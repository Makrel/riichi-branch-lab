from __future__ import annotations

import sys
import unittest
from pathlib import Path

from pyriichi.tiles import Suit, Tile

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab import houou_tables as ht
from riichi_lab.evaluation import _tile_safety, _visible_counts, tile_danger, tile_type
from riichi_lab.mjlog import GameLog
from riichi_lab.replay import ReplayAnalyzer
from riichi_lab.schools import DEFAULT_THRESHOLDS


class _FakeHand:
    def __init__(self, discards=None, is_riichi=True, melds=None):
        self.discards = list(discards or [])
        self.is_riichi = is_riichi
        self.melds = list(melds or [])


class _FakeGameState:
    dealer = 1


class _FakeEngine:
    def __init__(self, hands, dora=()):
        self._hands = hands
        self._last_discarded_tile = None
        self._last_discarded_player = -1
        self.game_state = _FakeGameState()
        self._dora = list(dora)

    def get_revealed_dora_tiles(self):
        return list(self._dora)


def visible(*counts) -> tuple[int, ...]:
    values = [0] * 34
    for index, value in counts:
        values[index] = value
    return tuple(values)


class WaitWinrateTests(unittest.TestCase):
    def test_tables_fall_with_more_visible_outs(self):
        for rows in (ht.SANMENCHAN_WINRATE, ht.RYANMEN_WINRATE, ht.SINGLE_WINRATE):
            for name, row in rows.items():
                if name == "Z":
                    # Tiny sample in the source table; not monotone.
                    continue
                # The source tables are empirical; the last bucket of a few
                # sanmenchan rows has a tiny sample and may tick up.
                comparable = row[:-1] if name in ht.SANMENCHAN_WINRATE else row
                self.assertTrue(
                    all(comparable[i] >= comparable[i + 1] for i in range(len(comparable) - 1)),
                    msg=f"{name}: {comparable}",
                )

    def test_proxy_prefers_live_ryanmen_over_thin_single(self):
        self.assertGreaterEqual(ht.wait_winrate_proxy(2, 8), 0.6)
        self.assertGreaterEqual(ht.wait_winrate_proxy(2, 6), ht.GOOD_WAIT_WINRATE)
        self.assertLess(ht.wait_winrate_proxy(2, 5), ht.GOOD_WAIT_WINRATE)
        self.assertLess(ht.wait_winrate_proxy(2, 2), ht.GOOD_WAIT_WINRATE)
        self.assertLess(ht.wait_winrate_proxy(1, 4), ht.GOOD_WAIT_WINRATE)
        self.assertEqual(ht.wait_winrate_proxy(2, 0), 0.0)

    def test_wide_shape_beats_narrow_shape_with_same_live_outs(self):
        self.assertGreater(ht.wait_winrate_proxy(3, 9), ht.wait_winrate_proxy(2, 5))
        self.assertGreater(ht.wait_winrate_proxy(2, 6), ht.wait_winrate_proxy(1, 3))


class FoldCostTests(unittest.TestCase):
    def test_one_riichi_cost_and_interpolation(self):
        self.assertEqual(ht.fold_cost_estimate(4, 1, dealer=False), -2000)
        self.assertEqual(ht.fold_cost_estimate(4, 1, dealer=True), -1200)
        self.assertEqual(ht.fold_cost_estimate(5, 1, dealer=False), -1950)
        self.assertEqual(ht.fold_cost_estimate(12, 1, dealer=False), -1800)

    def test_no_riichi_and_multiple_riichi(self):
        self.assertEqual(ht.fold_cost_estimate(8, 0, dealer=False), -1600)
        self.assertEqual(ht.fold_cost_estimate(8, 0, dealer=True), -1200)
        self.assertEqual(ht.fold_cost_estimate(8, 2, dealer=False), -1700)
        self.assertEqual(ht.fold_cost_estimate(99, 2, dealer=False), -1400)


class OpenTenpaiTests(unittest.TestCase):
    def test_more_calls_and_later_turns_raise_tenpai_chance(self):
        self.assertLess(ht.open_tenpai_chance(0, 8), ht.open_tenpai_chance(1, 8))
        self.assertLess(ht.open_tenpai_chance(1, 8), ht.open_tenpai_chance(2, 8))
        self.assertLess(ht.open_tenpai_chance(1, 4), ht.open_tenpai_chance(1, 12))
        self.assertAlmostEqual(ht.open_tenpai_chance(1, 8), 0.1896, places=4)

    def test_threat_factor_is_anchored_and_bounded(self):
        self.assertAlmostEqual(ht.open_threat_factor(1, 8, base=0.4), 0.4, places=6)
        self.assertGreater(ht.open_threat_factor(2, 8, base=0.4), 0.4)
        self.assertLess(ht.open_threat_factor(0, 4, base=0.4), 0.4)
        self.assertLessEqual(ht.open_threat_factor(3, 16, base=0.4), 1.0)
        self.assertGreaterEqual(ht.open_threat_factor(0, 4, base=0.4), 0.05)


class AllLastTests(unittest.TestCase):
    def test_larger_gap_reduces_fourth_risk_for_third(self):
        close = ht.all_last_fourth_chance(0, 3, "4th_nd")
        far = ht.all_last_fourth_chance(12000, 3, "4th_nd")
        self.assertGreater(close, far)
        self.assertGreater(ht.all_last_fourth_chance(0, 3, "dealer"), close)

    def test_fourth_is_more_at_risk_than_third(self):
        self.assertGreater(
            ht.all_last_fourth_chance(0, 4, "3rd_nd"),
            ht.all_last_fourth_chance(0, 3, "4th_nd"),
        )

    def test_interpolation_and_fallback(self):
        low = ht.all_last_fourth_chance(0, 3, "4th_nd")
        high = ht.all_last_fourth_chance(1000, 3, "4th_nd")
        mid = ht.all_last_fourth_chance(500, 3, "4th_nd")
        self.assertTrue(high < mid < low)
        self.assertEqual(
            ht.all_last_fourth_chance(500, 3, "unknown"),
            ht.all_last_fourth_chance(500, 3, "4th_nd"),
        )


class SafetyLevelTests(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(ht.safety_level_from_danger(0.0), 1)
        self.assertEqual(ht.safety_level_from_danger(0.3), 2)
        self.assertEqual(ht.safety_level_from_danger(4.0), 3)
        self.assertEqual(ht.safety_level_from_danger(6.2), 4)
        self.assertEqual(ht.safety_level_from_danger(10.1), 5)
        self.assertEqual(ht.safety_level_from_danger(13.9), 6)
        for level in range(1, 7):
            self.assertTrue(ht.safety_level_name(level))


class TileDangerTests(unittest.TestCase):
    def test_genbutsu_and_suji_and_no_suji(self):
        hand = _FakeHand(discards=[Tile(Suit.MANZU, 1), Tile(Suit.MANZU, 4)])
        engine = _FakeEngine([_FakeHand(), hand])
        genbutsu = tile_type(Tile(Suit.MANZU, 1))
        suji = tile_type(Tile(Suit.MANZU, 7))  # 4m is discarded -> 7m suji
        no_suji = tile_type(Tile(Suit.MANZU, 5))
        label, danger, notes = tile_danger(engine, 0, genbutsu, 1, visible())
        self.assertEqual((label, danger), ("100%", 0.0))
        self.assertTrue(any("гэнбуцу" in note for note in notes))
        _, suji_danger, _ = tile_danger(engine, 0, suji, 1, visible())
        _, raw_danger, _ = tile_danger(engine, 0, no_suji, 1, visible())
        self.assertLess(suji_danger, raw_danger)

    def test_honour_visibility_and_dealer_multiplier(self):
        engine = _FakeEngine([_FakeHand(), _FakeHand()])
        honor = 27
        _, three_visible, _ = tile_danger(engine, 0, honor, 1, visible((honor, 3)))
        _, one_visible, _ = tile_danger(engine, 0, honor, 1, visible((honor, 1)))
        self.assertLess(three_visible, one_visible)
        _, dealer_danger, _ = tile_danger(engine, 0, tile_type(Tile(Suit.MANZU, 5)), 1, visible())
        self.assertGreater(dealer_danger, 13.9)

    def test_dora_multiplier(self):
        engine = _FakeEngine(
            [_FakeHand(), _FakeHand()],
            dora=[Tile(Suit.MANZU, 5)],
        )
        index = tile_type(Tile(Suit.MANZU, 5))
        _, danger, notes = tile_danger(engine, 0, index, 1, visible())
        self.assertGreater(danger, 13.9)
        self.assertIn("дора", notes)


class CalibrationDefaultsTests(unittest.TestCase):
    def test_defaults_reflect_houou_calibration(self):
        self.assertEqual(DEFAULT_THRESHOLDS["common.fold_cost"], 1800)
        self.assertEqual(DEFAULT_THRESHOLDS["common.riichi_value_nodealer"], 5600)
        self.assertEqual(DEFAULT_THRESHOLDS["common.riichi_value_dealer"], 8400)
        self.assertEqual(DEFAULT_THRESHOLDS["common.dora_danger_mult"], 1.5)


class EvaluationPayloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = next((ROOT / "games").glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        cls.game = GameLog.load(path)
        cls.analyzer = ReplayAnalyzer()
        cls.analyzer.timeline(cls.game, 0)

    def test_criteria_expose_wait_winrate_and_safety_level(self):
        state = self.analyzer.branch_state(self.game, 0, 0, [])
        criteria = [
            option["payload"]["evaluation"]["criteria"]
            for option in state["options"]
            if option["payload"].get("evaluation")
        ]
        self.assertTrue(criteria)
        for item in criteria:
            self.assertIn("wait_winrate", item)
            self.assertGreaterEqual(item["wait_winrate"], 0.0)
            self.assertLessEqual(item["wait_winrate"], 1.0)
            self.assertIn("safety_level", item)
            self.assertGreaterEqual(item["safety_level"], 0)
            self.assertLessEqual(item["safety_level"], 6)

    def test_genbutsu_safety_reports_level_one(self):
        timeline = self.analyzer.timeline(self.game, 0)
        frame = next(
            frame
            for frame in timeline.frames
            if frame.engine._phase.value == "playing"
            and any(hand.is_riichi for hand in frame.engine._hands)
        )
        engine = frame.engine
        opponent = next(player for player, hand in enumerate(engine._hands) if hand.is_riichi and hand.discards)
        actor = (opponent + 1) % 4
        genbutsu = engine._hands[opponent].discards[0]
        safety, notes = _tile_safety(engine, actor, genbutsu, _visible_counts(engine, actor))
        self.assertGreaterEqual(safety, 95)
        self.assertTrue(any("ур. безопасности 1/6" in note for note in notes))


if __name__ == "__main__":
    unittest.main()