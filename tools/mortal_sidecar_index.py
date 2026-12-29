#!/usr/bin/env python3
"""Build a compact SQLite index over Mortal sidecar JSON files.

The full sidecars stay on disk. The index stores one row per game and one row
per decision with the chosen/best option, regret, rank and calibrated verdict.
This keeps corpus-scale analysis queryable without loading every JSON file.

    release/.venv/Scripts/python.exe tools/mortal_sidecar_index.py \
      --sidecar-dir datasets/amae-koromo/sample1000/sidecars \
      --out datasets/amae-koromo/sample1000/sidecars.sqlite
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
from riichi_lab.mortal_verdicts import classify  # noqa: E402

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS games (
    uuid TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    decisions INTEGER NOT NULL,
    approximations TEXT NOT NULL,
    file TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    uuid TEXT NOT NULL,
    round INTEGER NOT NULL,
    event_index INTEGER NOT NULL,
    actor INTEGER NOT NULL,
    chosen TEXT,
    chosen_q REAL,
    best_q REAL,
    regret REAL,
    rank INTEGER,
    verdict TEXT,
    options INTEGER NOT NULL,
    PRIMARY KEY (uuid, round, event_index, actor)
);
CREATE INDEX IF NOT EXISTS idx_decisions_verdict ON decisions(verdict);
CREATE INDEX IF NOT EXISTS idx_decisions_rank ON decisions(rank);
CREATE INDEX IF NOT EXISTS idx_decisions_chosen ON decisions(chosen);
"""


def read_sidecar(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    game = {
        "uuid": payload.get("game_id") or path.stem,
        "model": str(payload.get("model") or ""),
        "schema_version": int(payload.get("schema_version") or 0),
        "decisions": len(payload.get("decisions") or []),
        "approximations": ",".join(payload.get("approximations") or []),
        "file": str(path),
    }
    rows: list[dict[str, Any]] = []
    for decision in payload.get("decisions") or []:
        if not isinstance(decision, dict):
            continue
        options = decision.get("options") or {}
        values = {
            str(key): float(value["q"])
            for key, value in options.items()
            if isinstance(value, dict) and isinstance(value.get("q"), (int, float))
        }
        if not values:
            continue
        chosen = decision.get("chosen")
        best_q = max(values.values())
        chosen_q = values.get(chosen) if chosen in values else None
        regret = max(0.0, best_q - chosen_q) if chosen_q is not None else None
        rows.append({
            "uuid": game["uuid"],
            "round": int(decision.get("round", -1)),
            "event_index": int(decision.get("event_index", -1)),
            "actor": int(decision.get("actor", -1)),
            "chosen": chosen,
            "chosen_q": chosen_q,
            "best_q": best_q,
            "regret": regret,
            "rank": (1 + sum(value > chosen_q for value in values.values())
                     if chosen_q is not None else None),
            "verdict": classify(regret) if regret is not None else None,
            "options": len(values),
        })
    return game, rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sidecar-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    files = sorted(args.sidecar_dir.glob("*.json"))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(args.out)
    connection.executescript(SCHEMA)
    games = 0
    decisions = 0
    verdicts: Counter[str] = Counter()
    try:
        for path in files:
            try:
                game, rows = read_sidecar(path)
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                print(f"skip {path.name}: {exc}", file=sys.stderr)
                continue
            connection.execute(
                "INSERT OR REPLACE INTO games(uuid, model, schema_version, decisions, approximations, file) "
                "VALUES (?,?,?,?,?,?)",
                (game["uuid"], game["model"], game["schema_version"],
                 game["decisions"], game["approximations"], game["file"]),
            )
            for row in rows:
                connection.execute(
                    "INSERT OR REPLACE INTO decisions(uuid, round, event_index, actor, chosen, chosen_q, best_q, regret, rank, verdict, options) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (row["uuid"], row["round"], row["event_index"], row["actor"],
                     row["chosen"], row["chosen_q"], row["best_q"], row["regret"],
                     row["rank"], row["verdict"], row["options"]),
                )
                verdicts[row["verdict"]] += 1
            games += 1
            decisions += len(rows)
        connection.commit()
    finally:
        connection.close()
    print(json.dumps({
        "out": str(args.out),
        "sidecar_files": len(files),
        "games": games,
        "decisions": decisions,
        "verdicts": dict(verdicts),
    }, ensure_ascii=False, indent=1))
    return 0 if games else 1


if __name__ == "__main__":
    raise SystemExit(main())