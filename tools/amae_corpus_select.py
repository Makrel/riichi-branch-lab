#!/usr/bin/env python3
"""Select experienced low/mid-rank players and their games from the amae index.

The index contains MJS `level.id`/`level.score` per player-game. For a first
sustained-failure corpus, a useful proxy is a player who has played at least
``--min-games`` archived games and whose highest observed major rank is low
(3 or less) or medium (4). Within each band, the ``--bottom-pct`` fraction by
average ``grading_score`` is selected.

Examples:
    python tools/amae_corpus_select.py \
      --db datasets/amae-koromo/index.sqlite \
      --out-dir datasets/amae-koromo/corpus --min-games 100
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from pathlib import Path
from typing import Any

BAND_NAMES = {"low": 3, "medium": 4}


def select_players(
    connection: sqlite3.Connection,
    *,
    min_games: int,
    bottom_pct: float,
    bands: tuple[str, ...],
    max_players: int | None,
) -> list[dict[str, Any]]:
    if not 0 < bottom_pct <= 1:
        raise ValueError("bottom_pct must be in (0, 1]")
    query = """
SELECT p.account_id,
       COUNT(*) AS games,
       AVG(p.grading_score) AS avg_grading,
       AVG(p.total_point) AS avg_points,
       MAX(p.major) AS max_major,
       MIN(p.major) AS min_major
FROM players p
WHERE p.account_id IS NOT NULL
  AND p.major IS NOT NULL
  AND p.grading_score IS NOT NULL
GROUP BY p.account_id
HAVING COUNT(*) >= ?
"""
    stats: list[dict[str, Any]] = []
    for row in connection.execute(query, (min_games,)):
        max_major = row[4]
        if max_major <= 3:
            band = "low"
        elif max_major == 4:
            band = "medium"
        else:
            band = "high"
        if band not in bands:
            continue
        stats.append({
            "account_id": row[0],
            "band": band,
            "games": row[1],
            "avg_grading": float(row[2]) if row[2] is not None else None,
            "avg_points": float(row[3]) if row[3] is not None else None,
            "max_major": row[4],
            "min_major": row[5],
            "first_archive": None,
            "last_archive": None,
        })

    # Ranking in Python avoids a SQLite window over millions of rows while
    # keeping the exact same threshold: bottom fraction by average grading.
    selected: list[dict[str, Any]] = []
    for band in bands:
        group = [item for item in stats if item["band"] == band]
        group.sort(key=lambda item: (item["avg_grading"] or 0.0, -item["games"], item["account_id"]))
        band_count = len(group)
        cutoff = max(1, int(band_count * bottom_pct))
        for position, item in enumerate(group[:cutoff], start=1):
            selected.append({
                **item,
                "avg_grading": round(item["avg_grading"], 4) if item["avg_grading"] is not None else None,
                "avg_points": round(item["avg_points"], 4) if item["avg_points"] is not None else None,
                "position": position,
                "band_count": band_count,
            })
    selected.sort(key=lambda item: (item["band"], item["position"]))
    if max_players is not None:
        per_band = max(1, max_players // len(bands))
        limited = []
        counts = {band: 0 for band in bands}
        for item in selected:
            band = item["band"]
            if counts[band] >= per_band or len(limited) >= max_players:
                continue
            counts[band] += 1
            limited.append(item)
        selected = limited
    return selected


def select_games(
    connection: sqlite3.Connection,
    targets: list[dict[str, Any]],
    *,
    max_games: int | None,
) -> list[str]:
    if not targets:
        return []
    ids = [item["account_id"] for item in targets]
    placeholders = ",".join("?" for _ in ids)
    query = f"""
SELECT DISTINCT p.uuid
FROM players p
WHERE p.account_id IN ({placeholders})
ORDER BY p.uuid
"""
    params: list[Any] = list(ids)
    if max_games is not None:
        query += " LIMIT ?"
        params.append(max_games)
    return [row[0] for row in connection.execute(query, params)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("datasets/amae-koromo/index.sqlite"))
    parser.add_argument("--out-dir", type=Path, default=Path("datasets/amae-koromo/corpus"))
    parser.add_argument("--min-games", type=int, default=20)
    parser.add_argument("--bottom-pct", type=float, default=0.2)
    parser.add_argument("--bands", default="low,medium")
    parser.add_argument("--max-players", type=int, default=None)
    parser.add_argument("--max-games", type=int, default=None)
    args = parser.parse_args()
    bands = tuple(part.strip() for part in args.bands.split(",") if part.strip())
    if not bands or any(band not in BAND_NAMES for band in bands):
        parser.error("--bands must contain low and/or medium")
    connection = sqlite3.connect(args.db)
    try:
        targets = select_players(
            connection,
            min_games=args.min_games,
            bottom_pct=args.bottom_pct,
            bands=bands,
            max_players=args.max_players,
        )
        games = select_games(connection, targets, max_games=args.max_games)
    finally:
        connection.close()
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    (out / "targets.json").write_text(
        json.dumps(targets, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    (out / "games.txt").write_text("".join(f"{uuid}\n" for uuid in games), encoding="utf-8")
    with (out / "targets.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(targets[0]) if targets else [
            "account_id", "band", "games", "avg_grading", "avg_points",
            "max_major", "min_major", "first_archive", "last_archive",
            "position", "band_count",
        ])
        writer.writeheader()
        writer.writerows(targets)
    print(json.dumps({
        "db": str(args.db),
        "out_dir": str(out),
        "min_games": args.min_games,
        "bottom_pct": args.bottom_pct,
        "bands": list(bands),
        "players": len(targets),
        "games": len(games),
        "by_band": {
            band: sum(1 for target in targets if target["band"] == band)
            for band in bands
        },
    }, ensure_ascii=False, indent=1))
    return 0 if targets else 1


if __name__ == "__main__":
    raise SystemExit(main())