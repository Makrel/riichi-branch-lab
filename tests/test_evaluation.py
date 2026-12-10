from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

from pyriichi.hand import Hand
from pyriichi.tiles import Suit, Tile

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.evaluation import (
    _tile_safety,
    _ukeire,
    _visible_counts,
    counts_34,
    hand_shanten,
)
from riichi_lab.mjlog import GameLog
from riichi_lab.replay import ReplayAnalyzer
from riichi_lab.schools import META_SCHOOL_DEFS, SCHOOL_DEFS, SCHOOL_FUNCS, STATE_DEFS


def tile(suit: Suit, rank: int) -> Tile:
    return Tile(suit, rank)


class UkeireTests(unittest.TestCase):
    def test_known_tenpai_ukeire(self):
        tiles = [
            tile(Suit.MANZU, 1), tile(Suit.MANZU, 2), tile(Suit.MANZU, 3),
            tile(Suit.PINZU, 4), tile(Suit.PINZU, 5), tile(Suit.PINZU, 6),
            tile(Suit.SOUZU, 7), tile(Suit.SOUZU, 8), tile(Suit.SOUZU, 9),
            tile(Suit.HONORS, 1), tile(Suit.HONORS, 1),
            tile(Suit.SOUZU, 4), tile(Suit.SOUZU, 5),
        ]
        hand = Hand(tiles)
        counts = counts_34(tiles)
        self.assertEqual(hand_shanten(hand), 0)
        total, types, effective = _ukeire(counts, 0, counts, True)
        self.assertEqual((total, types), (8, 2))
        self.assertEqual(effective, {"3s": 4, "6s": 4})

    def test_visible_copy_reduces_ukeire(self):
        tiles = [
            tile(Suit.MANZU, 1), tile(Suit.MANZU, 2), tile(Suit.MANZU, 3),
            tile(Suit.PINZU, 4), tile(Suit.PINZU, 5), tile(Suit.PINZU, 6),
            tile(Suit.SOUZU, 7), tile(Suit.SOUZU, 8), tile(Suit.SOUZU, 9),
            tile(Suit.HONORS, 1), tile(Suit.HONORS, 1),
            tile(Suit.SOUZU, 4), tile(Suit.SOUZU, 5),
        ]
        hand_counts = counts_34(tiles)
        visible = list(hand_counts)
        visible[20] += 1
        total, _, _ = _ukeire(hand_counts, 0, tuple(visible), True)
        self.assertEqual(total, 7)


class SchoolDefinitionTests(unittest.TestCase):
    def test_every_school_and_state_has_unique_glyph(self):
        school_glyphs = [item["glyph"] for item in SCHOOL_DEFS]
        state_glyphs = [item["glyph"] for item in STATE_DEFS]
        self.assertEqual(len(school_glyphs), len(set(school_glyphs)))
        self.assertEqual(len(state_glyphs), len(set(state_glyphs)))
        self.assertEqual(len(SCHOOL_FUNCS), len(SCHOOL_DEFS))
        self.assertEqual([item["id"] for item in SCHOOL_DEFS], [item[0] for item in SCHOOL_FUNCS])

    def test_removed_and_new_schools(self):
        ids = {item["id"] for item in SCHOOL_DEFS}
        self.assertNotIn("p1_ev", ids)
        self.assertNotIn("p2_ev_table", ids)
        new_ids = {
            "j1_akukan", "j2_janki", "j3_tsuchida", "j4_nakiyomi", "j5_tetsunaki",
            "j6_oi", "j7_hirasawa", "am1_reach", "am2_lpy", "r4_tesuji",
        }
        self.assertTrue(new_ids <= ids)
        for item in SCHOOL_DEFS:
            if item["id"] in new_ids:
                self.assertNotIn("status", item)
        meta_ids = {item["id"] for item in META_SCHOOL_DEFS}
        self.assertEqual(len(meta_ids), 14)
        self.assertFalse(meta_ids & ids)
        for item in META_SCHOOL_DEFS:
            self.assertEqual(item.get("status"), "не реализовано")

    def test_every_school_has_detailed_description(self):
        for item in SCHOOL_DEFS + META_SCHOOL_DEFS:
            text = item.get("long_description", "")
            self.assertTrue(text, item["id"])
            sentences = [part for part in re.split(r"[.!?]+", text) if part.strip()]
            self.assertGreaterEqual(len(sentences), 3, item["id"])
            self.assertLessEqual(len(sentences), 15, item["id"])


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = next((ROOT / "games").glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        cls.game = GameLog.load(path)
        cls.analyzer = ReplayAnalyzer()
        cls.analyzer.timeline(cls.game, 0)

    def test_all_discards_have_research_criteria_and_schools(self):
        state = self.analyzer.branch_state(self.game, 0, 0, [])
        discards = [
            option
            for option in state["options"]
            if option["payload"].get("evaluation", {}).get("criteria")
        ]
        self.assertGreater(len(discards), 5)
        self.assertEqual(len(state["school_defs"]), len(SCHOOL_DEFS))
        self.assertEqual(len(state["state_defs"]), 6)
        for option in discards:
            evaluation = option["payload"]["evaluation"]
            criteria = evaluation["criteria"]
            self.assertIn("shanten", criteria)
            self.assertIn("ukeire", criteria)
            self.assertIn("min_points", criteria)
            self.assertIn("safety_rank", criteria)
            self.assertIn("safe_reserve", criteria)
            self.assertEqual(len(evaluation["schools"]), len(SCHOOL_DEFS))
            for verdict in evaluation["schools"].values():
                self.assertIn(verdict["verdict"], {"best", "allowed", "risky", "forbidden"})
                self.assertTrue(verdict["reason"])

    def test_threshold_override_reaches_analysis(self):
        state = self.analyzer.branch_state(self.game, 0, 0, [], {"d3.high_risk_value": 16000})
        self.assertEqual(state["analysis"]["thresholds"]["d3.high_risk_value"], 16000)

    def test_riichi_decision_has_damaten_and_marks_discard(self):
        timeline = self.analyzer.timeline(self.game, 0)
        riichi_frame = next(
            frame
            for frame in timeline.frames
            if frame.kind == "turn" and any(option.kind == "riichi" for option in frame.options)
        )
        state = self.analyzer.branch_state(self.game, 0, riichi_frame.index, [])
        labels = [option["label"] for option in state["options"]]
        self.assertTrue(any("даматен" in label for label in labels))
        self.assertTrue(any(option["kind"] == "riichi" for option in state["options"]))
        marked_frame = next(
            frame
            for frame in timeline.frames
            if frame.engine._phase.value == "playing"
            and any(hand.is_riichi and hand.discards for hand in frame.engine._hands)
        )
        marked = self.analyzer.branch_state(self.game, 0, marked_frame.index, [])
        flags = [
            discard.get("riichi", False)
            for hand in marked["hands"]
            for discard in hand["discards"]
        ]
        self.assertTrue(any(flags))

    def test_call_window_has_school_and_state_evaluations(self):
        timeline = self.analyzer.timeline(self.game, 0)
        frame = next(frame for frame in timeline.frames if frame.kind == "call")
        state = self.analyzer.branch_state(self.game, 0, frame.index, [])
        self.assertEqual(state["analysis"]["kind"], "call")
        evaluations = []
        for option in state["options"]:
            evaluations.extend(option["payload"].get("evaluations") or [])
            if option["payload"].get("evaluation"):
                evaluations.append(option["payload"]["evaluation"])
        self.assertTrue(any(item["criteria"]["kind"] == "pass" for item in evaluations))
        self.assertTrue(any(item["criteria"]["kind"] != "pass" for item in evaluations))
        for item in evaluations:
            self.assertEqual(len(item["schools"]), len(SCHOOL_DEFS))
            self.assertTrue(item["best_schools"] or item["state_allowed"])

    def test_tsumo_is_evaluated_alongside_discards(self):
        timeline = self.analyzer.timeline(self.game, 4)
        frame = next(
            item
            for item in timeline.frames
            if item.kind == "turn"
            and any(option.kind == "tsumo" for option in item.options)
            and any(option.kind in {"discard", "riichi"} for option in item.options)
        )
        state = self.analyzer.branch_state(self.game, 4, frame.index, [])
        tsumo = next(option for option in state["options"] if option["kind"] == "tsumo")
        discard = next(option for option in state["options"] if option["kind"] == "discard")
        tsumo_eval = tsumo["payload"]["evaluation"]
        discard_eval = discard["payload"]["evaluation"]

        self.assertEqual(tsumo_eval["criteria"]["kind"], "tsumo")
        self.assertEqual(tsumo_eval["criteria"]["shanten"], -1)
        self.assertGreater(tsumo_eval["criteria"]["min_points"], 0)
        self.assertEqual(len(tsumo_eval["schools"]), len(SCHOOL_DEFS))
        self.assertTrue(all(item["verdict"] == "best" for item in tsumo_eval["schools"].values()))
        self.assertEqual(tsumo_eval["best_schools"], [item["id"] for item in SCHOOL_DEFS])

        self.assertIn("доступно цумо", discard_eval["notes"])
        self.assertEqual(discard_eval["best_schools"], [])
        self.assertFalse(any(item["verdict"] == "best" for item in discard_eval["schools"].values()))

    def test_ron_is_evaluated_in_call_window(self):
        timeline = self.analyzer.timeline(self.game, 0)
        frame = next(
            item for item in timeline.frames
            if item.kind == "call" and item.realized and ":ron:" in item.realized
        )
        state = self.analyzer.branch_state(self.game, 0, frame.index, [])
        ron = next(option for option in state["options"] if option["kind"] == "ron")
        evaluation = ron["payload"]["evaluation"]
        self.assertEqual(evaluation["criteria"]["kind"], "ron")
        self.assertGreater(evaluation["criteria"]["min_points"], 0)
        self.assertEqual(len(evaluation["schools"]), len(SCHOOL_DEFS))

    def test_genbutsu_safety_is_recognized(self):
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
        self.assertTrue(any("гэнбуцу" in note for note in notes))

    def test_chi_without_speed_gain_is_not_best(self):
        path = next((ROOT / "games").glob("*81919cc3*.mjlog"), None)
        if path is None:
            self.skipTest("Tenhou log fixtures are not included in the repository")
        game = GameLog.load(path)
        analyzer = ReplayAnalyzer()
        state = analyzer.branch_state(game, 1, 17, [])
        chi = next(option for option in state["options"] if option["kind"] == "chi")
        evaluation = chi["payload"]["evaluation"]
        self.assertEqual(evaluation["best_schools"], [])
        self.assertNotIn("тойтой", evaluation["notes"])
        branched = analyzer.branch_state(game, 1, 17, [chi["id"]])
        discards = [option["tile"] for option in branched["options"] if option["kind"] == "discard"]
        self.assertNotIn("7p", discards)  # kuikae: the called tile cannot be discarded

    def test_flush_school_prefers_off_suit_numbers(self):
        analyzer = ReplayAnalyzer()
        analyzer.timeline(self.game, 5)
        state = analyzer.branch_state(self.game, 5, 0, [])
        best = {
            option["tile"]
            for option in state["options"]
            if option["payload"].get("evaluation", {}).get("schools", {})
            .get("v1_yaku", {}).get("verdict") == "best"
        }
        self.assertEqual(best, {"2s", "7s"})

    def test_closed_kan_is_evaluated_and_unlocks_riichi(self):
        path = next((ROOT / "games").glob("*439a922d*.mjlog"), None)
        if path is None:
            self.skipTest("Tenhou log fixtures are not included in the repository")
        game = GameLog.load(path)
        analyzer = ReplayAnalyzer()
        analyzer.timeline(game, 0)
        state = analyzer.branch_state(game, 0, 47, [])
        kan = next(option for option in state["options"] if option["kind"] == "ankan")
        evaluation = kan["payload"]["evaluation"]
        self.assertEqual(evaluation["criteria"]["kind"], "ankan")
        self.assertTrue(evaluation["schools"])
        self.assertTrue(any("после кана" in note for note in evaluation["notes"]))
        after = analyzer.branch_state(game, 0, 48, [])
        riichi_tiles = {option["tile"] for option in after["options"] if option["kind"] == "riichi"}
        self.assertEqual(riichi_tiles, {"6p", "9p"})


if __name__ == "__main__":
    unittest.main()
