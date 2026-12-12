from __future__ import annotations

import csv
import gzip
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.tenhou_raw import (
    _tier_from_id,
    cmd_parse,
    cmd_queue_scc,
    index_date,
    parse_file_index,
    parse_scb_line,
    parse_scc_ids,
    pending_entries,
    read_queue,
    tier_from_rules,
)


class TenhouRawParsingTests(unittest.TestCase):
    def test_file_index(self):
        text = "list([{file:'scb2026120112.log.gz',size:12345},{file:'scc2026120112.html.gz',size:99}]);"
        entries = parse_file_index(text)
        self.assertEqual(entries, [
            {"file": "scb2026120112.log.gz", "size": 12345},
            {"file": "scc2026120112.html.gz", "size": 99},
        ])

    def test_index_date_and_tier(self):
        self.assertEqual(index_date("scb2026120112.log.gz"), ("20261201", "12"))
        self.assertEqual(index_date("2026/scb20260101.log.gz"), ("20260101", ""))
        self.assertIsNone(index_date("notes.txt"))
        self.assertEqual(tier_from_rules("四特南喰赤－"), "tokujou")
        self.assertEqual(tier_from_rules("四上南喰赤－"), "joukyu")
        self.assertEqual(tier_from_rules("四鳳南喰赤－"), "phoenix")
        self.assertEqual(tier_from_rules("四般南喰赤－"), "general")

    def test_scb_line(self):
        row = parse_scb_line("00:38 | 12 | 四特南喰赤－ | 山田(+12.3), 田中(-4.5)")
        self.assertIsNotNone(row)
        self.assertEqual(row["tier"], "tokujou")
        self.assertEqual(row["time"], "00:38")
        self.assertEqual(row["sequence"], "12")
        self.assertEqual(len(row["players"]), 2)
        self.assertEqual(row["players"][0]["name"], "山田")
        self.assertAlmostEqual(row["players"][0]["delta"], 12.3)
        self.assertIsNone(parse_scb_line("not an index line"))

    def test_tier_from_log_id(self):
        self.assertEqual(_tier_from_id("2026120200gm-0029-0000-abcdef12"), "tokujou")
        self.assertEqual(_tier_from_id("2026120200gm-0089-0000-abcdef12"), "joukyu")
        self.assertEqual(_tier_from_id("2026120200gm-00a9-0000-abcdef12"), "phoenix")
        self.assertEqual(_tier_from_id("2026120200gm-0009-0000-abcdef12"), "general")

    def test_pending_entries_skips_current_files(self):
        with tempfile.TemporaryDirectory() as temp:
            data_dir = Path(temp)
            raw = data_dir / "raw"
            raw.mkdir()
            (raw / "scb2026120112.log.gz").write_bytes(b"x" * 10)
            entries = [
                {"file": "scb2026120112.log.gz", "size": 10},
                {"file": "scb2026120113.log.gz", "size": 10},
                {"file": "scb2026120114.log.gz", "size": 11},
            ]
            (raw / "scb2026120114.log.gz").write_bytes(b"x" * 10)
            pending = pending_entries(data_dir, entries)
            self.assertEqual([item["file"] for item in pending], [
                "scb2026120113.log.gz",
                "scb2026120114.log.gz",
            ])


class TenhouRawQueueTests(unittest.TestCase):
    def test_parse_scc_ids(self):
        html = (
            '<a href="http://tenhou.net/0/?log=2026120200gm-00a9-0000-abcdef12">x</a>'
            '<a href="http://tenhou.net/0/?log=2026120200gm-00a9-0000-abcdef12">x</a>'
            '<a href="http://tenhou.net/0/?log=2026120201gm-0029-0000-12345678">y</a>'
        )
        self.assertEqual(parse_scc_ids(html), [
            "2026120200gm-00a9-0000-abcdef12",
            "2026120200gm-00a9-0000-abcdef12",
            "2026120201gm-0029-0000-12345678",
        ])

    def test_read_queue_ignores_comments_and_invalid(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "queue.txt"
            path.write_text(
                "# comment\n2026120200gm-00a9-0000-abcdef12\nbad\n"
                "2026120200gm-00a9-0000-abcdef12\n",
                encoding="utf-8",
            )
            self.assertEqual(read_queue(path), ["2026120200gm-00a9-0000-abcdef12"])

    def test_queue_scc_appends_unique_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            data_dir = Path(temp)
            raw = data_dir / "raw"
            raw.mkdir()
            with gzip.open(raw / "scc2026120200.html.gz", "wt", encoding="utf-8") as handle:
                handle.write(
                    '<a href="http://tenhou.net/0/?log=2026120200gm-00a9-0000-abcdef12">x</a>'
                    '<a href="http://tenhou.net/0/?log=2026120201gm-0029-0000-12345678">y</a>'
                )
            queue = data_dir / "queue.txt"
            queue.write_text("2026120200gm-00a9-0000-abcdef12\n", encoding="utf-8")
            code = cmd_queue_scc(Namespace(data_dir=str(data_dir), out=str(queue), max=None))
            self.assertEqual(code, 0)
            self.assertEqual(read_queue(queue), [
                "2026120200gm-00a9-0000-abcdef12",
                "2026120201gm-0029-0000-12345678",
            ])


class TenhouRawParseCommandTests(unittest.TestCase):
    def test_parse_local_scb_to_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            data_dir = Path(temp)
            raw = data_dir / "raw"
            raw.mkdir()
            lines = [
                "00:38 | 12 | 四特南喰赤－ | 山田(+12.3), 田中(-4.5)",
                "01:02 | 13 | 四上南喰赤－ | 佐藤(+1.0), 鈴木(-1.0)",
                "bad line",
            ]
            with gzip.open(raw / "scb2026120112.log.gz", "wt", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
            output = data_dir / "games.csv"
            code = cmd_parse(Namespace(data_dir=str(data_dir), tiers="tokujou,joukyu", out=str(output)))
            self.assertEqual(code, 0)
            rows = []
            with output.open(encoding="utf-8") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows[0], ["date", "hour", "time", "sequence", "tier", "rules", "players", "source_file"])
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1][4], "tokujou")
            self.assertEqual(rows[2][4], "joukyu")


if __name__ == "__main__":
    unittest.main()