from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.convert_mjai_to_mjlog import GameBuilder, init_rank_db, lookup_rank
from tools.extract_tenhou_ranks import normalize_name, parse_un


class RankExtractionTests(unittest.TestCase):
    def test_parse_un(self):
        xml = (
            b'<mjloggm><UN n0="%E5%B1%B1%E7%94%B0" n1="%E7%94%B0%E4%B8%AD" '
            b'n2="P3" n3="P4" dan="16,17,18,0" rate="2100.5,2050.25,2000,1500" '
            b'sx="M,F,M,C"/></mjloggm>'
        )
        parsed = parse_un(xml)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["names"], ["山田", "田中", "P3", "P4"])
        self.assertEqual(parsed["dan"], [16, 17, 18, 0])
        self.assertEqual(parsed["rate"], [2100.5, 2050.25, 2000.0, 1500.0])
        self.assertEqual(parsed["sexes"], ["M", "F", "M", "C"])

    def test_normalize_name(self):
        self.assertEqual(normalize_name("  ＡＢＣ  "), "ABC")

    def test_lookup_rank(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ranks.sqlite"
            con = sqlite3.connect(path)
            con.executescript(
                """
                CREATE TABLE player_games (
                    game_id TEXT, seat INTEGER, name TEXT, name_key TEXT,
                    dan INTEGER, rate REAL, sex TEXT, rank_valid INTEGER
                );
                """
            )
            for seat, dan, rate, sex in ((0, 16, 2100.5, "M"), (1, 17, 2050.0, "F"),
                                         (2, 18, 2000.0, "M"), (3, 0, 1500.0, "C")):
                con.execute(
                    "INSERT INTO player_games VALUES (?,?,?,?,?,?,?,?)",
                    ("2020010100gm-00a9-0000-abcdef12", seat, f"P{seat}", f"P{seat}", dan, rate, sex, 1),
                )
            con.commit()
            con.close()
            init_rank_db(path)
            dan, rate, sex = lookup_rank("2020010100gm-00a9-0000-abcdef12")
            self.assertEqual(dan, [16, 17, 18, 0])
            self.assertEqual(rate, [2100.5, 2050.0, 2000.0, 1500.0])
            self.assertEqual(sex, ["M", "F", "M", "C"])
            self.assertIsNone(lookup_rank("missing"))
            init_rank_db(None)

    def test_game_builder_uses_rank(self):
        rank = ([16, 17, 18, 19], [2100.0, 2050.0, 2000.0, 1950.0], ["M", "F", "M", "C"])
        xml = GameBuilder([], "2020010100gm-00a9-0000-abcdef12", rank=rank).serialize()
        self.assertIn('dan="16,17,18,19"', xml)
        self.assertIn('rate="2100.0,2050.0,2000.0,1950.0"', xml)
        self.assertIn('sx="M,F,M,C"', xml)


if __name__ == "__main__":
    unittest.main()