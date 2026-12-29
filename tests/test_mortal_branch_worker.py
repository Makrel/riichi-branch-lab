from __future__ import annotations

import unittest
from pathlib import Path

from tools.mortal_branch_worker import action_tail, load_mjai, raw_prefix


ROOT = Path(__file__).resolve().parent.parent / "release"


class MortalBranchWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from riichi_lab.mjlog import GameLog
        from riichi_lab.replay import ReplayAnalyzer

        path = next((ROOT / "games").glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixture is not included")
        cls.game = GameLog.load(path)
        cls.analyzer = ReplayAnalyzer(cache_size=1)
        cls.frame = cls.analyzer.timeline(cls.game, 0).frames[0]
        cls.events = load_mjai(cls.game)

    def test_prefix_ends_at_factual_turn_event(self):
        prefix = raw_prefix(self.events, self.game, 0, self.frame.event_index)
        self.assertEqual(prefix[0]["type"], "start_game")
        self.assertEqual(prefix[-1]["type"], "tsumo")
        self.assertGreater(len(prefix), 2)

    def test_discard_tail_uses_project_actor(self):
        from riichi_lab.engine import turn_options

        options = [
            option for option in turn_options(self.frame.engine)
            if option.kind == "discard"
        ]
        self.assertTrue(options)
        tail = action_tail(options[0], self.frame.engine)
        self.assertEqual(tail[0]["type"], "dahai")
        self.assertEqual(tail[0]["actor"], options[0].actor)
        self.assertEqual(tail[0]["pai"], options[0].tile)


if __name__ == "__main__":
    unittest.main()