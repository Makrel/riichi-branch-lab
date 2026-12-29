#!/usr/bin/env python3
"""Live S42 evaluation of the current turn's discard branches.

This worker is deliberately separate from the Python 3.15 web server: S42
runs in the S42 Python 3.12 environment. It evaluates up to 14 alternatives
for one current turn frame. For a no-call branch the project engine has
already drawn the next actor's tile, so we synthesize the short MJAI tail
``dahai`` + ``tsumo`` after the actual prefix and ask the next actor's Bot for
its Q vector. If the branch opens a call window, the Q vector for each waiting
actor is returned instead.

The output is a neutral JSON report keyed by project ActionSpec ids; it is not
a calibrated probability and does not invent a branch beyond the first next
decision.

Run with the S42 environment:

    datasets/mortal-s42-src/.venv/Scripts/python.exe tools/mortal_branch_worker.py \
      --runtime datasets/mortal-s42-src --game release/games/<id>.mjlog \
      --frame 0 --out /tmp/branches.json
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
sys.path.insert(0, str(ROOT / "release" / "vendor"))
sys.path.insert(0, str(ROOT))

from pyriichi.rules import GameAction  # noqa: E402
from riichi_lab.engine import call_options, turn_options  # noqa: E402
from riichi_lab.mjlog import GameLog, tile_key  # noqa: E402
from riichi_lab.replay import ReplayAnalyzer  # noqa: E402


def load_mjai(game: GameLog) -> list[dict[str, Any]]:
    from mjlog2mjai.parse import load_mjlog, parse_mjlog_to_mjai

    text = parse_mjlog_to_mjai(load_mjlog(str(game.path)))
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def raw_prefix(events: list[dict[str, Any]], game: GameLog,
               round_index: int, raw_index: int) -> list[dict[str, Any]]:
    """Return MJAI events through the raw event at ``raw_index``."""
    raw = game.rounds[round_index]
    if not 0 <= raw_index < len(raw):
        raise ValueError("raw event index out of range")
    tag = raw[raw_index]["tag"]
    if tag == "DRAW":
        wanted = "tsumo"
        ordinal = sum(1 for event in raw[: raw_index + 1] if event["tag"] == "DRAW") - 1
    elif tag == "DISCARD":
        wanted = "dahai"
        ordinal = sum(1 for event in raw[: raw_index + 1] if event["tag"] == "DISCARD") - 1
    elif tag == "CALL":
        call_types = {"chi", "pon", "daiminkan", "ankan", "kakan"}
        ordinal = sum(
            1 for event in raw[: raw_index + 1]
            if event["tag"] == "CALL"
        ) - 1
        wanted = None
        call_types = call_types
    else:
        raise ValueError(f"unsupported frame event: {tag}")
    round_starts = [
        index for index, event in enumerate(events)
        if event.get("type") == "start_kyoku"
    ]
    if round_index >= len(round_starts):
        raise ValueError("round start not found")
    start = round_starts[round_index]
    count = 0
    for index in range(start, len(events)):
        event = events[index]
        matches = event.get("type") == wanted if wanted else event.get("type") in {"chi", "pon", "daiminkan", "ankan", "kakan"}
        if matches:
            if count == ordinal:
                return events[: index + 1]
            count += 1
    raise ValueError("target MJAI event not found")


def action_tail(option: Any, engine: Any) -> list[dict[str, Any]]:
    """Synthetic MJAI events for one current-turn branch."""
    if option.kind not in {"discard", "riichi"}:
        raise ValueError(f"unsupported live branch: {option.kind}")
    drawn = getattr(engine, "_last_drawn_tile", None)
    tsumogiri = bool(
        drawn is not None
        and drawn[0] == option.actor
        and tile_key(drawn[1]) == option.tile
    )
    if option.kind == "riichi":
        return [
            {"type": "reach", "actor": option.actor},
            {"type": "dahai", "actor": option.actor, "pai": option.tile, "tsumogiri": tsumogiri},
        ]
    return [
        {"type": "dahai", "actor": option.actor, "pai": option.tile, "tsumogiri": tsumogiri},
    ]


def next_tail(engine: Any) -> tuple[list[dict[str, Any]], list[int]]:
    """Get the next draw event and actors that will receive a Q vector."""
    waiting = getattr(engine, "waiting_for_actions", {})
    call_actions = {GameAction.RON, GameAction.PON, GameAction.CHI, GameAction.PASS}
    if waiting and any(
        action in call_actions or action == GameAction.KAN
        for actions in waiting.values()
        for action in actions
    ):
        return [], sorted(waiting)
    drawn = getattr(engine, "_last_drawn_tile", None)
    if drawn is None:
        return [], []
    actor, tile = drawn
    return [{"type": "tsumo", "actor": actor, "pai": tile_key(tile)}], [actor]


def feed_bot(engine: Any, seat: int, events: list[dict[str, Any]]) -> dict[str, Any] | None:
    from libriichi.mjai import Bot

    bot = Bot(engine, seat)
    last = None
    for event in events:
        reaction = bot.react(json.dumps(event, ensure_ascii=False, separators=(",", ":")))
        if reaction is not None:
            last = json.loads(reaction)
    return last


def q_by_option(meta: dict[str, Any], options: list[Any],
                mapper: Any) -> dict[str, dict[str, float]]:
    from tools.mortal_export import q_vector

    values = q_vector(meta)
    if values is None:
        return {}
    result: dict[str, dict[str, float]] = {}
    for option in options:
        index = mapper(option)
        if index is None or values[index] is None:
            return {}
        result[option.id] = {"q": float(values[index])}
    return result


def evaluate_branch(args: tuple[Any, Any, list[dict[str, Any]], Any]) -> dict[str, Any]:
    analyzer, game, prefix, option = args
    branch_engine = analyzer.branch_engine(game, option.round_index, option.frame_index, [option.id])
    tail = action_tail(option, option.base_engine)
    next_events, actors = next_tail(branch_engine)
    events = prefix + tail + next_events
    seed = next(iter(branch_engine.waiting_for_actions), None)
    waiting_actions = getattr(branch_engine, "waiting_for_actions", {})
    call_actions = {GameAction.RON, GameAction.PON, GameAction.CHI, GameAction.PASS}
    call_window = bool(waiting_actions) and any(
        action in call_actions or action == GameAction.KAN
        for actions in waiting_actions.values()
        for action in actions
    )
    if call_window:
        next_options = call_options(branch_engine)
        mapper = __import__("tools.mortal_export", fromlist=["call_option_index"]).call_option_index
    else:
        next_options = turn_options(branch_engine)
        mapper = __import__("tools.mortal_export", fromlist=["turn_option_index"]).turn_option_index
    if not actors:
        return {"option": option.id, "kind": option.kind, "skipped": "no next actor"}
    reactions: dict[int, dict[str, Any]] = {}
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=len(actors)) as pool:
        futures = {
            pool.submit(feed_bot, option.engine, actor, events): actor
            for actor in actors
        }
        for future, actor in futures.items():
            try:
                reaction = future.result()
            except Exception as exc:  # noqa: BLE001
                return {"option": option.id, "kind": option.kind, "skipped": f"bot: {exc}"}
            if reaction is not None:
                reactions[actor] = reaction
    result_options: dict[str, Any] = {}
    for actor, reaction in reactions.items():
        q = q_by_option(reaction.get("meta") or {}, next_options, mapper)
        if q:
            result_options[str(actor)] = q
    if not result_options:
        return {"option": option.id, "kind": option.kind, "skipped": "no Q coverage"}
    return {
        "option": option.id,
        "kind": option.kind,
        "next_actors": actors,
        "call_window": call_window,
        "options": result_options,
    }


def run(game: GameLog, round_index: int, frame: int, engine: Any, analyzer: ReplayAnalyzer,
        workers: int, batch_size: int) -> dict[str, Any]:
    from tools.mortal_batch import BatchEngine

    timeline = analyzer.timeline(game, round_index)
    if frame < 0 or frame >= len(timeline.frames):
        raise ValueError("frame out of range")
    selected = timeline.frames[frame]
    if selected.kind != "turn":
        raise ValueError("live branch worker currently supports turn frames only")
    options = [
        option for option in turn_options(selected.engine)
        if option.kind in {"discard", "riichi"}
    ][:14]
    if not options:
        return {"game_id": game.game_id, "round": 0, "frame": frame, "branches": [], "skipped": "no discard options"}
    prefix = raw_prefix(load_mjai(game), game, round_index, selected.event_index)
    batch = BatchEngine(engine, max_batch=max(1, batch_size), max_wait_ms=5)
    wrapped = []
    for option in options:
        option.round_index = round_index
        option.frame_index = frame
        option.base_engine = selected.engine
        option.engine = batch
        wrapped.append(option)
    try:
        results = []
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(wrapped)))) as pool:
            futures = [
                pool.submit(evaluate_branch, (analyzer, game, prefix, option))
                for option in wrapped
            ]
            for future in futures:
                results.append(future.result())
    finally:
        batch.close()
    return {
        "schema_version": 1,
        "model": "mortal-s42-live-branches",
        "game_id": game.game_id,
        "round": round_index,
        "frame": frame,
        "actor": selected.engine._current_player,
        "branches": results,
        "prefix_events": len(prefix),
        "note": "Q of the next actor after each current discard; not a terminal branch EV.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", default="datasets/mortal-s42-src")
    parser.add_argument("--game", default="")
    parser.add_argument("--round", type=int, default=0)
    parser.add_argument("--frame", type=int, default=0)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--workers", type=int, default=14)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--out", default="")
    parser.add_argument("--serve", action="store_true",
                        help="serve JSON requests on stdin, one response per line")
    args = parser.parse_args()
    runtime = Path(args.runtime).resolve()
    sys.path.insert(0, str(runtime))
    from inference import load_engine

    engine = load_engine(args.device)
    analyzer = ReplayAnalyzer(cache_size=4)
    if args.serve:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
                game_path = Path(str(request["game"]))
                game = GameLog.load(game_path)
                result = run(
                    game,
                    int(request.get("round", 0)),
                    int(request.get("frame", 0)),
                    engine,
                    analyzer,
                    int(request.get("workers", args.workers)),
                    int(request.get("batch_size", args.batch_size)),
                )
            except Exception as exc:  # noqa: BLE001 - keep the worker alive
                result = {"error": f"{type(exc).__name__}: {exc}"}
            print(json.dumps(result, ensure_ascii=False, separators=(",", ":")), flush=True)
        return 0

    game = GameLog.load(Path(args.game))
    result = run(game, args.round, args.frame, engine, analyzer, args.workers, args.batch_size)
    text = json.dumps(result, ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())