from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mortal_exact_calibrate import exact_share, fit_exact_threshold


class MortalExactCalibrateTests(unittest.TestCase):
    def test_fit_quantile_and_share(self):
        regrets = [0.0, 0.0, 0.1, 0.2, 1.0]
        threshold = fit_exact_threshold(regrets, 0.75)
        self.assertAlmostEqual(threshold, 0.2)
        self.assertEqual(exact_share(regrets, threshold), 0.8)
        self.assertIsNone(exact_share([], threshold))

    def test_invalid_quantile(self):
        with self.assertRaises(ValueError):
            fit_exact_threshold([0.0], 1.0)
        with self.assertRaises(ValueError):
            fit_exact_threshold([], 0.5)


if __name__ == "__main__":
    unittest.main()
