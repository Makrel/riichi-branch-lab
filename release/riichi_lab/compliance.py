"""Whole-log school compliance: share of moves matching each school's best move."""
from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from pyriichi.rules import GamePhase

from .calls import evaluate_call_options
from .engine import turn_options
from .mjlog import GameLog
from .replay import build_timeline
from .schools import SCHOOL_DEFS, evaluate_options, resolve_thresholds


def thresholds_hash(thresholds: dict[str, float]) -> str:
    payload = json.dumps(thresholds, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(payload).hexdigest()[:12]


def _empty_counts() -> dict[str, dict[str, Any]]:
    return {
        str(player): {"decisions": 0, "matches": Counter(), "accepted": Counter()}
        for player in range(4)
    }


def _count_evaluation(counts: dict[str, Any], player: int, evaluation: dict[str, Any]) -> None:
    schools = evaluation.get("schools") or {}
    if not schools:
        return
    entry = counts[str(player)]
    entry["decisions"] += 1
    for school in SCHOOL_DEFS:
        verdict = schools.get(school["id"], {}).get("verdict")
        if verdict == "best":
            entry["matches"][school["id"]] += 1
            entry["accepted"][school["id"]] += 1
        elif verdict == "allowed":
            entry["accepted"][school["id"]] += 1


def _frame_call_evaluations(options: list[Any]) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, dict[str, Any]]]]:
    """Return per-actor pass and call evaluations for a call window."""
    pass_by_actor: dict[int, dict[str, Any]] = {}
    calls_by_actor: dict[int, dict[str, dict[str, Any]]] = {}
    for option in options:
        payload = option.payload or {}
        if option.kind == "pass":
            for evaluation in payload.get("evaluations", []):
                pass_by_actor[evaluation["actor"]] = evaluation
            continue
        evaluations = payload.get("evaluations")
        if evaluations:
            for evaluation in evaluations:
                calls_by_actor.setdefault(evaluation["actor"], {})[option.id] = evaluation
        else:
            evaluation = payload.get("evaluation")
            if evaluation and evaluation.get("actor") is not None:
                calls_by_actor.setdefault(evaluation["actor"], {})[option.id] = evaluation
    return pass_by_actor, calls_by_actor


def _compliance_round(args: tuple[str, int, dict[str, float]]) -> dict[str, dict[str, Any]]:
    path, round_index, thresholds = args
    game = GameLog.load(path)
    timeline = build_timeline(game, round_index)
    counts = _empty_counts()
    for frame in timeline.frames:
        engine = frame.engine
        if engine._phase != GamePhase.PLAYING:
            continue
        options = turn_options(engine)
        if not options or frame.realized is None:
            continue
        realized = next((option for option in options if option.id == frame.realized), None)
        if realized is None:
            continue
        if frame.kind == "turn":
            if not any(option.kind in {"discard", "riichi"} for option in options):
                continue
            # After riichi the discard is forced (tsumogiri), so these moves
            # are not evidence of the player's school preference.
            if engine._hands[engine._current_player].is_riichi:
                continue
            evaluate_options(engine, options, thresholds)
            actual = next((option for option in options if option.id == frame.realized), None)
            evaluation = actual.payload.get("evaluation") if actual else None
            if evaluation and evaluation.get("criteria"):
                _count_evaluation(counts, engine._current_player, evaluation)
        elif frame.kind == "call":
            evaluate_call_options(engine, options, thresholds)
            pass_by_actor, calls_by_actor = _frame_call_evaluations(options)
            responses = (realized.payload or {}).get("responses", {}) if realized else {}
            riichi_players = {
                player for player, hand in enumerate(engine._hands) if hand.is_riichi
            }
            for player in sorted(set(pass_by_actor) | set(calls_by_actor)):
                if player in riichi_players:
                    continue
                if str(player) in responses:
                    calls = calls_by_actor.get(player, {})
                    evaluation = calls.get(realized.id)
                    if evaluation is None:
                        kind = responses[str(player)].get("kind")
                        evaluation = next(
                            (item for item in calls.values() if item.get("criteria", {}).get("kind") == kind),
                            None,
                        )
                else:
                    evaluation = pass_by_actor.get(player)
                if evaluation:
                    _count_evaluation(counts, player, evaluation)
    return counts


def _merge_counts(target: dict[str, dict[str, Any]], source: dict[str, dict[str, Any]]) -> None:
    for player, entry in source.items():
        target[player]["decisions"] += entry["decisions"]
        target[player]["matches"].update(entry["matches"])
        target[player]["accepted"].update(entry["accepted"])


def _payload(game: GameLog, counts: dict[str, dict[str, Any]], thresholds: dict[str, float],
             elapsed: float, cached: bool = False) -> dict[str, Any]:
    players = []
    school_order = {school["id"]: index for index, school in enumerate(SCHOOL_DEFS)}
    for player, name in enumerate(game.names):
        entry = counts[str(player)]
        decisions = entry["decisions"]
        schools = []
        for school in SCHOOL_DEFS:
            matches = entry["matches"].get(school["id"], 0)
            accepted = entry["accepted"].get(school["id"], 0)
            schools.append(
                {
                    "id": school["id"],
                    "name": school["name"],
                    "short": school["short"],
                    "glyph": school["glyph"],
                    "color": school["color"],
                    "status": school.get("status"),
                    "matches": matches,
                    "accepted": accepted,
                    "percent": round(100.0 * matches / decisions, 1) if decisions else 0.0,
                    "accepted_percent": round(100.0 * accepted / decisions, 1) if decisions else 0.0,
                }
            )
        top = sorted(schools, key=lambda item: (-item["percent"], -item["matches"], school_order[item["id"]]))[:5]
        players.append({"player": player, "name": name, "decisions": decisions, "schools": schools, "top": top})
    return {
        "file": game.path.name,
        "game_id": game.game_id,
        "names": game.names,
        "players": players,
        "thresholds_hash": thresholds_hash(thresholds),
        "elapsed": elapsed,
        "cached": cached,
    }


def compute_compliance(path: str | Path, thresholds: dict[str, Any] | None = None,
                       workers: int = 4) -> dict[str, Any]:
    started = time.perf_counter()
    game = GameLog.load(path)
    th = resolve_thresholds(thresholds)
    counts = _empty_counts()
    rounds = len(game.rounds)
    jobs = [(str(game.path), index, th) for index in range(rounds)]
    try:
        with ProcessPoolExecutor(max_workers=max(1, min(workers, rounds))) as executor:
            for result in executor.map(_compliance_round, jobs):
                _merge_counts(counts, result)
    except Exception:
        counts = _empty_counts()
        for job in jobs:
            _merge_counts(counts, _compliance_round(job))
    elapsed = time.perf_counter() - started
    return _payload(game, counts, th, elapsed)


def cache_path(cache_dir: str | Path, game: GameLog, thash: str) -> Path:
    stem = "".join(char if char.isalnum() or char in "-_." else "_" for char in game.path.stem)
    mtime = game.path.stat().st_mtime_ns
    return Path(cache_dir) / f"{stem}.{mtime}.{thash}.json"