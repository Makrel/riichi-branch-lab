from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mjs_profile_pilot_analyze import _is_complex, bootstrap_diff
from tools.mjs_profile_corpus import priority
from tools.mjs_profile_pilot_prepare import sample_uuids


class ProfilePipelineTests(unittest.TestCase):
    def test_priority_is_deterministic_and_seed_dependent(self):
        first = priority(42, 123, "260601-abc")
        self.assertEqual(first, priority(42, 123, "260601-abc"))
        self.assertNotEqual(first, priority(43, 123, "260601-abc"))
        self.assertGreaterEqual(first, 0)

    def test_complex_situations(self):
        self.assertFalse(_is_complex("turn:early:none:tenpai:cheap"))
        self.assertTrue(_is_complex("turn:mid:riichi:tenpai:value"))
        self.assertTrue(_is_complex("turn:late:none:2plus:cheap"))
        self.assertTrue(_is_complex("call:pon:mid:none"))

    def test_bootstrap_diff(self):
        result = bootstrap_diff([1.0, 2.0, 3.0], [0.0, 0.0, 1.0], n=200, seed=42)
        self.assertIsNotNone(result)
        self.assertGreater(result["diff"], 0.0)
        self.assertLessEqual(result["ci95"][0], result["diff"])
        self.assertGreaterEqual(result["ci95"][1], result["diff"])

    def test_pilot_game_sampling_is_equal_and_deterministic(self):
        games = [{"uuid": f"u{index}", "start_time": index} for index in range(50)]
        first = sample_uuids(games, 10, 42, 7)
        second = sample_uuids(games, 10, 42, 7)
        self.assertEqual(len(first), 10)
        self.assertEqual(len(set(first)), 10)
        self.assertEqual(first, second)
        self.assertEqual(sample_uuids(games[:5], 10, 42, 7), sorted(game["uuid"] for game in games[:5]))


if __name__ == "__main__":
    unittest.main()
