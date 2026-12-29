from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mjs_profile_cohorts import (
    TARGET_BY_CATEGORY,
    TARGET_TOTAL,
    build_candidates,
    select_category,
)


def candidate(account_id: int, level: str, level_id: int, score: float | None, games: int = 201) -> dict:
    return {
        "account_id": account_id,
        "rank": level.split()[0],
        "level": level,
        "level_id": level_id,
        "score": score,
        "games": games,
        "latest_start_time": 1,
        "latest_archive": "a",
        "latest_uuid": f"u{account_id}",
    }


class MjsProfileCohortsTests(unittest.TestCase):
    def test_targets_sum_to_10000(self):
        self.assertEqual(sum(TARGET_BY_CATEGORY.values()), TARGET_TOTAL)
        self.assertEqual(TARGET_BY_CATEGORY, {"unsuccessful": 3334, "average": 3333, "successful": 3333})

    def test_unsuccessful_tier_order(self):
        candidates = [
            candidate(1, "Expert I", 10301, 100),
            candidate(2, "Expert I", 10301, 700),
            candidate(3, "Expert II", 10302, 100),
            candidate(4, "Expert II", 10302, 800),
        ]
        selected, tiers = select_category(candidates, "unsuccessful", target=3, seed=42)
        self.assertEqual([p["account_id"] for p in selected], [1, 2, 3])
        self.assertEqual([p["priority"] for p in selected], [1, 2, 3])
        self.assertEqual([t["selected"] for t in tiers], [1, 1, 1, 0])

    def test_average_score_tiers(self):
        candidates = [
            candidate(1, "Master I", 10401, 1200),
            candidate(2, "Master I", 10401, 1600),
            candidate(3, "Master I", 10401, 1100),
            candidate(4, "Master I", 10401, 1700),
            candidate(5, "Master I", 10401, 1900),
        ]
        selected, _ = select_category(candidates, "average", target=4, seed=42)
        self.assertEqual({p["account_id"] for p in selected}, {1, 2, 3, 4})
        self.assertTrue(all(p["priority"] <= 2 for p in selected))

    def test_successful_descending_levels(self):
        candidates = [
            candidate(1, "Celestial Lv2", 10702, 1000),
            candidate(2, "Celestial Lv1", 10701, 1000),
            candidate(3, "Saint III", 10503, 1000),
            candidate(4, "Saint II", 10502, 1000),
        ]
        selected, _ = select_category(candidates, "successful", target=2, seed=42)
        self.assertEqual([p["account_id"] for p in selected], [1, 2])
        self.assertEqual([p["level"] for p in selected], ["Celestial Lv2", "Celestial Lv1"])

    def test_selection_is_deterministic(self):
        candidates = [candidate(i, "Expert I", 10301, 700) for i in range(1, 20)]
        first, _ = select_category(candidates, "unsuccessful", target=5, seed=42)
        second, _ = select_category(candidates, "unsuccessful", target=5, seed=42)
        self.assertEqual([p["account_id"] for p in first], [p["account_id"] for p in second])

    def test_build_candidates_requires_strictly_more_than_200_games(self):
        latest = {
            1: ((100, "a", "u1"), 10301, 500.0),
            2: ((200, "a", "u2"), 10301, 500.0),
        }
        from collections import Counter
        candidates = build_candidates(latest, Counter({1: 200, 2: 201}))
        self.assertEqual([p["account_id"] for p in candidates], [2])


if __name__ == "__main__":
    unittest.main()
