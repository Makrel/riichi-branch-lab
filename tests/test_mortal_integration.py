from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.calls import evaluate_call_options
from riichi_lab.engine import call_options, turn_options
from riichi_lab.mjlog import GameLog
from riichi_lab.mortal_review import (
    MortalReview,
    ReferenceDecision,
    ReferenceScore,
    load_mortal_review,
    load_mortal_review_for_game,
)
from riichi_lab.profile import compute_style_profile
from riichi_lab.replay import ReplayAnalyzer, build_timeline
from riichi_lab.schools import evaluate_options, resolve_thresholds


class MortalLoaderTests(unittest.TestCase):
    def test_load_review_and_lookup(self):
        payload = {
            "schema_version": 1,
            "model": "mortal-test",
            "game_id": "g1",
            "exact_threshold": 0.25,
            "decisions": [{
                "round": 0,
                "event_index": 4,
                "actor": 2,
                "chosen": "turn:2:discard:5m",
                "options": {
                    "turn:2:discard:5m": {"q": 1.5, "policy": 0.7},
                    "turn:2:discard:7p": {"q": 0.5},
                },
            }],
        }
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "g1.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            review = load_mortal_review(path)
            self.assertEqual(review.model, "mortal-test")
            self.assertEqual(review.exact_threshold, 0.25)
            decision = review.decision(0, 4, 2)
            self.assertIsNotNone(decision)
            self.assertEqual(decision.best()[0], "turn:2:discard:5m")
            self.assertEqual(decision.rank("turn:2:discard:7p"), 2)
            self.assertIsNone(review.reference_payload(0, 4, 2, "missing"))
            self.assertEqual(load_mortal_review_for_game("g1", temp).game_id, "g1")

    def test_missing_directory_or_game_is_none(self):
        self.assertIsNone(load_mortal_review_for_game("g1", None))
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(load_mortal_review_for_game("g1", temp))


class MortalEvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = next((ROOT / "games").glob("*7285bef8*.mjlog"), None)
        if path is None:
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        cls.game = GameLog.load(path)
        cls.timeline = build_timeline(cls.game, 0)

    def _turn_fixture(self):
        for frame in self.timeline.frames:
            if frame.kind != "turn" or not frame.realized:
                continue
            options = turn_options(frame.engine)
            if not any(option.kind in {"discard", "riichi"} for option in options):
                continue
            preview = evaluate_options(frame.engine, options, None)
            evaluated = [
                option for option in options
                if (option.payload.get("evaluation") or {}).get("criteria")
            ]
            if evaluated:
                return frame, options, evaluated
        self.skipTest("no suitable turn frame in fixture")

    def _review(self, evaluated, q_offset: float = 0.0) -> MortalReview:
        actor = evaluated[0].payload["evaluation"]["actor"]
        options = {
            option.id: ReferenceScore(q=10.0 - index + q_offset, policy=1.0 / len(evaluated))
            for index, option in enumerate(evaluated)
        }
        decision = ReferenceDecision(
            round=0,
            event_index=self.frame.event_index,
            actor=actor,
            options=options,
            chosen=evaluated[0].id,
        )
        return MortalReview(
            model="mortal-test",
            game_id=self.game.game_id,
            decisions={(0, self.frame.event_index, actor): decision},
            exact_threshold=0.25,
        )

    def test_complete_sidecar_becomes_reference(self):
        self.frame, _, evaluated = self._turn_fixture()
        review = self._review(evaluated)
        options = turn_options(self.frame.engine)
        evaluate_options(
            self.frame.engine, options, None,
            mortal_review=review,
            round_index=0,
            event_index=self.frame.event_index,
            reference_source="mortal",
        )
        actual = next(option for option in options if option.id == evaluated[0].id)
        evaluation = actual.payload["evaluation"]
        self.assertEqual(evaluation["reference"]["model"], "mortal-test")
        self.assertEqual(evaluation["reference"]["source"], "mortal-sidecar")
        self.assertEqual(evaluation["reference"]["exact_threshold"], 0.25)
        self.assertIn("mortal", evaluation)

    def test_incomplete_sidecar_keeps_proxy_with_marker(self):
        self.frame, _, evaluated = self._turn_fixture()
        actor = evaluated[0].payload["evaluation"]["actor"]
        partial = MortalReview(
            model="mortal-test",
            game_id=self.game.game_id,
            decisions={
                (0, self.frame.event_index, actor): ReferenceDecision(
                    round=0,
                    event_index=self.frame.event_index,
                    actor=actor,
                    options={evaluated[0].id: ReferenceScore(q=1.0)},
                )
            },
        )
        options = turn_options(self.frame.engine)
        evaluate_options(
            self.frame.engine, options, None,
            mortal_review=partial,
            round_index=0,
            event_index=self.frame.event_index,
            reference_source="mortal",
        )
        actual = next(option for option in options if option.id == evaluated[0].id)
        evaluation = actual.payload["evaluation"]
        self.assertEqual(evaluation["reference"]["model"], "akochan-ev-proxy")
        self.assertIn("mortal_fallback", evaluation["reference"])
        self.assertIn("mortal", evaluation)

    def test_profile_accepts_mortal_sidecar_directory(self):
        self.frame, _, evaluated = self._turn_fixture()
        actor = evaluated[0].payload["evaluation"]["actor"]
        payload = {
            "schema_version": 1,
            "model": "mortal-test",
            "game_id": self.game.game_id,
            "exact_threshold": 0.25,
            "decisions": [{
                "round": 0,
                "event_index": self.frame.event_index,
                "actor": actor,
                "options": {
                    option.id: {"q": 10.0 - index, "policy": 1.0 / len(evaluated)}
                    for index, option in enumerate(evaluated)
                },
            }],
        }
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / f"{self.game.game_id}.json").write_text(
                json.dumps(payload), encoding="utf-8"
            )
            profile = compute_style_profile(
                [self.game.path], resolve_thresholds(None), workers=1,
                mortal_dir=temp, reference_source="mortal",
            )
        self.assertTrue(profile["players"])
        self.assertTrue(any(player["quality"]["samples"] > 0 for player in profile["players"]))

    def test_branch_state_uses_sidecar_only_for_factual_frame(self):
        frame, _, evaluated = self._turn_fixture()
        self.frame = frame
        review = self._review(evaluated)
        analyzer = ReplayAnalyzer(cache_size=1)
        factual = analyzer.branch_state(
            self.game, 0, frame.index, [],
            mortal_review=review, reference_source="auto",
        )
        factual_models = {
            (option.get("payload", {}).get("evaluation") or {})
            .get("reference", {}).get("model")
            for option in factual["options"]
        }
        self.assertIn("mortal-test", factual_models)
        alternate = next(option.id for option in evaluated if option.id != frame.realized)
        branched = analyzer.branch_state(
            self.game, 0, frame.index, [alternate],
            mortal_review=review, reference_source="auto",
        )
        branched_models = {
            (option.get("payload", {}).get("evaluation") or {})
            .get("reference", {}).get("model")
            for option in branched["options"]
        }
        self.assertNotIn("mortal-test", branched_models)
        self.assertEqual(branched_models, {"akochan-ev-proxy"})

    def test_call_sidecar_becomes_reference(self):
        frame = None
        options = None
        actor = None
        alternatives = None
        for round_index in range(len(self.game.rounds)):
            timeline = build_timeline(self.game, round_index)
            for candidate in timeline.frames:
                if candidate.kind != "call" or not candidate.realized:
                    continue
                candidate_options = call_options(candidate.engine)
                pass_option = next(
                    (option for option in candidate_options if option.kind == "pass"), None
                )
                if pass_option is None:
                    continue
                for candidate_actor in sorted(candidate.engine.waiting_for_actions):
                    choices = [pass_option]
                    for option in candidate_options:
                        if option.kind in {"ron", "pon", "chi", "kan"} and candidate_actor in (
                            option.actors or ([option.actor] if option.actor is not None else [])
                        ):
                            choices.append(option)
                    if len(choices) > 1:
                        frame = candidate
                        options = candidate_options
                        actor = candidate_actor
                        alternatives = choices
                        break
                if frame is not None:
                    break
            if frame is not None:
                break
        if frame is None:
            self.skipTest("no call-window fixture")

        decision = ReferenceDecision(
            round=frame.engine._lab_round_index if hasattr(frame.engine, "_lab_round_index") else 0,
            event_index=frame.event_index,
            actor=actor,
            options={option.id: ReferenceScore(q=10.0 - index)
                     for index, option in enumerate(alternatives)},
        )
        round_index = decision.round
        review = MortalReview(
            model="mortal-test",
            game_id=self.game.game_id,
            decisions={(round_index, frame.event_index, actor): decision},
        )
        evaluate_call_options(
            frame.engine, options, None,
            mortal_review=review,
            round_index=round_index,
            event_index=frame.event_index,
            reference_source="mortal",
        )
        references = []
        for option in options:
            payloads = list(option.payload.get("evaluations") or [])
            if option.payload.get("evaluation"):
                payloads.append(option.payload["evaluation"])
            for payload in payloads:
                if payload.get("actor") == actor and payload.get("reference"):
                    references.append(payload["reference"])
        self.assertTrue(references)
        self.assertTrue(all(ref["model"] == "mortal-test" for ref in references))


if __name__ == "__main__":
    unittest.main()