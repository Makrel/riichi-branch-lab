#!/usr/bin/env python3
"""Convert amae-koromo pilot recordData files to mjlog.

The archive stores each game as ``.recordData`` (a ``.lq.GameDetailRecords``
protobuf wrapper) plus a metadata ``.json``. The local project needs Tenhou
``.mjlog``, so this script:

1. synthesizes a minimal ``ResGameRecord`` ``.pb`` from the metadata and the
   record wrapper;
2. runs ``tools/mjs_to_mjai_lite`` on it;
3. converts MJAI to ``.mjlog`` with ``tools/convert_mjai_to_mjlog.py``.

The synthesis is needed only because the Rust converter expects the
``fetchGameRecord`` response shape; the actual game actions stay untouched.

    python tools/amae_recorddata_convert.py
    python tools/amae_recorddata_convert.py --limit 5 --force
"""
from __future__ import annotations

import argparse
import gzip
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from convert_mjai_to_mjlog import build_xml  # noqa: E402


def varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def field(number: int, data: int | bytes) -> bytes:
    if isinstance(data, int):
        return varint(number << 3) + varint(data)
    return varint((number << 3) | 2) + varint(len(data)) + data


def synthetic_pb(metadata: dict[str, Any], record_data: bytes) -> bytes:
    uuid = str(metadata.get("uuid", ""))
    head = field(1, uuid.encode("utf-8"))
    start_time = metadata.get("start_time")
    if isinstance(start_time, int):
        head += field(2, start_time)
    accounts = sorted(
        metadata.get("accounts") or [],
        key=lambda account: int(account.get("seat") or 0),
    )
    for account in accounts:
        account_message = (
            field(1, int(account.get("account_id") or 0))
            + field(2, int(account.get("seat") or 0))
            + field(3, str(account.get("nickname") or "").encode("utf-8"))
        )
        head += field(11, account_message)
    return field(3, head) + field(4, record_data)


def convert_one(
    uuid: str,
    metadata_path: Path,
    record_path: Path,
    mjai_dir: Path,
    mjlog_dir: Path,
    converter: Path,
    force: bool,
) -> tuple[str, str]:
    mjai_path = mjai_dir / f"{uuid}.mjai.json"
    mjlog_path = mjlog_dir / f"{uuid}.mjlog"
    if mjlog_path.is_file() and not force:
        return "skip", str(mjlog_path)
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    pb_path = mjai_dir.parent / "pb" / f"{uuid}.pb"
    pb_path.parent.mkdir(parents=True, exist_ok=True)
    pb_path.write_bytes(synthetic_pb(metadata, record_path.read_bytes()))
    subprocess.run(
        [str(converter), str(pb_path), str(mjai_path)],
        check=True,
        capture_output=True,
    )
    events = [
        json.loads(line)
        for line in mjai_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    # The compiled MJS converter historically set aka_flag=false while replay
    # did not preserve red-five identity on calls. Replay now removes exact
    # physical tiles, so keep the real MJS red-five flag (tiles already carry
    # 5mr/5pr/5sr in the emitted events).
    for event in events:
        if event.get("type") == "start_game":
            event["aka_flag"] = True
    xml = build_xml(events, uuid)
    mjlog_dir.mkdir(parents=True, exist_ok=True)
    mjlog_path.write_bytes(gzip.compress(xml.encode("utf-8"), compresslevel=1, mtime=0))
    pb_path.unlink(missing_ok=True)
    return "ok", str(mjlog_path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=ROOT / "datasets/amae-koromo/pilot")
    parser.add_argument(
        "--converter",
        type=Path,
        default=ROOT / "tools/mjs_to_mjai_lite/target/release/mjs-to-mjai-lite.exe",
    )
    parser.add_argument("--mjai-dir", type=Path, default=None)
    parser.add_argument("--mjlog-dir", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    if not args.converter.is_file():
        print(
            f"converter not found: {args.converter}\n"
            "build it with: cd tools/mjs_to_mjai_lite && cargo build --release",
            file=sys.stderr,
        )
        return 2
    mjai_dir = args.mjai_dir or args.pilot / "mjai"
    mjlog_dir = args.mjlog_dir or args.pilot / "mjlog"
    mjai_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((args.pilot / "manifest.json").read_text(encoding="utf-8"))
    selected = manifest.get("selected") or []
    if args.limit is not None:
        selected = selected[: args.limit]
    counts = {"ok": 0, "skip": 0, "failed": 0}
    failures: list[dict[str, str]] = []
    for game in selected:
        uuid = str(game["uuid"])
        try:
            status, destination = convert_one(
                uuid,
                args.pilot / "games" / uuid / f"{uuid}.json",
                args.pilot / "games" / uuid / f"{uuid}.recordData",
                mjai_dir,
                mjlog_dir,
                args.converter,
                args.force,
            )
            counts[status] += 1
        except Exception as exc:  # noqa: BLE001 - report per-game failures
            counts["failed"] += 1
            failures.append({"uuid": uuid, "error": f"{type(exc).__name__}: {exc}"})
    print(json.dumps({
        "games": len(selected),
        "mjlog_dir": str(mjlog_dir),
        **counts,
        "failures": failures[:20],
    }, ensure_ascii=False, indent=1))
    return 0 if counts["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())