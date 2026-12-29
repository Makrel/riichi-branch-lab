from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "release"))

from tools.mortal_vs_proxy import spearman, top_set


class MortalVsProxyTests(unittest.TestCase):
    def test_top_set_keeps_ties(self):
        self.assertEqual(top_set({"a": 2.0, "b": 2.0, "c": 1.0}), {"a", "b"})
        self.assertEqual(top_set({}), set())

    def test_spearman_detects_order(self):
        self.assertAlmostEqual(
            spearman([(1, 1), (2, 2), (3, 3), (4, 4)]), 1.0, places=6
        )
        self.assertAlmostEqual(
            spearman([(1, 4), (2, 3), (3, 2), (4, 1)]), -1.0, places=6
        )


if __name__ == "__main__":
    unittest.main()