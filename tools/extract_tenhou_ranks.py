#!/usr/bin/env python3
"""Extract Tenhou player identities and pre-game dan/rate from XML SQLite logs.

Input: yearly databases produced by the original-XML archive
(``logs(id, date, num_players, is_tonpu, log BLOB)``, where ``log`` is gzip XML).

Output: SQLite with

* ``games(game_id, date, num_players, is_tonpu)``
* ``player_games(game_id, seat, name, name_key, dan, rate, sex, rank_valid)``
* ``players`` aggregate by normalized name (pseudo-ID, not a true account ID)

Tenhou XML has no stable player_id: only names and per-game dan/rate. The
``name_key`` is NFKC-normalized name and is deliberately called a **pseudo-ID**.
Renames split a player's history; collisions are possible. This limitation is
documented in docs/11-identity-and-ranks.md.

Examples:
  python tools/extract_tenhou_ranks.py --years 2020 --limit 1000
  python tools/extract_tenhou_ranks.py --hanchan-only
  python tools/extract_tenhou_ranks.py --db-dir datasets/tenhou-houou-mjai/tenhou-original-xml
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
import sys
import time
import unicodedata
import urllib.parse
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_DIR = PROJECT_ROOT / "datasets" / "tenhou-houou-mjai" / "tenhou-original-xml"
DEFAULT_OUT = PROJECT_ROOT / "datasets" / "tenhou-ranks" / "player_games.sqlite"
UN_RE = re.compile(rb"<UN\b([^>]*)>")
ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
YEARS = tuple(range(2009, 2026))


def normalize_name(name: str) -> str:
    return unicodedata.normalize("NFKC", name).strip()


def parse_un(xml: bytes) -> dict[str, object] | None:
    match = UN_RE.search(xml)
    if not match:
        return None
    attrs = dict(ATTR_RE.findall(match.group(1).decode("utf-8", "replace")))
    names = [urllib.parse.unquote(attrs.get(f"n{i}", "")) for i in range(4)]
    try:
        dan = [int(value) for value in attrs.get("dan", "").split(",")]
        rate = [float(value) for value in attrs.get("rate", "").split(",")]
    except ValueError:
        return None
    sexes = (attrs.get("sx", "C,C,C,C").split(",") + ["C"] * 4)[:4]
    if len(dan) != 4 or len(rate) != 4 or not any(names):
        return None
    return {"names": names, "dan": dan, "rate": rate, "sexes": sexes}


def ensure_schema(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=NORMAL;
        CREATE TABLE IF NOT EXISTS games (
            game_id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            num_players INTEGER NOT NULL,
            is_tonpu INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS player_games (
            game_id TEXT NOT NULL,
            seat INTEGER NOT NULL,
            name TEXT NOT NULL,
            name_key TEXT NOT NULL,
            dan INTEGER NOT NULL,
            rate REAL NOT NULL,
            sex TEXT NOT NULL,
            rank_valid INTEGER NOT NULL,
            PRIMARY KEY (game_id, seat)
        );
        CREATE INDEX IF NOT EXISTS idx_pg_name ON player_games(name_key);
        CREATE INDEX IF NOT EXISTS idx_pg_game ON player_games(game_id);
        """
    )


def rebuild_players(con: sqlite3.Connection) -> None:
    con.executescript(
        """
        DROP TABLE IF EXISTS players;
        CREATE TABLE players AS
        SELECT
            name_key,
            COUNT(*) AS games,
            MIN(rate) AS min_rate,
            MAX(rate) AS max_rate,
            AVG(rate) AS avg_rate,
            MAX(dan) AS max_dan,
            SUM(rank_valid) AS valid_rank_games,
            COUNT(DISTINCT name) AS name_variants,
            MIN(g.date) AS first_date,
            MAX(g.date) AS last_date
        FROM player_games pg
        JOIN games g USING (game_id)
        GROUP BY name_key;
        CREATE INDEX IF NOT EXISTS idx_players_games ON players(games DESC);
        """
    )


def iter_year(db_path: Path, players: int, hanchan_only: bool, limit: int | None):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    query = "SELECT id, date, num_players, is_tonpu, log FROM logs WHERE log IS NOT NULL"
    params: list[object] = []
    if players:
        query += " AND num_players = ?"
        params.append(players)
    if hanchan_only:
        query += " AND is_tonpu = 0"
    produced = 0
    try:
        for game_id, date, num_players, is_tonpu, blob in con.execute(query, params):
            if limit is not None and produced >= limit:
                return
            produced += 1
            try:
                xml = gzip.decompress(blob) if blob[:2] == b"\x1f\x8b" else blob
                parsed = parse_un(xml)
            except Exception:
                parsed = None
            yield str(game_id), str(date), int(num_players), int(is_tonpu), parsed
    finally:
        con.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db-dir", type=Path, default=DEFAULT_DB_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--years", default="", help="comma list/ranges, e.g. 2019-2025; default all")
    parser.add_argument("--players", type=int, default=4, choices=(0, 3, 4))
    parser.add_argument("--hanchan-only", action="store_true")
    parser.add_argument("--limit", type=int, default=None, help="max games per year (for tests)")
    parser.add_argument("--no-progress", action="store_true")
    args = parser.parse_args()

    if args.years:
        years = []
        for token in args.years.replace(" ", "").split(","):
            if not token:
                continue
            if "-" in token:
                start, end = map(int, token.split("-", 1))
                years.extend(range(start, end + 1))
            else:
                years.append(int(token))
    else:
        years = list(YEARS)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(args.out)
    ensure_schema(con)
    started = time.monotonic()
    total_games = total_rows = 0
    for year in years:
        db = args.db_dir / f"{year}.db"
        if not db.is_file():
            print(f"skip {year}: {db} not found", file=sys.stderr)
            continue
        games_batch: list[tuple] = []
        players_batch: list[tuple] = []
        year_games = 0
        for game_id, date, num_players, is_tonpu, parsed in iter_year(
            db, args.players, args.hanchan_only, args.limit
        ):
            if parsed is None:
                continue
            games_batch.append((game_id, date, num_players, is_tonpu))
            for seat, name in enumerate(parsed["names"]):
                key = normalize_name(name)
                if not key:
                    key = f"<empty:{game_id}:{seat}>"
                dan = int(parsed["dan"][seat])
                rate = float(parsed["rate"][seat])
                players_batch.append((
                    game_id, seat, name, key, dan, rate,
                    str(parsed["sexes"][seat]), 1 if dan > 0 else 0,
                ))
            year_games += 1
            if len(games_batch) >= 2000:
                con.executemany("INSERT OR REPLACE INTO games VALUES (?,?,?,?)", games_batch)
                con.executemany("INSERT OR REPLACE INTO player_games VALUES (?,?,?,?,?,?,?,?)", players_batch)
                con.commit()
                total_games += len(games_batch)
                total_rows += len(players_batch)
                games_batch.clear()
                players_batch.clear()
        if games_batch:
            con.executemany("INSERT OR REPLACE INTO games VALUES (?,?,?,?)", games_batch)
            con.executemany("INSERT OR REPLACE INTO player_games VALUES (?,?,?,?,?,?,?,?)", players_batch)
            con.commit()
            total_games += len(games_batch)
            total_rows += len(players_batch)
        if not args.no_progress:
            elapsed = max(time.monotonic() - started, 1e-9)
            print(f"{year}: {year_games} games, total {total_games} ({total_games / elapsed:.0f}/s)", flush=True)
    rebuild_players(con)
    con.commit()
    con.close()
    print(f"wrote {args.out}: games={total_games}, player_rows={total_rows}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())