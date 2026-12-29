#!/usr/bin/env python3
"""Export a Mortal S42 sidecar for Tenhou mjlog decisions.

Run with the S42 Python 3.12 environment (it has libriichi, torch, pyriichi
and mahjong):

    datasets/mortal-s42-src/.venv/Scripts/python.exe tools/mortal_export.py \
      --runtime datasets/mortal-s42-src --game release/games/<id>.mjlog \
      --out-dir release/mortal-reviews

The exporter feeds the *actual* mjai events to four S42 bots, records the Q
vector at draw, call-window and post-call decisions, and maps:
  - discards to their tile indices;
  - riichi to action 37 (shared across tile choices, marked approximate);
  - kan/ankan to action 42 (type marked approximate);
  - pass/pon/chi/ron/kan call windows to actions 45/41/38-40/43/42.

It does not invent actions: the actual game events continue the replay.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

# S42 action order: 0..33 normal tiles, 34..36 red fives.
TILE_LABELS = [
    "1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m",
    "1p", "2p", "3p", "4p", "5p", "6p", "7p", "8p", "9p",
    "1s", "2s", "3s", "4s", "5s", "6s", "7s", "8s", "9s",
    "E", "S", "W", "N", "P", "F", "C",
    "5mr", "5pr", "5sr",
]
TILE_INDEX = {label: index for index, label in enumerate(TILE_LABELS)}


def q_vector(meta: dict[str, Any]) -> list[float | None] | None:
    """Expand S42's compact q_values/mask_bits into a full 46-slot vector."""
    values = meta.get("q_values")
    mask_bits = meta.get("mask_bits")
    if not isinstance(values, list) or not isinstance(mask_bits, int):
        return None
    full: list[float | None] = [None] * 46
    cursor = 0
    for index in range(46):
        if mask_bits & (1 << index):
            if cursor >= len(values):
                return None
            value = values[cursor]
            cursor += 1
            if not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                return None
            full[index] = float(value)
    if cursor != len(values):
        return None
    return full


def discard_index(tile: str | None) -> int | None:
    if not tile:
        return None
    return TILE_INDEX.get(tile)


def _base_tile(tile: str) -> str:
    return tile[:-1] if tile.endswith("r") else tile


BASE_INDEX = {_base_tile(label): index for index, label in enumerate(TILE_LABELS[:34])}
CALL_TYPES = {"chi", "pon", "daiminkan", "kakan", "ankan"}


def chi_index(option: Any, actor: int) -> int | None:
    responses = (option.payload or {}).get("responses") or {}
    response = responses.get(str(actor))
    if not isinstance(response, dict):
        return None
    sequence = response.get("sequence")
    if not isinstance(sequence, list) or len(sequence) != 2 or not option.tile:
        return None
    full = [str(option.tile)] + [str(tile) for tile in sequence]
    values = [BASE_INDEX.get(_base_tile(tile)) for tile in full]
    if any(value is None for value in values):
        return None
    called = BASE_INDEX.get(_base_tile(str(option.tile)))
    if called is None:
        return None
    ordered = sorted(values)
    try:
        position = ordered.index(called)
    except ValueError:
        return None
    return 38 + position


def call_option_index(option: Any) -> int | None:
    kind = option.kind
    if kind == "pass":
        return 45
    if kind == "ron":
        return 43
    if kind == "pon":
        return 41
    if kind == "kan":
        return 42
    if kind == "chi":
        actor = option.actor
        if actor is None:
            return None
        return chi_index(option, actor)
    return None


def turn_option_index(option: Any) -> int | None:
    if option.kind == "discard":
        return discard_index(option.tile)
    if option.kind == "riichi":
        return 37
    if option.kind in {"kan", "ankan"}:
        return 42
    return None


def _raw_indices(game: Any, round_index: int, tag: str) -> list[int]:
    return [
        index
        for index, event in enumerate(game.rounds[round_index])
        if event["tag"] == tag
    ]


def _mjai_rounds(events: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    rounds: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] | None = None
    for event in events:
        if event.get("type") == "start_kyoku":
            current = [event]
        elif current is not None:
            current.append(event)
            if event.get("type") == "end_kyoku":
                rounds.append(current)
                current = None
    return rounds


def collect_reactions(game: Any, events: list[dict[str, Any]], engine: Any) -> dict[tuple[int, int, int], dict[str, Any]]:
    """Run four S42 bots over the actual event stream.

    Returns ``{(round, raw_event_index, actor): meta}`` for draw, discard-call
    and post-call decisions.
    """
    from libriichi.mjai import Bot

    bots = [Bot(engine, seat) for seat in range(4)]
    result: dict[tuple[int, int, int], dict[str, Any]] = {}
    round_index = -1
    draw_cursor = discard_cursor = call_cursor = 0
    draw_indices: list[int] = []
    discard_indices: list[int] = []
    call_indices: list[int] = []
    for event in events:
        if event.get("type") == "start_kyoku":
            round_index += 1
            draw_cursor = discard_cursor = call_cursor = 0
            if round_index < len(game.rounds):
                draw_indices = _raw_indices(game, round_index, "DRAW")
                discard_indices = _raw_indices(game, round_index, "DISCARD")
                call_indices = _raw_indices(game, round_index, "CALL")
            else:
                draw_indices, discard_indices, call_indices = [], [], []
        event_type = event.get("type")
        raw_index: int | None = None
        if event_type == "tsumo":
            if draw_cursor < len(draw_indices):
                raw_index = draw_indices[draw_cursor]
            draw_cursor += 1
        elif event_type == "dahai":
            if discard_cursor < len(discard_indices):
                raw_index = discard_indices[discard_cursor]
            discard_cursor += 1
        elif event_type in CALL_TYPES:
            if call_cursor < len(call_indices):
                raw_index = call_indices[call_cursor]
            call_cursor += 1

        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        for seat, bot in enumerate(bots):
            reaction = bot.react(line)
            if reaction is None or raw_index is None:
                continue
            parsed = json.loads(reaction)
            meta = parsed.get("meta") or {}
            if q_vector(meta) is not None:
                result[(round_index, raw_index, seat)] = meta
    return result


def sidecar_for_game(game: Any, reactions: dict[tuple[int, int, int], dict[str, Any]],
                     runtime_path: Path) -> dict[str, Any]:
    from riichi_lab.engine import call_options, turn_options
    from riichi_lab.replay import build_timeline

    decisions: list[dict[str, Any]] = []
    skipped = {
        "not_decision": 0,
        "no_options": 0,
        "no_reaction": 0,
        "coverage": 0,
    }
    approximations: set[str] = set()
    for round_index in range(len(game.rounds)):
        timeline = build_timeline(game, round_index)
        raw_events = game.rounds[round_index]
        for frame in timeline.frames:
            if frame.realized is None:
                continue
            if frame.event_index >= len(raw_events):
                continue
            raw_tag = raw_events[frame.event_index]["tag"]

            if frame.kind == "call" and raw_tag == "DISCARD":
                options = call_options(frame.engine)
                pass_option = next((option for option in options if option.kind == "pass"), None)
                if pass_option is None:
                    skipped["no_options"] += 1
                    continue
                actors = sorted(frame.engine.waiting_for_actions)
                for actor in actors:
                    actor_options = [pass_option]
                    for option in options:
                        if option.kind in {"ron", "pon", "chi", "kan"} and actor in (
                            option.actors or ([option.actor] if option.actor is not None else [])
                        ):
                            actor_options.append(option)
                    if len(actor_options) <= 1:
                        continue
                    meta = reactions.get((round_index, frame.event_index, actor))
                    if meta is None:
                        skipped["no_reaction"] += 1
                        continue
                    full = q_vector(meta)
                    if full is None:
                        skipped["coverage"] += 1
                        continue
                    option_q: dict[str, dict[str, float]] = {}
                    complete = True
                    for option in actor_options:
                        index = call_option_index(option)
                        value = full[index] if index is not None else None
                        if value is None:
                            complete = False
                            break
                        option_q[option.id] = {"q": value}
                    if not complete or not option_q:
                        skipped["coverage"] += 1
                        continue
                    decision = {
                        "round": round_index,
                        "event_index": frame.event_index,
                        "actor": actor,
                        "options": option_q,
                    }
                    chosen = frame.realized if frame.realized in option_q else pass_option.id
                    if chosen in option_q:
                        decision["chosen"] = chosen
                    decisions.append(decision)
                continue

            if frame.kind == "turn" and raw_tag in {"DRAW", "CALL"}:
                options = turn_options(frame.engine)
                raw_options = [
                    option for option in options
                    if option.kind in {"discard", "riichi", "kan", "ankan"}
                ]
                if not raw_options:
                    skipped["no_options"] += 1
                    continue
                actor = raw_options[0].actor
                if actor is None:
                    skipped["no_options"] += 1
                    continue
                meta = reactions.get((round_index, frame.event_index, actor))
                if meta is None:
                    skipped["no_reaction"] += 1
                    continue
                full = q_vector(meta)
                if full is None:
                    skipped["coverage"] += 1
                    continue
                option_q: dict[str, dict[str, float]] = {}
                complete = True
                for option in raw_options:
                    index = turn_option_index(option)
                    value = full[index] if index is not None else None
                    if value is None:
                        complete = False
                        break
                    option_q[option.id] = {"q": value}
                    if option.kind == "riichi":
                        approximations.add("riichi_tile")
                    elif option.kind in {"kan", "ankan"}:
                        approximations.add("kan_type")
                if not complete or not option_q:
                    skipped["coverage"] += 1
                    continue
                decision = {
                    "round": round_index,
                    "event_index": frame.event_index,
                    "actor": actor,
                    "options": option_q,
                }
                if frame.realized in option_q:
                    decision["chosen"] = frame.realized
                decisions.append(decision)
                continue

            skipped["not_decision"] += 1
    return {
        "schema_version": 1,
        "model": "mortal-s42",
        "game_id": game.game_id,
        "decisions": decisions,
        "approximations": sorted(approximations),
        "exporter": {
            "runtime": str(runtime_path),
            "scope": "turn-discard-riichi-kan-call",
            "skipped": skipped,
        },
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", default="datasets/mortal-s42-src")
    parser.add_argument("--game", action="append", help="mjlog path; repeatable")
    parser.add_argument("--game-dir", default="", help="directory of *.mjlog files")
    parser.add_argument("--game-list", default="", help="text file with one mjlog path per line")
    parser.add_argument("--out-dir", default="release/mortal-reviews")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--workers", type=int, default=8,
                        help="concurrent games; Q calls are coalesced by BatchEngine")
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--limit", type=int, default=None,
                        help="process only the first N selected games")
    parser.add_argument("--skip-existing", action="store_true",
                        help="keep and skip an already written <game_id>.json sidecar")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    runtime = Path(args.runtime).resolve()
    sys.path.insert(0, str(runtime))
    sys.path.insert(0, str(Path("release/vendor").resolve()))
    sys.path.insert(0, str(Path("release").resolve()))
    from inference import load_engine
    from mjlog2mjai.parse import load_mjlog, parse_mjlog_to_mjai
    from riichi_lab.mjlog import GameLog

    engine = load_engine(args.device)
    from mortal_batch import BatchEngine
    engine = BatchEngine(engine, max_batch=max(1, args.batch_size), max_wait_ms=5)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    game_args = list(args.game or [])
    if args.game_dir:
        game_args.extend(str(path) for path in sorted(Path(args.game_dir).glob("*.mjlog")))
    if args.game_list:
        for line in Path(args.game_list).read_text(encoding="utf-8").splitlines():
            value = line.strip()
            if value and not value.startswith("#"):
                game_args.append(value)
    if args.limit is not None:
        game_args = game_args[:max(0, args.limit)]
    if not game_args:
        print("error: no games; use --game or --game-dir", file=sys.stderr)
        return 1

    def process(game_arg: str) -> tuple[str, Any]:
        path = Path(game_arg)
        try:
            game_id = path.stem
            destination = out_dir / f"{game_id}.json"
            if args.skip_existing and destination.is_file():
                return "skip", str(destination)
            game = GameLog.load(path)
            events = [
                json.loads(line)
                for line in parse_mjlog_to_mjai(load_mjlog(str(path))).splitlines()
                if line.strip()
            ]
            reactions = collect_reactions(game, events, engine)
            sidecar = sidecar_for_game(game, reactions, runtime)
            if not sidecar["decisions"]:
                return "empty", (game.game_id, sidecar["exporter"]["skipped"])
            destination = out_dir / f"{game.game_id}.json"
            destination.write_text(
                json.dumps(sidecar, ensure_ascii=False, indent=1) + "\n",
                encoding="utf-8",
            )
            return "ok", (game.game_id, len(sidecar["decisions"]), str(destination),
                          sidecar["exporter"]["skipped"])
        except Exception as exc:  # noqa: BLE001 - one bad game must not stop the batch
            return "error", (str(path), f"{type(exc).__name__}: {exc}"[:300])

    total = 0
    started = time.monotonic()
    workers = max(1, args.workers)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(process, game_arg) for game_arg in game_args]
            for future in as_completed(futures):
                status, payload = future.result()
                if status == "ok":
                    game_id, decisions, destination, skipped = payload
                    total += decisions
                    print(json.dumps({
                        "game": game_id,
                        "decisions": decisions,
                        "sidecar": destination,
                        "skipped": skipped,
                    }, ensure_ascii=False), flush=True)
                elif status == "empty":
                    game_id, skipped = payload
                    print(json.dumps({
                        "game": game_id,
                        "decisions": 0,
                        "skipped": skipped,
                    }, ensure_ascii=False), flush=True)
                elif status == "skip":
                    print(json.dumps({
                        "game": Path(payload).stem,
                        "skipped": "existing sidecar",
                    }, ensure_ascii=False), flush=True)
                else:
                    print(json.dumps({"game": payload[0], "error": payload[1]}, ensure_ascii=False), flush=True)
    finally:
        engine.close()
    print(json.dumps({
        "games": len(game_args),
        "decisions": total,
        "out_dir": str(out_dir),
        "workers": workers,
        "batch_calls": getattr(engine, "calls", None),
        "seconds": round(time.monotonic() - started, 1),
    }, ensure_ascii=False), flush=True)
    return 0 if total else 1


if __name__ == "__main__":
    raise SystemExit(main())