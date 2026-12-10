from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.backtest import LEGACY_THRESHOLDS, compute_backtest
from riichi_lab.schools import DEFAULT_THRESHOLDS, SCHOOL_DEFS


class BacktestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = next((ROOT / "games").glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        cls.path = path
        cls.payload = compute_backtest([path], DEFAULT_THRESHOLDS, compare=False, workers=1)

    def test_totals_and_sections(self):
        self.assertEqual(self.payload["games"], 1)
        self.assertGreater(self.payload["rounds"], 0)
        self.assertGreater(self.payload["decisions"], 0)
        self.assertEqual(len(self.payload["schools"]), len(SCHOOL_DEFS))
        self.assertEqual(len(self.payload["danger"]), 6)
        self.assertEqual(len(self.payload["wait"]), 4)
        self.assertEqual(len(self.payload["form"]), 2)
        self.assertEqual(self.payload["legacy_schools"], {})

    def test_rates_are_bounded(self):
        for row in self.payload["danger"]:
            self.assertGreaterEqual(row["samples"], 0)
            self.assertGreaterEqual(row["rate"], 0.0)
            self.assertLessEqual(row["rate"], 100.0)
            self.assertGreaterEqual(row["predicted"], 0.0)
        for row in self.payload["wait"] + self.payload["form"]:
            self.assertGreaterEqual(row["wins"], 0)
            self.assertLessEqual(row["wins"], row["samples"])
            self.assertGreaterEqual(row["rate"], 0.0)
            self.assertLessEqual(row["rate"], 100.0)

    def test_legacy_comparison_covers_all_schools(self):
        payload = compute_backtest([self.path], DEFAULT_THRESHOLDS, compare=True, workers=1)
        self.assertEqual(set(payload["legacy_schools"]), {school["id"] for school in SCHOOL_DEFS})
        for entry in payload["legacy_schools"].values():
            self.assertGreaterEqual(entry["percent"], 0.0)
            self.assertLessEqual(entry["percent"], 100.0)

    def test_legacy_preset_is_documented(self):
        self.assertEqual(LEGACY_THRESHOLDS["common.fold_cost"], 1600)
        self.assertEqual(LEGACY_THRESHOLDS["common.riichi_value_nodealer"], 5000)
        self.assertEqual(LEGACY_THRESHOLDS["common.riichi_value_dealer"], 9000)
        self.assertEqual(LEGACY_THRESHOLDS["common.dora_danger_mult"], 2.0)


if __name__ == "__main__":
    unittest.main()