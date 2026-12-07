from __future__ import annotations

import atexit
import os
import pickle
import random
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from typing import Any

from pyriichi.rules import GamePhase, RuleEngine

from .engine import apply_action, clone_engine, randomize_unseen_wall, result_payload, turn_options


@dataclass
class Outcome:
    result: dict[str, Any]
    steps: int


def _is_terminal(engine: RuleEngine) -> bool:
    return engine._phase in {GamePhase.WINNING, GamePhase.RYUUKYOKU, GamePhase.ENDED}


def _playout(engine: RuleEngine, rng: random.Random, max_steps: int = 600) -> Outcome:
    steps = 0
    while not _is_terminal(engine) and steps < max_steps:
        options = turn_options(engine)
        if not options:
            break
        apply_action(engine, rng.choice(options))
        steps += 1
    result = result_payload(engine)
    if result is None:
        result = {
            "phase": engine._phase.value,
            "scores": engine.game_state.scores,
            "deltas": [
                score - start
                for score, start in zip(engine.game_state.scores, engine._lab_round_initial_scores)
            ],
            "ranks": [],
            "winners": [],
            "win_details": [],
            "ryuukyoku": "step_limit",
        }
    return Outcome(result=result, steps=steps)


def _monte_carlo_sample(engine_data: bytes, sample_seed: int, max_steps: int) -> Outcome:
    # This blob is produced locally from the trusted game engine, never from request data.
    engine = pickle.loads(engine_data)
    rng = random.Random(sample_seed)
    randomize_unseen_wall(engine, rng)
    return _playout(engine, rng, max_steps=max_steps)


def monte_carlo(
    base: RuleEngine,
    samples: int,
    seed: int,
    max_steps: int = 600,
) -> tuple[list[Outcome], dict[str, Any]]:
    started = time.perf_counter()
    engine_data = pickle.dumps(base)
    workers = min(4, os.cpu_count() or 1, samples)
    if workers > 1 and samples >= 20:
        with ProcessPoolExecutor(max_workers=workers) as executor:
            futures = [
                executor.submit(_monte_carlo_sample, engine_data, seed + index * 1000003, max_steps)
                for index in range(samples)
            ]
            outcomes = [future.result() for future in futures]
    else:
        rng = random.Random(seed)
        outcomes = []
        for _ in range(samples):
            engine = clone_engine(base)
            randomize_unseen_wall(engine, rng)
            outcomes.append(_playout(engine, rng, max_steps=max_steps))
    elapsed = time.perf_counter() - started
    return outcomes, {"elapsed": elapsed, "truncated": False, "completed": samples, "workers": workers}


CALL_KINDS = {"pass", "ron", "pon", "chi", "kan"}


def _select_school_branches(engine: RuleEngine, thresholds: dict[str, float], cap: int) -> list[Any]:
    options = turn_options(engine)
    if not options:
        return []
    kinds = {option.kind for option in options}
    if kinds & CALL_KINDS or options[0].kind == "draw":
        if options[0].kind == "draw":
            return options
        from .calls import evaluate_call_options

        try:
            evaluate_call_options(engine, options, thresholds)
        except Exception:
            pass
        votes: dict[str, float] = {}
        for option in options:
            evaluations = option.payload.get("evaluations") or [option.payload.get("evaluation")]
            votes[option.id] = sum(
                len(item.get("best_schools") or [])
                for item in evaluations
                if item and item.get("criteria")
            )
        pass_options = [option for option in options if option.kind == "pass"]
        ron_options = sorted(
            [option for option in options if option.kind == "ron"],
            key=lambda option: votes.get(option.id, 0),
            reverse=True,
        )
        calls = sorted(
            [option for option in options if option.kind in {"pon", "chi", "kan"}],
            key=lambda option: votes.get(option.id, 0),
            reverse=True,
        )
        selected = pass_options[:1] + ron_options[:2]
        for option in calls:
            if len(selected) >= max(1, cap):
                break
            if votes.get(option.id, 0) > 0:
                selected.append(option)
        if not selected:
            selected = options[:1]
        return selected[:max(1, cap)]

    from .schools import evaluate_options

    analysis = evaluate_options(engine, options, thresholds)
    if not analysis or analysis.get("actor") is None:
        return options[:1]
    scores: dict[str, float] = {}
    for option in options:
        evaluation = option.payload.get("evaluation") or {}
        votes = len(evaluation.get("best_schools") or [])
        states = len(evaluation.get("state_best") or [])
        criteria = evaluation.get("criteria") or {}
        speed = 0.0
        if criteria:
            speed = -criteria.get("shanten", 0) * 100.0 + criteria.get("ukeire", 0)
        scores[option.id] = votes * 1000.0 + states * 100.0 + speed
    ranked = sorted(options, key=lambda option: scores.get(option.id, -1e9), reverse=True)
    selected = ranked[:max(1, cap)]
    if not any(scores.get(option.id, 0) > 0 for option in selected):
        selected = ranked[:1]
    return selected


def _school_dfs(
    engine: RuleEngine,
    th: dict[str, float],
    node_limit: int,
    max_steps: int,
    cap: int,
) -> tuple[list[Outcome], int, bool]:
    outcomes: list[Outcome] = []
    nodes = 0
    truncated = False
    stack: list[tuple[RuleEngine, int]] = [(engine, 0)]
    while stack:
        if nodes >= node_limit:
            truncated = True
            break
        current, steps = stack.pop()
        nodes += 1
        if _is_terminal(current) or steps >= max_steps:
            outcomes.append(_playout(current, random.Random(0), max_steps=0))
            continue
        if not current.waiting_for_actions and current._phase == GamePhase.PLAYING:
            outcomes.append(_playout(current, random.Random(0), max_steps=0))
            continue
        try:
            selected = _select_school_branches(current, th, cap)
        except Exception:
            selected = turn_options(current)[:1]
        if not selected:
            outcomes.append(_playout(current, random.Random(0), max_steps=0))
            continue
        for option in reversed(selected):
            child = clone_engine(current)
            try:
                apply_action(child, option)
            except Exception:
                continue
            stack.append((child, steps + 1))
    return outcomes, nodes, truncated


def _school_task(
    payload: bytes,
    th: dict[str, float],
    node_limit: int,
    max_steps: int,
    cap: int,
) -> tuple[list[Outcome], int, bool]:
    # The blob is produced locally from the trusted game engine, never from request data.
    return _school_dfs(pickle.loads(payload), th, node_limit, max_steps, cap)


_executor: ProcessPoolExecutor | None = None
_executor_lock = threading.Lock()


def _stats_executor() -> ProcessPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ProcessPoolExecutor(max_workers=min(16, os.cpu_count() or 1))
            atexit.register(_executor.shutdown, wait=False, cancel_futures=True)
        return _executor


def _reset_executor() -> None:
    global _executor
    with _executor_lock:
        if _executor is not None:
            try:
                _executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            _executor = None


def _root_tasks(engines: list[RuleEngine], th: dict[str, float], cap: int) -> list[RuleEngine]:
    """Split the search at the root's school-preferred options.

    Splitting deeper than the root destroys the depth-first stack sharing that
    makes short node limits productive, so the root is the honest cut point.
    """
    tasks: list[RuleEngine] = []
    for engine in engines:
        if _is_terminal(engine) or not engine.waiting_for_actions:
            tasks.append(engine)
            continue
        try:
            selected = _select_school_branches(engine, th, cap)
        except Exception:
            selected = turn_options(engine)[:1]
        if not selected:
            tasks.append(engine)
            continue
        for option in selected:
            child = clone_engine(engine)
            try:
                apply_action(child, option)
            except Exception:
                continue
            tasks.append(child)
    return tasks or engines


def _run_school_tasks(
    tasks: list[RuleEngine],
    th: dict[str, float],
    node_limit: int,
    max_steps: int,
    cap: int,
) -> tuple[list[Outcome], int, bool] | None:
    budget = max(1, node_limit // max(1, len(tasks)))
    jobs = [(pickle.dumps(task), th, budget, max_steps, cap) for task in tasks]
    try:
        executor = _stats_executor()
        futures = [executor.submit(_school_task, *job) for job in jobs]
        results = [future.result() for future in futures]
    except Exception:
        _reset_executor()
        return None
    outcomes: list[Outcome] = []
    nodes = 1
    truncated = False
    for result_outcomes, result_nodes, result_truncated in results:
        outcomes.extend(result_outcomes)
        nodes += result_nodes
        truncated = truncated or result_truncated
    return outcomes, nodes, truncated


def school_guided_enumeration(
    base: RuleEngine,
    thresholds: dict[str, Any] | None = None,
    node_limit: int = 400,
    samples: int = 1,
    seed: int = 42,
    max_steps: int = 600,
) -> tuple[list[Outcome], dict[str, Any]]:
    """Branch only over moves that at least one school / state considers best.

    The unseen wall is fixed (the reconstructed order from the log) when
    ``samples == 1``; larger sample counts re-deal the wall, but the decision
    tree is always pruned to school-preferred moves. The root branches run in
    parallel worker processes; each worker keeps a depth-first search, so the
    outcome profile stays close to the sequential one.
    """
    from .schools import resolve_thresholds

    th = resolve_thresholds(thresholds)
    started = time.perf_counter()
    sample_count = max(1, samples)
    cap = int(th["common.branch_moves"])
    workers = min(16, os.cpu_count() or 1)
    outcomes: list[Outcome] = []
    nodes = 0
    truncated = False

    samples_engines: list[RuleEngine] = []
    for sample in range(sample_count):
        engine = clone_engine(base)
        if samples > 1:
            randomize_unseen_wall(engine, random.Random(seed + sample * 1000003))
        samples_engines.append(engine)

    parallel = False
    used_workers = 1
    if workers >= 2 and (sample_count >= 2 or node_limit >= 240):
        tasks = _root_tasks(samples_engines, th, cap)
        # Below ~64 nodes per branch a depth-first line cannot even reach the
        # first terminal; the sequential search is more informative there.
        if len(tasks) >= 2 and node_limit // len(tasks) >= 64:
            result = _run_school_tasks(tasks, th, node_limit, max_steps, cap)
            if result is not None:
                outcomes, nodes, truncated = result
                parallel = True
                used_workers = min(workers, max(1, len(tasks)))
    if not parallel:
        outcomes = []
        nodes = 0
        truncated = False
        for engine in samples_engines:
            budget = max(1, node_limit // sample_count)
            result_outcomes, result_nodes, result_truncated = _school_dfs(
                engine, th, budget, max_steps, cap
            )
            outcomes.extend(result_outcomes)
            nodes += result_nodes
            truncated = truncated or result_truncated

    elapsed = time.perf_counter() - started
    return outcomes, {
        "elapsed": elapsed,
        "truncated": truncated,
        "completed": len(outcomes),
        "nodes": nodes,
        "node_limit": node_limit,
        "branch_moves": cap,
        "samples": sample_count,
        "workers": used_workers,
    }


def _exact_dfs(
    engine: RuleEngine,
    node_limit: int,
    max_steps: int,
) -> tuple[list[Outcome], int, bool]:
    outcomes: list[Outcome] = []
    nodes = 0
    truncated = False
    stack: list[tuple[RuleEngine, int]] = [(engine, 0)]
    while stack:
        current, steps = stack.pop()
        if nodes >= node_limit:
            truncated = True
            break
        nodes += 1
        if _is_terminal(current) or steps >= max_steps:
            outcomes.append(_playout(current, random.Random(0), max_steps=0))
            continue
        options = turn_options(current)
        if not options:
            outcomes.append(_playout(current, random.Random(0), max_steps=0))
            continue
        for option in reversed(options):
            child = clone_engine(current)
            try:
                apply_action(child, option)
            except Exception:
                continue
            stack.append((child, steps + 1))
    return outcomes, nodes, truncated


def _exact_task(payload: bytes, node_limit: int, max_steps: int) -> tuple[list[Outcome], int, bool]:
    # The blob is produced locally from the trusted game engine, never from request data.
    return _exact_dfs(pickle.loads(payload), node_limit, max_steps)


def exact_enumeration(
    base: RuleEngine,
    node_limit: int,
    max_steps: int = 600,
) -> tuple[list[Outcome], dict[str, Any]]:
    started = time.perf_counter()
    outcomes: list[Outcome] = []
    nodes = 0
    truncated = False
    workers = min(16, os.cpu_count() or 1)
    parallel = False
    used_workers = 1
    probe = clone_engine(base)
    # Exact mode is cheap at the default limits, and splitting at the root
    # loses the depth-first stack sharing (fewer terminal outcomes). Only run
    # it in parallel for genuinely large trees.
    if workers >= 2 and node_limit >= 2000 and not _is_terminal(probe):
        options = turn_options(probe)
        tasks: list[RuleEngine] = []
        for option in options:
            child = clone_engine(probe)
            try:
                apply_action(child, option)
            except Exception:
                continue
            tasks.append(child)
        if len(tasks) >= 2 and node_limit // len(tasks) >= 64:
            budget = max(1, node_limit // len(tasks))
            jobs = [(pickle.dumps(task), budget, max_steps) for task in tasks]
            try:
                executor = _stats_executor()
                futures = [executor.submit(_exact_task, *job) for job in jobs]
                results = [future.result() for future in futures]
                nodes = 1
                for result_outcomes, result_nodes, result_truncated in results:
                    outcomes.extend(result_outcomes)
                    nodes += result_nodes
                    truncated = truncated or result_truncated
                parallel = True
                used_workers = min(workers, len(tasks))
            except Exception:
                _reset_executor()
                outcomes = []
                nodes = 0
                truncated = False
    if not parallel:
        outcomes, nodes, truncated = _exact_dfs(clone_engine(base), node_limit, max_steps)

    elapsed = time.perf_counter() - started
    return outcomes, {
        "elapsed": elapsed,
        "truncated": truncated,
        "completed": len(outcomes),
        "nodes": nodes,
        "node_limit": node_limit,
        "workers": used_workers,
    }


def summarize(outcomes: list[Outcome], names: list[str], method: str, seed: int, info: dict[str, Any]) -> dict[str, Any]:
    count = len(outcomes)
    players = []
    for player, name in enumerate(names):
        wins = 0
        deal_ins = 0
        draws = 0
        delta_sum = 0.0
        score_sum = 0.0
        placements = [0, 0, 0, 0]
        for outcome in outcomes:
            result = outcome.result
            winners = result.get("winners", [])
            if player in winners:
                wins += 1
            elif result.get("ryuukyoku"):
                draws += 1
            else:
                deal_ins += 1
            deltas = result.get("deltas", [0, 0, 0, 0])
            scores = result.get("scores", [0, 0, 0, 0])
            delta_sum += deltas[player] if player < len(deltas) else 0
            score_sum += scores[player] if player < len(scores) else 0
            result_ranks = result.get("ranks", [])
            if player < len(result_ranks) and 1 <= result_ranks[player] <= 4:
                placements[result_ranks[player] - 1] += 1
        players.append(
            {
                "player": player,
                "name": name,
                "win_probability": wins / count if count else 0,
                "deal_in_probability": deal_ins / count if count else 0,
                "draw_probability": draws / count if count else 0,
                "average_delta": delta_sum / count if count else 0,
                "average_score": score_sum / count if count else 0,
                "placements": [value / count if count else 0 for value in placements],
            }
        )
    terminal_counts = {
        "win": sum(1 for outcome in outcomes if outcome.result.get("winners")),
        "draw": sum(1 for outcome in outcomes if outcome.result.get("ryuukyoku")),
    }
    return {
        "method": method,
        "seed": seed,
        "samples": count,
        "elapsed": info.get("elapsed", 0),
        "truncated": info.get("truncated", False),
        "nodes": info.get("nodes"),
        "node_limit": info.get("node_limit"),
        "branch_moves": info.get("branch_moves"),
        "wall_samples": info.get("samples"),
        "workers": info.get("workers"),
        "metric": (
            "average score change in the current round; decisions pruned to school-preferred moves"
            if method == "schools"
            else "average score change in the current round"
        ),
        "players": players,
        "terminal_counts": terminal_counts,
    }
