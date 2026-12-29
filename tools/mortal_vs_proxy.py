#!/usr/bin/env python3
"""Compare Mortal-S42 and akochan-proxy references on actual pilot decisions.

The two references use different scales, so the report focuses on:
  - whether they choose the same best option;
  - rank/regret differences for the same option set;
  - Spearman correlation of option values.

Only decisions covered by both the project proxy evaluation and the offline
sidecar are compared. This is a validation report, not a claim that Q is a
probability or that either model is ground truth.

Run with the release environment (pyriichi/mahjong required):

    release/.venv/Scripts/python.exe tools/mortal_vs_proxy.py \
      --pilot datasets/amae-koromo/pilot --limit 20
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))

from riichi_lab.mjlog import GameLog  # noqa: E402
from riichi_lab.mortal_review import load_mortal_review_for_game  # noqa: E402
from riichi_lab.replay import ReplayAnalyzer  # noqa: E402


def option_evaluations(option: dict[str, Any]) -> list[dict[str, Any]]:
    payload = option.get("payload") or {}
    if payload.get("evaluations"):
        return list(payload["evaluations"])
    if payload.get("evaluation"):
        return [payload["evaluation"]]
    return []


def best_ref(references: dict[str, dict[str, Any]]) -> tuple[str | None, float]:
    if not references:
        return None, float("nan")
    best = max(references, key=lambda oid: (references[oid]["ev"], oid))
    return best, float(references[best]["ev"])


def rank_in(values: dict[str, float], key: str) -> int:
    value = values[key]
    return 1 + sum(other > value for other in values.values())


def top_set(values: dict[str, float]) -> set[str]:
    if not values:
        return set()
    best = max(values.values())
    return {oid for oid, value in values.items() if value == best}


def spearman(pairs: list[tuple[float, float]]) -> float | None:
    if len(pairs) < 3:
        return None
    x = [pair[0] for pair in pairs]
    y = [pair[1] for pair in pairs]
    xr = {index: 1 + sum(value > x[index] for value in x) for index in range(len(x))}
    yr = {index: 1 + sum(value > y[index] for value in y) for index in range(len(y))}
    mx = statistics.fmean(xr.values())
    my = statistics.fmean(yr.values())
    numerator = sum((xr[i] - mx) * (yr[i] - my) for i in range(len(pairs)))
    dx = math.sqrt(sum((xr[i] - mx) ** 2 for i in range(len(pairs))))
    dy = math.sqrt(sum((yr[i] - my) ** 2 for i in range(len(pairs))))
    return numerator / (dx * dy) if dx and dy else None


def collect_game(game: GameLog, review: Any, analyzer: ReplayAnalyzer,
                 game_meta: dict[str, Any]) -> list[dict[str, Any]]:
    players = {int(item["seat"]): item for item in game_meta.get("players", [])
               if item.get("seat") is not None}
    rows: list[dict[str, Any]] = []
    for round_index in range(len(game.rounds)):
        try:
            timeline = analyzer.timeline(game, round_index)
        except Exception:
            continue
        for frame in timeline.frames:
            try:
                state = analyzer.branch_state(
                    game, round_index, frame.index, [],
                    reference_source="proxy",
                )
            except Exception:
                continue
            by_actor: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
            proxy_by_actor: dict[int, dict[str, float]] = defaultdict(dict)
            for option in state.get("options", []):
                for evaluation in option_evaluations(option):
                    actor = evaluation.get("actor")
                    reference = evaluation.get("reference") or {}
                    if actor is None or reference.get("model") != "akochan-ev-proxy":
                        continue
                    if not isinstance(reference.get("ev"), (int, float)):
                        continue
                    option_id = option.get("id")
                    if not option_id:
                        continue
                    proxy_by_actor[actor][option_id] = float(reference["ev"])
                    by_actor[actor][option_id] = reference
            for actor, proxy_values in proxy_by_actor.items():
                decision = review.decision(round_index, frame.event_index, actor)
                if decision is None:
                    continue
                mortal_values: dict[str, float] = {}
                for option_id in proxy_values:
                    payload = review.reference_payload(
                        round_index, frame.event_index, actor, option_id
                    )
                    if payload is not None:
                        mortal_values[option_id] = float(payload["ev"])
                common = sorted(set(proxy_values) & set(mortal_values))
                if len(common) < 2:
                    continue
                proxy_common = {oid: proxy_values[oid] for oid in common}
                mortal_common = {oid: mortal_values[oid] for oid in common}
                proxy_best, proxy_best_value = best_ref({
                    oid: {"ev": proxy_common[oid]} for oid in common
                })
                mortal_best, mortal_best_value = best_ref({
                    oid: {"ev": mortal_common[oid]} for oid in common
                })
                if proxy_best is None or mortal_best is None:
                    continue
                same_best = bool(top_set(proxy_common) & top_set(mortal_common))
                player = players.get(actor, {})
                rows.append({
                    "game": game.game_id,
                    "round": round_index,
                    "event_index": frame.event_index,
                    "actor": actor,
                    "band": player.get("band", "unknown"),
                    "category": game_meta.get("category", "unknown"),
                    "kind": str(decision.best()[0]).split(":")[2]
                    if decision.best()[0].startswith("turn:") and decision.best()[0].count(":") >= 2
                    else str(decision.best()[0]).split(":")[0],
                    "options": len(common),
                    "proxy_best": proxy_best,
                    "mortal_best": mortal_best,
                    "same_best": same_best,
                    "proxy_best_set": sorted(top_set(proxy_common)),
                    "mortal_best_set": sorted(top_set(mortal_common)),
                    "proxy_best_value": round(proxy_best_value, 4),
                    "mortal_best_value": round(mortal_best_value, 4),
                    "proxy_rank_of_mortal": rank_in(proxy_common, mortal_best),
                    "mortal_rank_of_proxy": rank_in(mortal_common, proxy_best),
                    "spearman": spearman([
                        (proxy_common[oid], mortal_common[oid]) for oid in common
                    ]),
                })
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"decisions": 0}
    same = sum(bool(row["same_best"]) for row in rows)
    correlations = [row["spearman"] for row in rows if row["spearman"] is not None]
    return {
        "decisions": len(rows),
        "same_best": same,
        "same_best_share": round(same / len(rows), 4),
        "mean_rank_of_mortal_best_in_proxy": round(
            statistics.fmean(row["proxy_rank_of_mortal"] for row in rows), 4
        ),
        "mean_rank_of_proxy_best_in_mortal": round(
            statistics.fmean(row["mortal_rank_of_proxy"] for row in rows), 4
        ),
        "mean_spearman": round(statistics.fmean(correlations), 4) if correlations else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=Path("datasets/amae-koromo/pilot"))
    parser.add_argument("--sidecars", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=20, help="max games; 0 means all")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    pilot = args.pilot
    sidecars = args.sidecars or pilot / "sidecars"
    manifest = json.loads((pilot / "manifest.json").read_text(encoding="utf-8"))
    games = manifest.get("selected", [])
    if args.limit:
        games = games[: args.limit]
    analyzer = ReplayAnalyzer(cache_size=3)
    rows: list[dict[str, Any]] = []
    missing = 0
    for game_meta in games:
        uuid = str(game_meta["uuid"])
        mjlog = pilot / "mjlog" / f"{uuid}.mjlog"
        if not mjlog.is_file():
            missing += 1
            continue
        review = load_mortal_review_for_game(uuid, sidecars)
        if review is None:
            missing += 1
            continue
        game = GameLog.load(mjlog)
        rows.extend(collect_game(game, review, analyzer, game_meta))
    by_band = {
        band: summarize([row for row in rows if row["band"] == band])
        for band in ("high", "medium", "low", "unknown")
    }
    by_kind = {
        kind: summarize([row for row in rows if row["kind"] == kind])
        for kind in sorted({row["kind"] for row in rows})
    }
    by_category = {
        category: summarize([row for row in rows if row["category"] == category])
        for category in ("high", "medium", "low", "unknown")
    }
    report = {
        "pilot": str(pilot),
        "games_requested": len(games),
        "games_missing": missing,
        "overall": summarize(rows),
        "by_band": by_band,
        "by_category": by_category,
        "by_kind": by_kind,
        "decisions": rows,
        "note": "Different scales: compare same_best, ranks and Spearman, not raw EV.",
    }
    text = json.dumps(report, ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0 if rows else 1


if __name__ == "__main__":
    raise SystemExit(main())