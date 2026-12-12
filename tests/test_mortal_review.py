from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.mortal_review import MortalReviewError, load_mortal_review


def review_payload() -> dict:
    return {
        "schema_version": 1,
        "model": "mortal-s42",
        "game_id": "2020081120gm-00a9-0000-7285bef8",
        "decisions": [
            {
                "round": 0,
                "event_index": 12,
                "actor": 1,
                "chosen": "turn:1:discard:5m",
                "options": {
                    "turn:1:discard:5m": {"q": 0.42, "policy": 0.31},
                    "turn:1:riichi:5m": {"q": 0.38},
                    "turn:1:discard:7p": {"q": 0.10, "policy": 0.5},
                },
            }
        ],
    }


class MortalReviewTests(unittest.TestCase):
    def load(self, payload: dict):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "review.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            return load_mortal_review(path)

    def test_best_regret_rank_and_payload(self):
        review = self.load(review_payload())
        decision = review.decision(0, 12, 1)
        self.assertIsNotNone(decision)
        self.assertEqual(decision.best()[0], "turn:1:discard:5m")
        self.assertEqual(decision.regret("turn:1:discard:5m"), 0.0)
        self.assertAlmostEqual(decision.regret("turn:1:discard:7p"), 0.32)
        self.assertEqual(decision.rank("turn:1:discard:5m"), 1)
        self.assertEqual(decision.rank("turn:1:discard:7p"), 3)
        payload = review.reference_payload(0, 12, 1, "turn:1:discard:7p")
        self.assertEqual(payload["model"], "mortal-s42")
        self.assertEqual(payload["best_option"], "turn:1:discard:5m")
        self.assertAlmostEqual(payload["regret"], 0.32)
        self.assertEqual(payload["rank"], 3)
        self.assertEqual(payload["source"], "mortal-sidecar")

    def test_missing_decision_returns_none(self):
        review = self.load(review_payload())
        self.assertIsNone(review.decision(1, 12, 1))
        self.assertIsNone(review.reference_payload(0, 12, 1, "turn:1:discard:1m"))

    def test_invalid_schema_and_duplicates(self):
        payload = review_payload()
        payload["schema_version"] = 99
        with self.assertRaises(MortalReviewError):
            self.load(payload)

        payload = review_payload()
        payload["decisions"].append(payload["decisions"][0])
        with self.assertRaises(MortalReviewError):
            self.load(payload)

    def test_chosen_must_exist_and_policy_bounds(self):
        payload = review_payload()
        payload["decisions"][0]["chosen"] = "turn:1:discard:1m"
        with self.assertRaises(MortalReviewError):
            self.load(payload)

        payload = review_payload()
        payload["decisions"][0]["options"]["turn:1:discard:5m"]["policy"] = 1.2
        with self.assertRaises(MortalReviewError):
            self.load(payload)

    def test_non_finite_q_is_rejected(self):
        payload = review_payload()
        payload["decisions"][0]["options"]["turn:1:discard:5m"]["q"] = float("nan")
        with self.assertRaises(MortalReviewError):
            self.load(payload)


if __name__ == "__main__":
    unittest.main()