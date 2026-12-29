from __future__ import annotations

import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mjs_group_activity import build_rows, format_percent


class MjsGroupActivityTests(unittest.TestCase):
    def test_decimal_comma(self):
        self.assertEqual(format_percent(1, 3), "33,33")
        self.assertEqual(format_percent(0, 0), "0,00")

    def test_strict_thresholds_and_current_group(self):
        latest = {
            1: 10301,  # Expert I, 100 games -> none
            2: 10301,  # Expert I, 101 games -> >100
            3: 10301,  # Expert I, 201 games -> >100, >200
            4: 10401,  # Master I, 501 games -> all
        }
        games = Counter({1: 100, 2: 101, 3: 201, 4: 501})
        rows = {row["Подгруппа"]: row for row in build_rows(latest, games)}
        self.assertEqual(rows["Expert I"][">100 игр (чел.)"], 2)
        self.assertEqual(rows["Expert I"][">200 игр (чел.)"], 1)
        self.assertEqual(rows["Expert I"][">500 игр (чел.)"], 0)
        self.assertEqual(rows["Expert I"][">100 игр (%)"], "66,67")
        self.assertEqual(rows["Master I"][">500 игр (%)"], "100,00")
        self.assertEqual(rows["Expert II"]["Игроков"], 0)


if __name__ == "__main__":
    unittest.main()
