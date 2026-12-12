#!/usr/bin/env python3
"""Stratified pilot selection from amae-koromo daily tar.zst archives.

Run with the S42 Python 3.12 environment (it has zstandard):

    datasets/mortal-s42-src/.venv/Scripts/python.exe tools/amae_select_pilot.py \
      --archives-dir datasets/amae-koromo --limit 100 \
      --out-dir datasets/amae-koromo/pilot

Rating bands are defined from the available archive tiers, because MJS
``level.score`` is rank-local and not comparable across ranks:

  low    major rank 3  (Gold / Expert)
  medium major rank 4  (Jade / Master)
  high   major rank >=5 (Throne / Saint / Celestial)

A game belongs to the first matching category:
  high   at least one high player
  medium every player is medium
  low    at least one low player and no high player

The script scans all JSON metadata, counts the distribution, selects games
round-robin across archives and categories, then extracts the selected
``.json`` and ``.recordData`` members without unpacking the whole archive.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


@dataclass
class Game:
    uuid: str
    archive: str
    date: str
    mode_id: int | None
    start_time: int | None
    players: list[dict[str, Any]]
    category: str
    json_member: str
    record_member: str | None

    def manifest_row(self) -> dict[str, Any]:
        return {
            "uuid": self.uuid,
            "archive": self.archive,
            "date": self.date,
            "mode_id": self.mode_id,
            "start_time": self.start_time,
            "category": self.category,
            "players": self.players,
            "json_member": self.json_member,
            "record_member": self.record_member,
        }


def major_of(level_id: Any) -> int | None:
    if not isinstance(level_id, int) or level_id <= 0:
        return None
    major = (level_id // 100) % 100
    return major if 1 <= major <= 9 else None


def player_band(major: int | None) -> str:
    if major is None:
        return "unknown"
    if major <= 3:
        return "low"
    if major == 4:
        return "medium"
    return "high"


def game_category(majors: list[int | None]) -> str:
    known = [major for major in majors if major is not None]
    if not known:
        return "other"
    if any(major >= 5 for major in known):
        return "high"
    if all(major == 4 for major in known):
        return "medium"
    if any(major <= 3 for major in known):
        return "low"
    return "other"


def parse_game(archive: str, json_member: str, payload: dict[str, Any]) -> Game | None:
    uuid = payload.get("uuid")
    if not isinstance(uuid, str) or not uuid:
        return None
    players: list[dict[str, Any]] = []
    result_rows = {
        row.get("seat"): row for row in (payload.get("result") or {}).get("players") or []
        if isinstance(row, dict)
    }
    for account in payload.get("accounts") or []:
        if not isinstance(account, dict):
            continue
        level = account.get("level") or {}
        level_id = level.get("id") if isinstance(level, dict) else None
        score = level.get("score") if isinstance(level, dict) else None
        major = major_of(level_id)
        result = result_rows.get(account.get("seat"), {})
        players.append({
            "account_id": account.get("account_id"),
            "seat": account.get("seat"),
            "nickname": account.get("nickname"),
            "level_id": level_id,
            "major": major,
            "score": score,
            "band": player_band(major),
            "grading_score": result.get("grading_score"),
            "total_point": result.get("total_point"),
        })
    if len(players) != 4:
        return None
    category = game_category([player["major"] for player in players])
    config = payload.get("config") or {}
    meta = config.get("meta") or {}
    mode_id = meta.get("mode_id")
    record_member = json_member[:-5] + ".recordData" if json_member.endswith(".json") else None
    date = Path(archive).stem.split(".")[0]
    return Game(
        uuid=uuid,
        archive=archive,
        date=date,
        mode_id=mode_id if isinstance(mode_id, int) else None,
        start_time=payload.get("start_time") if isinstance(payload.get("start_time"), int) else None,
        players=players,
        category=category,
        json_member=json_member,
        record_member=record_member,
    )


def iter_archives(archives_dir: Path) -> list[Path]:
    return sorted(archives_dir.glob("*.tar.zst"))


def iter_games(archive: Path) -> Iterator[Game]:
    import tarfile
    import zstandard as zstd

    date = archive.stem.split(".")[0]
    with archive.open("rb") as handle:
        with zstd.ZstdDecompressor().stream_reader(handle) as reader:
            with tarfile.open(fileobj=reader, mode="r|") as tar:
                for member in tar:
                    if not member.isfile() or not member.name.endswith(".json"):
                        continue
                    extracted = tar.extractfile(member)
                    if extracted is None:
                        continue
                    try:
                        payload = json.loads(extracted.read())
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if not isinstance(payload, dict):
                        continue
                    game = parse_game(archive.name, member.name, payload)
                    if game is not None:
                        yield game


def score_summary(games: list[Game]) -> dict[str, Any]:
    majors: Counter[int] = Counter()
    bands: Counter[str] = Counter()
    scores: dict[int, list[float]] = defaultdict(list)
    for game in games:
        for player in game.players:
            major = player.get("major")
            if isinstance(major, int):
                majors[major] += 1
            bands[player.get("band", "unknown")] += 1
            score = player.get("score")
            if isinstance(major, int) and isinstance(score, (int, float)):
                scores[major].append(float(score))
    score_stats = {}
    for major, values in sorted(scores.items()):
        values.sort()
        score_stats[str(major)] = {
            "n": len(values),
            "min": values[0],
            "p10": values[int(0.10 * (len(values) - 1))],
            "median": values[len(values) // 2],
            "p90": values[int(0.90 * (len(values) - 1))],
            "max": values[-1],
        }
    return {
        "players": sum(bands.values()),
        "bands": dict(bands),
        "majors": {str(key): value for key, value in sorted(majors.items())},
        "score_by_major": score_stats,
    }


def choose(games: list[Game], limit: int, seed: int) -> list[Game]:
    categories = ("high", "medium", "low")
    targets = {category: limit // 3 for category in categories}
    for index in range(limit % 3):
        targets[categories[index]] += 1
    rng = random.Random(seed)
    pools: dict[tuple[str, str], list[Game]] = defaultdict(list)
    for game in games:
        if game.category in targets:
            pools[(game.category, game.archive)].append(game)
    for pool in pools.values():
        rng.shuffle(pool)
    archives = sorted({game.archive for game in games})
    chosen: list[Game] = []
    chosen_ids: set[str] = set()

    def take(category: str, archive: str) -> bool:
        pool = pools.get((category, archive), [])
        while pool:
            game = pool.pop()
            if game.uuid in chosen_ids:
                continue
            chosen_ids.add(game.uuid)
            chosen.append(game)
            return True
        return False

    # Round-robin by archive inside each category to spread all three dates.
    for category in categories:
        need = targets[category]
        while need > 0:
            progressed = False
            for archive in archives:
                if need <= 0:
                    break
                if take(category, archive):
                    need -= 1
                    progressed = True
            if not progressed:
                break
    # If a category was short, fill the total from any remaining category.
    if len(chosen) < limit:
        remaining = [game for game in games if game.uuid not in chosen_ids and game.category in targets]
        rng.shuffle(remaining)
        chosen.extend(remaining[:limit - len(chosen)])
    return chosen


def extract_selected(archives_dir: Path, selected: list[Game], out_dir: Path) -> None:
    import tarfile
    import zstandard as zstd

    games_dir = out_dir / "games"
    games_dir.mkdir(parents=True, exist_ok=True)
    by_archive: dict[str, dict[str, Game]] = defaultdict(dict)
    for game in selected:
        by_archive[game.archive][game.uuid] = game
    for archive_name, wanted in by_archive.items():
        archive = archives_dir / archive_name
        print(f"extracting {len(wanted)} games from {archive_name}", file=sys.stderr)
        with archive.open("rb") as handle:
            with zstd.ZstdDecompressor().stream_reader(handle) as reader:
                with tarfile.open(fileobj=reader, mode="r|") as tar:
                    for member in tar:
                        if not member.isfile():
                            continue
                        base = Path(member.name).name
                        if not (base.endswith(".json") or base.endswith(".recordData")):
                            continue
                        uuid = base.rsplit(".", 1)[0]
                        game = wanted.get(uuid)
                        if game is None:
                            continue
                        destination = games_dir / uuid
                        destination.mkdir(parents=True, exist_ok=True)
                        extracted = tar.extractfile(member)
                        if extracted is None:
                            continue
                        target = destination / base
                        target.write_bytes(extracted.read())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives-dir", default="datasets/amae-koromo")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--out-dir", default="datasets/amae-koromo/pilot")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--scan-only", action="store_true")
    parser.add_argument("--archives", nargs="*", default=None,
                        help="optional archive file names; default all *.tar.zst")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    archives_dir = Path(args.archives_dir)
    archives = iter_archives(archives_dir)
    if args.archives:
        wanted = set(args.archives)
        archives = [archive for archive in archives if archive.name in wanted]
    if not archives:
        print(f"error: no archives in {archives_dir}", file=sys.stderr)
        return 1
    games: list[Game] = []
    for archive in archives:
        print(f"scanning {archive.name}", file=sys.stderr)
        count = 0
        for game in iter_games(archive):
            games.append(game)
            count += 1
        print(f"  {count} four-player games", file=sys.stderr)
    if not games:
        print("error: no four-player games parsed", file=sys.stderr)
        return 1
    summary = score_summary(games)
    categories = Counter(game.category for game in games)
    print(json.dumps({
        "archives": [archive.name for archive in archives],
        "games": len(games),
        "categories": dict(categories),
        "rating_rule": {
            "low": "major rank <=3 (Gold/Expert)",
            "medium": "major rank ==4 (Jade/Master)",
            "high": "major rank >=5 (Throne/Saint/Celestial)",
            "note": "level.score is rank-local; bands use level.id major",
        },
        **summary,
    }, ensure_ascii=False, indent=1))
    if args.scan_only:
        return 0
    selected = choose(games, max(1, args.limit), args.seed)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    extract_selected(archives_dir, selected, out_dir)
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "archives": [archive.name for archive in archives],
        "limit": args.limit,
        "seed": args.seed,
        "rating_rule": {
            "low": "major rank <=3 (Gold/Expert)",
            "medium": "major rank ==4 (Jade/Master)",
            "high": "major rank >=5 (Throne/Saint/Celestial)",
            "note": "level.score is rank-local; bands use level.id major",
        },
        "distribution": {
            "games": len(games),
            "categories": dict(categories),
            **summary,
        },
        "selected": [game.manifest_row() for game in selected],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    with (out_dir / "pilot_games.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["uuid", "archive", "date", "mode_id", "category", "players"])
        for game in selected:
            writer.writerow([
                game.uuid, game.archive, game.date, game.mode_id, game.category,
                " | ".join(
                    f"{player['nickname']}:{player['band']}:{player['level_id']}/{player['score']}"
                    for player in game.players
                ),
            ])
    print(json.dumps({
        "selected": len(selected),
        "out_dir": str(out_dir),
        "categories": dict(Counter(game.category for game in selected)),
        "archives": dict(Counter(game.archive for game in selected)),
    }, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())