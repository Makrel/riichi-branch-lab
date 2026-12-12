from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.amae_select_pilot import game_category, major_of, parse_game, player_band


class AmaePilotTests(unittest.TestCase):
    def test_major_and_band(self):
        self.assertEqual(major_of(10302), 3)
        self.assertEqual(major_of(10401), 4)
        self.assertEqual(major_of(10501), 5)
        self.assertEqual(major_of(10713), 7)
        self.assertIsNone(major_of(None))
        self.assertEqual(player_band(3), "low")
        self.assertEqual(player_band(4), "medium")
        self.assertEqual(player_band(5), "high")
        self.assertEqual(player_band(7), "high")

    def test_game_category(self):
        self.assertEqual(game_category([3, 3, 3, 3]), "low")
        self.assertEqual(game_category([3, 4, 4, 4]), "low")
        self.assertEqual(game_category([4, 4, 4, 4]), "medium")
        self.assertEqual(game_category([5, 3, 4, 4]), "high")
        self.assertEqual(game_category([5, 5, 5, 5]), "high")
        self.assertEqual(game_category([None, None, None, None]), "other")

    def test_parse_game(self):
        payload = {
            "uuid": "260601-aaaa-bbbb",
            "start_time": 1780328001,
            "config": {"meta": {"mode_id": 9}},
            "accounts": [
                {"account_id": 1, "seat": 0, "nickname": "a", "level": {"id": 10302, "score": 600}},
                {"account_id": 2, "seat": 1, "nickname": "b", "level": {"id": 10301, "score": 700}},
                {"account_id": 3, "seat": 2, "nickname": "c", "level": {"id": 10303, "score": 800}},
                {"account_id": 4, "seat": 3, "nickname": "d", "level": {"id": 10301, "score": 900}},
            ],
            "result": {"players": [{"seat": seat, "grading_score": 10} for seat in range(4)]},
        }
        game = parse_game("260601.tar.zst", "260601/2/9/260601-aaaa-bbbb.json", payload)
        self.assertIsNotNone(game)
        self.assertEqual(game.archive, "260601.tar.zst")
        self.assertEqual(game.date, "260601")
        self.assertEqual(game.category, "low")
        self.assertEqual(game.record_member, "260601/2/9/260601-aaaa-bbbb.recordData")
        self.assertEqual([player["band"] for player in game.players], ["low"] * 4)


if __name__ == "__main__":
    unittest.main()