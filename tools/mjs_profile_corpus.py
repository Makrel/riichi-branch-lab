#!/usr/bin/env python3
"""Build a fixed, equal-size game corpus for the 10,000 profile players.

The input is the frozen ``profile-cohorts/selected_players.json`` manifest.
For each selected account this tool samples the same number of archived games
(default 20) using a deterministic hash priority, then stores:

  - account_games.json / account_games.csv: account -> sampled game UUIDs;
  - games.json: unique sampled game metadata and selected participants;
  - sampled_games.txt: unique UUID list for extraction tools;
  - summary.json: counts, category split and rough storage/time estimates.

Sampling is uniform over each account's archived games (not recent-only) and
independent of index row order. The full index is scanned once; no tar archive
is unpacked here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import heapq
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SELECTED_DEFAULT = ROOT / "datasets/amae-koromo/profile-cohorts/selected_players.json"
OUT_DEFAULT = ROOT / "datasets/amae-koromo/profile-cohorts/corpus"
SAMPLE1000_DEFAULT = ROOT / "datasets/amae-koromo/sample1000"

# Verified from docs/15 (sample1000, 1000 games, 64 workers, CUDA):
# 4,403.8 s for 1,000 games => 4.4038 s per unique game wall time.
S42_SECONDS_PER_GAME_64_WORKERS = 4.4038
# Rough single-worker profile timing measured on one sample1000 game.
PROFILE_CPU_SECONDS_PER_GAME = 11.5


def priority(seed: int, account_id: int, uuid: str) -> int:
    digest = hashlib.blake2b(
        f"{seed}:{account_id}:{uuid}".encode("utf-8"), digest_size=8
    ).digest()
    return int.from_bytes(digest, "big")


def load_selected(path: Path) -> dict[int, dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    players = payload.get("players") if isinstance(payload, dict) else payload
    selected: dict[int, dict[str, Any]] = {}
    for item in players:
        account_id = int(item["account_id"])
        selected[account_id] = {
            "account_id": account_id,
            "category": item.get("category"),
            "category_label": item.get("category_label"),
            "level": item.get("level"),
            "level_id": item.get("level_id"),
            "score": item.get("score"),
            "games_total": int(item.get("games") or 0),
        }
    return selected


_WORKER_CONN: sqlite3.Connection | None = None


def _init_worker(db: str) -> None:
    global _WORKER_CONN
    _WORKER_CONN = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)


def _scan_account(task: tuple[int, int, int]) -> tuple[int, int, list[tuple[str, int]]]:
    account_id, games_per_player, seed = task
    assert _WORKER_CONN is not None
    rows = _WORKER_CONN.execute(
        "SELECT p.uuid, p.seat FROM players p INDEXED BY idx_players_account "
        "WHERE p.account_id = ?",
        (account_id,),
    ).fetchall()
    heap: list[tuple[int, str, int]] = []
    for uuid, seat in rows:
        uuid_text = str(uuid)
        key = priority(seed, account_id, uuid_text)
        entry = (-key, uuid_text, int(seat))
        if len(heap) < games_per_player:
            heapq.heappush(heap, entry)
        else:
            worst = -heap[0][0]
            if key < worst:
                heapq.heapreplace(heap, entry)
    return account_id, len(rows), [(uuid, seat) for _, uuid, seat in heap]


def scan_and_sample(
    db: Path,
    selected: dict[int, dict[str, Any]],
    games_per_player: int,
    seed: int,
    workers: int = 16,
) -> tuple[dict[int, list[str]], dict[str, list[tuple[int, int]]], Counter[int], int]:
    tasks = [(account_id, games_per_player, seed) for account_id in sorted(selected)]
    seen_counts: Counter[int] = Counter()
    sampled: dict[int, list[str]] = {}
    participants: dict[str, list[tuple[int, int]]] = defaultdict(list)
    started = time.monotonic()
    if workers <= 1:
        _init_worker(str(db))
        results = (_scan_account(task) for task in tasks)
        for index, result in enumerate(results, start=1):
            account_id, count, chosen = result
            seen_counts[account_id] = count
            sampled[account_id] = sorted(uuid for uuid, _ in chosen)
            for uuid, seat in chosen:
                participants[uuid].append((account_id, seat))
            if index % 1000 == 0:
                print(f"scanned {index:,} accounts, {time.monotonic() - started:.0f}s",
                      file=sys.stderr, flush=True)
    else:
        with ProcessPoolExecutor(
            max_workers=workers, initializer=_init_worker, initargs=(str(db),)
        ) as executor:
            for index, result in enumerate(executor.map(_scan_account, tasks, chunksize=4), start=1):
                account_id, count, chosen = result
                seen_counts[account_id] = count
                sampled[account_id] = sorted(uuid for uuid, _ in chosen)
                for uuid, seat in chosen:
                    participants[uuid].append((account_id, seat))
                if index % 1000 == 0:
                    print(
                        f"scanned {index:,} accounts, {time.monotonic() - started:.0f}s",
                        file=sys.stderr,
                        flush=True,
                    )
    for uuid, values in participants.items():
        values.sort()
    return sampled, participants, seen_counts, sum(seen_counts.values())


def fetch_game_metadata(db: Path, uuids: list[str], chunk_size: int = 500) -> dict[str, dict[str, Any]]:
    connection = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    metadata: dict[str, dict[str, Any]] = {}
    for start in range(0, len(uuids), chunk_size):
        chunk = uuids[start:start + chunk_size]
        placeholders = ",".join("?" for _ in chunk)
        query = f"""
            SELECT uuid, archive, date, category, mode_id, start_time,
                   json_member, record_member
            FROM games
            WHERE uuid IN ({placeholders})
        """
        for row in connection.execute(query, chunk):
            metadata[str(row[0])] = {
                "uuid": str(row[0]),
                "archive": row[1],
                "date": row[2],
                "category": row[3],
                "mode_id": row[4],
                "start_time": row[5],
                "json_member": row[6],
                "record_member": row[7],
            }
    connection.close()
    return metadata


def dir_bytes(path: Path) -> int:
    if not path.is_dir():
        return 0
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def estimate_volume(
    sample1000: Path,
    unique_games: int,
    full_player_game_rows: int,
) -> dict[str, Any]:
    raw_dir = sample1000 / "games"
    mjlog_dir = sample1000 / "mjlog"
    sidecar_dir = sample1000 / "sidecars"
    sample_games = 1000
    raw_per_game = dir_bytes(raw_dir) / sample_games if raw_dir.is_dir() else None
    mjlog_per_game = dir_bytes(mjlog_dir) / sample_games if mjlog_dir.is_dir() else None
    sidecar_per_game = dir_bytes(sidecar_dir) / sample_games if sidecar_dir.is_dir() else None

    def mb(value: float | None, count: int) -> float | None:
        return round(value * count / (1024 * 1024), 1) if value is not None else None

    def gb(value: float | None, count: int) -> float | None:
        return round(value * count / (1024 ** 3), 2) if value is not None else None

    s42_hours = unique_games * S42_SECONDS_PER_GAME_64_WORKERS / 3600.0
    profile_hours = unique_games * PROFILE_CPU_SECONDS_PER_GAME / 3600.0
    return {
        "unique_games": unique_games,
        "full_cohort_player_game_rows": full_player_game_rows,
        "sample1000_baseline": {
            "raw_dir_mb_per_1000_games": round(dir_bytes(raw_dir) / (1024 * 1024), 1) if raw_dir.is_dir() else None,
            "mjlog_dir_mb_per_1000_games": round(dir_bytes(mjlog_dir) / (1024 * 1024), 1) if mjlog_dir.is_dir() else None,
            "sidecar_dir_mb_per_1000_games": round(dir_bytes(sidecar_dir) / (1024 * 1024), 1) if sidecar_dir.is_dir() else None,
        },
        "estimated_sampled_corpus": {
            "raw_pb_json_mb": mb(raw_per_game, unique_games),
            "mjlog_mb": mb(mjlog_per_game, unique_games),
            "s42_sidecar_json_mb": mb(sidecar_per_game, unique_games),
            "s42_export_hours_64workers": round(s42_hours, 1),
            "s42_export_days_64workers": round(s42_hours / 24.0, 1),
            "proxy_profile_cpu_hours_1worker": round(profile_hours, 1),
        },
        "note": (
            "Estimates use sample1000 byte sizes per game and verified S42 timing "
            "(4,403.8 s / 1,000 games, 64 workers, CUDA). Actual timings vary with "
            "duplicate games, archival extraction and hardware."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "datasets/amae-koromo/index.sqlite")
    parser.add_argument("--selected", type=Path, default=SELECTED_DEFAULT)
    parser.add_argument("--out-dir", type=Path, default=OUT_DEFAULT)
    parser.add_argument("--games-per-player", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--sample1000", type=Path, default=SAMPLE1000_DEFAULT)
    args = parser.parse_args()
    if args.games_per_player <= 0:
        parser.error("--games-per-player must be positive")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    selected = load_selected(args.selected)
    sampled, participants, seen_counts, scanned_selected = scan_and_sample(
        args.db, selected, args.games_per_player, args.seed, workers=args.workers
    )
    unique_uuids = sorted(participants)
    game_metadata = fetch_game_metadata(args.db, unique_uuids)
    missing_metadata = [uuid for uuid in unique_uuids if uuid not in game_metadata]

    account_rows = []
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: {"accounts": 0, "sampled_slots": 0})
    for account_id in sorted(selected):
        info = selected[account_id]
        uuids = sampled.get(account_id, [])
        account_rows.append({
            **info,
            "found_games_in_index": seen_counts.get(account_id, 0),
            "sampled_games": uuids,
        })
        stats = by_category[info["category"] or "unknown"]
        stats["accounts"] += 1
        stats["sampled_slots"] += len(uuids)

    games_rows = []
    for uuid in unique_uuids:
        meta = game_metadata.get(uuid, {})
        games_rows.append({
            "uuid": uuid,
            "archive": meta.get("archive"),
            "date": meta.get("date"),
            "category": meta.get("category"),
            "mode_id": meta.get("mode_id"),
            "start_time": meta.get("start_time"),
            "json_member": meta.get("json_member"),
            "record_member": meta.get("record_member"),
            "selected_participants": [
                {"account_id": account_id, "seat": seat}
                for account_id, seat in participants.get(uuid, [])
            ],
        })

    summary = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "db": str(args.db),
        "selected_manifest": str(args.selected),
        "games_per_player": args.games_per_player,
        "seed": args.seed,
        "sampling": (
            "uniform deterministic sample per account: lowest blake2b-64 of "
            "'<seed>:<account_id>:<uuid>' across all archived games"
        ),
        "accounts": len(selected),
        "selected_rows_in_index": scanned_selected,
        "expected_selected_rows": sum(item["games_total"] for item in selected.values()),
        "accounts_with_fewer_than_requested_games": sum(
            1 for account_id in selected
            if len(sampled.get(account_id, [])) < args.games_per_player
        ),
        "sampled_slots": sum(len(values) for values in sampled.values()),
        "unique_games": len(unique_uuids),
        "unique_games_missing_metadata": len(missing_metadata),
        "by_category": dict(by_category),
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }
    summary["volume_estimate"] = estimate_volume(
        args.sample1000, len(unique_uuids), scanned_selected
    )

    (args.out_dir / "account_games.json").write_text(
        json.dumps(account_rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    (args.out_dir / "games.json").write_text(
        json.dumps(games_rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    (args.out_dir / "sampled_games.txt").write_text(
        "".join(f"{uuid}\n" for uuid in unique_uuids), encoding="utf-8"
    )
    (args.out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    with (args.out_dir / "account_games.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\r\n")
        writer.writerow([
            "account_id", "category", "level", "level_id", "score",
            "games_total", "found_games_in_index", "sampled_count", "sampled_games",
        ])
        for row in account_rows:
            writer.writerow([
                row["account_id"], row["category"], row["level"], row["level_id"],
                row["score"], row["games_total"], row["found_games_in_index"],
                len(row["sampled_games"]), "|".join(row["sampled_games"]),
            ])
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
