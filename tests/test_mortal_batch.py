from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mortal_batch import BatchEngine


class FakeEngine:
    name = "fake"
    is_oracle = False
    version = 4
    enable_quick_eval = False
    enable_rule_based_agari_guard = True

    def __init__(self, delay: float = 0.01) -> None:
        self.delay = delay
        self.sizes: list[int] = []

    def react_batch(self, obs, masks, invisible_obs=None):
        size = len(obs)
        self.sizes.append(size)
        time.sleep(self.delay)
        return (
            [0] * size,
            [[0.0] * 46 for _ in range(size)],
            [list(mask) for mask in masks],
            [True] * size,
        )


class BatchEngineTests(unittest.TestCase):
    def test_concurrent_calls_are_batched(self):
        fake = FakeEngine()
        engine = BatchEngine(fake, max_batch=8, max_wait_ms=50)
        barrier = threading.Barrier(8)
        results = []
        errors = []

        def worker():
            try:
                barrier.wait(timeout=5)
                results.append(engine.react_batch([[1.0]], [[True] * 46]))
            except BaseException as exc:  # pragma: no cover - diagnostic
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        engine.close()

        self.assertFalse(errors)
        self.assertEqual(len(results), 8)
        self.assertEqual(engine.observations, 8)
        self.assertGreaterEqual(engine.max_seen, 2)
        self.assertEqual(sum(fake.sizes), 8)
        for result in results:
            actions, q_values, masks, greedy = result
            self.assertEqual(len(actions), 1)
            self.assertEqual(len(q_values), 1)
            self.assertEqual(len(masks), 1)
            self.assertEqual(len(greedy), 1)

    def test_slices_follow_request_sizes(self):
        fake = FakeEngine(delay=0.0)
        engine = BatchEngine(fake, max_batch=8, max_wait_ms=30)
        barrier = threading.Barrier(2)
        results = {}

        def worker(name, count):
            barrier.wait(timeout=5)
            results[name] = engine.react_batch(
                [[float(i)] for i in range(count)],
                [[True] * 46 for _ in range(count)],
            )

        first = threading.Thread(target=worker, args=("a", 2))
        second = threading.Thread(target=worker, args=("b", 3))
        first.start()
        second.start()
        first.join(timeout=10)
        second.join(timeout=10)
        engine.close()
        self.assertEqual(len(results["a"][0]), 2)
        self.assertEqual(len(results["b"][0]), 3)
        self.assertEqual(engine.observations, 5)

    def test_properties_delegate_and_close(self):
        fake = FakeEngine(delay=0.0)
        engine = BatchEngine(fake, max_batch=2, max_wait_ms=1)
        self.assertEqual(engine.name, "fake")
        self.assertFalse(engine.is_oracle)
        engine.close()
        with self.assertRaises(RuntimeError):
            engine.react_batch([[0.0]], [[True] * 46])


if __name__ == "__main__":
    unittest.main()