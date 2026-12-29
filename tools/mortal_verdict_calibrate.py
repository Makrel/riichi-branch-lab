#!/usr/bin/env python3
"""Calibrate Q-regret bands for Mortal reference verdicts.

The bands are descriptive, not a claim that Q is a calibrated win probability:

  best      regret == 0
  allowed   regret <= p90 of human choices
  risky     p90 < regret <= p95
  forbidden regret > p95

Thresholds are fitted on train games and reported on holdout games. Round
outcomes (win / deal-in / exhaustive draw) are descriptive validation only;
they are confounded by the actual players' choices and are not used to fit
the thresholds.

Run with the release environment:

    release/.venv/Scripts/python.exe tools/mortal_verdict_calibrate.py \
      --pilot datasets/amae-koromo/pilot \
      --out datasets/amae-koromo/pilot/verdict_calibration.json
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT / "release"))

from riichi_lab.mjlog import GameLog  # noqa: E402


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        raise ValueError("empty percentile")
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * (len(ordered) - 1)))]


def wilson(successes: int, total: int, z: float = 1.96) -> list[float] | None:
    if not total:
        return None
    p = successes / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    return [round(max(0.0, centre - spread), 4), round(min(1.0, centre + spread), 4)]


def load_rows(pilot: Path, sidecars: Path) -> list[dict[str, Any]]:
    manifest = json.loads((pilot / "manifest.json").read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    for game_meta in manifest.get("selected", []):
        uuid = str(game_meta["uuid"])
        sidecar = sidecars / f"{uuid}.json"
        mjlog = pilot / "mjlog" / f"{uuid}.mjlog"
        if not sidecar.is_file() or not mjlog.is_file():
            continue
        try:
            game = GameLog.load(mjlog)
        except Exception:
            continue
        outcomes = []
        for events in game.rounds:
            winner = loser = None
            draw = False
            for event in events:
                if event["tag"] == "AGARI":
                    winner = event["data"].get("winner")
                    loser = event["data"].get("loser")
                elif event["tag"] == "RYUUKYOKU":
                    draw = True
            outcomes.append((winner, loser, draw))
        players = {
            int(player["seat"]): player
            for player in game_meta.get("players", [])
            if player.get("seat") is not None
        }
        payload = json.loads(sidecar.read_text(encoding="utf-8"))
        for decision in payload.get("decisions", []):
            chosen = decision.get("chosen")
            options = decision.get("options") or {}
            if chosen not in options or len(options) < 2:
                continue
            values = [
                float(option["q"])
                for option in options.values()
                if isinstance(option, dict)
                and isinstance(option.get("q"), (int, float))
                and math.isfinite(float(option["q"]))
            ]
            if chosen not in options or len(values) < 2:
                continue
            q = float(options[chosen]["q"])
            regret = max(0.0, max(values) - q)
            round_index = decision.get("round")
            actor = decision.get("actor")
            if not isinstance(round_index, int) or round_index >= len(outcomes):
                continue
            winner, loser, draw = outcomes[round_index]
            player = players.get(actor, {})
            rows.append({
                "game": uuid,
                "round": round_index,
                "event_index": decision.get("event_index"),
                "actor": actor,
                "band": player.get("band", "unknown"),
                "category": game_meta.get("category", "unknown"),
                "regret": regret,
                "win": winner == actor,
                "deal_in": loser == actor,
                "draw": draw,
            })
    return rows


def band(regret: float, thresholds: dict[str, float]) -> str:
    if regret <= thresholds["exact"]:
        return "best"
    if regret <= thresholds["allowed"]:
        return "allowed"
    if regret <= thresholds["risky"]:
        return "risky"
    return "forbidden"


def fit_thresholds(rows: list[dict[str, Any]]) -> dict[str, float]:
    regrets = [row["regret"] for row in rows]
    return {
        "exact": 0.0,
        "allowed": round(percentile(regrets, 0.90), 4),
        "risky": round(percentile(regrets, 0.95), 4),
    }


def group_stats(rows: list[dict[str, Any]], thresholds: dict[str, float]) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[band(row["regret"], thresholds)].append(row)
    result = {}
    for name in ("best", "allowed", "risky", "forbidden"):
        group = groups.get(name, [])
        wins = sum(bool(row["win"]) for row in group)
        deals = sum(bool(row["deal_in"]) for row in group)
        result[name] = {
            "decisions": len(group),
            "share": round(len(group) / len(rows), 4) if rows else None,
            "win_rate": round(wins / len(group), 4) if group else None,
            "win_ci": wilson(wins, len(group)),
            "deal_in_rate": round(deals / len(group), 4) if group else None,
            "deal_in_ci": wilson(deals, len(group)),
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=Path("datasets/amae-koromo/pilot"))
    parser.add_argument("--sidecars", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--train-share", type=float, default=0.7)
    parser.add_argument("--bands", default="low,medium",
                        help="player bands used for fitting; use 'all' for every band")
    args = parser.parse_args()
    sidecars = args.sidecars or args.pilot / "sidecars"
    rows = load_rows(args.pilot, sidecars)
    bands = None if args.bands.strip().lower() == "all" else {
        part.strip() for part in args.bands.split(",") if part.strip()
    }
    if bands is not None:
        rows = [row for row in rows if row["band"] in bands]
    if not rows:
        print("error: no usable decisions", file=sys.stderr)
        return 1
    games = sorted({row["game"] for row in rows})
    rng = random.Random(args.seed)
    rng.shuffle(games)
    cut = max(1, int(len(games) * args.train_share))
    train_games = set(games[:cut])
    train = [row for row in rows if row["game"] in train_games]
    test = [row for row in rows if row["game"] not in train_games]
    thresholds = fit_thresholds(train)
    report = {
        "pilot": str(args.pilot),
        "sidecars": str(sidecars),
        "bands": "all" if bands is None else sorted(bands),
        "games": len(games),
        "decisions": len(rows),
        "split": {"train_games": len(train_games), "test_games": len(games) - len(train_games),
                  "train_decisions": len(train), "test_decisions": len(test)},
        "thresholds": thresholds,
        "train": group_stats(train, thresholds),
        "test": group_stats(test, thresholds),
        "all": group_stats(rows, thresholds),
        "by_band": {
            band: group_stats([row for row in test if row["band"] == band], thresholds)
            for band in ("high", "medium", "low")
        },
        "note": (
            "Bands are distributional, not calibrated probabilities. "
            "Outcome rates are descriptive; decisions within a round are correlated."
        ),
    }
    text = json.dumps(report, ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())