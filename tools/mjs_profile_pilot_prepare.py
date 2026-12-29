#!/usr/bin/env python3
"""Prepare a small profile pilot from the frozen 10k profile cohort.

Selects 30 players per category (by default) and 10 games per player from ten
evenly spaced amae archives, writes a pilot-compatible manifest with all four
players per game, and extracts only the needed .json/.recordData members.

Run with the S42 Python 3.12 environment (it has zstandard):

    datasets/mortal-s42-src/.venv/Scripts/python.exe tools/mjs_profile_pilot_prepare.py \
      --out-dir datasets/amae-koromo/profile-pilot
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from amae_sample_extract import extract_members  # noqa: E402

CATEGORY_ORDER = ("unsuccessful", "average", "successful")


def choose_archives(connection: sqlite3.Connection, count: int) -> list[str]:
    names = [row[0] for row in connection.execute("SELECT name FROM archives ORDER BY name")]
    if count >= len(names):
        return names
    if count <= 1:
        return names[:1]
    return [names[round(index * (len(names) - 1) / (count - 1))] for index in range(count)]


def priority(seed: int, account_id: int, uuid: str) -> int:
    digest = hashlib.blake2b(
        f"{seed}:{account_id}:{uuid}".encode("utf-8"), digest_size=8
    ).digest()
    return int.from_bytes(digest, "big")


def sample_uuids(games: list[dict[str, Any]], count: int, seed: int, account_id: int) -> list[str]:
    if len(games) <= count:
        return sorted(str(game["uuid"]) for game in games)
    ranked = sorted(
        games,
        key=lambda game: (priority(seed, account_id, str(game["uuid"])), str(game["uuid"])),
    )
    return sorted(str(game["uuid"]) for game in ranked[:count])


def chunked(values: list[Any], size: int):
    for start in range(0, len(values), size):
        yield values[start:start + size]


_WORKER_CONN: sqlite3.Connection | None = None
_WORKER_ARCHIVES: set[str] = set()


def _init_archive_worker(db: str, archives: tuple[str, ...]) -> None:
    global _WORKER_CONN, _WORKER_ARCHIVES
    _WORKER_CONN = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    _WORKER_ARCHIVES = set(archives)


def _account_games_in_archives(task: tuple[int, int]) -> tuple[int, int, list[dict[str, Any]]]:
    account_id, _ = task
    assert _WORKER_CONN is not None
    rows = _WORKER_CONN.execute(
        "SELECT g.uuid, g.archive, g.start_time, p.seat "
        "FROM players p INDEXED BY idx_players_account "
        "JOIN games g ON g.uuid = p.uuid "
        "WHERE p.account_id = ?",
        (account_id,),
    ).fetchall()
    games = [
        {"uuid": str(row[0]), "archive": row[1], "start_time": row[2], "seat": int(row[3])}
        for row in rows
        if row[1] in _WORKER_ARCHIVES
    ]
    return account_id, len(rows), games


def fetch_game_meta(connection: sqlite3.Connection, uuids: list[str]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for chunk in chunked(uuids, 500):
        placeholders = ",".join("?" for _ in chunk)
        query = f"""
            SELECT uuid, archive, date, category, mode_id, start_time,
                   json_member, record_member
            FROM games
            WHERE uuid IN ({placeholders})
        """
        for row in connection.execute(query, chunk):
            result[str(row[0])] = {
                "uuid": str(row[0]),
                "archive": row[1],
                "date": row[2],
                "category": row[3],
                "mode_id": row[4],
                "start_time": row[5],
                "json_member": row[6],
                "record_member": row[7],
            }
    return result


def fetch_game_players(connection: sqlite3.Connection, uuids: list[str]) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for chunk in chunked(uuids, 400):
        placeholders = ",".join("?" for _ in chunk)
        query = f"""
            SELECT uuid, seat, account_id, nickname, level_id, major,
                   score, band, grading_score, total_point
            FROM players
            WHERE uuid IN ({placeholders})
            ORDER BY uuid, seat
        """
        for row in connection.execute(query, chunk):
            result[str(row[0])].append({
                "seat": int(row[1]),
                "account_id": int(row[2]) if row[2] is not None else None,
                "nickname": row[3],
                "level_id": row[4],
                "major": row[5],
                "score": row[6],
                "band": row[7],
                "grading_score": row[8],
                "total_point": row[9],
            })
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "datasets/amae-koromo/index.sqlite")
    parser.add_argument(
        "--selected",
        type=Path,
        default=ROOT / "datasets/amae-koromo/profile-cohorts/selected_players.json",
    )
    parser.add_argument("--out-dir", type=Path, default=ROOT / "datasets/amae-koromo/profile-pilot")
    parser.add_argument("--players-per-category", type=int, default=30)
    parser.add_argument("--games-per-player", type=int, default=10)
    parser.add_argument("--archives", type=int, default=10)
    parser.add_argument(
        "--candidate-pool-per-category",
        type=int,
        default=300,
        help="pre-filter this many ranked cohort players per category for the pilot",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--s42-players-per-category", type=int, default=10,
                        help="deterministic subset for Mortal sidecars; 0 disables")
    parser.add_argument("--skip-extract", action="store_true")
    args = parser.parse_args()
    started = time.monotonic()
    payload = json.loads(args.selected.read_text(encoding="utf-8"))
    selected_players = payload["players"] if isinstance(payload, dict) else payload
    selected_by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    selected_info: dict[int, dict[str, Any]] = {}
    for player in selected_players:
        account_id = int(player["account_id"])
        category = str(player.get("category") or "unknown")
        item = {
            "account_id": account_id,
            "category": category,
            "level": player.get("level"),
            "level_id": player.get("level_id"),
            "score": player.get("score"),
            "rank_in_category": player.get("rank_in_category"),
            "games_total": player.get("games"),
        }
        selected_by_category[category].append(item)
        selected_info[account_id] = item
    selected_ids = set(selected_info)

    connection = sqlite3.connect(f"file:{args.db}?mode=ro&immutable=1", uri=True)
    archives = choose_archives(connection, args.archives)
    print(f"archives ({len(archives)}): {', '.join(archives)}", file=sys.stderr, flush=True)
    by_account: dict[int, list[dict[str, Any]]] = defaultdict(list)
    scanned = 0
    candidate_ids: set[int] = set()
    for category in CATEGORY_ORDER:
        ranked = sorted(
            selected_by_category.get(category, []),
            key=lambda player: (
                player.get("rank_in_category") if player.get("rank_in_category") is not None else 10**9,
                player["account_id"],
            ),
        )
        candidate_ids.update(
            player["account_id"]
            for player in ranked[: args.candidate_pool_per_category]
        )
    print(
        f"candidate accounts for pilot scan: {len(candidate_ids):,}",
        file=sys.stderr,
        flush=True,
    )
    tasks = [(account_id, 0) for account_id in sorted(candidate_ids)]
    if args.workers <= 1:
        _init_archive_worker(str(args.db), tuple(archives))
        results = (_account_games_in_archives(task) for task in tasks)
        for index, (account_id, total_rows, games) in enumerate(results, start=1):
            scanned += total_rows
            if games:
                by_account[account_id] = games
            if index % 1000 == 0:
                print(
                    f"scanned {index:,} accounts, present in chosen archives {len(by_account):,}, "
                    f"{time.monotonic() - started:.0f}s",
                    file=sys.stderr,
                    flush=True,
                )
    else:
        with ProcessPoolExecutor(
            max_workers=args.workers,
            initializer=_init_archive_worker,
            initargs=(str(args.db), tuple(archives)),
        ) as executor:
            for index, (account_id, total_rows, games) in enumerate(
                executor.map(_account_games_in_archives, tasks, chunksize=4), start=1
            ):
                scanned += total_rows
                if games:
                    by_account[account_id] = games
                if index % 1000 == 0:
                    print(
                        f"scanned {index:,} accounts, present in chosen archives {len(by_account):,}, "
                        f"{time.monotonic() - started:.0f}s",
                        file=sys.stderr,
                        flush=True,
                    )
    print(
        f"scanned {scanned:,} total account-game rows; selected accounts present {len(by_account):,}; "
        f"selected game rows in chosen archives {sum(len(v) for v in by_account.values()):,}",
        file=sys.stderr,
        flush=True,
    )

    pilot_accounts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sampled_accounts: dict[int, list[str]] = {}
    for category in CATEGORY_ORDER:
        candidates = [
            player for player in selected_by_category.get(category, [])
            if len(by_account.get(player["account_id"], [])) >= args.games_per_player
        ]
        candidates.sort(key=lambda player: (
            player.get("rank_in_category") if player.get("rank_in_category") is not None else 10**9,
            player["account_id"],
        ))
        chosen = candidates[: args.players_per_category]
        if len(chosen) < args.players_per_category:
            print(
                f"warning: {category}: only {len(chosen)} of {args.players_per_category} "
                f"players have >={args.games_per_player} games in chosen archives",
                file=sys.stderr,
            )
        for player in chosen:
            account_id = player["account_id"]
            uuids = sample_uuids(by_account[account_id], args.games_per_player, args.seed, account_id)
            sampled_accounts[account_id] = uuids
            pilot_accounts[category].append({
                **player,
                "games_in_chosen_archives": len(by_account[account_id]),
                "sampled_games": uuids,
            })
    target_uuids = sorted({uuid for uuids in sampled_accounts.values() for uuid in uuids})
    if not target_uuids:
        print("error: no pilot games selected", file=sys.stderr)
        connection.close()
        return 1
    meta = fetch_game_meta(connection, target_uuids)
    players_by_game = fetch_game_players(connection, target_uuids)
    connection.close()

    target_lookup = {
        account_id: selected_info[account_id]["category"]
        for account_id in sampled_accounts
    }
    selected_games = []
    for uuid in target_uuids:
        game_meta = meta.get(uuid)
        if game_meta is None:
            continue
        players = players_by_game.get(uuid, [])
        game_targets = [
            player["account_id"] for player in players
            if player.get("account_id") in target_lookup
        ]
        selected_games.append({
            **game_meta,
            "players": players,
            "target_accounts": game_targets,
        })

    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    manifest = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "amae-koromo profile pilot",
        "db": str(args.db),
        "archives": archives,
        "players_per_category": args.players_per_category,
        "games_per_player": args.games_per_player,
        "seed": args.seed,
        "limit": len(selected_games),
        "pilot_accounts": {category: pilot_accounts.get(category, []) for category in CATEGORY_ORDER},
        "selected": selected_games,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    s42_games: list[str] = []
    if args.s42_players_per_category > 0:
        for category in CATEGORY_ORDER:
            accounts = pilot_accounts.get(category, [])[: args.s42_players_per_category]
            s42_uuids = sorted({
                str(uuid)
                for account in accounts
                for uuid in account.get("sampled_games", [])
            })
            s42_games.extend(str(out / "mjlog" / f"{uuid}.mjlog") for uuid in s42_uuids)
        s42_games = sorted(set(s42_games))
        (out / "s42_game_list.txt").write_text(
            "".join(f"{path}\n" for path in s42_games), encoding="utf-8"
        )
    written = 0
    archives_used = 0
    if not args.skip_extract:
        written, archives_used = extract_members(Path(ROOT / "datasets/amae-koromo"), selected_games, out)
    print(json.dumps({
        "out_dir": str(out),
        "archives": archives,
        "pilot_accounts": {category: len(pilot_accounts.get(category, [])) for category in CATEGORY_ORDER},
        "candidate_accounts_scanned": len(candidate_ids),
        "games": len(selected_games),
        "s42_subset_games": len(s42_games),
        "members_written": written,
        "archives_extracted": archives_used,
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
