from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "release"))

from riichi_lab.mortal_review import MortalReview, ReferenceDecision, ReferenceScore
from riichi_lab.mortal_verdicts import (
    ALLOWED_MAX,
    PROFILE_EXACT_THRESHOLD,
    RISKY_MAX,
    classify,
    payload,
)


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

    def test_profile_exact_tolerance_is_separate_from_best_verdict(self):
        self.assertGreater(PROFILE_EXACT_THRESHOLD, 0.0)
        self.assertLess(PROFILE_EXACT_THRESHOLD, ALLOWED_MAX)

    def test_reference_payload_uses_calibrated_default_threshold(self):
        review = MortalReview(
            model="mortal-test",
            game_id="g1",
            decisions={
                (0, 1, 0): ReferenceDecision(
                    round=0,
                    event_index=1,
                    actor=0,
                    options={"a": ReferenceScore(1.0), "b": ReferenceScore(0.5)},
                )
            },
        )
        payload = review.reference_payload(0, 1, 0, "b")
        self.assertEqual(payload["exact_threshold"], PROFILE_EXACT_THRESHOLD)
        self.assertAlmostEqual(payload["regret"], 0.5)


if __name__ == "__main__":
    unittest.main()