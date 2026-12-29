from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "release"))

from riichi_lab.mortal_verdicts import ALLOWED_MAX, RISKY_MAX, classify, payload


class MortalVerdictTests(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(classify(0.0), "best")
        self.assertEqual(classify(ALLOWED_MAX), "allowed")
        self.assertEqual(classify(ALLOWED_MAX + 0.1), "risky")
        self.assertEqual(classify(RISKY_MAX + 0.1), "forbidden")

    def test_payload_contains_thresholds(self):
        item = payload(ALLOWED_MAX + 0.1)
        self.assertEqual(item["verdict"], "risky")
        self.assertEqual(item["thresholds"]["allowed"], ALLOWED_MAX)
        self.assertEqual(item["glyph"], "△")


if __name__ == "__main__":
    unittest.main()