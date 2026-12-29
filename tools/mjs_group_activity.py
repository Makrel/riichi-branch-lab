#!/usr/bin/env python3
"""Percentage of current players in selected MJS subgroups by archived games.

For each account, the current subgroup comes from the latest archived game
(max start_time, archive, uuid). Games played is the number of archived player
rows (games) for that account across the whole index.

Writes an MS Office-friendly CSV: UTF-8 BOM, ';' delimiter, decimal comma.
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

try:
    from tools.mjs_rank_distribution import level_label, rank_name
except ModuleNotFoundError:
    from mjs_rank_distribution import level_label, rank_name

TARGET_GROUPS = ("Expert I", "Expert II", "Expert III", "Master I")
THRESHOLDS = (100, 200, 500)
CSV_FIELDS = [
    "Подгруппа",
    "Игроков",
    ">100 игр (чел.)",
    ">100 игр (%)",
    ">200 игр (чел.)",
    ">200 игр (%)",
    ">500 игр (чел.)",
    ">500 игр (%)",
]


def scan_latest_and_counts(db: Path) -> tuple[dict[int, int], Counter[int], int]:
    connection = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    latest: dict[int, tuple[tuple[int, str, str], int]] = {}
    games_count: Counter[int] = Counter()
    skipped = 0
    query = """
        SELECT p.account_id, p.level_id, g.start_time, g.archive, p.uuid
        FROM players p
        JOIN games g ON g.uuid = p.uuid
        WHERE p.account_id IS NOT NULL
          AND p.level_id IS NOT NULL
    """
    started = time.monotonic()
    for index, row in enumerate(connection.execute(query), start=1):
        account_id, level_id, start_time, archive, uuid = row
        if level_id is None or level_id <= 0:
            skipped += 1
            continue
        games_count[account_id] += 1
        key = (int(start_time or 0), str(archive or ""), str(uuid or ""))
        current = latest.get(account_id)
        if current is None or key > current[0]:
            latest[account_id] = (key, int(level_id))
        if index % 5_000_000 == 0:
            print(
                f"scanned {index:,} rows, accounts {len(latest):,}, "
                f"{time.monotonic() - started:.0f}s",
                file=sys.stderr,
                flush=True,
            )
    connection.close()
    return {account_id: level_id for account_id, (_, level_id) in latest.items()}, games_count, skipped


def format_percent(part: int, total: int) -> str:
    value = (part / total * 100.0) if total else 0.0
    return f"{value:.2f}".replace(".", ",")


def build_rows(latest: dict[int, int], games_count: Counter[int]) -> list[dict[str, Any]]:
    stats = {group: {"players": 0, **{threshold: 0 for threshold in THRESHOLDS}} for group in TARGET_GROUPS}
    for account_id, level_id in latest.items():
        rank = rank_name(level_id)
        if rank is None:
            continue
        group = level_label(level_id, rank)
        if group not in stats:
            continue
        stats[group]["players"] += 1
        games = games_count.get(account_id, 0)
        for threshold in THRESHOLDS:
            if games > threshold:
                stats[group][threshold] += 1
    rows: list[dict[str, Any]] = []
    for group in TARGET_GROUPS:
        item = stats[group]
        total = item["players"]
        row: dict[str, Any] = {
            "Подгруппа": group,
            "Игроков": total,
        }
        for threshold in THRESHOLDS:
            count = item[threshold]
            row[f">{threshold} игр (чел.)"] = count
            row[f">{threshold} игр (%)"] = format_percent(count, total)
        rows.append(row)
    return rows


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, delimiter=";", lineterminator="\r\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("datasets/amae-koromo/index.sqlite"))
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("datasets/amae-koromo/rank-distribution-by-level/games_thresholds.csv"),
    )
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    latest, games_count, skipped = scan_latest_and_counts(args.db)
    rows = build_rows(latest, games_count)
    write_csv(args.out, rows)
    print(json.dumps({
        "out": str(args.out),
        "accounts": len(latest),
        "skipped_rows": skipped,
        "rows": rows,
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
