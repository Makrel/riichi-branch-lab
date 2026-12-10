"""Archive-wide calibration backtest over local Tenhou logs.

Runs the same per-decision evaluation as the compliance report, but also
collects realized outcomes for the calibrated components:

* danger level of an actual discard vs. whether it was ronned;
* predicted wait win rate vs. whether the actor eventually won the hand;
* form_good bucket vs. the same win label;
* per-school best/allowed agreement across all games.

It is a calibration audit, not a counterfactual EV estimator: only the actual
discard is labelled. Threshold-only comparison against the pre-calibration
values is available as ``compare=True``.
"""
from __future__ import annotations

import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from pyriichi.rules import GamePhase

from .calls import evaluate_call_options
from .compliance import (
    _count_evaluation,
    _empty_counts,
    _frame_call_evaluations,
    _merge_counts,
)
from .engine import turn_options
from .houou_tables import SAFETY_LEVEL_NAMES
from .mjlog import GameLog
from .replay import build_timeline
from .schools import SCHOOL_DEFS, evaluate_options

LEGACY_THRESHOLDS: dict[str, float] = {
    "common.fold_cost": 1600,
    "common.riichi_value_nodealer": 5000,
    "common.riichi_value_dealer": 9000,
    "common.dora_danger_mult": 2.0,
}

WAIT_BUCKETS = (
    ("< 40 %", 0.0, 0.40),
    ("40–50 %", 0.40, 0.50),
    ("50–60 %", 0.50, 0.60),
    ("≥ 60 %", 0.60, 1.01),
)


def _wait_bucket(winrate: float) -> str:
    for label, low, high in WAIT_BUCKETS:
        if low <= winrate < high:
            return label
    return WAIT_BUCKETS[-1][0]


def _empty_calibration() -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    danger = {
        str(level): {"samples": 0, "deals": 0, "predicted": 0.0}
        for level in range(1, 7)
    }
    wait = {label: {"samples": 0, "wins": 0, "predicted": 0.0} for label, _, _ in WAIT_BUCKETS}
    form = {key: {"samples": 0, "wins": 0, "predicted": 0.0} for key in ("good", "bad")}
    return danger, wait, form


def _merge_calibration(
    target: tuple[dict[str, dict[str, float]], dict[str, dict[str, float]], dict[str, dict[str, float]]],
    source: tuple[dict[str, dict[str, float]], dict[str, dict[str, float]], dict[str, dict[str, float]]],
) -> None:
    for tgt, src in zip(target, source):
        for key, current in tgt.items():
            record = src.get(key, {})
            for field in current:
                current[field] += record.get(field, 0)


def _round_backtest(args: tuple[str, int, dict[str, float], bool]) -> tuple[dict, tuple, tuple]:
    path, round_index, thresholds, collect = args
    game = GameLog.load(path)
    timeline = build_timeline(game, round_index)
    counts = _empty_counts()
    danger, wait, form = _empty_calibration()

    winners: set[int] = set()
    for frame in timeline.frames:
        if not frame.realized:
            continue
        realized = next((option for option in frame.options if option.id == frame.realized), None)
        if realized is not None and realized.kind in {"tsumo", "ron"}:
            winners.add(realized.actor)

    for position, frame in enumerate(timeline.frames):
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
            forced = engine._hands[engine._current_player].is_riichi
            evaluate_options(engine, options, thresholds)
            actual = next((option for option in options if option.id == frame.realized), None)
            evaluation = actual.payload.get("evaluation") if actual else None
            if not evaluation or not evaluation.get("criteria"):
                continue
            if not forced:
                _count_evaluation(counts, engine._current_player, evaluation)
            if not collect:
                continue
            criteria = evaluation["criteria"]
            tile = actual.tile
            level = int(criteria.get("safety_level") or 0)
            deal_in = 0
            if position + 1 < len(timeline.frames):
                following = timeline.frames[position + 1]
                if following.kind == "call" and following.realized:
                    call = next(
                        (option for option in following.options if option.id == following.realized),
                        None,
                    )
                    if call is not None and call.kind == "ron" and tile and call.tile == tile:
                        deal_in = 1
            if level > 0:
                record = danger[str(level)]
                record["samples"] += 1
                record["deals"] += deal_in
                record["predicted"] += float(criteria.get("danger") or 0.0)

            if int(criteria.get("shanten", 99)) == 0:
                winrate = float(criteria.get("wait_winrate") or 0.0)
                if winrate > 0:
                    won = 1 if engine._current_player in winners else 0
                    record = wait[_wait_bucket(winrate)]
                    record["samples"] += 1
                    record["wins"] += won
                    record["predicted"] += winrate
                    form_record = form["good" if criteria.get("form_good") else "bad"]
                    form_record["samples"] += 1
                    form_record["wins"] += won
                    form_record["predicted"] += winrate
            continue

        if frame.kind == "call":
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
                            (
                                item
                                for item in calls.values()
                                if item.get("criteria", {}).get("kind") == kind
                            ),
                            None,
                        )
                else:
                    evaluation = pass_by_actor.get(player)
                if evaluation:
                    _count_evaluation(counts, player, evaluation)
    return counts, danger, wait, form


def _school_rows(counts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    decisions = sum(entry["decisions"] for entry in counts.values())
    rows = []
    for school in SCHOOL_DEFS:
        matches = sum(entry["matches"].get(school["id"], 0) for entry in counts.values())
        accepted = sum(entry["accepted"].get(school["id"], 0) for entry in counts.values())
        rows.append(
            {
                "id": school["id"],
                "name": school["name"],
                "short": school["short"],
                "glyph": school["glyph"],
                "color": school["color"],
                "matches": matches,
                "accepted": accepted,
                "percent": round(100.0 * matches / decisions, 1) if decisions else 0.0,
                "accepted_percent": round(100.0 * accepted / decisions, 1) if decisions else 0.0,
            }
        )
    rows.sort(key=lambda item: (-item["percent"], -item["matches"], item["name"]))
    return rows


def _calibration_payload(
    danger: dict[str, dict[str, float]],
    wait: dict[str, dict[str, float]],
    form: dict[str, dict[str, float]],
) -> dict[str, Any]:
    danger_rows = []
    for level in range(1, 7):
        record = danger[str(level)]
        samples = int(record["samples"])
        danger_rows.append(
            {
                "level": level,
                "name": SAFETY_LEVEL_NAMES.get(level, ""),
                "samples": samples,
                "deals": int(record["deals"]),
                "rate": round(100.0 * record["deals"] / samples, 2) if samples else 0.0,
                "predicted": round(record["predicted"] / samples, 2) if samples else 0.0,
            }
        )
    wait_rows = []
    for label, _, _ in WAIT_BUCKETS:
        record = wait[label]
        samples = int(record["samples"])
        wait_rows.append(
            {
                "bucket": label,
                "samples": samples,
                "wins": int(record["wins"]),
                "rate": round(100.0 * record["wins"] / samples, 2) if samples else 0.0,
                "predicted": round(100.0 * record["predicted"] / samples, 2) if samples else 0.0,
            }
        )
    form_rows = []
    for key, label in (("good", "хорошая"), ("bad", "слабая")):
        record = form[key]
        samples = int(record["samples"])
        form_rows.append(
            {
                "bucket": label,
                "samples": samples,
                "wins": int(record["wins"]),
                "rate": round(100.0 * record["wins"] / samples, 2) if samples else 0.0,
                "predicted": round(100.0 * record["predicted"] / samples, 2) if samples else 0.0,
            }
        )
    return {"danger": danger_rows, "wait": wait_rows, "form": form_rows}


def _run_jobs(paths: list[Path], thresholds: dict[str, float], workers: int, collect: bool) -> tuple[dict, tuple, int]:
    game_rounds: list[tuple[str, int]] = []
    for path in paths:
        game = GameLog.load(path)
        for round_index in range(len(game.rounds)):
            game_rounds.append((str(path), round_index))
    jobs = [(path, index, thresholds, collect) for path, index in game_rounds]
    counts = _empty_counts()
    calibration = _empty_calibration()
    if not jobs:
        return counts, calibration, 0
    if workers <= 1:
        for job in jobs:
            result_counts, danger, wait, form = _round_backtest(job)
            _merge_counts(counts, result_counts)
            _merge_calibration(calibration, (danger, wait, form))
        return counts, calibration, len(jobs)
    try:
        with ProcessPoolExecutor(max_workers=max(1, min(workers, len(jobs)))) as executor:
            for result_counts, danger, wait, form in executor.map(_round_backtest, jobs):
                _merge_counts(counts, result_counts)
                _merge_calibration(calibration, (danger, wait, form))
    except Exception:
        for job in jobs:
            result_counts, danger, wait, form = _round_backtest(job)
            _merge_counts(counts, result_counts)
            _merge_calibration(calibration, (danger, wait, form))
    return counts, calibration, len(jobs)


def compute_backtest(
    paths: list[str | Path],
    thresholds: dict[str, Any],
    *,
    compare: bool = False,
    workers: int = 4,
) -> dict[str, Any]:
    started = time.perf_counter()
    resolved_paths = [Path(path) for path in paths]
    counts, calibration, rounds = _run_jobs(resolved_paths, thresholds, workers, True)
    payload = {
        "games": len(resolved_paths),
        "rounds": rounds,
        "decisions": sum(entry["decisions"] for entry in counts.values()),
        "files": [path.name for path in resolved_paths],
        "schools": _school_rows(counts),
        "legacy_schools": {},
        **_calibration_payload(*calibration),
    }
    if compare:
        legacy = dict(thresholds)
        legacy.update(LEGACY_THRESHOLDS)
        legacy_counts, _, _ = _run_jobs(resolved_paths, legacy, workers, False)
        payload["legacy_schools"] = {
            row["id"]: {
                "percent": row["percent"],
                "accepted_percent": row["accepted_percent"],
            }
            for row in _school_rows(legacy_counts)
        }
    payload["elapsed"] = round(time.perf_counter() - started, 2)
    return payload