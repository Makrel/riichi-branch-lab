from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.mjs_gold_download import (
    ConfigError,
    build_command,
    classify_failure,
    load_state,
    load_todo,
    read_one_account,
    reset_daily,
    save_state,
)
from tools.mjs_gold_select import (
    SelectError,
    aggregate,
    load_records,
    select_players,
    write_outputs,
)


class MjsGoldDownloadTests(unittest.TestCase):
    def test_one_account_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "accounts.txt"
            path.write_text("# comment\nuser@example.com\n", encoding="utf-8")
            self.assertEqual(read_one_account(path), "user@example.com")
            path.write_text("a@example.com\nb@example.com\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                read_one_account(path)

    def test_todo_dedupe_and_validation(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "todo.txt"
            path.write_text(
                "0123456789abcdef0123456789abcdef\n"
                "0123456789abcdef0123456789abcdef\n"
                "# comment\n"
                "abcdef0123456789abcdef0123456789\n",
                encoding="utf-8",
            )
            self.assertEqual(load_todo(path), [
                "0123456789abcdef0123456789abcdef",
                "abcdef0123456789abcdef0123456789",
            ])
            path.write_text("not a uuid!\n", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_todo(path)

    def test_state_daily_reset(self):
        state = {"date": "2026-12-11", "downloaded_today": 10, "total_downloaded": 100}
        reset_daily(state, "2026-12-12")
        self.assertEqual(state["downloaded_today"], 0)
        self.assertEqual(state["total_downloaded"], 100)
        reset_daily(state, "2026-12-12")
        self.assertEqual(state["downloaded_today"], 0)

    def test_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "state.json"
            save_state(path, {"date": "2026-12-12", "downloaded_today": 3})
            self.assertEqual(load_state(path)["downloaded_today"], 3)

    def test_command_contains_safety_flags(self):
        cmd = build_command(
            scraper="tenhou-scraper.exe",
            accounts=Path("accounts.txt"),
            todo=Path("todo.txt"),
            completed=Path("completed.log"),
            output=Path("raw"),
            server="en",
            limit=10,
            delay_ms=2500,
        )
        self.assertEqual(cmd[:3], ["tenhou-scraper.exe", "majsoul", "raw-download"])
        self.assertIn("--delay-ms", cmd)
        self.assertEqual(cmd[cmd.index("--delay-ms") + 1], "2500")
        self.assertNotIn("--password", cmd)

    def test_failure_classification(self):
        self.assertEqual(classify_failure("HTTP 429: rate limit", 1), 2)
        self.assertEqual(classify_failure("CAPTCHA required", 1), 2)
        self.assertEqual(classify_failure("login failed", 1), 3)
        self.assertEqual(classify_failure("some error", 1), 4)
        self.assertEqual(classify_failure("ok", 0), 0)


class MjsGoldSelectTests(unittest.TestCase):
    def records(self):
        return [
            {
                "uuid": "u1", "modeId": 9, "startTime": 100,
                "players": [
                    {"accountId": 1, "nickname": "low", "level": 3, "score": 1000, "gradingScore": -20},
                    {"accountId": 2, "nickname": "mid", "level": 3, "score": 1500, "gradingScore": 0},
                    {"accountId": 3, "nickname": "high", "level": 4, "score": 2200, "gradingScore": 10},
                ],
            },
            {
                "uuid": "u2", "modeId": 9, "startTime": 200,
                "players": [
                    {"accountId": 1, "nickname": "low", "level": 3, "score": 990, "gradingScore": -30},
                    {"accountId": 2, "nickname": "mid", "level": 3, "score": 1490, "gradingScore": -1},
                    {"accountId": 4, "nickname": "other", "level": 3, "score": 1400, "gradingScore": -5},
                ],
            },
        ]

    def test_aggregate_filters_level(self):
        players = aggregate(self.records(), mode=9, levels={3})
        self.assertEqual(set(players), {1, 2, 4})
        self.assertEqual(players[1]["appearances"], 2)
        self.assertEqual(players[1]["score"], 990)
        self.assertEqual(players[1]["uuids"], {"u1", "u2"})

    def test_select_bottom_percentile_and_outputs(self):
        players = aggregate(self.records(), mode=9, levels={3})
        selected = select_players(
            players,
            min_appearances=1,
            bottom_pct=0.25,
            max_targets=10,
            max_avg_grading=0.0,
        )
        self.assertEqual([item["account_id"] for item in selected], [1])
        with tempfile.TemporaryDirectory() as temp:
            targets = Path(temp) / "targets.json"
            todo = Path(temp) / "todo.txt"
            count = write_outputs(selected, targets_path=targets, todo_path=todo)
            self.assertEqual(count, 2)
            self.assertEqual(set(todo.read_text(encoding="utf-8").split()), {"u1", "u2"})
            payload = json.loads(targets.read_text(encoding="utf-8"))
            self.assertEqual(payload["count"], 1)
            self.assertEqual(payload["players"][0]["account_id"], 1)

    def test_min_appearances_excludes(self):
        players = aggregate(self.records(), mode=9, levels={3})
        selected = select_players(
            players,
            min_appearances=2,
            bottom_pct=0.5,
            max_targets=10,
            max_avg_grading=None,
        )
        self.assertEqual([item["account_id"] for item in selected], [1])

    def test_load_records_jsonl(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "games.jsonl"
            path.write_text(
                "\n".join(json.dumps(item) for item in self.records()) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(len(load_records(path)), 2)
            path.write_text("{bad json}\n", encoding="utf-8")
            with self.assertRaises(SelectError):
                load_records(path)


if __name__ == "__main__":
    unittest.main()