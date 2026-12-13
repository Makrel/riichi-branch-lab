#!/usr/bin/env python3
"""Calibrate the behavioral temperature of Mortal S42 Q values.

Q from Mortal is an action-value score, not a calibrated probability. This
script fits a single softmax temperature ``tau`` so that
``softmax(Q / tau)`` reproduces the observed human action on the amae pilot:

    tau* = argmin_tau  mean[-log p(chosen | Q, tau)]

The split is by game, not by decision, and uses 5-fold cross-validation, so a
temperature selected on training games is evaluated on unseen games. Top-1
accuracy is independent of tau and is reported as the argmax baseline.

Run with any Python 3.11+ that can read the sidecars (no torch needed):

    python tools/mortal_calibrate.py \
      --pilot datasets/amae-koromo/pilot \
      --out datasets/amae-koromo/pilot/calibration.json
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


def load_manifest(pilot: Path) -> dict[str, Any]:
    return json.loads((pilot / "manifest.json").read_text(encoding="utf-8"))


def load_decisions(pilot: Path, sidecars: Path) -> list[dict[str, Any]]:
    manifest = load_manifest(pilot)
    decisions: list[dict[str, Any]] = []
    for game in manifest.get("selected", []):
        uuid = str(game["uuid"])
        path = sidecars / f"{uuid}.json"
        if not path.is_file():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        players = {
            int(player["seat"]): player
            for player in game.get("players", [])
            if player.get("seat") is not None
        }
        for decision in payload.get("decisions", []):
            options = decision.get("options") or {}
            chosen = decision.get("chosen")
            values = {
                str(key): float(option["q"])
                for key, option in options.items()
                if isinstance(option, dict)
                and isinstance(option.get("q"), (int, float))
                and math.isfinite(float(option["q"]))
            }
            if chosen not in values or len(values) < 2:
                continue
            actor = int(decision.get("actor", -1))
            player = players.get(actor, {})
            decisions.append({
                "game": uuid,
                "category": game.get("category", "unknown"),
                "band": player.get("band", "unknown"),
                "kind": str(chosen).split(":")[2]
                if str(chosen).startswith("turn:") and str(chosen).count(":") >= 2
                else str(chosen).split(":")[0],
                "chosen": chosen,
                "values": values,
            })
    return decisions


def nll(decisions: list[dict[str, Any]], tau: float) -> float:
    if tau <= 0:
        raise ValueError("tau must be positive")
    total = 0.0
    for decision in decisions:
        values = list(decision["values"].values())
        chosen = decision["chosen"]
        maximum = max(values)
        log_z = maximum / tau + math.log(sum(math.exp((value - maximum) / tau) for value in values))
        total += log_z - decision["values"][chosen] / tau
    return total / len(decisions) if decisions else float("nan")


def top1(decisions: list[dict[str, Any]]) -> float:
    if not decisions:
        return float("nan")
    hits = 0
    for decision in decisions:
        values = decision["values"]
        best = max(values.values())
        hits += values[decision["chosen"]] == best
    return hits / len(decisions)


def nll_grid() -> list[float]:
    # Fine near the expected 0.1-2 range; Q scores in the pilot are O(1-10).
    return [0.02 * (1.15 ** index) for index in range(0, 50)]


def fit_tau(decisions: list[dict[str, Any]]) -> tuple[float, float]:
    candidates = [(nll(decisions, tau), tau) for tau in nll_grid()]
    value, tau = min(candidates)
    return tau, value


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * (len(ordered) - 1)))]


def summarize(decisions: list[dict[str, Any]], tau: float) -> dict[str, Any]:
    return {
        "decisions": len(decisions),
        "tau": round(tau, 6),
        "nll": round(nll(decisions, tau), 6),
        "top1": round(top1(decisions), 4),
        "mean_chosen_prob": round(
            statistics.fmean(
                math.exp(-nll([decision], tau)) for decision in decisions
            ),
            6,
        ) if decisions else None,
    }


def cross_validate(decisions: list[dict[str, Any]], seed: int, folds: int) -> dict[str, Any]:
    games = sorted({decision["game"] for decision in decisions})
    rng = random.Random(seed)
    rng.shuffle(games)
    fold_rows: list[dict[str, Any]] = []
    for index in range(folds):
        test_games = set(games[index::folds])
        train = [decision for decision in decisions if decision["game"] not in test_games]
        test = [decision for decision in decisions if decision["game"] in test_games]
        tau, train_nll = fit_tau(train)
        fold_rows.append({
            "fold": index,
            "train_games": len({decision["game"] for decision in train}),
            "test_games": len(test_games),
            "tau": round(tau, 6),
            "train_nll": round(train_nll, 6),
            "test": summarize(test, tau),
        })
    taus = [fold["tau"] for fold in fold_rows]
    return {
        "folds": fold_rows,
        "tau_median": round(statistics.median(taus), 6),
        "tau_min": min(taus),
        "tau_max": max(taus),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=Path("datasets/amae-koromo/pilot"))
    parser.add_argument("--sidecars", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    sidecars = args.sidecars or args.pilot / "sidecars"
    decisions = load_decisions(args.pilot, sidecars)
    if not decisions:
        print("error: no usable decisions", file=__import__("sys").stderr)
        return 1
    tau_all, nll_all = fit_tau(decisions)
    cv = cross_validate(decisions, args.seed, max(2, args.folds))
    by_band = {}
    for band in ("high", "medium", "low", "unknown"):
        group = [decision for decision in decisions if decision["band"] == band]
        if group:
            tau_band, nll_band = fit_tau(group)
            by_band[band] = {
                **summarize(group, tau_all),
                "tau_optimal": round(tau_band, 6),
                "nll_optimal": round(nll_band, 6),
            }
    by_kind = {}
    for kind in sorted({decision["kind"] for decision in decisions}):
        group = [decision for decision in decisions if decision["kind"] == kind]
        tau_kind, nll_kind = fit_tau(group)
        by_kind[kind] = {
            **summarize(group, tau_all),
            "tau_optimal": round(tau_kind, 6),
            "nll_optimal": round(nll_kind, 6),
        }
    report = {
        "pilot": str(args.pilot),
        "sidecars": str(sidecars),
        "games": len({decision["game"] for decision in decisions}),
        "decisions": len(decisions),
        "tau_all": round(tau_all, 6),
        "nll_all": round(nll_all, 6),
        "top1_all": round(top1(decisions), 4),
        "cross_validation": cv,
        "by_band": by_band,
        "by_kind": by_kind,
        "interpretation": (
            "tau is a behavioral softmax temperature, not a calibrated win "
            "probability; top1 does not depend on tau."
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