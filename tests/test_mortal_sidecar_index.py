from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mortal_sidecar_index import read_sidecar


class MortalSidecarIndexTests(unittest.TestCase):
    def test_read_sidecar_rows(self):
        payload = {
            "schema_version": 1,
            "model": "mortal-s42",
            "game_id": "g1",
            "decisions": [{
                "round": 0,
                "event_index": 4,
                "actor": 2,
                "chosen": "turn:2:discard:5m",
                "options": {
                    "turn:2:discard:5m": {"q": 1.0},
                    "turn:2:discard:7p": {"q": 2.0},
                },
            }],
        }
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "g1.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            game, rows = read_sidecar(path)
        self.assertEqual(game["uuid"], "g1")
        self.assertEqual(game["decisions"], 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["regret"], 1.0)
        self.assertEqual(rows[0]["rank"], 2)
        self.assertEqual(rows[0]["verdict"], "allowed")
        self.assertEqual(rows[0]["options"], 2)


if __name__ == "__main__":
    unittest.main()