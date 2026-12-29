"""Neutral sidecar format for external reference reviews (Mortal).

The project's main runtime is Python 3.15 and has no Mortal/ONNX stack. To keep
Mortal optional and reproducible, an external reviewer (for example a Docker
run of ``mjai-reviewer`` or a separate ONNX service) writes a JSON sidecar with
per-decision Q/policy values. This module validates that sidecar and exposes
regret/rank helpers. It does not run a model.

Schema (version 1)::

    {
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
            "turn:1:riichi:5m": {"q": 0.38}
          }
        }
      ]
    }

Option keys are the project's ``ActionSpec.id`` values. A future exporter must
evaluate the same decision with the project engine and map Mortal actions to
those ids. Q values are comparable only inside one decision; they are not
calibrated probabilities.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .mortal_verdicts import PROFILE_EXACT_THRESHOLD, payload as verdict_payload

SCHEMA_VERSION = 1


class MortalReviewError(ValueError):
    """Invalid or unsupported Mortal review sidecar."""


@dataclass(frozen=True)
class ReferenceScore:
    q: float
    policy: float | None = None


@dataclass(frozen=True)
class ReferenceDecision:
    round: int
    event_index: int
    actor: int
    options: dict[str, ReferenceScore]
    chosen: str | None = None

    def best(self) -> tuple[str, ReferenceScore]:
        if not self.options:
            raise MortalReviewError("Decision has no options")
        return max(self.options.items(), key=lambda item: (item[1].q, item[0]))

    def ordered(self) -> list[str]:
        return [option_id for option_id, _ in sorted(
            self.options.items(), key=lambda item: (-item[1].q, item[0])
        )]

    def regret(self, option_id: str) -> float | None:
        score = self.options.get(option_id)
        if score is None:
            return None
        best_id, best_score = self.best()
        return max(0.0, best_score.q - score.q)

    def rank(self, option_id: str) -> int | None:
        if option_id not in self.options:
            return None
        return self.ordered().index(option_id) + 1


@dataclass(frozen=True)
class MortalReview:
    model: str
    game_id: str
    decisions: dict[tuple[int, int, int], ReferenceDecision]
    exact_threshold: float | None = None

    def decision(self, round_index: int, event_index: int, actor: int) -> ReferenceDecision | None:
        return self.decisions.get((round_index, event_index, actor))

    def reference_payload(self, round_index: int, event_index: int,
                          actor: int, option_id: str) -> dict[str, Any] | None:
        decision = self.decision(round_index, event_index, actor)
        if decision is None or option_id not in decision.options:
            return None
        score = decision.options[option_id]
        best_id, best = decision.best()
        regret = max(0.0, best.q - score.q)
        exact_threshold = (
            self.exact_threshold
            if self.exact_threshold is not None
            else PROFILE_EXACT_THRESHOLD
        )
        result = {
            "model": self.model,
            "ev": round(score.q, 4),
            "best_ev": round(best.q, 4),
            "regret": round(regret, 4),
            "rank": decision.rank(option_id),
            "options": len(decision.options),
            "best_option": best_id,
            "policy": score.policy,
            "source": "mortal-sidecar",
            "exact_threshold": exact_threshold,
        }
        result.update(verdict_payload(regret))
        return result


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MortalReviewError(f"{label} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise MortalReviewError(f"{label} must be finite")
    return number


def load_mortal_review(path: str | Path) -> MortalReview:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise MortalReviewError("Review root must be an object")
    if raw.get("schema_version") != SCHEMA_VERSION:
        raise MortalReviewError(f"Unsupported schema_version: {raw.get('schema_version')!r}")
    model = raw.get("model")
    game_id = raw.get("game_id")
    if not isinstance(model, str) or not model.strip():
        raise MortalReviewError("model must be a non-empty string")
    if not isinstance(game_id, str) or not game_id.strip():
        raise MortalReviewError("game_id must be a non-empty string")
    exact_threshold_raw = raw.get("exact_threshold")
    exact_threshold = None
    if exact_threshold_raw is not None:
        exact_threshold = _number(exact_threshold_raw, "exact_threshold")
        if exact_threshold < 0:
            raise MortalReviewError("exact_threshold must be non-negative")
    entries = raw.get("decisions")
    if not isinstance(entries, list) or not entries:
        raise MortalReviewError("decisions must be a non-empty list")

    decisions: dict[tuple[int, int, int], ReferenceDecision] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise MortalReviewError(f"decisions[{index}] must be an object")
        round_index = entry.get("round")
        event_index = entry.get("event_index")
        actor = entry.get("actor")
        for value, label in ((round_index, "round"), (event_index, "event_index"), (actor, "actor")):
            if isinstance(value, bool) or not isinstance(value, int):
                raise MortalReviewError(f"decisions[{index}].{label} must be an integer")
        if round_index < 0 or event_index < 0 or not 0 <= actor <= 3:
            raise MortalReviewError(f"decisions[{index}] has out-of-range coordinates")
        options_raw = entry.get("options")
        if not isinstance(options_raw, dict) or not options_raw:
            raise MortalReviewError(f"decisions[{index}].options must be a non-empty object")
        options: dict[str, ReferenceScore] = {}
        for option_id, score_raw in options_raw.items():
            if not isinstance(option_id, str) or not option_id:
                raise MortalReviewError(f"decisions[{index}] has an empty option id")
            if not isinstance(score_raw, dict):
                raise MortalReviewError(f"decisions[{index}].options[{option_id}] must be an object")
            q = _number(score_raw.get("q"), f"decisions[{index}].{option_id}.q")
            policy_raw = score_raw.get("policy")
            policy = None
            if policy_raw is not None:
                policy = _number(policy_raw, f"decisions[{index}].{option_id}.policy")
                if not 0.0 <= policy <= 1.0:
                    raise MortalReviewError(
                        f"decisions[{index}].{option_id}.policy must be in [0, 1]"
                    )
            options[option_id] = ReferenceScore(q=q, policy=policy)
        chosen = entry.get("chosen")
        if chosen is not None:
            if not isinstance(chosen, str):
                raise MortalReviewError(f"decisions[{index}].chosen must be a string")
            if chosen not in options:
                raise MortalReviewError(f"decisions[{index}].chosen is not in options")
        key = (round_index, event_index, actor)
        if key in decisions:
            raise MortalReviewError(f"Duplicate decision coordinates: {key}")
        decisions[key] = ReferenceDecision(
            round=round_index,
            event_index=event_index,
            actor=actor,
            options=options,
            chosen=chosen,
        )
    return MortalReview(
        model=model,
        game_id=game_id,
        decisions=decisions,
        exact_threshold=exact_threshold,
    )


def load_mortal_review_for_game(game_id: str, directory: str | Path | None) -> MortalReview | None:
    """Load ``<game_id>.json`` (or ``<game_id>.review.json``) if present.

    ``directory`` is optional: no directory means Mortal is not configured and
    the caller keeps the akochan proxy unchanged.
    """
    if not directory or not game_id:
        return None
    base = Path(directory)
    for name in (f"{game_id}.json", f"{game_id}.review.json"):
        path = base / name
        if path.is_file():
            return load_mortal_review(path)
    return None