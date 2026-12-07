from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.engine import tenhou_ruleset
from riichi_lab.mjlog import GAME_ID_RE, GameLog, tile_from_id, tile_key
from riichi_lab.replay import ReplayAnalyzer, build_timeline
from riichi_lab.stats import Outcome, exact_enumeration, monte_carlo, school_guided_enumeration, summarize
from server import ApiError, download_tenhou

GAMES = ROOT / "games"


def game_by_fragment(fragment: str) -> GameLog:
    path = next(GAMES.glob(f"*{fragment}*.mjlog"), None)
    if path is None:
        raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
    return GameLog.load(path)


class TileTests(unittest.TestCase):
    def test_tile_labels_and_red_fives(self):
        self.assertEqual(tile_key(tile_from_id(0)), "1m")
        self.assertEqual(tile_key(tile_from_id(16)), "5mr")
        self.assertEqual(tile_key(tile_from_id(52)), "5pr")
        self.assertEqual(tile_key(tile_from_id(88)), "5sr")
        self.assertEqual(tile_key(tile_from_id(108)), "E")
        self.assertEqual(tile_key(tile_from_id(135)), "C")

    def test_new_tenhou_game_id_format(self):
        self.assertTrue(GAME_ID_RE.fullmatch("2026110721gm-000b-10099-ce8303b8"))
        self.assertTrue(GAME_ID_RE.fullmatch("2020081120gm-00a9-0000-7285bef8"))
        self.assertFalse(GAME_ID_RE.fullmatch("2026110721gm-000b-10099-ce8303b8x"))

    def test_tenhou_double_ron_rule(self):
        rules = tenhou_ruleset()
        self.assertFalse(rules.head_bump_only)
        self.assertTrue(rules.allow_double_ron)
        self.assertFalse(rules.allow_triple_ron)


class LogTests(unittest.TestCase):
    def test_sanma_log_is_marked_unsupported(self):
        path = next(GAMES.glob("*87bd3cee*.mjlog"), None)
        if path is None:
            self.skipTest("sanma sample is not present")
        game = GameLog.load(path)
        self.assertFalse(game.supported)
        self.assertIn("Санма", game.unsupported_reason)
        self.assertFalse(game.summary()["supported"])

    def test_all_downloaded_logs_parse(self):
        paths = list(GAMES.glob("*.mjlog"))
        if not paths:
            self.skipTest("Tenhou log fixtures are not included in the repository")
        self.assertGreaterEqual(len(paths), 6)
        for path in paths:
            game = GameLog.load(path)
            self.assertEqual(len(game.names), 4)
            self.assertGreater(len(game.rounds), 0)
            self.assertEqual(len(game.final_scores), 4)

    def test_representative_rounds_match_real_scores(self):
        cases = [
            ("7285bef8", 0),
            ("cc48b139", 4),
            ("0c0698fe", 7),
        ]
        for fragment, round_index in cases:
            with self.subTest(game=fragment, round=round_index):
                game = game_by_fragment(fragment)
                timeline = build_timeline(game, round_index)
                expected = (
                    game.rounds[round_index + 1][0]["data"]["scores"]
                    if round_index + 1 < len(game.rounds)
                    else game.final_scores
                )
                self.assertEqual(timeline.frames[-1].engine.game_state.scores, expected)
                self.assertTrue(timeline.frames[-1].summary()["terminal"])

    def test_alternative_branch_is_available(self):
        game = game_by_fragment("7285bef8")
        analyzer = ReplayAnalyzer()
        realized = analyzer.branch_state(game, 0, 0, [])
        self.assertTrue(realized["is_realized"])
        self.assertIsNotNone(realized["realized_option"])
        alternate = next(option for option in realized["options"] if option["id"] != realized["realized_option"])
        branched = analyzer.branch_state(game, 0, 0, [alternate["id"]])
        self.assertFalse(branched["is_realized"])
        self.assertEqual(branched["branch_depth"], 1)
        self.assertNotEqual(branched["hands"][0]["discards"][-1]["key"], realized["hands"][0]["discards"][-1]["key"] if realized["hands"][0]["discards"] else None)

    def test_actual_ron_uses_log_ura_and_clean_points(self):
        game = game_by_fragment("81919cc3")
        analyzer = ReplayAnalyzer()
        frame = len(analyzer.timeline(game, 0).frames) - 1
        state = analyzer.branch_state(game, 0, frame, [])
        detail = state["result"]["win_details"][0]
        self.assertEqual(detail["han"], 3)
        self.assertEqual(detail["fu"], 30)
        self.assertEqual(detail["hand_points"], 3900)
        self.assertEqual(detail["dora"], 1)
        self.assertEqual(detail["ura"], 0)
        self.assertTrue(detail["riichi"])

    def test_actual_tsumo_does_not_double_count_dora(self):
        game = game_by_fragment("81919cc3")
        analyzer = ReplayAnalyzer()
        frame = len(analyzer.timeline(game, 1).frames) - 1
        state = analyzer.branch_state(game, 1, frame, [])
        detail = state["result"]["win_details"][0]
        self.assertEqual(detail["han"], 3)
        self.assertEqual(detail["hand_points"], 6000)
        self.assertEqual(detail["dora"], 1)
        self.assertEqual(detail["aka"], 0)

    def test_call_window_has_pass_and_realized_call(self):
        game = game_by_fragment("7285bef8")
        timeline = build_timeline(game, 0)
        call_frame = next(frame for frame in timeline.frames if frame.kind == "call")
        self.assertIn("pass", {option.kind for option in call_frame.options})
        self.assertIsNotNone(call_frame.realized)


class StatsTests(unittest.TestCase):
    def test_small_monte_carlo_completes(self):
        game = game_by_fragment("7285bef8")
        analyzer = ReplayAnalyzer()
        analyzer.timeline(game, 0)
        outcomes, info = monte_carlo(analyzer.branch_engine(game, 0, 0, []), samples=2, seed=7)
        self.assertEqual(len(outcomes), 2)
        self.assertFalse(info["truncated"])

    def test_school_guided_search_branches_and_completes(self):
        game = game_by_fragment("7285bef8")
        analyzer = ReplayAnalyzer()
        analyzer.timeline(game, 0)
        base = analyzer.branch_engine(game, 0, 0, [])
        outcomes, info = school_guided_enumeration(base, node_limit=120, samples=1, seed=7)
        self.assertGreater(len(outcomes), 0)
        self.assertEqual(info["branch_moves"], 3)
        self.assertGreater(info["nodes"], 0)
        result = summarize(outcomes, game.names, "schools", 7, info)
        self.assertEqual(result["method"], "schools")
        self.assertEqual(len(result["players"]), 4)

    def test_exact_terminal_has_one_outcome(self):
        game = game_by_fragment("7285bef8")
        analyzer = ReplayAnalyzer()
        timeline = analyzer.timeline(game, 0)
        outcomes, info = exact_enumeration(analyzer.branch_engine(game, 0, len(timeline.frames) - 1, []), node_limit=100)
        self.assertEqual(len(outcomes), 1)
        self.assertFalse(info["truncated"])

    def test_summary_probabilities_and_average_delta(self):
        outcomes = [
            Outcome({"winners": [0], "ryuukyoku": None, "deltas": [4000, -1000, -1000, -2000], "scores": [29000, 24000, 24000, 23000], "ranks": [1, 2, 3, 4]}, 10),
            Outcome({"winners": [], "ryuukyoku": "exhaustive_draw", "deltas": [-1000, 0, 0, 1000], "scores": [24000, 25000, 25000, 26000], "ranks": [4, 2, 3, 1]}, 20),
        ]
        result = summarize(outcomes, ["A", "B", "C", "D"], "test", 1, {"elapsed": 0.1})
        self.assertAlmostEqual(result["players"][0]["win_probability"], 0.5)
        self.assertAlmostEqual(result["players"][0]["draw_probability"], 0.5)
        self.assertAlmostEqual(result["players"][0]["average_delta"], 1500)
        self.assertAlmostEqual(result["players"][3]["placements"][0], 0.5)


class _FakeResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def read(self, limit: int = -1) -> bytes:
        return self._data if limit < 0 else self._data[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None


class DownloadTests(unittest.TestCase):
    def test_non_tenhou_url_is_rejected(self):
        with self.assertRaises(ApiError):
            download_tenhou("https://example.com/game")

    def test_sanma_download_is_rejected_without_saving(self):
        path = next(GAMES.glob("*87bd3cee*.mjlog"), None)
        if path is None:
            self.skipTest("sanma sample is not present")
        url = "https://tenhou.net/0/?log=2026120402gm-0099-0000-87bd3cee"
        with patch("server.urllib.request.urlopen", return_value=_FakeResponse(path.read_bytes())):
            with self.assertRaises(ApiError) as context:
                download_tenhou(url)
        self.assertIn("Санма", str(context.exception))


if __name__ == "__main__":
    unittest.main()
