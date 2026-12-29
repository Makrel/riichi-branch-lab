#!/usr/bin/env python3
"""Extract a small stratified low/medium sample from the amae index.

The full corpus is intentionally not unpacked. This tool selects games from a
small number of daily archives, balances low/medium player bands, extracts only
the selected ``.json``/``.recordData`` members, and writes a pilot-compatible
manifest for ``tools/amae_recorddata_convert.py``.

Run with the S42 Python 3.12 environment (it has zstandard):

    datasets/mortal-s42-src/.venv/Scripts/python.exe tools/amae_sample_extract.py \
      --db datasets/amae-koromo/index.sqlite \
      --targets datasets/amae-koromo/corpus/targets.json \
      --out-dir datasets/amae-koromo/sample1000 --games 1000 --archives 10
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
import tarfile
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BANDS = ("low", "medium")


def load_targets(path: Path, bands: set[str]) -> set[int]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {
        int(item["account_id"])
        for item in payload
        if item.get("band") in bands and item.get("account_id") is not None
    }


def choose_archives(connection: sqlite3.Connection, count: int) -> list[str]:
    names = [row[0] for row in connection.execute(
        "SELECT name FROM archives ORDER BY name"
    )]
    if count >= len(names):
        return names
    # Even spread across the downloaded date range.
    return [names[round(index * (len(names) - 1) / (count - 1))] for index in range(count)]


def candidates_for_archive(
    connection: sqlite3.Connection,
    archive: str,
    targets: set[int],
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT g.uuid, g.archive, g.date, g.category, g.mode_id,
               g.json_member, g.record_member,
               p.account_id, p.seat, p.nickname, p.level_id, p.major,
               p.score, p.band, p.grading_score, p.total_point
        FROM games g
        JOIN players p ON p.uuid = g.uuid
        WHERE g.archive = ? AND g.category IN ('low', 'medium')
        """,
        (archive,),
    ).fetchall()
    by_game: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row[7] not in targets:
            continue
        uuid = row[0]
        game = by_game.get(uuid)
        if game is None:
            game = {
                "uuid": uuid,
                "archive": row[1],
                "date": row[2],
                "category": row[3],
                "mode_id": row[4],
                "json_member": row[5],
                "record_member": row[6],
                "players": [],
                "target_band": row[13],
            }
            by_game[uuid] = game
        game["players"].append({
            "account_id": row[7],
            "seat": row[8],
            "nickname": row[9],
            "level_id": row[10],
            "major": row[11],
            "score": row[12],
            "band": row[13],
            "grading_score": row[14],
            "total_point": row[15],
        })
    return list(by_game.values())


def choose_sample(
    connection: sqlite3.Connection,
    targets: set[int],
    archives: int,
    games: int,
    seed: int,
) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    names = choose_archives(connection, archives)
    per_archive = max(1, games // len(names))
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for archive in names:
        pool = candidates_for_archive(connection, archive, targets)
        rng.shuffle(pool)
        by_band: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for game in pool:
            by_band[game["target_band"]].append(game)
        quota = {band: max(1, per_archive // len(BANDS)) for band in BANDS}
        for band in BANDS:
            for game in by_band.get(band, []):
                if len([item for item in selected if item["archive"] == archive and item["target_band"] == band]) >= quota[band]:
                    break
                if game["uuid"] in seen:
                    continue
                seen.add(game["uuid"])
                selected.append(game)
    # Fill any remaining slots from all selected archives.
    if len(selected) < games:
        for archive in names:
            pool = candidates_for_archive(
                connection, archive,
                {int(player["account_id"]) for game in selected for player in game["players"]},
            )
            for game in pool:
                if len(selected) >= games:
                    break
                if game["uuid"] in seen:
                    continue
                seen.add(game["uuid"])
                selected.append(game)
    return selected[:games]


def extract_members(
    archives_dir: Path,
    sample: list[dict[str, Any]],
    out_dir: Path,
) -> tuple[int, int]:
    import zstandard as zstd

    targets_by_archive: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for game in sample:
        base = game["uuid"]
        targets_by_archive[game["archive"]][base].update({
            Path(game["json_member"]).name,
            Path(game["record_member"]).name,
        })
    written = 0
    archives = 0
    for archive_name, wanted in sorted(targets_by_archive.items()):
        archive = archives_dir / archive_name
        print(f"extracting {len(wanted)} games from {archive_name}", file=sys.stderr)
        archives += 1
        with archive.open("rb") as handle:
            with zstd.ZstdDecompressor().stream_reader(handle) as reader:
                with tarfile.open(fileobj=reader, mode="r|") as tar:
                    for member in tar:
                        if not member.isfile():
                            continue
                        base = Path(member.name).name
                        uuid = base.rsplit(".", 1)[0]
                        if uuid not in wanted or base not in wanted[uuid]:
                            continue
                        extracted = tar.extractfile(member)
                        if extracted is None:
                            continue
                        destination = out_dir / "games" / uuid / base
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(extracted.read())
                        written += 1
    return written, archives


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("datasets/amae-koromo/index.sqlite"))
    parser.add_argument("--targets", type=Path, default=Path("datasets/amae-koromo/corpus/targets.json"))
    parser.add_argument("--out-dir", type=Path, default=Path("datasets/amae-koromo/sample1000"))
    parser.add_argument("--games", type=int, default=1000)
    parser.add_argument("--archives", type=int, default=10)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    connection = sqlite3.connect(args.db)
    try:
        targets = load_targets(args.targets, set(BANDS))
        selected = choose_sample(connection, targets, args.archives, args.games, args.seed)
    finally:
        connection.close()
    if not selected:
        print("error: no games selected", file=sys.stderr)
        return 1
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    written, archives = extract_members(Path("datasets/amae-koromo"), selected, out)
    manifest = {
        "generated_at": "2026-12-14",
        "source": "amae-koromo sample",
        "archives": sorted({game["archive"] for game in selected}),
        "limit": len(selected),
        "seed": args.seed,
        "selected": selected,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(json.dumps({
        "out_dir": str(out),
        "games": len(selected),
        "archives": archives,
        "members_written": written,
        "by_band": {
            band: sum(1 for game in selected if game["target_band"] == band)
            for band in BANDS
        },
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())