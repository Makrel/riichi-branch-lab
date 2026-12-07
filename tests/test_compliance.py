from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.compliance import _compliance_round, _empty_counts, _merge_counts, _payload
from riichi_lab.mjlog import GameLog
from riichi_lab.schools import resolve_thresholds

GAMES = ROOT / "games"


class ComplianceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = next(GAMES.glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        cls.game = GameLog.load(path)
        thresholds = resolve_thresholds(None)
        cls.counts = _empty_counts()
        _merge_counts(cls.counts, _compliance_round((str(cls.game.path), 0, thresholds)))
        cls.payload = _payload(cls.game, cls.counts, thresholds, 0.2)

    def test_each_player_has_top_five_schools(self):
        self.assertEqual(len(self.payload["players"]), 4)
        for player in self.payload["players"]:
            self.assertGreater(player["decisions"], 0)
            self.assertEqual(len(player["top"]), 5)
            for school in player["top"]:
                self.assertGreaterEqual(school["percent"], 0.0)
                self.assertLessEqual(school["percent"], 100.0)
                self.assertIn("glyph", school)

    def test_counts_are_consistent(self):
        for player in self.payload["players"]:
            for school in player["schools"]:
                self.assertGreaterEqual(school["matches"], 0)
                self.assertLessEqual(school["matches"], player["decisions"])
                self.assertGreaterEqual(school["accepted_percent"], school["percent"] - 0.1)


if __name__ == "__main__":
    unittest.main()