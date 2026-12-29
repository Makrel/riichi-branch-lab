#!/usr/bin/env python3
"""Build a distribution of current MJS players by rank and rating points.

"Current" means the latest archived game per account_id (max game start_time,
then archive/date). The index is read-only and immutable, so no tar archive is
scanned again.

Grouping requested by the project:
  - Novice / Adept: one group per rank, no level or score subdivision;
  - Expert: 150-point buckets, also split by sublevels I/II/III;
  - Master / Saint: 400-point buckets, also split by sublevels I/II/III;
  - Celestial: one row per level, plus an exact per-Soul-Points CSV.

The aggregated files are rank_distribution.*; the newer sublevel report is
rank_distribution_by_level.{json,csv,md}.

Run with the release or S42 Python environment:

    python tools/mjs_rank_distribution.py \
      --db datasets/amae-koromo/index.sqlite \
      --out-dir datasets/amae-koromo/rank-distribution-by-level
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RANK_BY_MAJOR = {
    1: "Novice",
    2: "Adept",
    3: "Expert",
    4: "Master",
    5: "Saint",
    6: "Celestial",
    7: "Celestial",
}


def level_major(level_id: int) -> int:
    return (level_id // 100) % 100


def rank_name(level_id: int) -> str | None:
    return RANK_BY_MAJOR.get(level_major(level_id))


BUCKET_WIDTHS = {"Expert": 150, "Master": 400, "Saint": 400}
RANK_ORDER = ("Novice", "Adept", "Expert", "Master", "Saint")
ROMAN_BY_SUBLEVEL = {1: "I", 2: "II", 3: "III"}
PRIMARY_BY_RANK = {"Expert": 3, "Master": 4, "Saint": 5}
LEVEL_NAMES = tuple(
    f"{rank} {ROMAN_BY_SUBLEVEL[sub]}"
    for rank in ("Expert", "Master", "Saint")
    for sub in (1, 2, 3)
)
LEVEL_RANK = {
    f"{rank} {ROMAN_BY_SUBLEVEL[sub]}": rank
    for rank in ("Expert", "Master", "Saint")
    for sub in (1, 2, 3)
}
LEVEL_IDS = {
    f"{rank} {ROMAN_BY_SUBLEVEL[sub]}": 10000 + PRIMARY_BY_RANK[rank] * 100 + sub
    for rank in ("Expert", "Master", "Saint")
    for sub in (1, 2, 3)
}


def level_label(level_id: int, rank: str) -> str:
    if rank not in BUCKET_WIDTHS:
        return rank
    return f"{rank} {ROMAN_BY_SUBLEVEL.get(level_id % 100, str(level_id % 100))}"


def bucket_label(rank: str, score: float | None) -> str:
    if rank in {"Novice", "Adept"}:
        return rank
    if score is None:
        return "unknown"
    points = max(0, int(score))
    width = BUCKET_WIDTHS.get(rank)
    if width is None:
        return "unknown"
    low = (points // width) * width
    return f"{low}-{low + width - 1}"


def celestial_level(level_id: int) -> str:
    minor = level_id % 100
    if level_id == 10601 or minor == 1:
        return "Celestial Lv1" if level_id != 10601 else "Celestial (legacy)"
    return f"Celestial Lv{minor}"


def build_latest(db: Path) -> tuple[dict[int, tuple[tuple[int, str, str], int, int, float | None]], int]:
    """Return account_id -> latest tuple and number of skipped rows."""
    connection = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
    latest: dict[int, tuple[tuple[int, str, str], int, int, float | None]] = {}
    skipped = 0
    query = """
        SELECT p.account_id, p.level_id, p.score, p.major,
               g.start_time, g.archive, p.uuid
        FROM players p
        JOIN games g ON g.uuid = p.uuid
        WHERE p.account_id IS NOT NULL
          AND p.level_id IS NOT NULL
    """
    started = time.monotonic()
    for index, row in enumerate(connection.execute(query), start=1):
        account_id, level_id, score, major, start_time, archive, uuid = row
        if level_id is None or level_id <= 0:
            skipped += 1
            continue
        key = (int(start_time or 0), str(archive or ""), str(uuid or ""))
        current = latest.get(account_id)
        if current is None or key > current[0]:
            latest[account_id] = (
                key, int(level_id), int(score) if isinstance(score, (int, float)) else 0,
                float(score) if isinstance(score, (int, float)) else None,
            )
        if index % 5_000_000 == 0:
            print(f"scanned {index:,} rows, accounts {len(latest):,}, {time.monotonic() - started:.0f}s",
                  file=sys.stderr, flush=True)
    connection.close()
    return latest, skipped


def write_level_report(
    path: Path,
    *,
    summary: dict[str, Any],
    level_summary_rows: list[dict[str, Any]],
    level_rows: list[dict[str, Any]],
    celestial_rows: list[dict[str, Any]],
) -> None:
    lines = [
        "# MJS current-rank distribution by sublevel",
        "",
        f"- Аккаунтов в архиве: {summary['accounts']:,}",
        f"- Последняя запись на аккаунт: `{summary['latest_definition']}`",
        f"- Аккаунтов без числового score: {summary['unknown_score_accounts']:,}",
        "",
        "## Итоги по рангам",
        "",
        "| Ранг | Игроки | Доля |",
        "|---|---:|---:|",
    ]
    for rank in RANK_ORDER:
        count = summary["by_rank"].get(rank, 0)
        lines.append(f"| {rank} | {count:,} | {count / summary['ranked_accounts'] * 100:.2f}% |")
    if summary["by_rank"].get("Celestial"):
        count = summary["by_rank"]["Celestial"]
        lines.append(f"| Celestial | {count:,} | {count / summary['ranked_accounts'] * 100:.2f}% |")
    lines.extend([
        "",
        "## Итоги по подуровням",
        "",
        "| Ранг | Уровень | level_id | Игроки | Доля ранга | Доля всех |",
        "|---|---|---:|---:|---:|---:|",
    ])
    for row in level_summary_rows:
        share_rank = f"{row['share_of_rank'] * 100:.2f}%" if row["share_of_rank"] is not None else ""
        share_all = f"{row['share_of_all'] * 100:.2f}%" if row["share_of_all"] is not None else ""
        lines.append(
            f"| {row['rank']} | {row['level']} | {row['level_id'] if row['level_id'] is not None else ''} "
            f"| {row['players']:,} | {share_rank} | {share_all} |"
        )

    for rank in ("Expert", "Master", "Saint"):
        width = BUCKET_WIDTHS[rank]
        levels = [name for name in LEVEL_NAMES if LEVEL_RANK[name] == rank]
        values = {
            (row["level"], row["bucket"]): row["players"]
            for row in level_rows
            if row["rank"] == rank
        }
        buckets = sorted(
            {row["bucket"] for row in level_rows if row["rank"] == rank and row["bucket"] != "unknown"},
            key=lambda bucket: int(bucket.split("-", 1)[0]),
        )
        lines.extend([
            "",
            f"## {rank} — интервалы по {width} очков и подуровням",
            "",
            "| Очки | " + " | ".join(levels) + " | Итого |",
            "|---|" + "---:|" * (len(levels) + 1),
        ])
        for bucket in buckets:
            counts = [values.get((level, bucket), 0) for level in levels]
            lines.append(
                f"| {bucket} | " + " | ".join(f"{count:,}" for count in counts) + f" | {sum(counts):,} |"
            )
        unknown_counts = [values.get((level, "unknown"), 0) for level in levels]
        if any(unknown_counts):
            lines.append(
                "| unknown | " + " | ".join(f"{count:,}" for count in unknown_counts) + f" | {sum(unknown_counts):,} |"
            )

    lines.extend([
        "",
        "## Celestial — уровни и Soul Points",
        "",
        "Точное распределение по каждой паре «уровень × Soul Points» — в `celestial_points.csv`.",
        "",
        "| Уровень | Игроки | Доля Celestial | Soul Points min | медиана | max |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for row in celestial_rows:
        share = f"{row['share_of_celestial'] * 100:.2f}%" if row["share_of_celestial"] is not None else ""
        median_value = row["soul_points_median"]
        if isinstance(median_value, float) and median_value.is_integer():
            median_value = int(median_value)
        lines.append(
            f"| {row['level']} | {row['players']:,} | {share} | {row['soul_points_min']} "
            f"| {median_value} | {row['soul_points_max']} |"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("datasets/amae-koromo/index.sqlite"))
    parser.add_argument("--out-dir", type=Path, default=Path("datasets/amae-koromo/rank-distribution"))
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    latest, skipped = build_latest(args.db)
    print(f"latest accounts: {len(latest):,}; skipped rows: {skipped:,}; "
          f"elapsed: {time.monotonic() - started:.1f}s", file=sys.stderr, flush=True)

    totals: Counter[tuple[str, str]] = Counter()
    by_rank: Counter[str] = Counter()
    max_score: dict[str, int] = {}
    level_totals: Counter[tuple[str, str, str]] = Counter()
    by_level: Counter[str] = Counter()
    level_max_score: dict[str, int] = {}
    celestial_scores: dict[str, list[int]] = defaultdict(list)
    celestial_exact: Counter[tuple[str, int]] = Counter()
    unknown = 0
    for _, value in latest.items():
        _, level_id, _, score = value
        rank = rank_name(level_id)
        if rank is None:
            unknown += 1
            continue
        by_rank[rank] += 1
        if rank == "Celestial":
            level = celestial_level(level_id)
            points = int(score or 0)
            celestial_scores[level].append(points)
            celestial_exact[(level, points)] += 1
            continue
        level = level_label(level_id, rank)
        bucket = bucket_label(rank, score)
        totals[(rank, bucket)] += 1
        by_level[level] += 1
        level_totals[(rank, level, bucket)] += 1
        if bucket != "unknown":
            max_score[rank] = max(max_score.get(rank, 0), int(score))
            level_max_score[level] = max(level_max_score.get(level, 0), int(score))

    ranked_total = sum(by_rank.values())
    rows: list[dict[str, Any]] = []
    for rank in RANK_ORDER:
        if rank in BUCKET_WIDTHS:
            width = BUCKET_WIDTHS[rank]
            top_low = (max_score.get(rank, 0) // width) * width
            for low in range(0, top_low + width, width):
                bucket = f"{low}-{low + width - 1}"
                count = totals.get((rank, bucket), 0)
                rows.append({
                    "rank": rank,
                    "bucket": bucket,
                    "players": count,
                    "share_of_rank": round(count / by_rank[rank], 6) if by_rank[rank] else None,
                    "share_of_all": round(count / ranked_total, 6) if ranked_total else None,
                })
            unknown_count = totals.get((rank, "unknown"), 0)
            if unknown_count:
                rows.append({
                    "rank": rank,
                    "bucket": "unknown",
                    "players": unknown_count,
                    "share_of_rank": round(unknown_count / by_rank[rank], 6) if by_rank[rank] else None,
                    "share_of_all": round(unknown_count / ranked_total, 6) if ranked_total else None,
                })
        else:
            count = totals.get((rank, rank), by_rank[rank])
            if count:
                rows.append({
                    "rank": rank,
                    "bucket": rank,
                    "players": count,
                    "share_of_rank": round(count / by_rank[rank], 6) if by_rank[rank] else None,
                    "share_of_all": round(count / ranked_total, 6) if ranked_total else None,
                })

    level_summary_rows: list[dict[str, Any]] = []
    level_rows: list[dict[str, Any]] = []
    for rank in RANK_ORDER:
        if rank in BUCKET_WIDTHS:
            width = BUCKET_WIDTHS[rank]
            for level in (name for name in LEVEL_NAMES if LEVEL_RANK[name] == rank):
                level_count = by_level.get(level, 0)
                level_summary_rows.append({
                    "rank": rank,
                    "level": level,
                    "level_id": LEVEL_IDS[level],
                    "players": level_count,
                    "share_of_rank": round(level_count / by_rank[rank], 6) if by_rank[rank] else None,
                    "share_of_all": round(level_count / ranked_total, 6) if ranked_total else None,
                })
                if not level_count:
                    continue
                top_low = (level_max_score.get(level, 0) // width) * width
                for low in range(0, top_low + width, width):
                    bucket = f"{low}-{low + width - 1}"
                    count = level_totals.get((rank, level, bucket), 0)
                    level_rows.append({
                        "rank": rank,
                        "level": level,
                        "level_id": LEVEL_IDS[level],
                        "bucket": bucket,
                        "players": count,
                        "share_of_level": round(count / level_count, 6) if level_count else None,
                        "share_of_all": round(count / ranked_total, 6) if ranked_total else None,
                    })
                unknown_count = level_totals.get((rank, level, "unknown"), 0)
                if unknown_count:
                    level_rows.append({
                        "rank": rank,
                        "level": level,
                        "level_id": LEVEL_IDS[level],
                        "bucket": "unknown",
                        "players": unknown_count,
                        "share_of_level": round(unknown_count / level_count, 6) if level_count else None,
                        "share_of_all": round(unknown_count / ranked_total, 6) if ranked_total else None,
                    })
        else:
            count = by_level.get(rank, 0)
            if count:
                level_summary_rows.append({
                    "rank": rank,
                    "level": rank,
                    "level_id": None,
                    "players": count,
                    "share_of_rank": round(count / by_rank[rank], 6) if by_rank[rank] else None,
                    "share_of_all": round(count / ranked_total, 6) if ranked_total else None,
                })
                level_rows.append({
                    "rank": rank,
                    "level": rank,
                    "level_id": None,
                    "bucket": rank,
                    "players": count,
                    "share_of_level": 1.0,
                    "share_of_all": round(count / ranked_total, 6) if ranked_total else None,
                })

    def celestial_level_key(name: str) -> tuple[int, int]:
        if name == "Celestial (legacy)":
            return (0, 0)
        prefix = "Celestial Lv"
        if name.startswith(prefix) and name[len(prefix):].isdigit():
            return (1, int(name[len(prefix):]))
        return (2, 0)

    celestial_rows = []
    for level in sorted(celestial_scores, key=celestial_level_key):
        scores = celestial_scores[level]
        celestial_rows.append({
            "level": level,
            "players": len(scores),
            "share_of_celestial": round(len(scores) / by_rank["Celestial"], 6) if by_rank["Celestial"] else None,
            "soul_points_min": min(scores),
            "soul_points_median": median(scores),
            "soul_points_max": max(scores),
        })
    exact_rows = [
        {"level": level, "soul_points": points, "players": count}
        for (level, points), count in sorted(
            celestial_exact.items(), key=lambda item: (celestial_level_key(item[0][0]), item[0][1])
        )
    ]

    by_rank_ordered = {
        rank: by_rank[rank]
        for rank in (*RANK_ORDER, "Celestial")
        if by_rank.get(rank)
    }
    unknown_score_accounts = sum(row["players"] for row in rows if row["bucket"] == "unknown")
    summary = {
        "db": str(args.db),
        "accounts": len(latest),
        "ranked_accounts": ranked_total,
        "skipped_rows": skipped,
        "unknown_level_accounts": unknown,
        "unknown_score_accounts": unknown_score_accounts,
        "latest_definition": "max(start_time, archive, uuid) per account_id",
        "by_rank": by_rank_ordered,
        "rows": rows,
        "celestial_levels": celestial_rows,
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }
    (args.out_dir / "rank_distribution.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    with (args.out_dir / "rank_distribution.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["rank", "bucket", "players", "share_of_rank", "share_of_all"])
        writer.writeheader()
        writer.writerows(rows)
    with (args.out_dir / "celestial_levels.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "level", "players", "share_of_celestial",
            "soul_points_min", "soul_points_median", "soul_points_max",
        ])
        writer.writeheader()
        writer.writerows(celestial_rows)
    with (args.out_dir / "celestial_points.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["level", "soul_points", "players"])
        writer.writeheader()
        writer.writerows(exact_rows)

    by_level_summary = {
        "db": str(args.db),
        "accounts": len(latest),
        "ranked_accounts": ranked_total,
        "skipped_rows": skipped,
        "unknown_level_accounts": unknown,
        "unknown_score_accounts": unknown_score_accounts,
        "latest_definition": "max(start_time, archive, uuid) per account_id",
        "by_rank": by_rank_ordered,
        "levels": level_summary_rows,
        "rows": level_rows,
        "celestial_levels": celestial_rows,
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }
    (args.out_dir / "rank_distribution_by_level.json").write_text(
        json.dumps(by_level_summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    with (args.out_dir / "rank_distribution_by_level.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "rank", "level", "level_id", "bucket", "players", "share_of_level", "share_of_all",
        ])
        writer.writeheader()
        writer.writerows(level_rows)
    write_level_report(
        args.out_dir / "rank_distribution_by_level.md",
        summary=summary,
        level_summary_rows=level_summary_rows,
        level_rows=level_rows,
        celestial_rows=celestial_rows,
    )
    print(json.dumps({
        "out_dir": str(args.out_dir),
        "accounts": len(latest),
        "ranked_accounts": sum(by_rank.values()),
        "by_rank": by_rank_ordered,
        "rows": len(rows),
        "level_summary_rows": len(level_summary_rows),
        "level_rows": len(level_rows),
        "celestial_levels": len(celestial_rows),
        "celestial_points_rows": len(exact_rows),
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())