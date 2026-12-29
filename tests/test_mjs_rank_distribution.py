from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mjs_rank_distribution import bucket_label, celestial_level, level_label, rank_name


class MjsRankDistributionTests(unittest.TestCase):
    def test_sublevel_labels(self):
        self.assertEqual(level_label(10301, "Expert"), "Expert I")
        self.assertEqual(level_label(10303, "Expert"), "Expert III")
        self.assertEqual(level_label(10402, "Master"), "Master II")
        self.assertEqual(level_label(10503, "Saint"), "Saint III")
        self.assertEqual(level_label(10101, "Novice"), "Novice")

    def test_rank_mapping(self):
        self.assertEqual(rank_name(10101), "Novice")
        self.assertEqual(rank_name(10203), "Adept")
        self.assertEqual(rank_name(10303), "Expert")
        self.assertEqual(rank_name(10402), "Master")
        self.assertEqual(rank_name(10501), "Saint")
        self.assertEqual(rank_name(10720), "Celestial")
        self.assertEqual(rank_name(10601), "Celestial")

    def test_novice_and_adept_have_no_score_buckets(self):
        self.assertEqual(bucket_label("Novice", 1), "Novice")
        self.assertEqual(bucket_label("Novice", 999), "Novice")
        self.assertEqual(bucket_label("Adept", 500), "Adept")

    def test_score_bucket_boundaries(self):
        self.assertEqual(bucket_label("Expert", 149), "0-149")
        self.assertEqual(bucket_label("Expert", 150), "150-299")
        self.assertEqual(bucket_label("Master", 399), "0-399")
        self.assertEqual(bucket_label("Master", 400), "400-799")
        self.assertEqual(bucket_label("Saint", 799), "400-799")
        self.assertEqual(bucket_label("Saint", 800), "800-1199")

    def test_celestial_levels(self):
        self.assertEqual(celestial_level(10601), "Celestial (legacy)")
        self.assertEqual(celestial_level(10701), "Celestial Lv1")
        self.assertEqual(celestial_level(10720), "Celestial Lv20")


if __name__ == "__main__":
    unittest.main()
