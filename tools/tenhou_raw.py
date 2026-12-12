#!/usr/bin/env python3
"""Tenhou lower-lobby metadata and known-ID log downloader.

Official reality (checked 2026-12-11):
* ``scb`` is the 段位戦 stream. Tokujou/Joukyuu are not separate file codes;
  the tier is the second character of the rules column (般/上/特/鳳).
* ``scb`` index files contain result summaries (time, rules, players, rating
  deltas) but **no log IDs**. There is no official bulk full-log feed for
  Tokujou/Joukyuu.
* A full log is downloadable only when its ID is already known:
  ``https://tenhou.net/0/log/?<id>``.

This tool therefore does two lawful things:
1. Syncs and parses ``scb`` metadata locally (no bulk game logs).
2. Downloads one full log by known ID.

It does not mirror/redistribute logs or FileIndex files. Tenhou rules:
at most one download session, >=20 minutes between sync cycles, size checks,
only ``*.gz`` index files, no viewer.cgi auto-collection, no competing service.
Local research use only.

Examples:
  python tools/tenhou_raw.py sync-index --since 20261201 --acknowledge-tos
  python tools/tenhou_raw.py parse --tiers tokujou,joukyuu
  python tools/tenhou_raw.py game 2026120200gm-0029-0000-abcdef12 --acknowledge-tos
"""
from __future__ import annotations

import argparse
import csv
import errno
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = "https://tenhou.net"
LIST_URL = BASE + "/sc/raw/list.cgi"
LIST_OLD_URL = BASE + "/sc/raw/list.cgi?old"
DAT_URL = BASE + "/sc/raw/dat/"
LOG_URL = BASE + "/0/log/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
)
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = PROJECT_ROOT / "datasets" / "tenhou-raw"
MIN_SYNC_INTERVAL = timedelta(minutes=20)
FILE_ENTRY_RE = re.compile(r"\{file:'([^']+)',size:(\d+)\}")
LOG_ID_RE = re.compile(r"^\d{10}gm-[0-9a-f]{4}-[0-9a-f]{4,6}-[0-9a-f]{8}$", re.I)
INDEX_NAME_RE = re.compile(r"^sc[abcf](\d{8})(\d{2})?\.(?:log|html)\.gz$")
PLAYER_RE = re.compile(r"([^,]+?)\(\s*([+-]?\d+(?:\.\d+)?)\s*\)")
TIER_BY_CHAR = {"般": "general", "上": "joukyu", "特": "tokujou", "鳳": "phoenix"}
TIER_BY_ARG = {"general": "般", "joukyu": "上", "tokujou": "特", "phoenix": "鳳"}


def _headers(referer: str = BASE + "/sc/raw/") -> dict[str, str]:
    return {"User-Agent": USER_AGENT, "Referer": referer, "Accept": "*/*"}


def _get(url: str, timeout: int = 30) -> bytes:
    request = urllib.request.Request(url, headers=_headers())
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def parse_file_index(text: str) -> list[dict[str, object]]:
    """Parse ``list([{file:'...',size:N},...]);`` from list.cgi."""
    return [{"file": name, "size": int(size)} for name, size in FILE_ENTRY_RE.findall(text)]


def index_date(name: str) -> tuple[str, str] | None:
    match = INDEX_NAME_RE.match(Path(name).name)
    if not match:
        return None
    date, hour = match.group(1), match.group(2) or ""
    return date, hour


def file_type(name: str) -> str:
    base = Path(name).name
    return base[:3] if base[:1] == "s" else ""


def tier_from_rules(rules: str) -> str:
    if len(rules) >= 2:
        return TIER_BY_CHAR.get(rules[1], "unknown")
    return "unknown"


def parse_scb_line(line: str) -> dict[str, object] | None:
    """Parse one ``scb`` summary line: HH:MM | seq | rules | name(+pt), ..."""
    raw = line.rstrip("\r\n")
    if not raw or raw.startswith("#"):
        return None
    parts = [part.strip() for part in raw.split("|")]
    if len(parts) < 4:
        return None
    time_text, sequence, rules = parts[0], parts[1], parts[2]
    players_raw = parts[3]
    players = [
        {"name": name.strip(), "delta": float(delta)}
        for name, delta in PLAYER_RE.findall(players_raw)
    ]
    return {
        "time": time_text,
        "sequence": sequence,
        "rules": rules,
        "tier": tier_from_rules(rules),
        "players": players,
        "raw": raw,
    }


def _state_path(data_dir: Path) -> Path:
    return data_dir / "state.json"


def _manifest_path(data_dir: Path) -> Path:
    return data_dir / "manifest.jsonl"


def _load_manifest(data_dir: Path) -> dict[str, dict[str, object]]:
    path = _manifest_path(data_dir)
    result: dict[str, dict[str, object]] = {}
    if not path.is_file():
        return result
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("file"):
            result[str(entry["file"])] = entry
    return result


def _append_manifest(data_dir: Path, entry: dict[str, object]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    with _manifest_path(data_dir).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")


def _check_throttle(data_dir: Path) -> None:
    path = _state_path(data_dir)
    if not path.is_file():
        return
    try:
        last = datetime.fromisoformat(json.loads(path.read_text(encoding="utf-8"))["last_sync"])
    except Exception:
        return
    wait = MIN_SYNC_INTERVAL - (datetime.now(timezone.utc) - last)
    if wait > timedelta(0):
        raise SystemExit(f"Tenhou politeness: wait {wait.total_seconds() / 60:.1f} min before next sync.")


def _mark_sync(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    _state_path(data_dir).write_text(
        json.dumps({"last_sync": datetime.now(timezone.utc).isoformat()}),
        encoding="utf-8",
    )


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        # Windows uses WinError 87 for a dead/unknown PID; POSIX uses ESRCH.
        if getattr(exc, "winerror", None) == 87 or getattr(exc, "errno", None) == errno.ESRCH:
            return False
        return True
    return True


class _SessionLock:
    def __init__(self, data_dir: Path):
        self.path = data_dir / ".download.lock"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            stale = False
            try:
                pid = int(self.path.read_text(encoding="ascii").strip())
                stale = not _pid_alive(pid)
            except (OSError, ValueError):
                stale = True
            if stale:
                self.path.unlink(missing_ok=True)
                descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            else:
                raise SystemExit(
                    f"Another Tenhou download session holds {self.path}. "
                    "Tenhou allows one simultaneous session."
                ) from exc
        os.write(descriptor, str(os.getpid()).encode("ascii"))
        os.close(descriptor)
        return self

    def __exit__(self, *exc_info):
        self.path.unlink(missing_ok=True)


def _is_current(data_dir: Path, name: str, size: int) -> bool:
    target = data_dir / "raw" / name
    return target.is_file() and target.stat().st_size == size


def pending_entries(data_dir: Path, entries: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        entry for entry in entries
        if not _is_current(data_dir, str(entry["file"]), int(entry["size"]))
    ]


def _download_file(data_dir: Path, name: str, size: int) -> bool:
    target = data_dir / "raw" / name
    if target.is_file() and target.stat().st_size == size:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    url = DAT_URL + name
    data = _get(url, timeout=60)
    if len(data) != size:
        raise RuntimeError(f"size mismatch for {name}: remote {size}, got {len(data)}")
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_bytes(data)
    temp.replace(target)
    _append_manifest(data_dir, {
        "file": name,
        "url": url,
        "size": size,
        "sha256": hashlib.sha256(data).hexdigest(),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    })
    return True


def cmd_sync_index(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    with _SessionLock(data_dir):
        _check_throttle(data_dir)
        if not args.dry_run:
            # Mark the cycle at its start, not at the end: a crashed or closed
            # console must still wait the 20-minute Tenhou interval on restart.
            _mark_sync(data_dir)
        sources = [(LIST_URL, "list.cgi")]
        if args.include_old:
            sources.append((LIST_OLD_URL, "list.cgi?old"))
        wanted_types = {item.strip() for item in args.types.split(",") if item.strip()}
        selected: list[dict[str, object]] = []
        for url, label in sources:
            text = _get(url).decode("utf-8", "replace")
            for entry in parse_file_index(text):
                name = str(entry["file"])
                meta = index_date(name)
                if meta is None or file_type(name) not in wanted_types:
                    continue
                date, hour = meta
                if args.since and date < args.since:
                    continue
                if args.until and date > args.until:
                    continue
                selected.append(entry)
        selected.sort(key=lambda item: str(item["file"]))
        selected = pending_entries(data_dir, selected)
        if args.max_files:
            selected = selected[: args.max_files]
        if args.dry_run:
            for entry in selected:
                print(entry["file"], entry["size"])
            print(f"would download {len(selected)} new files from {len(sources)} indexes")
            return 0
        if not selected:
            print("No new index files.")
            return 0
        downloaded = 0
        for entry in selected:
            if _download_file(data_dir, str(entry["file"]), int(entry["size"])):
                downloaded += 1
            time.sleep(1.5)
        print(f"downloaded {downloaded} new index files; {len(selected)} selected")
        return 0


def _iter_scb(data_dir: Path):
    for path in sorted((data_dir / "raw").glob("**/scb*.log.gz")):
        meta = index_date(path.name)
        if meta is None:
            continue
        date, hour = meta
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                parsed = parse_scb_line(line)
                if parsed:
                    parsed["date"] = date
                    parsed["hour"] = hour
                    parsed["source_file"] = path.name
                    yield parsed


def cmd_parse(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    tiers = {item.strip() for item in args.tiers.split(",") if item.strip()}
    rows = [row for row in _iter_scb(data_dir) if not tiers or row["tier"] in tiers]
    output = Path(args.out) if args.out else data_dir / "games.csv"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "hour", "time", "sequence", "tier", "rules", "players", "source_file"])
        for row in rows:
            players = " ; ".join(f"{p['name']} ({p['delta']:+g})" for p in row["players"])
            writer.writerow([
                row["date"], row["hour"], row["time"], row["sequence"],
                row["tier"], row["rules"], players, row["source_file"],
            ])
    print(f"wrote {len(rows)} rows to {output}")
    return 0


def _tier_from_id(log_id: str) -> str:
    try:
        type_hex = log_id.split("-")[1]
        bits = int(type_hex, 16) & 0xA0
    except (IndexError, ValueError):
        return "unknown"
    return {0x20: "tokujou", 0x80: "joukyu", 0xA0: "phoenix", 0x00: "general"}.get(bits, "unknown")


def cmd_game(args: argparse.Namespace) -> int:
    log_id = args.id.strip()
    if not LOG_ID_RE.match(log_id):
        raise SystemExit("Invalid Tenhou log id")
    if args.tier and _tier_from_id(log_id) not in {args.tier, "unknown"}:
        raise SystemExit(f"ID looks like {_tier_from_id(log_id)}, not {args.tier}")
    data_dir = Path(args.data_dir)
    with _SessionLock(data_dir):
        target, downloaded = _download_game(data_dir, log_id, force=args.force)
    print(("saved " if downloaded else "exists: ") + str(target))
    return 0


def _download_game(data_dir: Path, log_id: str, force: bool = False) -> tuple[Path, bool]:
    target = data_dir / "logs" / f"{log_id}.mjlog"
    if target.is_file() and not force:
        return target, False
    target.parent.mkdir(parents=True, exist_ok=True)
    data = _get(LOG_URL + "?" + log_id, timeout=60)
    if b"mjloggm" not in data[:4096]:
        raise RuntimeError("Tenhou did not return an mjlog XML log")
    compressed = gzip.compress(data)
    target.write_bytes(compressed)
    _append_manifest(data_dir, {
        "file": f"logs/{log_id}.mjlog",
        "url": LOG_URL + "?" + log_id,
        "size": len(compressed),
        "sha256": hashlib.sha256(compressed).hexdigest(),
        "tier": _tier_from_id(log_id),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    })
    return target, True


SCC_ID_RE = re.compile(
    r"log=([0-9]{10}gm-[0-9a-fA-F]{4}-[0-9a-fA-F]{4,6}-[0-9a-fA-F]{8})"
)


def parse_scc_ids(text: str) -> list[str]:
    return [match.group(1) for match in SCC_ID_RE.finditer(text)]


def read_queue(path: Path) -> list[str]:
    if not path.is_file():
        return []
    ids: list[str] = []
    seen: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        value = line.strip()
        if not value or value.startswith("#") or not LOG_ID_RE.match(value):
            continue
        if value not in seen:
            seen.add(value)
            ids.append(value)
    return ids


def cmd_queue_scc(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    queue = Path(args.out) if args.out else data_dir / "queue.txt"
    existing = set(read_queue(queue))
    found: list[str] = []
    seen = set(existing)
    for path in sorted((data_dir / "raw").glob("**/scc*.html.gz")):
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
            for log_id in parse_scc_ids(handle.read()):
                if log_id not in seen:
                    seen.add(log_id)
                    found.append(log_id)
    if args.max:
        found = found[: args.max]
    if not found:
        print("No new scc IDs found (sync-index --types scc first).")
        return 0
    queue.parent.mkdir(parents=True, exist_ok=True)
    with queue.open("a", encoding="utf-8") as handle:
        for log_id in found:
            handle.write(log_id + "\n")
    print(f"added {len(found)} IDs to {queue}")
    return 0


def cmd_download_queue(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    queue = Path(args.ids_file) if args.ids_file else data_dir / "queue.txt"
    if not queue.is_file():
        queue.parent.mkdir(parents=True, exist_ok=True)
        queue.write_text(
            "# Tenhou log IDs, one per line. Add your own/published IDs here.\n",
            encoding="utf-8",
        )
        print(f"created empty queue: {queue}")
        return 0
    ids = read_queue(queue)
    pending = [
        log_id for log_id in ids
        if not (data_dir / "logs" / f"{log_id}.mjlog").is_file()
    ]
    if args.max:
        pending = pending[: args.max]
    if not pending:
        print("No pending IDs in queue.")
        return 0
    with _SessionLock(data_dir):
        for log_id in pending:
            try:
                target, _ = _download_game(data_dir, log_id)
                print(f"saved {target}")
            except Exception as exc:  # noqa: BLE001 - keep queue and continue
                print(f"failed {log_id}: {exc}", file=sys.stderr)
            time.sleep(max(0.0, args.delay))
    print(f"queue processed: {len(pending)} IDs")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync-index", help="download scb/scc FileIndex files (metadata only)")
    sync.add_argument("--since", help="YYYYMMDD")
    sync.add_argument("--until", help="YYYYMMDD")
    sync.add_argument("--types", default="scb", help="comma-separated sca/scb/scc/scf")
    sync.add_argument("--include-old", action="store_true", help="also read list.cgi?old")
    sync.add_argument("--max-files", type=int, default=24)
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--acknowledge-tos", action="store_true", required=True)
    sync.set_defaults(func=cmd_sync_index)

    parse_cmd = sub.add_parser("parse", help="parse local scb summaries to CSV")
    parse_cmd.add_argument("--tiers", default="tokujou,joukyu")
    parse_cmd.add_argument("--out")
    parse_cmd.set_defaults(func=cmd_parse)

    game = sub.add_parser("game", help="download one full log by known ID")
    game.add_argument("id")
    game.add_argument("--tier", choices=sorted(TIER_BY_ARG))
    game.add_argument("--force", action="store_true")
    game.add_argument("--acknowledge-tos", action="store_true", required=True)
    game.set_defaults(func=cmd_game)

    queue_cmd = sub.add_parser("queue-scc", help="extract full-log IDs from local scc indexes")
    queue_cmd.add_argument("--out")
    queue_cmd.add_argument("--max", type=int, default=None)
    queue_cmd.set_defaults(func=cmd_queue_scc)

    download = sub.add_parser("download-queue", help="download known IDs from queue.txt")
    download.add_argument("--ids-file")
    download.add_argument("--max", type=int, default=100)
    download.add_argument("--delay", type=float, default=2.0)
    download.add_argument("--acknowledge-tos", action="store_true", required=True)
    download.set_defaults(func=cmd_download_queue)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command in {"sync-index", "game", "download-queue"} and not args.acknowledge_tos:
        raise SystemExit("Pass --acknowledge-tos after reading Tenhou's raw-log rules.")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())