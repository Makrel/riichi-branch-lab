#!/usr/bin/env python3
"""Select experienced, below-average Gold players from an amae-koromo export.

Input: JSON or JSONL of amae-koromo `GameRecord` objects. For the todo list,
use the player-records endpoint (full UUIDs):
  /api/v2/pl4/player_records/{player_id}/{end}/{start}?mode=9&limit=500&descending=true
The room `/games/...` endpoint is useful for discovery but may contain short
UUIDs; those cannot be sent to the downloader. Each record should contain:
  {"uuid": "...", "modeId": 9, "startTime": 1700000000,
   "players": [{"accountId": 1, "nickname": "...", "level": 3,
                "score": 1200, "gradingScore": -10}, ...]}

The script does not call the network and does not bypass CAPTCHA. Save the
export yourself with an authorized amae-koromo key/export or use an official
data export.

It selects players with:
  - level in --level (default 3, the Gold/Expert rank);
  - at least --min-appearances games in the sample;
  - score in the bottom --bottom-pct of candidates;
  - optional average gradingScore <= --max-avg-grading (default 0).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any


class SelectError(RuntimeError):
    pass


def load_records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise SelectError(f"input not found: {path}")
    text = path.read_text(encoding="utf-8")
    records: list[dict[str, Any]] = []
    try:
        data = json.loads(text)
        if isinstance(data, list):
            records = [item for item in data if isinstance(item, dict)]
        elif isinstance(data, dict) and isinstance(data.get("games"), list):
            records = [item for item in data["games"] if isinstance(item, dict)]
        elif isinstance(data, dict):
            records = [data]
        else:
            raise SelectError("input must be a JSON array/object or JSONL")
    except json.JSONDecodeError:
        for line_no, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise SelectError(f"invalid JSON on line {line_no}: {exc}") from exc
            if isinstance(item, dict):
                records.append(item)
    if not records:
        raise SelectError("input contains no game records")
    return records


def aggregate(records: list[dict[str, Any]], mode: int | None, levels: set[int] | None) -> dict[int, dict[str, Any]]:
    players: dict[int, dict[str, Any]] = {}
    for record in records:
        if mode is not None and record.get("modeId") not in (None, mode):
            continue
        for player in record.get("players") or []:
            if not isinstance(player, dict):
                continue
            account_id = player.get("accountId")
            if not isinstance(account_id, int) or account_id <= 0:
                continue
            level = player.get("level")
            if not isinstance(level, int):
                continue
            if levels is not None and level not in levels:
                continue
            score = player.get("score")
            if not isinstance(score, (int, float)):
                continue
            grading = player.get("gradingScore")
            grading_value = float(grading) if isinstance(grading, (int, float)) else None
            entry = players.setdefault(account_id, {
                "account_id": account_id,
                "nickname": player.get("nickname") or "",
                "level": level,
                "score": float(score),
                "appearances": 0,
                "grading_sum": 0.0,
                "grading_count": 0,
                "last_start": -1,
                "uuids": set(),
            })
            entry["appearances"] += 1
            entry["last_start"] = max(entry["last_start"], int(record.get("startTime") or 0))
            entry["level"] = level
            entry["score"] = float(score)
            entry["nickname"] = player.get("nickname") or entry["nickname"]
            if grading_value is not None:
                entry["grading_sum"] += grading_value
                entry["grading_count"] += 1
            uuid = record.get("uuid")
            if isinstance(uuid, str) and uuid:
                entry["uuids"].add(uuid)
    return players


def select_players(
    players: dict[int, dict[str, Any]],
    *,
    min_appearances: int,
    bottom_pct: float,
    max_targets: int,
    max_avg_grading: float | None,
) -> list[dict[str, Any]]:
    candidates = [
        item for item in players.values()
        if item["appearances"] >= min_appearances
    ]
    if max_avg_grading is not None:
        def avg(item: dict[str, Any]) -> float:
            if item["grading_count"] == 0:
                return 0.0
            return item["grading_sum"] / item["grading_count"]
        candidates = [item for item in candidates if avg(item) <= max_avg_grading]

    candidates.sort(key=lambda item: (item["score"], item["account_id"]))
    if not candidates:
        return []
    take = max(1, math.ceil(len(candidates) * bottom_pct))
    take = min(take, max_targets)
    selected = candidates[:take]
    for item in selected:
        item["avg_grading"] = (
            item["grading_sum"] / item["grading_count"]
            if item["grading_count"] else None
        )
    return selected


def write_outputs(
    selected: list[dict[str, Any]],
    *,
    targets_path: Path,
    todo_path: Path,
) -> int:
    targets_path.parent.mkdir(parents=True, exist_ok=True)
    todo_path.parent.mkdir(parents=True, exist_ok=True)
    payload = []
    uuids: set[str] = set()
    for item in selected:
        uuids.update(item.pop("uuids"))
        payload.append(item)
    targets_path.write_text(
        json.dumps({"count": len(payload), "players": payload}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    todo_path.write_text("\n".join(sorted(uuids)) + ("\n" if uuids else ""), encoding="utf-8")
    return len(uuids)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, help="amae GameRecord JSON/JSONL export")
    parser.add_argument("--targets", default="datasets/mjs-gold/targets.json")
    parser.add_argument("--todo", default="datasets/mjs-gold/todo.txt")
    parser.add_argument("--mode", type=int, default=9, help="amae mode, 9=Gold")
    parser.add_argument("--level", type=int, action="append", dest="levels",
                        help="rank level id to include (default: 3); repeatable")
    parser.add_argument("--min-appearances", type=int, default=5)
    parser.add_argument("--bottom-pct", type=float, default=0.25)
    parser.add_argument("--max-targets", type=int, default=10000)
    parser.add_argument("--max-avg-grading", type=float, default=0.0,
                        help="keep players with avg gradingScore <= this; use a huge number to disable")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not 0.0 < args.bottom_pct <= 1.0:
        print("error: --bottom-pct must be in (0, 1]", file=sys.stderr)
        return 1
    if args.min_appearances < 1:
        print("error: --min-appearances must be >= 1", file=sys.stderr)
        return 1
    levels = set(args.levels) if args.levels else {3}
    try:
        records = load_records(Path(args.input))
        players = aggregate(records, args.mode, levels)
        selected = select_players(
            players,
            min_appearances=args.min_appearances,
            bottom_pct=args.bottom_pct,
            max_targets=args.max_targets,
            max_avg_grading=args.max_avg_grading,
        )
        if not selected:
            raise SelectError(
                "no players matched; lower --min-appearances, widen --level, "
                "or provide a larger date range"
            )
        uuid_count = write_outputs(
            selected,
            targets_path=Path(args.targets),
            todo_path=Path(args.todo),
        )
    except SelectError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "records": len(records),
        "candidates": len(players),
        "selected": len(selected),
        "uuids": uuid_count,
        "targets": args.targets,
        "todo": args.todo,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())