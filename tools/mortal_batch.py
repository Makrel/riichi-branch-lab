#!/usr/bin/env python3
"""Batch evaluator for Mortal S42.

The stock ``Session``/``Bot`` calls ``engine.react_batch`` with one observation
at a time, so CUDA is slower than CPU for a single game. This harness keeps the
real game events, runs several games/seats concurrently, and coalesces their
model calls into one ``react_batch``. It does not choose actions: the actual
MJAI event stream is fed to every bot, so Q is recorded at real decisions.

Run it with the S42 Python 3.12 environment:

    datasets/mortal-s42-src/.venv/Scripts/python.exe tools/mortal_batch.py \
      --runtime datasets/mortal-s42-src --device cuda --games 10 --batch-size 64

The runtime and weights are local and Git-excluded. The script is a throughput
and Q-capture harness; mapping Q actions to project ActionSpec ids is a
separate step.
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any


class _Request:
    __slots__ = ("obs", "masks", "invisible", "done", "result", "error")

    def __init__(self, obs: list[Any], masks: list[Any], invisible: list[Any] | None) -> None:
        self.obs = obs
        self.masks = masks
        self.invisible = invisible
        self.done = threading.Event()
        self.result: tuple[list[Any], list[Any], list[Any], list[Any]] | None = None
        self.error: BaseException | None = None


class BatchEngine:
    """Thread-safe facade that batches concurrent ``react_batch`` calls.

    Only the worker thread calls the wrapped engine. Each caller gets its own
    slice of actions/Q/masks/is_greedy back.
    """

    def __init__(self, engine: Any, *, max_batch: int = 64, max_wait_ms: int = 5) -> None:
        self.engine = engine
        self.max_batch = max(1, max_batch)
        self.max_wait_ms = max(0, max_wait_ms)
        self.calls = 0
        self.observations = 0
        self.max_seen = 0
        self._queue: queue.Queue[_Request | None] = queue.Queue()
        self._closed = False
        self._worker = threading.Thread(target=self._worker_loop, name="mortal-batch", daemon=True)
        self._worker.start()

    def __getattr__(self, name: str) -> Any:
        # MortalBatchAgent reads name/is_oracle/version/enable_* from the engine.
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self.engine, name)

    def react_batch(self, obs: list[Any], masks: list[Any], invisible_obs: list[Any] | None = None):
        if self._closed:
            raise RuntimeError("BatchEngine is closed")
        request = _Request(list(obs), list(masks), list(invisible_obs) if invisible_obs is not None else None)
        self._queue.put(request)
        request.done.wait()
        if request.error is not None:
            raise request.error
        if request.result is None:
            raise RuntimeError("Batch request finished without a result")
        return request.result

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._queue.put(None)
        self._worker.join(timeout=30)

    def _worker_loop(self) -> None:
        while True:
            first = self._queue.get()
            if first is None:
                return
            batch = [first]
            deadline = time.monotonic() + self.max_wait_ms / 1000.0
            while len(batch) < self.max_batch:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    item = self._queue.get(timeout=remaining)
                except queue.Empty:
                    break
                if item is None:
                    # Let the queued requests finish before shutting down.
                    self._run(batch)
                    return
                batch.append(item)
            self._run(batch)

    def _run(self, batch: list[_Request]) -> None:
        sizes = [len(item.obs) for item in batch]
        total = sum(sizes)
        self.calls += 1
        self.observations += total
        self.max_seen = max(self.max_seen, total)
        obs = [array for item in batch for array in item.obs]
        masks = [array for item in batch for array in item.masks]
        invisible = (
            [array for item in batch for array in item.invisible]
            if batch[0].invisible is not None
            else None
        )
        try:
            actions, q_values, returned_masks, greedy = self.engine.react_batch(obs, masks, invisible)
            offset = 0
            for item, size in zip(batch, sizes):
                item.result = (
                    list(actions[offset:offset + size]),
                    list(q_values[offset:offset + size]),
                    list(returned_masks[offset:offset + size]),
                    list(greedy[offset:offset + size]),
                )
                offset += size
        except BaseException as exc:
            for item in batch:
                item.error = exc
        finally:
            for item in batch:
                item.done.set()


def _load_events(path: Path) -> list[dict[str, Any]]:
    from mjlog2mjai.parse import load_mjlog, parse_mjlog_to_mjai
    text = parse_mjlog_to_mjai(load_mjlog(str(path)))
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _run_game(game_path: Path, engine: BatchEngine,
              max_events: int | None) -> tuple[int, int]:
    from libriichi.mjai import Bot
    events = _load_events(game_path)
    if max_events:
        events = events[:max_events]
    bots = [Bot(engine, seat) for seat in range(4)]
    decisions = 0
    q_records = 0
    for event_index, event in enumerate(events):
        line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
        for seat, bot in enumerate(bots):
            reaction = bot.react(line)
            if reaction is None:
                continue
            decisions += 1
            parsed = json.loads(reaction)
            meta = parsed.get("meta") or {}
            if meta.get("q_values"):
                q_records += 1
            # The harness does not apply the model action. The next actual
            # event is fed below, keeping the replay identical to the log.
    return decisions, q_records


def _game_paths(args: argparse.Namespace) -> list[Path]:
    if args.game:
        roots = [Path(item) for item in args.game]
    else:
        roots = sorted(Path(args.game_dir).glob("*.mjlog"))
    seen: set[str] = set()
    paths: list[Path] = []
    for path in roots:
        try:
            key = path.resolve().as_posix()
        except OSError:
            key = str(path)
        if key not in seen and path.is_file():
            seen.add(key)
            paths.append(path)
    return paths


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", default="datasets/mortal-s42-src")
    parser.add_argument("--game-dir", default="release/games")
    parser.add_argument("--game", action="append", help="explicit mjlog path; repeatable")
    parser.add_argument("--games", type=int, default=0, help="limit number of games")
    parser.add_argument("--repeat", type=int, default=1,
                        help="repeat the selected games (benchmark only; Q is identical per repeat)")
    parser.add_argument("--max-events", type=int, default=0)
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--workers", type=int, default=0, help="games processed in parallel")
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--max-wait-ms", type=int, default=5)
    parser.add_argument("--torch-threads", type=int, default=0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    runtime = Path(args.runtime).resolve()
    if not runtime.is_dir():
        print(f"error: runtime not found: {runtime}", file=sys.stderr)
        return 1
    sys.path.insert(0, str(runtime))
    sys.path.insert(0, str((Path("release/vendor")).resolve()))
    import torch
    if args.torch_threads:
        torch.set_num_threads(args.torch_threads)

    from inference import load_engine

    paths = _game_paths(args)
    if args.games:
        paths = paths[:args.games]
    if not paths:
        print("error: no games found", file=sys.stderr)
        return 1
    if args.repeat > 1:
        paths = paths * args.repeat

    started = time.perf_counter()
    base = load_engine(args.device)
    engine = BatchEngine(base, max_batch=args.batch_size, max_wait_ms=args.max_wait_ms)
    workers = args.workers or min(len(paths), 8)
    decisions = 0
    q_records = 0
    try:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
            futures = [
                executor.submit(_run_game, path, engine, args.max_events or None)
                for path in paths
            ]
            for future in futures:
                game_decisions, game_q = future.result()
                decisions += game_decisions
                q_records += game_q
    finally:
        engine.close()
    elapsed = time.perf_counter() - started
    summary = {
        "device": args.device,
        "games": len(paths),
        "workers": workers,
        "batch_size": args.batch_size,
        "max_wait_ms": args.max_wait_ms,
        "decisions": decisions,
        "q_records": q_records,
        "model_calls": engine.calls,
        "observations": engine.observations,
        "avg_batch": round(engine.observations / max(1, engine.calls), 2),
        "max_batch_seen": engine.max_seen,
        "elapsed_s": round(elapsed, 2),
        "games_s": round(len(paths) / elapsed, 3) if elapsed else 0.0,
        "decisions_s": round(decisions / elapsed, 1) if elapsed else 0.0,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())