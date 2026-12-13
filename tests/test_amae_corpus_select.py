from __future__ import annotations

import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.amae_corpus_select import select_games, select_players


class AmaeCorpusSelectTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.executescript("""
            CREATE TABLE games (uuid TEXT PRIMARY KEY, date TEXT, archive TEXT);
            CREATE TABLE players (
                uuid TEXT, seat INTEGER, account_id INTEGER, major INTEGER,
                grading_score REAL, total_point REAL
            );
        """)
        rows = [
            ("g1", 1, 100, 3, 1.0, 10.0),
            ("g2", 1, 100, 3, 3.0, 30.0),
            ("g3", 2, 200, 3, 2.0, 20.0),
            ("g4", 2, 300, 4, 5.0, 50.0),
            ("g5", 3, 400, 5, 9.0, 90.0),
        ]
        self.connection.executemany("INSERT INTO games VALUES (?,?,?)", [
            ("g1", "260601", "a.tar.zst"),
            ("g2", "260602", "b.tar.zst"),
            ("g3", "260601", "a.tar.zst"),
            ("g4", "260602", "b.tar.zst"),
            ("g5", "260603", "c.tar.zst"),
        ])
        self.connection.executemany(
            "INSERT INTO players VALUES (?,?,?,?,?,?)", rows
        )

    def tearDown(self):
        self.connection.close()

    def test_low_bottom_percentile_and_games(self):
        players = select_players(
            self.connection, min_games=1, bottom_pct=1.0,
            bands=("low",), max_players=None,
        )
        self.assertEqual([player["account_id"] for player in players], [100, 200])
        self.assertEqual(players[0]["band"], "low")
        self.assertEqual(players[0]["games"], 2)
        games = select_games(self.connection, players, max_games=None)
        self.assertEqual(games, ["g1", "g2", "g3"])

    def test_medium_excludes_high_and_low(self):
        players = select_players(
            self.connection, min_games=1, bottom_pct=1.0,
            bands=("medium",), max_players=10,
        )
        self.assertEqual([player["account_id"] for player in players], [300])


if __name__ == "__main__":
    unittest.main()