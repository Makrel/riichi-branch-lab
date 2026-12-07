from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.mjlog import GameLog
from riichi_lab.replay import ReplayAnalyzer

GAMES = ROOT / "games"


class PlayerPathsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = next(GAMES.glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        cls.game = GameLog.load(path)
        cls.analyzer = ReplayAnalyzer()
        cls.analyzer.timeline(cls.game, 0)

    def test_paths_payload_has_four_wall_lines(self):
        state = self.analyzer.branch_state(self.game, 0, 47, [])
        paths = state["paths"]
        self.assertTrue(paths["available"])
        self.assertEqual(len(paths["initial"]), 70)
        self.assertEqual(paths["lines"], 4)
        self.assertIn("dealer", paths)
        self.assertGreater(paths["actual"]["consumed"], 0)
        self.assertTrue(paths["actual"]["last_draw"])
        self.assertTrue(any(call["shift"] for call in paths["calls"]))

    def test_view_call_marks_branch_shift(self):
        base = self.analyzer.branch_state(self.game, 0, 46, [])
        chi = next(option["id"] for option in base["options"] if option["kind"] == "chi")
        state = self.analyzer.branch_state(self.game, 0, 46, [chi])
        paths = state["paths"]
        self.assertEqual(paths["view"]["path"], [chi])
        self.assertIn("draws", paths["view"])
        branch_calls = [call for call in paths["view"]["calls"] if call["actual"] is False]
        self.assertTrue(branch_calls)
        self.assertTrue(branch_calls[-1]["shift"])

    def test_branch_trace_records_auto_draw(self):
        base = self.analyzer.branch_state(self.game, 0, 45, [])
        discard = next(option["id"] for option in base["options"] if option["kind"] == "discard")
        state = self.analyzer.branch_state(self.game, 0, 45, [discard])
        paths = state["paths"]
        self.assertTrue(paths["view"]["path"])
        self.assertTrue(paths["view"]["branch_draws"])
        self.assertIsNotNone(paths["view"]["start_draw"])
        self.assertEqual(
            paths["view"]["branch_draws"][-1]["wall_index"],
            paths["view"]["consumed"] - 1,
        )

    def test_branch_draws_carry_path_index_for_back_navigation(self):
        base = self.analyzer.branch_state(self.game, 0, 45, [])
        first = next(option["id"] for option in base["options"] if option["kind"] == "discard")
        one = self.analyzer.branch_state(self.game, 0, 45, [first])
        draws = one["paths"]["view"]["branch_draws"]
        self.assertTrue(draws)
        self.assertTrue(all(draw.get("path_index") == 1 for draw in draws))
        second = next((option["id"] for option in one["options"]), None)
        if second is None:
            return
        two = self.analyzer.branch_state(self.game, 0, 45, [first, second])
        draws_two = two["paths"]["view"]["branch_draws"]
        self.assertTrue(draws_two)
        for draw in draws_two:
            self.assertIn("path_index", draw)
            self.assertGreaterEqual(draw["path_index"], 1)
            self.assertLessEqual(draw["path_index"], 2)
        # The prefix view matches the draws up to the clicked step.
        self.assertEqual(
            [draw["wall_index"] for draw in draws],
            [draw["wall_index"] for draw in draws_two if draw["path_index"] <= 1],
        )

    def test_terminal_frame_has_paths(self):
        timeline = self.analyzer.timeline(self.game, 0)
        terminal = timeline.frames[-1]
        state = self.analyzer.branch_state(self.game, 0, terminal.index, [])
        self.assertTrue(state["paths"]["available"])
        self.assertTrue(state["paths"]["actual"]["terminal"])

    def test_prediction_star_points_to_probable_call(self):
        path = next(GAMES.glob("*81919cc3*.mjlog"), None)
        if path is None:
            self.skipTest("Tenhou log fixtures are not included in the repository")
        game = GameLog.load(path)
        analyzer = ReplayAnalyzer()
        analyzer.timeline(game, 1)
        state = analyzer.branch_state(game, 1, 18, [])
        prediction = state["paths"]["prediction"]
        self.assertTrue(prediction["available"])
        self.assertEqual(prediction["star_wall"], 14)
        self.assertEqual(prediction["call"]["kind"], "chi")
        draw = next(item for item in state["paths"]["draws"] if item["wall_index"] == 14)
        self.assertEqual(draw["frame"], 18)

    def test_kan_shrinks_live_wall_and_exhaustion_is_zero(self):
        path = next(GAMES.glob("*439a922d*.mjlog"), None)
        if path is None:
            self.skipTest("Tenhou log fixtures are not included in the repository")
        game = GameLog.load(path)
        analyzer = ReplayAnalyzer()
        timeline = analyzer.timeline(game, 0)
        before = analyzer.branch_state(game, 0, 47, [])
        after = analyzer.branch_state(game, 0, 48, [])
        self.assertEqual(after["wall"]["live"], before["wall"]["live"] - 1)
        terminal = analyzer.branch_state(game, 0, len(timeline.frames) - 1, [])
        self.assertEqual(terminal["wall"]["live"], 0)


if __name__ == "__main__":
    unittest.main()