#!/usr/bin/env python3
"""Build a SQLite metadata index for amae-koromo daily archives.

Run with the S42 Python 3.12 environment (it has zstandard):

    datasets/mortal-s42-src/.venv/Scripts/python.exe tools/amae_index.py \
      --archives-dir datasets/amae-koromo --db datasets/amae-koromo/index.sqlite

The index stores only metadata (game uuid/paths, mode, category, players'
level/score/band); recordData stays in the tar archives. It is resumable per
archive and is intended for selecting/extracting games across many daily
archives without holding all games in memory.

Rating bands use the available rank tiers:
  low = major <=3 (Gold/Expert), medium = major 4 (Jade/Master),
  high = major >=5 (Throne/Saint/Celestial).
Game category: high if any high, medium if all medium, low if any low and no
high.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from amae_select_pilot import Game, iter_games  # noqa: E402

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS archives (
    name TEXT PRIMARY KEY,
    indexed_at TEXT NOT NULL,
    games INTEGER NOT NULL,
    players INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS games (
    uuid TEXT PRIMARY KEY,
    archive TEXT NOT NULL,
    date TEXT NOT NULL,
    mode_id INTEGER,
    start_time INTEGER,
    category TEXT NOT NULL,
    json_member TEXT NOT NULL,
    record_member TEXT
);
CREATE TABLE IF NOT EXISTS players (
    uuid TEXT NOT NULL,
    seat INTEGER NOT NULL,
    account_id INTEGER,
    nickname TEXT,
    level_id INTEGER,
    major INTEGER,
    score REAL,
    band TEXT NOT NULL,
    grading_score REAL,
    total_point INTEGER,
    PRIMARY KEY (uuid, seat)
);
CREATE INDEX IF NOT EXISTS idx_games_category ON games(category);
CREATE INDEX IF NOT EXISTS idx_games_archive ON games(archive);
CREATE INDEX IF NOT EXISTS idx_players_major ON players(major);
CREATE INDEX IF NOT EXISTS idx_players_band ON players(band);
CREATE INDEX IF NOT EXISTS idx_players_account ON players(account_id);
CREATE INDEX IF NOT EXISTS idx_players_corpus ON players(account_id, grading_score, total_point, major);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.executescript(SCHEMA)
    return connection


def archive_done(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute("SELECT games FROM archives WHERE name = ?", (name,)).fetchone()
    return bool(row and row[0] > 0)


def insert_archive(connection: sqlite3.Connection, name: str, games: list[Game]) -> None:
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    player_rows = 0
    connection.execute("BEGIN")
    try:
        for game in games:
            connection.execute(
                "INSERT OR IGNORE INTO games(uuid, archive, date, mode_id, start_time, category, json_member, record_member) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (game.uuid, game.archive, game.date, game.mode_id, game.start_time,
                 game.category, game.json_member, game.record_member),
            )
            for player in game.players:
                connection.execute(
                    "INSERT OR IGNORE INTO players(uuid, seat, account_id, nickname, level_id, major, score, band, grading_score, total_point) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (game.uuid, player.get("seat"), player.get("account_id"), player.get("nickname"),
                     player.get("level_id"), player.get("major"), player.get("score"),
                     player.get("band", "unknown"), player.get("grading_score"), player.get("total_point")),
                )
                player_rows += 1
        connection.execute(
            "INSERT OR REPLACE INTO archives(name, indexed_at, games, players) VALUES (?,?,?,?)",
            (name, now, len(games), player_rows),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def summary(connection: sqlite3.Connection) -> dict:
    games = connection.execute("SELECT COUNT(*) FROM games").fetchone()[0]
    players = connection.execute("SELECT COUNT(*) FROM players").fetchone()[0]
    categories = dict(connection.execute("SELECT category, COUNT(*) FROM games GROUP BY category"))
    bands = dict(connection.execute("SELECT band, COUNT(*) FROM players GROUP BY band"))
    majors = dict(connection.execute("SELECT major, COUNT(*) FROM players WHERE major IS NOT NULL GROUP BY major"))
    archive_rows = connection.execute("SELECT name, games, players FROM archives ORDER BY name").fetchall()
    return {
        "games": games,
        "players": players,
        "categories": categories,
        "bands": bands,
        "majors": {str(key): value for key, value in sorted(majors.items())},
        "archives": [
            {"name": name, "games": game_count, "players": player_count}
            for name, game_count, player_count in archive_rows
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archives-dir", default="datasets/amae-koromo")
    parser.add_argument("--db", default="datasets/amae-koromo/index.sqlite")
    parser.add_argument("--archives", nargs="*", default=None)
    parser.add_argument("--force", action="store_true", help="reindex archives even if present")
    parser.add_argument("--summary-only", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    archives_dir = Path(args.archives_dir)
    archives = sorted(archives_dir.glob("*.tar.zst"))
    if args.archives:
        wanted = set(args.archives)
        archives = [archive for archive in archives if archive.name in wanted]
    connection = connect(Path(args.db))
    try:
        if not args.summary_only:
            for archive in archives:
                if not args.force and archive_done(connection, archive.name):
                    print(f"skip indexed {archive.name}", file=sys.stderr)
                    continue
                print(f"indexing {archive.name}", file=sys.stderr)
                games = list(iter_games(archive))
                insert_archive(connection, archive.name, games)
                print(f"  {len(games)} games", file=sys.stderr)
        print(__import__("json").dumps(summary(connection), ensure_ascii=False, indent=1))
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())