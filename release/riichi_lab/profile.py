"""Pointwise style and decision-quality profiles.

Step A of the goal: instead of one integral "school compliance", classify every
actual decision into a situation bucket (turn phase, threat, shanten, price,
call type) and record which schools call the actual move best/allowed.

Step B: every discard evaluation carries a reference EV (akochan proxy) and
``regret = best_ev - chosen_ev``. The profile aggregates this residual by
player and by situation, so a player's style and decision quality can be read
together.

This is descriptive: the reference is a heuristic EV proxy, not Mortal and not
a counterfactual oracle. See docs/06-goal-and-roadmap.md.
"""
from __future__ import annotations

import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from pyriichi.rules import GamePhase

from .calls import evaluate_call_options
from .compliance import _frame_call_evaluations, thresholds_hash
from .engine import turn_options
from .mjlog import GameLog
from .mortal_review import load_mortal_review_for_game
from .replay import build_timeline
from .schools import SCHOOL_DEFS, evaluate_options, resolve_thresholds

PHASE_LABELS = {"early": "начало", "mid": "середина", "late": "конец"}
THREAT_LABELS = {
    "none": "нет угроз",
    "open": "открытая",
    "riichi": "риичи",
    "riichi_open": "риичи+открытая",
    "multi": "несколько риичи",
    "other": "прочее",
}
SHANTEN_LABELS = {"tenpai": "темпай", "1sh": "1-шантен", "2plus": "2+ шантен"}
PRICE_LABELS = {"cheap": "дешёвая", "value": "ценная"}
CALL_LABELS = {
    "pass": "пас", "ron": "рон", "pon": "пон", "chi": "чи", "kan": "кан",
}


def _new_entry() -> dict[str, Any]:
    return {"decisions": 0, "matches": Counter(), "accepted": Counter()}


def _new_quality() -> dict[str, float]:
    return {"samples": 0, "sum_regret": 0.0, "exact": 0, "loss": 0, "max_regret": 0.0}


def _merge_entry(target: dict[str, Any], source: dict[str, Any]) -> None:
    target["decisions"] += source["decisions"]
    target["matches"].update(source["matches"])
    target["accepted"].update(source["accepted"])


def _merge_quality(target: dict[str, float], source: dict[str, float]) -> None:
    for key in ("samples", "exact", "loss"):
        target[key] += source[key]
    target["sum_regret"] += source["sum_regret"]
    target["max_regret"] = max(target["max_regret"], source["max_regret"])


def _count_evaluation(entry: dict[str, Any], evaluation: dict[str, Any]) -> bool:
    schools = evaluation.get("schools") or {}
    if not schools:
        return False
    entry["decisions"] += 1
    for school in SCHOOL_DEFS:
        verdict = schools.get(school["id"], {}).get("verdict")
        if verdict == "best":
            entry["matches"][school["id"]] += 1
            entry["accepted"][school["id"]] += 1
        elif verdict == "allowed":
            entry["accepted"][school["id"]] += 1
    return True


def _add_quality(quality: dict[str, float], evaluation: dict[str, Any]) -> None:
    reference = evaluation.get("reference") or {}
    if "regret" not in reference:
        return
    regret = max(0.0, float(reference.get("regret") or 0.0))
    quality["samples"] += 1
    quality["sum_regret"] += regret
    quality["max_regret"] = max(quality["max_regret"], regret)
    threshold = reference.get("exact_threshold", 0.5)
    if threshold is not None:
        if regret <= float(threshold):
            quality["exact"] += 1
        else:
            quality["loss"] += 1


def _phase(turn: int) -> str:
    if turn <= 6:
        return "early"
    if turn <= 12:
        return "mid"
    return "late"


def _threat_key(label: str) -> str:
    if "нет" in label:
        return "none"
    if "риичи" in label and "открыт" in label:
        return "riichi_open"
    if "риичи" in label and ("×" in label or "," in label):
        return "multi"
    if "риичи" in label:
        return "riichi"
    if "открыт" in label:
        return "open"
    return "other"


def _situation(criteria: dict[str, Any], is_call: bool = False,
               call_kind: str = "") -> tuple[str, str]:
    turn = int(criteria.get("turn") or 0)
    phase = _phase(turn)
    threat = _threat_key(str(criteria.get("threat") or ""))
    shanten = int(criteria.get("shanten", 99))
    sh = "tenpai" if shanten <= 0 else "1sh" if shanten == 1 else "2plus"
    price = "value" if int(criteria.get("min_points") or 0) >= 5200 else "cheap"
    if is_call:
        kind = call_kind or str(criteria.get("kind") or "call")
        key = f"call:{kind}:{phase}:{threat}"
        label = f"{CALL_LABELS.get(kind, kind)} · {PHASE_LABELS[phase]} · {THREAT_LABELS[threat]}"
        return key, label
    key = f"turn:{phase}:{threat}:{sh}:{price}"
    label = (
        f"ход · {PHASE_LABELS[phase]} · {THREAT_LABELS[threat]} · "
        f"{SHANTEN_LABELS[sh]} · {PRICE_LABELS[price]}"
    )
    return key, label


def _quality_payload(quality: dict[str, float]) -> dict[str, Any]:
    samples = int(quality["samples"])
    return {
        "samples": samples,
        "avg_regret": round(quality["sum_regret"] / samples, 1) if samples else 0.0,
        "max_regret": round(quality["max_regret"], 1),
        "exact_share": round(100.0 * quality["exact"] / samples, 1) if samples else 0.0,
        "loss_share": round(100.0 * quality["loss"] / samples, 1) if samples else 0.0,
    }


def _school_rows(entry: dict[str, Any], top: int | None = None) -> list[dict[str, Any]]:
    decisions = entry["decisions"]
    rows = []
    for school in SCHOOL_DEFS:
        matches = entry["matches"].get(school["id"], 0)
        accepted = entry["accepted"].get(school["id"], 0)
        rows.append(
            {
                "id": school["id"],
                "name": school["name"],
                "short": school["short"],
                "glyph": school["glyph"],
                "color": school["color"],
                "matches": matches,
                "accepted": accepted,
                "percent": round(100.0 * matches / decisions, 1) if decisions else 0.0,
                "accepted_percent": round(100.0 * accepted / decisions, 1) if decisions else 0.0,
            }
        )
    rows.sort(key=lambda item: (-item["percent"], -item["matches"], item["name"]))
    return rows[:top] if top else rows


def _empty_player(game: GameLog, player: int) -> dict[str, Any]:
    info = game.players[player] if player < len(game.players) else {}
    return {
        "player": player,
        "name": info.get("name") or game.names[player],
        "dan": info.get("dan"),
        "rate": info.get("rate"),
        "game_ids": {game.game_id},
        "decisions": 0,
        "overall": _new_entry(),
        "quality": _new_quality(),
        "situations": {},
    }


def _situation_entry(player: dict[str, Any], key: str, label: str) -> dict[str, Any]:
    situations = player["situations"]
    if key not in situations:
        situations[key] = {
            "key": key,
            "label": label,
            "entry": _new_entry(),
            "quality": _new_quality(),
        }
    return situations[key]


def _merge_player(target: dict[str, Any], source: dict[str, Any]) -> None:
    target["game_ids"] |= source["game_ids"]
    target["decisions"] += source["decisions"]
    _merge_entry(target["overall"], source["overall"])
    _merge_quality(target["quality"], source["quality"])
    for key, item in source["situations"].items():
        dest = target["situations"].setdefault(
            key,
            {"key": key, "label": item["label"], "entry": _new_entry(), "quality": _new_quality()},
        )
        _merge_entry(dest["entry"], item["entry"])
        _merge_quality(dest["quality"], item["quality"])


def _profile_round(args: tuple[str, int, dict[str, float], str | None, str]) -> dict[int, dict[str, Any]]:
    path, round_index, thresholds, mortal_dir, reference_source = args
    game = GameLog.load(path)
    try:
        mortal = load_mortal_review_for_game(game.game_id, mortal_dir)
    except Exception:
        # A broken optional sidecar must not break the existing proxy mode.
        mortal = None
    timeline = build_timeline(game, round_index)
    players: dict[int, dict[str, Any]] = {}

    def ensure(player: int) -> dict[str, Any]:
        if player not in players:
            players[player] = _empty_player(game, player)
        return players[player]

    for frame in timeline.frames:
        engine = frame.engine
        if engine._phase != GamePhase.PLAYING:
            continue
        options = turn_options(engine)
        if not options or frame.realized is None:
            continue
        realized = next((option for option in options if option.id == frame.realized), None)
        if realized is None:
            continue

        if frame.kind == "turn":
            if not any(option.kind in {"discard", "riichi"} for option in options):
                continue
            if engine._hands[engine._current_player].is_riichi:
                continue
            evaluate_options(
                engine, options, thresholds,
                mortal_review=mortal,
                round_index=round_index,
                event_index=frame.event_index,
                reference_source=reference_source,
            )
            actual = next((option for option in options if option.id == frame.realized), None)
            evaluation = actual.payload.get("evaluation") if actual else None
            if not evaluation or not evaluation.get("criteria"):
                continue
            player = ensure(engine._current_player)
            key, label = _situation(evaluation["criteria"])
            if not _count_evaluation(player["overall"], evaluation):
                continue
            player["decisions"] += 1
            _add_quality(player["quality"], evaluation)
            item = _situation_entry(player, key, label)
            _count_evaluation(item["entry"], evaluation)
            _add_quality(item["quality"], evaluation)
            continue

        if frame.kind == "call":
            evaluate_call_options(
                engine, options, thresholds,
                mortal_review=mortal,
                round_index=round_index,
                event_index=frame.event_index,
                reference_source=reference_source,
            )
            pass_by_actor, calls_by_actor = _frame_call_evaluations(options)
            responses = (realized.payload or {}).get("responses", {}) if realized else {}
            riichi_players = {
                actor for actor, hand in enumerate(engine._hands) if hand.is_riichi
            }
            for actor in sorted(set(pass_by_actor) | set(calls_by_actor)):
                if actor in riichi_players:
                    continue
                if str(actor) in responses:
                    calls = calls_by_actor.get(actor, {})
                    evaluation = calls.get(realized.id)
                    if evaluation is None:
                        kind = responses[str(actor)].get("kind")
                        evaluation = next(
                            (item for item in calls.values()
                             if item.get("criteria", {}).get("kind") == kind),
                            None,
                        )
                else:
                    evaluation = pass_by_actor.get(actor)
                if not evaluation or not evaluation.get("criteria"):
                    continue
                player = ensure(actor)
                kind = str(evaluation["criteria"].get("kind") or "")
                key, label = _situation(evaluation["criteria"], is_call=True, call_kind=kind)
                if not _count_evaluation(player["overall"], evaluation):
                    continue
                player["decisions"] += 1
                _add_quality(player["quality"], evaluation)
                item = _situation_entry(player, key, label)
                _count_evaluation(item["entry"], evaluation)
                _add_quality(item["quality"], evaluation)
    return players


def compute_style_profile(paths: list[str | Path], thresholds: dict[str, Any],
                          workers: int = 4, *,
                          mortal_dir: str | Path | None = None,
                          reference_source: str = "proxy") -> dict[str, Any]:
    started = time.perf_counter()
    resolved = [Path(path) for path in paths]
    mortal_dir_str = str(mortal_dir) if mortal_dir else None
    jobs: list[tuple[str, int, dict[str, float], str | None, str]] = []
    for path in resolved:
        game = GameLog.load(path)
        for round_index in range(len(game.rounds)):
            jobs.append((str(path), round_index, thresholds, mortal_dir_str, reference_source))
    merged: dict[str, dict[str, Any]] = {}
    for path in resolved:
        game = GameLog.load(path)
        for player in range(4):
            info = _empty_player(game, player)
            key = info["name"]
            if key not in merged:
                merged[key] = info
            else:
                _merge_player(merged[key], info)

    def consume(round_players: dict[int, dict[str, Any]]) -> None:
        # The worker does not know the source file; names are the join key.
        for source in round_players.values():
            key = source["name"]
            if key not in merged:
                merged[key] = source
            else:
                _merge_player(merged[key], source)

    if jobs:
        if workers <= 1:
            for job in jobs:
                consume(_profile_round(job))
        else:
            try:
                with ProcessPoolExecutor(max_workers=max(1, min(workers, len(jobs)))) as executor:
                    for result in executor.map(_profile_round, jobs):
                        consume(result)
            except Exception:
                for job in jobs:
                    consume(_profile_round(job))

    players = []
    for data in merged.values():
        situations = []
        for item in data["situations"].values():
            situations.append(
                {
                    "key": item["key"],
                    "label": item["label"],
                    "decisions": item["entry"]["decisions"],
                    "top": _school_rows(item["entry"], top=5),
                    "quality": _quality_payload(item["quality"]),
                }
            )
        situations.sort(key=lambda item: (-item["decisions"], item["label"]))
        players.append(
            {
                "player": data["player"],
                "name": data["name"],
                "dan": data["dan"],
                "rate": data["rate"],
                "games": len(data["game_ids"]),
                "decisions": data["decisions"],
                "overall": _school_rows(data["overall"]),
                "top": _school_rows(data["overall"], top=5),
                "quality": _quality_payload(data["quality"]),
                "situations": situations,
            }
        )
    players.sort(key=lambda item: (-item["decisions"], item["name"]))
    return {
        "file": resolved[0].name if len(resolved) == 1 else "archive",
        "games": len(resolved),
        "rounds": len(jobs),
        "players": players,
        "thresholds_hash": thresholds_hash(thresholds),
        "elapsed": round(time.perf_counter() - started, 2),
    }