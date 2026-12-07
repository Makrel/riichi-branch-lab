from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from riichi_lab.engine import build_round_engine
from riichi_lab.mjlog import GameLog
from riichi_lab.replay import build_timeline


def synthetic_payload() -> dict:
    hands = [
        ["1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m", "1p", "2p", "3p", "4p", "5p"],
        ["1m", "1m", "1s", "2s", "3s", "4s", "5s", "6s", "7s", "8s", "9s", "1z", "2z"],
        ["2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m", "2p", "3p", "4p", "5p", "6p"],
        ["1p", "2p", "6p", "7p", "8p", "9p", "1s", "2s", "3s", "4s", "3z", "4z", "5z"],
    ]
    actions = [
        {
            "type": "new_round",
            "kyoku": 0,
            "dealer": 0,
            "honba": 0,
            "kyotaku": 0,
            "scores": [25000, 25000, 25000, 25000],
            "dora": ["3z"],
            "hands": hands,
        },
        {"type": "discard", "seat": 0, "tile": "1m", "tsumogiri": False, "riichi": False, "doras": []},
        {"type": "call", "seat": 1, "call_type": 1, "tiles": ["1m", "1m", "1m"]},
        {"type": "discard", "seat": 1, "tile": "9s", "tsumogiri": False, "riichi": False, "doras": []},
        {"type": "deal", "seat": 2, "tile": "7p", "doras": []},
        {"type": "discard", "seat": 2, "tile": "7p", "tsumogiri": True, "riichi": False, "doras": []},
        {"type": "deal", "seat": 3, "tile": "9p", "doras": []},
        {"type": "discard", "seat": 3, "tile": "9p", "tsumogiri": True, "riichi": False, "doras": []},
    ]
    kyoku = [[0, 0, 0], [25000] * 4, [], [], [], [], [], [], [], [], [], [], [], [], [], [], ["流局", [0, 0, 0, 0]]]
    return {
        "format": "branchlab/majsoul-actions",
        "version": 1,
        "head": {
            "uuid": "test-majsoul",
            "mode": 2,
            "names": ["A", "B", "C", "D"],
            "sc": [25000, 0, 25000, 0, 25000, 0, 25000, 0],
            "endTime": 0,
            "url": "https://game.maj-soul.com/1/?paipu=test-majsoul",
        },
        "actions": actions,
        "tenhou": {"log": [kyoku], "name": ["A", "B", "C", "D"], "rule": {"disp": "南喰赤", "aka": 1}},
    }


class MajsoulImportTests(unittest.TestCase):
    def load_game(self) -> GameLog:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as handle:
            json.dump(synthetic_payload(), handle, ensure_ascii=False)
            path = Path(handle.name)
        self.addCleanup(path.unlink, missing_ok=True)
        return GameLog.load(path)

    def test_payload_loads_and_builds_engine(self):
        game = self.load_game()
        self.assertTrue(game.supported)
        self.assertEqual(game.names, ["A", "B", "C", "D"])
        self.assertEqual(len(game.rounds), 1)
        tags = [event["tag"] for event in game.rounds[0]]
        self.assertEqual(tags[0], "INIT")
        self.assertIn("CALL", tags)
        self.assertEqual(tags[-1], "RYUUKYOKU")
        engine = build_round_engine(game, 0)
        self.assertEqual(engine._tile_set.remaining, 70)

    def test_payload_timeline(self):
        game = self.load_game()
        timeline = build_timeline(game, 0)
        self.assertGreater(len(timeline.frames), 0)


if __name__ == "__main__":
    unittest.main()