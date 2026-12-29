#!/usr/bin/env python3
"""Calibrate a distributional exact-decision threshold for Mortal-S42 profiles.

The verdict bands use exact=0 (Q maximum), allowed=p90, risky=p95. Profiles
also report ``exact_share`` / ``loss_share``; using the proxy's 0.5 EV scale on
Q-regret would mix incompatible units. This tool fits a separate tolerance:
``exact_threshold`` = p75 of human Q regret on train games, evaluated on
holdout games. It is descriptive, not a probability calibration.

Run with the release environment:

    release/.venv/Scripts/python.exe tools/mortal_exact_calibrate.py \
      --pilot datasets/amae-koromo/sample1000 \
      --out datasets/amae-koromo/sample1000/exact_calibration.json
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from mortal_verdict_calibrate import load_rows, percentile  # noqa: E402


def fit_exact_threshold(regrets: list[float], quantile: float) -> float:
    if not regrets:
        raise ValueError("no regrets to calibrate")
    if not 0.0 < quantile < 1.0:
        raise ValueError("quantile must be in (0, 1)")
    return round(percentile(regrets, quantile), 4)


def exact_share(regrets: list[float], threshold: float) -> float | None:
    if not regrets:
        return None
    return round(sum(value <= threshold for value in regrets) / len(regrets), 4)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=Path("datasets/amae-koromo/sample1000"))
    parser.add_argument("--sidecars", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--quantile", type=float, default=0.75)
    parser.add_argument("--train-share", type=float, default=0.7)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    sidecars = args.sidecars or args.pilot / "sidecars"
    rows = load_rows(args.pilot, sidecars)
    if not rows:
        print("error: no usable decisions", file=sys.stderr)
        return 1
    games = sorted({row["game"] for row in rows})
    rng = random.Random(args.seed)
    rng.shuffle(games)
    cut = max(1, int(len(games) * args.train_share))
    train_games = set(games[:cut])
    train_regrets = [row["regret"] for row in rows if row["game"] in train_games]
    test_regrets = [row["regret"] for row in rows if row["game"] not in train_games]
    threshold = fit_exact_threshold(train_regrets, args.quantile)
    report: dict[str, Any] = {
        "pilot": str(args.pilot),
        "sidecars": str(sidecars),
        "games": len(games),
        "decisions": len(rows),
        "quantile": args.quantile,
        "split": {
            "train_games": len(train_games),
            "test_games": len(games) - len(train_games),
            "train_decisions": len(train_regrets),
            "test_decisions": len(test_regrets),
        },
        "threshold": threshold,
        "train_exact_share": exact_share(train_regrets, threshold),
        "test_exact_share": exact_share(test_regrets, threshold),
        "note": (
            "Distributional profile tolerance, not a probability calibration; "
            "decisions within a round are correlated. Use the verdict bands "
            "(best/allowed/risky/forbidden) for UI verdicts."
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
