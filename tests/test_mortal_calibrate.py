from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mortal_calibrate import nll, top1


def decision(chosen: str, values: dict[str, float]) -> dict:
    return {"chosen": chosen, "values": values}


class MortalCalibrateTests(unittest.TestCase):
    def test_tied_values_have_log_two_nll(self):
        row = decision("a", {"a": 1.0, "b": 1.0})
        self.assertAlmostEqual(nll([row], 1.0), 0.693147, places=6)
        self.assertEqual(top1([row]), 1.0)

    def test_lower_temperature_penalizes_wrong_human_choice(self):
        row = decision("a", {"a": 0.0, "b": 1.0})
        self.assertGreater(nll([row], 0.1), nll([row], 1.0))
        self.assertEqual(top1([row]), 0.0)

    def test_top1_uses_argmax_not_temperature(self):
        rows = [
            decision("a", {"a": 2.0, "b": 0.0}),
            decision("b", {"a": 0.0, "b": 2.0}),
        ]
        self.assertEqual(top1(rows), 1.0)


if __name__ == "__main__":
    unittest.main()