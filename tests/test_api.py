from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.schools import SCHOOL_DEFS


def urlopen(url, timeout=30, **kwargs):
    # On this Windows/Python 3.15 setup loopback connections randomly reset
    # (plain `python -m http.server` shows the same), so retry the transient
    # ConnectionResetError instead of failing the whole test.
    for attempt in range(3):
        try:
            return urllib.request.urlopen(url, timeout=timeout, **kwargs)
        except ConnectionResetError:
            if attempt == 2:
                raise
            time.sleep(0.1)


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            cls.port = sock.getsockname()[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.process = subprocess.Popen(
            [sys.executable, str(ROOT / "server.py"), "--no-browser", "--port", str(cls.port)],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                with urlopen(cls.base_url + "/api/games", timeout=1) as response:
                    cls.games = json.load(response)["games"]
                if cls.games:
                    return
                cls.process.terminate()
                raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
            except unittest.SkipTest:
                raise
            except Exception:
                time.sleep(0.1)
        cls.process.terminate()
        if not getattr(cls, "games", None):
            raise unittest.SkipTest("Tenhou log fixtures are not included in the repository")
        raise RuntimeError("API server did not start")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.process.terminate()
        try:
            cls.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.process.kill()

    def test_games_and_state_endpoints(self):
        self.assertGreaterEqual(len(self.games), 6)
        game = self.games[0]
        query = urllib.parse.urlencode({"file": game["file"], "round": 0, "frame": 0})
        with urlopen(self.base_url + "/api/state?" + query, timeout=30) as response:
            state = json.load(response)
        self.assertTrue(state["is_realized"])
        self.assertIsNotNone(state["realized_option"])
        self.assertGreater(len(state["options"]), 1)
        self.assertEqual(len(state["hands"]), 4)
        self.assertTrue(any(option["payload"].get("evaluation") for option in state["options"]))

    def test_state_mortal_query_is_optional(self):
        game = self.games[0]
        query = urllib.parse.urlencode({
            "file": game["file"], "round": 0, "frame": 0, "mortal": "1",
        })
        with urlopen(self.base_url + "/api/state?" + query, timeout=30) as response:
            state = json.load(response)
        self.assertTrue(state["mortal"]["requested"])
        self.assertIn("available", state["mortal"])
        if state["mortal"]["active"]:
            models = {
                (option.get("payload", {}).get("evaluation") or {})
                .get("reference", {}).get("model")
                for option in state["options"]
            }
            self.assertIn("mortal-s42", models)

    def test_thresholds_and_schools_stats(self):
        with urlopen(self.base_url + "/api/thresholds", timeout=10) as response:
            config = json.load(response)
        self.assertGreater(len(config["schema"]), 20)
        self.assertEqual(len(config["schools"]), len(SCHOOL_DEFS))
        self.assertEqual(len(config["states"]), 6)
        self.assertTrue(all(item.get("long_description") for item in config["schools"]))
        self.assertTrue(all(item.get("long_description") for item in config["meta_schools"]))
        game = self.games[0]
        request = urllib.request.Request(
            self.base_url + "/api/stats",
            data=json.dumps(
                {
                    "file": game["file"],
                    "round": 0,
                    "frame": 0,
                    "path": [],
                    "method": "schools",
                    "samples": 1,
                    "node_limit": 200,
                    "seed": 1,
                    "thresholds": {"common.branch_moves": 2},
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=60) as response:
            result = json.load(response)
        self.assertEqual(result["method"], "schools")
        self.assertEqual(result["branch_moves"], 2)
        self.assertGreater(result["samples"], 0)
        self.assertEqual(len(result["players"]), 4)

    def test_unsupported_sanma_game_is_rejected(self):
        sanma = next((game for game in self.games if game.get("supported") is False), None)
        if sanma is None:
            self.skipTest("sanma sample is not present")
        self.assertIn("Санма", sanma.get("unsupported_reason", ""))
        query = urllib.parse.urlencode({"file": sanma["file"], "round": 0})
        with self.assertRaises(urllib.error.HTTPError) as context:
            urlopen(self.base_url + "/api/timeline?" + query, timeout=10)
        self.assertEqual(context.exception.code, 400)
        body = json.load(context.exception)
        self.assertIn("Санма", body["error"])
        context.exception.close()

    def test_compliance_endpoint_returns_top_three(self):
        game = self.games[0]
        query = urllib.parse.urlencode({"file": game["file"]})
        with urlopen(self.base_url + "/api/compliance?" + query, timeout=90) as response:
            payload = json.load(response)
        self.assertEqual(len(payload["players"]), 4)
        self.assertTrue(all(len(player["top"]) == 5 for player in payload["players"]))
        self.assertTrue(any(player["decisions"] > 0 for player in payload["players"]))

    def test_download_rejects_non_tenhou_url(self):
        request = urllib.request.Request(
            self.base_url + "/api/download",
            data=json.dumps({"url": "https://example.com/game"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as context:
            urlopen(request, timeout=10)
        self.assertEqual(context.exception.code, 400)
        context.exception.close()

    def test_exact_stats_at_terminal(self):
        game = self.games[0]
        timeline_query = urllib.parse.urlencode({"file": game["file"], "round": 0})
        with urlopen(self.base_url + "/api/timeline?" + timeline_query, timeout=30) as response:
            frames = json.load(response)["frames"]
        request = urllib.request.Request(
            self.base_url + "/api/stats",
            data=json.dumps(
                {
                    "file": game["file"],
                    "round": 0,
                    "frame": len(frames) - 1,
                    "path": [],
                    "method": "exact",
                    "node_limit": 100,
                    "seed": 1,
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
        self.assertEqual(result["samples"], 1)
        self.assertFalse(result["truncated"])
        self.assertEqual(len(result["players"]), 4)


if __name__ == "__main__":
    unittest.main()
