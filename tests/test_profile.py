from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.mjlog import GameLog
from riichi_lab.profile import compute_style_profile
from riichi_lab.replay import ReplayAnalyzer
from riichi_lab.schools import DEFAULT_THRESHOLDS


class ReferenceQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = next((ROOT / "games").glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        cls.game = GameLog.load(path)
        cls.analyzer = ReplayAnalyzer()
        cls.analyzer.timeline(cls.game, 0)

    def test_discard_evaluations_carry_reference_and_regret(self):
        state = self.analyzer.branch_state(self.game, 0, 0, [])
        references = [
            option["payload"]["evaluation"]["reference"]
            for option in state["options"]
            if option["payload"].get("evaluation", {}).get("reference")
        ]
        self.assertTrue(references)
        self.assertTrue(all(item["model"] == "akochan-ev-proxy" for item in references))
        self.assertTrue(all(item["regret"] >= 0 for item in references))
        best = [item for item in references if item["rank"] == 1]
        self.assertEqual(len(best), 1)
        self.assertEqual(best[0]["regret"], 0.0)
        self.assertEqual(best[0]["ev"], best[0]["best_ev"])
        self.assertTrue(0.0 <= best[0]["vote_share"] <= 1.0)

    def test_realized_discard_has_reference(self):
        state = self.analyzer.branch_state(self.game, 0, 0, [])
        realized = state.get("realized_option")
        self.assertIsNotNone(realized)
        option = next(item for item in state["options"] if item["id"] == realized)
        self.assertIn("reference", option["payload"]["evaluation"])


class StyleProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = next((ROOT / "games").glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        cls.payload = compute_style_profile([path], DEFAULT_THRESHOLDS, workers=1)

    def test_profile_has_players_and_situations(self):
        self.assertEqual(self.payload["games"], 1)
        self.assertGreater(self.payload["rounds"], 0)
        self.assertEqual(len(self.payload["players"]), 4)
        self.assertTrue(any(player["decisions"] > 0 for player in self.payload["players"]))
        for player in self.payload["players"]:
            self.assertIn("dan", player)
            self.assertIn("rate", player)
            self.assertTrue(player["situations"])
            self.assertLessEqual(len(player["top"]), 5)
            for item in player["situations"]:
                self.assertTrue(item["label"])
                self.assertGreaterEqual(item["decisions"], 0)
                self.assertLessEqual(len(item["top"]), 5)

    def test_quality_is_bounded(self):
        for player in self.payload["players"]:
            quality = player["quality"]
            self.assertGreaterEqual(quality["avg_regret"], 0.0)
            self.assertGreaterEqual(quality["max_regret"], quality["avg_regret"])
            self.assertGreaterEqual(quality["exact_share"], 0.0)
            self.assertLessEqual(quality["exact_share"], 100.0)
            self.assertGreaterEqual(quality["loss_share"], 0.0)
            self.assertLessEqual(quality["loss_share"], 100.0)

    def test_school_shares_are_bounded(self):
        for player in self.payload["players"]:
            for school in player["overall"]:
                self.assertGreaterEqual(school["percent"], 0.0)
                self.assertLessEqual(school["percent"], 100.0)
                self.assertGreaterEqual(school["accepted_percent"], school["percent"])
                self.assertLessEqual(school["accepted_percent"], 100.0)


if __name__ == "__main__":
    unittest.main()