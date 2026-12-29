#!/usr/bin/env python3
"""Compute proxy/Mortal profiles for the frozen profile-pilot corpus.

The pilot manifest maps each game seat to an account_id, so profiles are
aggregated by account rather than by unstable display name. Each pilot player
is restricted to the games sampled for that account.

Run with the release environment (pyriichi/mahjong):

    release/.venv/Scripts/python.exe tools/mjs_profile_pilot_analyze.py \
      --pilot datasets/amae-koromo/profile-pilot \
      --workers 24 --reference-source proxy \
      --out datasets/amae-koromo/profile-pilot/profile_proxy.json
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))

from riichi_lab.mjlog import GameLog  # noqa: E402
from riichi_lab.profile import (  # noqa: E402
    _merge_player,
    _new_entry,
    _new_quality,
    _profile_round,
    _quality_payload,
    _school_rows,
)
from riichi_lab.schools import resolve_thresholds  # noqa: E402

CATEGORY_ORDER = ("unsuccessful", "average", "successful")


def _worker(spec: tuple[str, int, dict[str, float], str | None, str, str]) -> tuple[str, int, dict[int, dict[str, Any]], str | None]:
    path, round_index, thresholds, mortal_dir, source, uuid = spec
    try:
        result = _profile_round((path, round_index, thresholds, mortal_dir, source))
        return uuid, round_index, result, None
    except Exception as exc:  # noqa: BLE001 - report failed round and continue
        return uuid, round_index, {}, f"{type(exc).__name__}: {exc}"


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * (len(ordered) - 1)))]


def bootstrap_diff(a: list[float], b: list[float], n: int = 5000, seed: int = 42) -> dict[str, Any] | None:
    if not a or not b:
        return None
    rng = random.Random(seed)
    diffs = []
    for _ in range(n):
        sample_a = [a[rng.randrange(len(a))] for _ in a]
        sample_b = [b[rng.randrange(len(b))] for _ in b]
        diffs.append(statistics.fmean(sample_a) - statistics.fmean(sample_b))
    diffs.sort()
    return {
        "diff": round(statistics.fmean(a) - statistics.fmean(b), 4),
        "ci95": [round(diffs[int(0.025 * (n - 1))], 4), round(diffs[int(0.975 * (n - 1))], 4)],
    }


def make_player(account_id: int, meta: dict[str, Any]) -> dict[str, Any]:
    return {
        "account_id": account_id,
        "category": meta.get("category"),
        "level": meta.get("level"),
        "level_id": meta.get("level_id"),
        "score": meta.get("score"),
        "game_ids": set(),
        "decisions": 0,
        "overall": _new_entry(),
        "quality": _new_quality(),
        "situations": {},
    }


def aggregate_category(players: list[dict[str, Any]]) -> dict[str, Any]:
    if not players:
        return {"players": 0, "decisions": 0, "games": 0}
    regrets = [float(p["quality"]["avg_regret"]) for p in players]
    exact = [float(p["quality"]["exact_share"]) for p in players]
    loss = [float(p["quality"]["loss_share"]) for p in players]
    samples = [int(p["quality"]["samples"]) for p in players]
    situation_stats: dict[str, dict[str, Any]] = {}
    for player in players:
        for item in player["situations"]:
            key = item["key"]
            q = item["quality"]
            n = int(q["samples"])
            if n <= 0:
                continue
            acc = situation_stats.setdefault(key, {
                "key": key,
                "label": item["label"],
                "samples": 0,
                "sum_regret": 0.0,
                "exact": 0.0,
                "complex": _is_complex(key),
            })
            acc["samples"] += n
            acc["sum_regret"] += float(q["avg_regret"]) * n
            acc["exact"] += float(q["exact_share"]) * n
    situations = []
    for item in sorted(situation_stats.values(), key=lambda row: (-row["samples"], row["key"])):
        n = item["samples"]
        situations.append({
            "key": item["key"],
            "label": item["label"],
            "samples": n,
            "avg_regret": round(item["sum_regret"] / n, 2) if n else 0.0,
            "exact_share": round(item["exact"] / n, 1) if n else 0.0,
            "complex": item["complex"],
        })
    return {
        "players": len(players),
        "games": sum(int(p["games"]) for p in players),
        "decisions": sum(samples),
        "mean_player_regret": round(statistics.fmean(regrets), 4),
        "median_player_regret": round(statistics.median(regrets), 4),
        "mean_player_exact_share": round(statistics.fmean(exact), 2),
        "mean_player_loss_share": round(statistics.fmean(loss), 2),
        "min_player_decisions": min(samples),
        "max_player_decisions": max(samples),
        "situations": situations,
    }


def _is_complex(key: str) -> bool:
    parts = key.split(":")
    if parts[0] == "turn" and len(parts) >= 5:
        threat, shanten = parts[2], parts[3]
        return threat != "none" or shanten != "tenpai"
    if parts[0] == "call":
        return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", type=Path, default=ROOT / "datasets/amae-koromo/profile-pilot")
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--reference-source", choices=("proxy", "mortal", "auto"), default="proxy")
    parser.add_argument("--mortal-dir", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--game-list", type=Path, default=None,
                        help="text file with selected game UUIDs or mjlog paths")
    args = parser.parse_args()
    started = time.monotonic()
    manifest = json.loads((args.pilot / "manifest.json").read_text(encoding="utf-8"))
    games = manifest.get("selected", [])
    if args.limit:
        games = games[: args.limit]
    if args.game_list:
        wanted = {
            Path(line.strip()).stem
            for line in args.game_list.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        games = [game for game in games if str(game.get("uuid")) in wanted]
    selected_uuids = {str(game["uuid"]) for game in games}
    target_info: dict[int, dict[str, Any]] = {}
    member_games: dict[int, set[str]] = {}
    for category in CATEGORY_ORDER:
        for item in manifest.get("pilot_accounts", {}).get(category, []):
            account_id = int(item["account_id"])
            member = {str(uuid) for uuid in item.get("sampled_games", [])}
            if not (member & selected_uuids):
                continue
            target_info[account_id] = {
                "account_id": account_id,
                "category": category,
                "level": item.get("level"),
                "level_id": item.get("level_id"),
                "score": item.get("score"),
            }
            member_games[account_id] = member
    accounts: dict[int, dict[str, Any]] = {
        account_id: make_player(account_id, meta)
        for account_id, meta in target_info.items()
    }
    game_seat_accounts: dict[str, dict[int, int]] = {}
    jobs: list[tuple[str, int, dict[str, float], str | None, str, str]] = []
    thresholds = resolve_thresholds(None)
    mortal_dir = str(args.mortal_dir or args.pilot / "sidecars") if args.reference_source != "proxy" else None
    for game_meta in games:
        uuid = str(game_meta["uuid"])
        path = args.pilot / "mjlog" / f"{uuid}.mjlog"
        if not path.is_file():
            continue
        seat_map = {
            int(player["seat"]): int(player["account_id"])
            for player in game_meta.get("players", [])
            if player.get("seat") is not None and player.get("account_id") is not None
        }
        game_seat_accounts[uuid] = seat_map
        for account_id in seat_map.values():
            if account_id in accounts and uuid in member_games.get(account_id, set()):
                accounts[account_id]["game_ids"].add(uuid)
        try:
            game = GameLog.load(path)
        except Exception:
            continue
        for round_index in range(len(game.rounds)):
            jobs.append((str(path), round_index, thresholds, mortal_dir, args.reference_source, uuid))

    results = []
    errors = 0
    if args.workers <= 1:
        for job in jobs:
            result = _worker(job)
            if result[3]:
                errors += 1
                print(f"round error {result[0]} r{result[1]}: {result[3]}", file=sys.stderr)
            else:
                results.append(result)
    else:
        with ProcessPoolExecutor(max_workers=args.workers) as executor:
            for index, result in enumerate(executor.map(_worker, jobs, chunksize=4), start=1):
                if index % 500 == 0:
                    elapsed = time.monotonic() - started
                    print(f"profile jobs {index}/{len(jobs)} ({elapsed:.0f}s)", file=sys.stderr, flush=True)
                if result[3]:
                    errors += 1
                    if errors <= 20:
                        print(f"round error {result[0]} r{result[1]}: {result[3]}", file=sys.stderr)
                    continue
                results.append(result)

    for uuid, round_index, round_players, _ in results:
        seat_map = game_seat_accounts.get(uuid, {})
        for seat, source in round_players.items():
            account_id = seat_map.get(int(seat))
            if account_id is None or account_id not in accounts:
                continue
            if uuid not in member_games.get(account_id, set()):
                continue
            _merge_player(accounts[account_id], source)

    players: list[dict[str, Any]] = []
    for account_id in sorted(accounts):
        data = accounts[account_id]
        situations = []
        for item in data["situations"].values():
            situations.append({
                "key": item["key"],
                "label": item["label"],
                "decisions": item["entry"]["decisions"],
                "quality": _quality_payload(item["quality"]),
                "top": _school_rows(item["entry"], top=5),
            })
        situations.sort(key=lambda item: (-item["decisions"], item["label"]))
        players.append({
            "account_id": account_id,
            "category": data["category"],
            "level": data["level"],
            "level_id": data["level_id"],
            "score": data["score"],
            "games": len(data["game_ids"]),
            "decisions": data["decisions"],
            "quality": _quality_payload(data["quality"]),
            "overall": _school_rows(data["overall"]),
            "top": _school_rows(data["overall"], top=5),
            "situations": situations,
        })

    by_category = {}
    for category in CATEGORY_ORDER:
        subset = [p for p in players if p["category"] == category]
        by_category[category] = aggregate_category(subset)
    regret_values = {
        cat: [float(p["quality"]["avg_regret"]) for p in players if p["category"] == cat]
        for cat in CATEGORY_ORDER
    }
    comparisons = {}
    for left, right in (("unsuccessful", "average"), ("average", "successful"), ("unsuccessful", "successful")):
        comparisons[f"{left}_minus_{right}"] = bootstrap_diff(regret_values[left], regret_values[right])
    report = {
        "pilot": str(args.pilot),
        "reference_source": args.reference_source,
        "mortal_dir": mortal_dir,
        "games_requested": len(games),
        "games_with_mjlog": len(game_seat_accounts),
        "round_jobs": len(jobs),
        "round_errors": errors,
        "players": len(players),
        "by_category": by_category,
        "comparisons": comparisons,
        "players_detail": players,
        "elapsed_seconds": round(time.monotonic() - started, 2),
    }
    text = json.dumps(report, ensure_ascii=False, indent=1)
    out = args.out
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
    summary = {
        "pilot": str(args.pilot),
        "reference_source": args.reference_source,
        "games_requested": len(games),
        "games_with_mjlog": len(game_seat_accounts),
        "round_jobs": len(jobs),
        "round_errors": errors,
        "players": len(players),
        "by_category": {
            cat: {key: value for key, value in item.items() if key != "situations"}
            for cat, item in by_category.items()
        },
        "comparisons": comparisons,
        "elapsed_seconds": report["elapsed_seconds"],
        "out": str(out) if out else None,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
