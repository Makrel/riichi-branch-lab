#!/usr/bin/env python3
"""Select fixed profile-analysis cohorts from the amae MJS index.

Pools are restricted to players with strictly more than 200 archived games.
Current level and score are taken from the latest archived game per account.
The total is 10,000 players split as 3,334 / 3,333 / 3,333 (remainder to the
first category).

Priority rules:
  - unsuccessful: Expert I -> Expert II; within each level score < 600 first,
    then the rest (including unknown score);
  - average: Master I; score 1200..1600 first, then remaining 1000..1800,
    then any remaining Master I;
  - successful: descending level_id from Celestial Lv20 down through Saint,
    Master and Expert (all Celestial levels, then Saint III/II/I, etc.).

Within one priority tier candidates are ordered by SHA-256 of
"<seed>:<account_id>", so the fixed selection is reproducible without relying
on account-id order or index row order.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from tools.mjs_rank_distribution import celestial_level, level_label, rank_name
except ModuleNotFoundError:
    from mjs_rank_distribution import celestial_level, level_label, rank_name

CATEGORY_ORDER = ("unsuccessful", "average", "successful")
CATEGORY_LABELS = {
    "unsuccessful": "неуспешные",
    "average": "средние",
    "successful": "успешные",
}
TARGET_TOTAL = 10_000
TARGET_BY_CATEGORY = {"unsuccessful": 3_334, "average": 3_333, "successful": 3_333}
MIN_GAMES_EXCLUSIVE = 200
SELECTED_FIELDS = [
    "account_id",
    "category",
    "category_label",
    "rank_in_category",
    "priority",
    "priority_label",
    "rank",
    "level",
    "level_id",
    "score",
    "games",
    "latest_start_time",
    "latest_archive",
    "latest_uuid",
]
ELIGIBLE_FIELDS = [
    "account_id",
    "rank",
    "level",
    "level_id",
    "score",
    "games",
    "latest_start_time",
    "latest_archive",
    "latest_uuid",
]


def display_level(level_id: int) -> tuple[str | None, str | None]:
    rank = rank_name(level_id)
    if rank is None:
        return None, None
    if rank == "Celestial":
        return rank, celestial_level(level_id)
    return rank, level_label(level_id, rank)


def selection_key(account_id: int, seed: int) -> str:
    return hashlib.sha256(f"{seed}:{account_id}".encode("utf-8")).hexdigest()


def normalize_score(score: float | None) -> int | float | None:
    if score is None:
        return None
    value = float(score)
    return int(value) if value.is_integer() else round(value, 4)


def format_score(score: float | None) -> str:
    if score is None:
        return ""
    value = normalize_score(score)
    if isinstance(value, int):
        return str(value)
    return f"{value:.4f}".rstrip("0").rstrip(".").replace(".", ",")


def in_range(score: float | None, low: float, high: float) -> bool:
    return score is not None and low <= float(score) <= high


def scan_latest(db: Path) -> tuple[dict[int, tuple[tuple[int, str, str], int, float | None]], Counter[int], int]:
    connection = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    latest: dict[int, tuple[tuple[int, str, str], int, float | None]] = {}
    games_count: Counter[int] = Counter()
    skipped = 0
    query = """
        SELECT p.account_id, p.level_id, p.score, g.start_time, g.archive, p.uuid
        FROM players p
        JOIN games g ON g.uuid = p.uuid
        WHERE p.account_id IS NOT NULL
          AND p.level_id IS NOT NULL
    """
    started = time.monotonic()
    for index, row in enumerate(connection.execute(query), start=1):
        account_id, level_id, score, start_time, archive, uuid = row
        if level_id is None or level_id <= 0:
            skipped += 1
            continue
        games_count[account_id] += 1
        key = (int(start_time or 0), str(archive or ""), str(uuid or ""))
        current = latest.get(account_id)
        if current is None or key > current[0]:
            score_value = float(score) if isinstance(score, (int, float)) else None
            latest[account_id] = (key, int(level_id), score_value)
        if index % 5_000_000 == 0:
            print(
                f"scanned {index:,} rows, accounts {len(latest):,}, "
                f"{time.monotonic() - started:.0f}s",
                file=sys.stderr,
                flush=True,
            )
    connection.close()
    return latest, games_count, skipped


def build_candidates(
    latest: dict[int, tuple[tuple[int, str, str], int, float | None]],
    games_count: Counter[int],
    *,
    min_games_exclusive: int = MIN_GAMES_EXCLUSIVE,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for account_id, (key, level_id, score) in latest.items():
        games = games_count.get(account_id, 0)
        if games <= min_games_exclusive:
            continue
        rank, level = display_level(level_id)
        if rank is None:
            continue
        candidates.append({
            "account_id": int(account_id),
            "rank": rank,
            "level": level,
            "level_id": level_id,
            "score": score,
            "games": games,
            "latest_start_time": key[0],
            "latest_archive": key[1],
            "latest_uuid": key[2],
        })
    return candidates


def build_tiers(candidates: list[dict[str, Any]], category: str) -> list[dict[str, Any]]:
    if category == "unsuccessful":
        low = lambda p: p["score"] is not None and p["score"] < 600
        return [
            {
                "priority": 1,
                "label": "Expert I, score < 600",
                "match": lambda p: p["level"] == "Expert I" and low(p),
            },
            {
                "priority": 2,
                "label": "Expert I, остальные (score >= 600 или неизвестен)",
                "match": lambda p: p["level"] == "Expert I" and not low(p),
            },
            {
                "priority": 3,
                "label": "Expert II, score < 600",
                "match": lambda p: p["level"] == "Expert II" and low(p),
            },
            {
                "priority": 4,
                "label": "Expert II, остальные (score >= 600 или неизвестен)",
                "match": lambda p: p["level"] == "Expert II" and not low(p),
            },
        ]
    if category == "average":
        return [
            {
                "priority": 1,
                "label": "Master I, score 1200-1600",
                "match": lambda p: p["level"] == "Master I" and in_range(p["score"], 1200, 1600),
            },
            {
                "priority": 2,
                "label": "Master I, score 1000-1800 вне 1200-1600",
                "match": lambda p: (
                    p["level"] == "Master I"
                    and in_range(p["score"], 1000, 1800)
                    and not in_range(p["score"], 1200, 1600)
                ),
            },
            {
                "priority": 3,
                "label": "Master I, остальные (без ограничения по score)",
                "match": lambda p: (
                    p["level"] == "Master I"
                    and not in_range(p["score"], 1000, 1800)
                ),
            },
        ]
    if category == "successful":
        level_ids = sorted(
            {p["level_id"] for p in candidates if rank_name(p["level_id"]) is not None},
            reverse=True,
        )
        tiers = []
        for priority, level_id in enumerate(level_ids, start=1):
            _, name = display_level(level_id)
            tiers.append({
                "priority": priority,
                "label": name,
                "match": lambda p, lid=level_id: p["level_id"] == lid,
            })
        return tiers
    raise ValueError(f"unknown category: {category}")


def select_category(
    candidates: list[dict[str, Any]],
    category: str,
    *,
    target: int,
    seed: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tiers = build_tiers(candidates, category)
    selected: list[dict[str, Any]] = []
    selected_ids: set[int] = set()
    tier_stats: list[dict[str, Any]] = []
    for tier in tiers:
        pool = [
            p for p in candidates
            if tier["match"](p) and p["account_id"] not in selected_ids
        ]
        need = target - len(selected)
        chosen: list[dict[str, Any]] = []
        if need > 0 and pool:
            pool_sorted = sorted(
                pool,
                key=lambda p: (selection_key(p["account_id"], seed), p["account_id"]),
            )
            chosen = pool_sorted[:need]
            for player in chosen:
                entry = {
                    "account_id": player["account_id"],
                    "category": category,
                    "category_label": CATEGORY_LABELS[category],
                    "rank_in_category": len(selected) + 1,
                    "priority": tier["priority"],
                    "priority_label": tier["label"],
                    "rank": player["rank"],
                    "level": player["level"],
                    "level_id": player["level_id"],
                    "score": normalize_score(player["score"]),
                    "games": player["games"],
                    "latest_start_time": player["latest_start_time"],
                    "latest_archive": player["latest_archive"],
                    "latest_uuid": player["latest_uuid"],
                }
                selected.append(entry)
                selected_ids.add(player["account_id"])
        tier_stats.append({
            "priority": tier["priority"],
            "label": tier["label"],
            "eligible": len(pool),
            "selected": len(chosen),
        })
    if len(selected) < target:
        raise RuntimeError(
            f"{category}: selected {len(selected)} of {target}; "
            f"tiers: {[(t['label'], t['eligible']) for t in tier_stats]}"
        )
    return selected, tier_stats


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter=";", lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("datasets/amae-koromo/index.sqlite"))
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("datasets/amae-koromo/profile-cohorts"),
    )
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    latest, games_count, skipped = scan_latest(args.db)
    candidates = build_candidates(latest, games_count)
    selected_by_category: dict[str, list[dict[str, Any]]] = {}
    category_summaries: list[dict[str, Any]] = []
    for category in CATEGORY_ORDER:
        selected, tier_stats = select_category(
            candidates,
            category,
            target=TARGET_BY_CATEGORY[category],
            seed=args.seed,
        )
        selected_by_category[category] = selected
        category_summaries.append({
            "category": category,
            "category_label": CATEGORY_LABELS[category],
            "target": TARGET_BY_CATEGORY[category],
            "selected": len(selected),
            "tiers": tier_stats,
        })

    all_selected = [player for category in CATEGORY_ORDER for player in selected_by_category[category]]
    if len(all_selected) != TARGET_TOTAL:
        raise RuntimeError(f"selected {len(all_selected)} players, expected {TARGET_TOTAL}")

    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    summary = {
        "created_at": created_at,
        "db": str(args.db),
        "latest_definition": "max(start_time, archive, uuid) per account_id",
        "games_definition": "count of archived player rows per account_id across the full amae index",
        "min_games_exclusive": MIN_GAMES_EXCLUSIVE,
        "target_total": TARGET_TOTAL,
        "target_by_category": TARGET_BY_CATEGORY,
        "seed": args.seed,
        "within_tier_order": "sha256('<seed>:<account_id>') ascending, then account_id",
        "category_rules": {
            "unsuccessful": "Expert I -> Expert II; within each level score < 600 first, then the rest",
            "average": "Master I; score 1200-1600 inclusive, then 1000-1800 inclusive outside 1200-1600, then any score",
            "successful": "descending level_id from Celestial Lv20 down through Saint, Master and Expert",
        },
        "eligible_over_200_games": len(candidates),
        "selected_total": len(all_selected),
        "categories": category_summaries,
    }
    manifest = {**summary, "players": all_selected}
    (args.out_dir / "selection_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    (args.out_dir / "selected_players.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )

    csv_selected = []
    for player in all_selected:
        row = dict(player)
        row["score"] = format_score(player["score"])
        csv_selected.append(row)
    write_csv(args.out_dir / "selected_players.csv", SELECTED_FIELDS, csv_selected)

    eligible_rows = []
    for player in sorted(
        candidates,
        key=lambda p: (p["level_id"], p["score"] if p["score"] is not None else -1e18, p["account_id"]),
    ):
        row = {
            "account_id": player["account_id"],
            "rank": player["rank"],
            "level": player["level"],
            "level_id": player["level_id"],
            "score": format_score(player["score"]),
            "games": player["games"],
            "latest_start_time": player["latest_start_time"],
            "latest_archive": player["latest_archive"],
            "latest_uuid": player["latest_uuid"],
        }
        eligible_rows.append(row)
    write_csv(args.out_dir / "eligible_players.csv", ELIGIBLE_FIELDS, eligible_rows)

    for category in CATEGORY_ORDER:
        ids = [str(player["account_id"]) for player in selected_by_category[category]]
        (args.out_dir / f"{category}_account_ids.txt").write_text(
            "\n".join(ids) + "\n", encoding="utf-8"
        )

    print(json.dumps({
        "out_dir": str(args.out_dir),
        "eligible_over_200_games": len(candidates),
        "skipped_rows": skipped,
        "selected_total": len(all_selected),
        "categories": [
            {
                "category": item["category"],
                "target": item["target"],
                "selected": item["selected"],
                "used_tiers": [
                    (t["priority"], t["label"], t["eligible"], t["selected"])
                    for t in item["tiers"] if t["selected"] > 0
                ],
                "cutoff_tier": next(
                    (t for t in item["tiers"] if 0 < t["selected"] < t["eligible"]),
                    None,
                ),
            }
            for item in category_summaries
        ],
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
