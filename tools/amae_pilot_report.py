#!/usr/bin/env python3
"""Summarize S42 sidecars for the stratified amae-koromo pilot.

The sidecar stores Q values per option, not calibrated probabilities. This
report therefore reports regret (best Q minus chosen Q), chosen-vs-best rank
and top-1 agreement, grouped by the pilot's game category and player band.

    python tools/amae_pilot_report.py \
      --pilot datasets/amae-koromo/pilot \
      --sidecars datasets/amae-koromo/pilot/sidecars
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def load_manifest(pilot: Path) -> dict[str, Any]:
    return json.loads((pilot / "manifest.json").read_text(encoding="utf-8"))


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * (len(ordered) - 1)))]


def summarize_group(rows: list[dict[str, Any]]) -> dict[str, Any]:
    regrets = [row["regret"] for row in rows]
    ranks = Counter(row["rank"] for row in rows)
    decisions = len(rows)
    return {
        "decisions": decisions,
        "mean_regret": round(statistics.fmean(regrets), 4) if regrets else None,
        "median_regret": round(statistics.median(regrets), 4) if regrets else None,
        "p90_regret": round(percentile(regrets, 0.90), 4) if regrets else None,
        "max_regret": round(max(regrets), 4) if regrets else None,
        "top1_share": round(ranks.get(1, 0) / decisions, 4) if decisions else None,
        "top2_share": round((ranks.get(1, 0) + ranks.get(2, 0)) / decisions, 4)
        if decisions else None,
        "mean_chosen_q": round(statistics.fmean(row["chosen_q"] for row in rows), 4)
        if rows else None,
    }


def read_sidecar(path: Path, game: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    players = {
        int(player["seat"]): player
        for player in game.get("players", [])
        if player.get("seat") is not None
    }
    rows: list[dict[str, Any]] = []
    malformed = 0
    for decision in payload.get("decisions", []):
        options = decision.get("options") or {}
        chosen = decision.get("chosen")
        values = [
            (key, float(option["q"]))
            for key, option in options.items()
            if isinstance(option, dict) and isinstance(option.get("q"), (int, float))
            and math.isfinite(float(option["q"]))
        ]
        if len(values) < 2 or chosen not in options:
            malformed += 1
            continue
        chosen_q = float(options[chosen]["q"])
        best_q = max(value for _, value in values)
        rank = 1 + sum(value > chosen_q for _, value in values)
        actor = int(decision.get("actor", -1))
        player = players.get(actor, {})
        parts = chosen.split(":")
        kind = parts[2] if parts[0] == "turn" and len(parts) > 2 else parts[0]
        rows.append({
            "game": payload.get("game_id"),
            "category": game.get("category", "unknown"),
            "actor": actor,
            "band": player.get("band", "unknown"),
            "major": player.get("major"),
            "kind": kind,
            "chosen_q": chosen_q,
            "best_q": best_q,
            "regret": max(0.0, best_q - chosen_q),
            "rank": rank,
            "options": len(values),
        })
    meta = {
        "game_id": payload.get("game_id"),
        "decisions_in_file": len(payload.get("decisions", [])),
        "malformed": malformed,
        "exporter_skipped": (payload.get("exporter") or {}).get("skipped"),
        "approximations": payload.get("approximations") or [],
    }
    return rows, meta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=Path("datasets/amae-koromo/pilot"))
    parser.add_argument("--sidecars", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    sidecars = args.sidecars or args.pilot / "sidecars"
    manifest = load_manifest(args.pilot)
    games = {game["uuid"]: game for game in manifest.get("selected", [])}
    rows: list[dict[str, Any]] = []
    game_meta: list[dict[str, Any]] = []
    missing: list[str] = []
    for uuid, game in games.items():
        path = sidecars / f"{uuid}.json"
        if not path.is_file():
            missing.append(uuid)
            continue
        game_rows, meta = read_sidecar(path, game)
        rows.extend(game_rows)
        game_meta.append(meta)

    by_category = {
        category: summarize_group([row for row in rows if row["category"] == category])
        for category in ("high", "medium", "low", "other")
    }
    by_band = {
        band: summarize_group([row for row in rows if row["band"] == band])
        for band in ("high", "medium", "low", "unknown")
    }
    by_category_band: dict[str, dict[str, Any]] = defaultdict(dict)
    for category in ("high", "medium", "low"):
        for band in ("high", "medium", "low"):
            group = [
                row for row in rows
                if row["category"] == category and row["band"] == band
            ]
            if group:
                by_category_band[category][band] = summarize_group(group)
    by_kind = {
        kind: summarize_group([row for row in rows if row["kind"] == kind])
        for kind in sorted({row["kind"] for row in rows})
    }
    player_rows: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        player_rows[(row["game"], row["actor"])].append(row)
    player_summary: list[dict[str, Any]] = []
    for (game, actor), group in player_rows.items():
        player_summary.append({
            "game": game,
            "actor": actor,
            "category": group[0]["category"],
            "band": group[0]["band"],
            "decisions": len(group),
            "mean_regret": statistics.fmean(row["regret"] for row in group),
            "top1_share": sum(row["rank"] == 1 for row in group) / len(group),
        })
    players_by_band: dict[str, Any] = {}
    for band in ("high", "medium", "low", "unknown"):
        group = [row for row in player_summary if row["band"] == band]
        if not group:
            continue
        players_by_band[band] = {
            "players": len(group),
            "decisions": sum(row["decisions"] for row in group),
            "mean_player_regret": round(statistics.fmean(row["mean_regret"] for row in group), 4),
            "median_player_regret": round(statistics.median(row["mean_regret"] for row in group), 4),
            "mean_player_top1": round(statistics.fmean(row["top1_share"] for row in group), 4),
        }

    skipped = Counter()
    malformed = 0
    for meta in game_meta:
        malformed += int(meta.get("malformed") or 0)
        for key, value in (meta.get("exporter_skipped") or {}).items():
            skipped[key] += int(value or 0)

    report = {
        "pilot": str(args.pilot),
        "sidecars": str(sidecars),
        "games_in_manifest": len(games),
        "games_with_sidecar": len(game_meta),
        "missing_sidecar_count": len(missing),
        "missing_sidecars": missing[:10],
        "decisions": len(rows),
        "sidecar_decisions": sum(int(meta.get("decisions_in_file") or 0) for meta in game_meta),
        "malformed_decisions": malformed,
        "overall": summarize_group(rows),
        "by_category": by_category,
        "by_band": by_band,
        "by_category_band": by_category_band,
        "by_kind": by_kind,
        "players_by_band": players_by_band,
        "games": game_meta,
        "exporter_skipped": dict(skipped),
        "note": "Q is an action-value scale, not a probability; use regret and ranks.",
    }
    text = json.dumps(report, ensure_ascii=False, indent=1)
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())