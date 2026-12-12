from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.amae_recorddata_convert import synthetic_pb


def fields(data: bytes):
    pos = 0
    while pos < len(data):
        tag = 0
        shift = 0
        while True:
            byte = data[pos]
            pos += 1
            tag |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
            shift += 7
        number, wire = tag >> 3, tag & 7
        if wire == 0:
            value = 0
            shift = 0
            while True:
                byte = data[pos]
                pos += 1
                value |= (byte & 0x7F) << shift
                if not byte & 0x80:
                    break
                shift += 7
            yield number, value
        elif wire == 2:
            length = 0
            shift = 0
            while True:
                byte = data[pos]
                pos += 1
                length |= (byte & 0x7F) << shift
                if not byte & 0x80:
                    break
                shift += 7
            yield number, data[pos:pos + length]
            pos += length
        else:
            raise AssertionError(f"unexpected wire type {wire}")


class AmaeRecordDataConvertTests(unittest.TestCase):
    def test_synthetic_pb_preserves_wrapper_and_header(self):
        record = b"\x0a\x15.lq.GameDetailRecords\x12\x00"
        payload = {
            "uuid": "260601-test",
            "start_time": 1780328001,
            "accounts": [
                {"account_id": 7, "seat": 1, "nickname": "player"},
            ],
        }
        raw = synthetic_pb(payload, record)
        outer = dict(fields(raw))
        self.assertEqual(outer[4], record)
        head = dict(fields(outer[3]))
        self.assertEqual(head[1], b"260601-test")
        self.assertEqual(head[2], 1780328001)
        account = dict(fields(head[11]))
        self.assertEqual(account[3], b"player")


if __name__ == "__main__":
    unittest.main()