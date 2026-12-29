from __future__ import annotations

import pickle
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyriichi.hand import Meld, MeldType
from pyriichi.rules import GameAction, GamePhase, RuleEngine

from .engine import (
    ActionSpec,
    apply_action,
    build_round_engine,
    call_options,
    clean_win_points,
    clone_engine,
    dora_breakdown,
    kuikae_forbidden_types,
    replenish_live_wall,
    result_payload,
    state_payload,
    turn_options,
)
from .mjlog import GameLog, tile_from_id, tile_key

CALL_KIND = {
    "Chi": "chi",
    "Pon": "pon",
    "KaKan": "kan",
    "MinKan": "kan",
    "AnKan": "ankan",
}
RELEVANT_TAGS = {"DRAW", "DISCARD", "CALL", "REACH", "AGARI", "RYUUKYOKU"}
CALL_ACTIONS = {GameAction.RON, GameAction.PON, GameAction.CHI, GameAction.PASS}

PREDICTION_CALL_KINDS = {"ron", "pon", "chi", "kan"}
PREDICTION_NODE_LIMIT = 72
PREDICTION_MAX_STEPS = 26


@dataclass
class DecisionFrame:
    index: int
    kind: str
    event_index: int
    description: str
    engine: RuleEngine
    options: list[ActionSpec]
    realized: str | None

    def summary(self) -> dict[str, Any]:
        realized = next((option for option in self.options if option.id == self.realized), None)
        return {
            "index": self.index,
            "kind": self.kind,
            "event_index": self.event_index,
            "description": self.description,
            "actor": realized.actor if realized else None,
            "realized": self.realized,
            "realized_label": realized.label if realized else None,
            "option_count": len(self.options),
            "terminal": self.engine._phase != GamePhase.PLAYING,
        }


@dataclass
class RoundTimeline:
    game: GameLog
    round_index: int
    frames: list[DecisionFrame]


def _next_relevant(events: list[dict[str, Any]], start: int) -> int | None:
    for index in range(start, len(events)):
        tag = events[index]["tag"]
        if tag in RELEVANT_TAGS and not (tag == "REACH" and events[index]["data"]["step"] > 1):
            return index
    return None


def _find_tile(tiles: list[Any], key: str) -> Any | None:
    return next((tile for tile in tiles if tile_key(tile) == key), None)


def _pop_hand_tile(hand: Any, wanted: Any) -> Any:
    """Remove the exact physical tile, preserving red-five identity.

    pyriichi's Tile.__eq__ intentionally compares only suit/rank, so
    Hand.chi/Hand.pon can remove a red five instead of a normal five (or vice
    versa) when both are present. MJS/Tenhou call events carry the exact
    physical tile ids, so replay removes tiles by their red-aware key.
    """
    key = tile_key(wanted)
    for index, tile in enumerate(hand._tiles):
        if tile_key(tile) == key:
            return hand._tiles.pop(index)
    raise ValueError(f"Tile {key} is missing from caller's hand")


def _append_hand_meld(hand: Any, meld: Meld) -> None:
    hand._melds.append(meld)
    hand._tile_counts_cache = None
    hand._tenpai_discards = hand.calculate_tenpai_discards()
    hand._last_drawn_tile = None


def _hand_chi(hand: Any, called_tile: Any, sequence: list[Any], called_from: int) -> None:
    if not hand.can_chi(called_tile, 0):
        raise ValueError("cannot_chi_tile")
    consumed = [_pop_hand_tile(hand, tile) for tile in sequence]
    meld = Meld(
        MeldType.CHI_MELD,
        consumed + [called_tile],
        called_tile=called_tile,
        called_from=called_from,
    )
    _append_hand_meld(hand, meld)


def _hand_pon(hand: Any, called_tile: Any, consumed: list[Any], called_from: int) -> None:
    if not hand.can_pon(called_tile):
        raise ValueError("cannot_pon_tile")
    tiles = [_pop_hand_tile(hand, tile) for tile in consumed]
    meld = Meld(
        MeldType.PON_MELD,
        tiles + [called_tile],
        called_tile=called_tile,
        called_from=called_from,
    )
    _append_hand_meld(hand, meld)


def _take_tile(pool: list[Any], expected_id: int) -> Any:
    expected = tile_from_id(expected_id)
    for index, tile in enumerate(pool):
        if (tile.suit, tile.rank) == (expected.suit, expected.rank):
            return pool.pop(index)
    raise ValueError(f"Tile {tile_key(expected)} is missing from the reconstructed wall")


def _set_turn_actions(engine: RuleEngine, actor: int) -> None:
    engine._current_player = actor
    engine._waiting_for_actions = {actor: engine._calculate_turn_actions(actor)}
    engine._incoming_actions = {}


def _has_call_window(engine: RuleEngine) -> bool:
    return any(action in CALL_ACTIONS for actions in engine.waiting_for_actions.values() for action in actions)


def _mark_passed_ron(engine: RuleEngine, declared: set[int]) -> None:
    for player, actions in engine.waiting_for_actions.items():
        if GameAction.RON in actions and player not in declared:
            engine._furiten_temp[player] = True
            engine._furiten_temp_round[player] = engine._turn_count
            if engine._hands[player].is_riichi:
                engine._furiten_permanent[player] = True


def _record_draw(engine: RuleEngine, data: dict[str, Any], rinshan: bool) -> None:
    if _has_call_window(engine):
        _mark_passed_ron(engine, set())
        engine._waiting_for_actions = {}
        engine._incoming_actions = {}
    actor = data["player"]
    tile_set = engine._tile_set
    live_before = int(getattr(engine, "_lab_live_draws", 0))
    pool = tile_set._rinshan_tiles if rinshan else tile_set._tiles
    tile = _take_tile(pool, data["tile"])
    if rinshan:
        # The replacement comes from the dead wall, but the live wall still
        # loses its last tile (moved into the dead wall).
        replenish_live_wall(engine)
    else:
        engine._lab_live_draws = live_before + 1
    engine._hands[actor].add_tile(tile)
    engine._last_drawn_tile = (actor, tile)
    engine._last_discarded_tile = None
    engine._last_discarded_player = None
    _set_turn_actions(engine, actor)
    engine._lab_pending_draw_wall = None if rinshan else live_before
    engine._lab_last_discard_draw = None


def _record_discard(engine: RuleEngine, data: dict[str, Any], riichi: bool) -> None:
    actor = data["player"]
    key = tile_key(tile_from_id(data["tile"], bool(getattr(engine, "_lab_red_fives", True))))
    tile = _find_tile(engine._hands[actor].tiles, key)
    if tile is None:
        raise ValueError(f"Discard tile {key} is not in P{actor + 1}'s hand")
    if not engine._hands[actor].discard(tile):
        raise ValueError(f"Could not discard {key}")
    engine._hands[actor].reset_last_drawn_tile()
    engine._last_drawn_tile = None
    engine._last_discarded_tile = tile
    engine._last_discarded_player = actor
    engine._discard_history.append((actor, tile))
    engine._discard_history = engine._discard_history[-4:]
    engine._turn_count += 1
    engine._is_first_turn_after_deal = False
    engine._is_first_round = False

    if engine._riichi_ippatsu.get(actor):
        if engine._riichi_ippatsu_discard.get(actor) == 1:
            engine._riichi_ippatsu[actor] = False
        engine._riichi_ippatsu_discard[actor] = engine._riichi_ippatsu_discard.get(actor, 0) + 1

    if riichi:
        engine._hands[actor].set_riichi(True, turn=len(engine._hands[actor].discards) - 1)
        engine._game_state.add_riichi_stick()
        engine._game_state.update_score(actor, -1000)
        engine._riichi_ippatsu[actor] = True
        engine._riichi_ippatsu_discard[actor] = 0
        tile._lab_riichi_discard = True
    elif getattr(engine._hands[actor], "_lab_riichi_called", False):
        tile._lab_riichi_discard = True
        engine._hands[actor]._lab_riichi_called = False

    engine._waiting_for_actions = engine._check_interrupts(tile, actor)
    engine._incoming_actions = {}
    engine._lab_last_discard_draw = getattr(engine, "_lab_pending_draw_wall", None)
    engine._lab_pending_draw_wall = None


def _record_call(engine: RuleEngine, data: dict[str, Any]) -> bool:
    caller = data["caller"]
    callee = data["callee"]
    call_type = data["call_type"]
    red = bool(getattr(engine, "_lab_red_fives", True))
    mentsu = [tile_from_id(tile_id, red) for tile_id in data["mentsu"]]
    called_tile = mentsu[0]
    hand = engine._hands[caller]

    if call_type in {"Chi", "Pon", "MinKan"}:
        if engine._last_discarded_player is None:
            raise ValueError("Call without a preceding discard")
        discarder_hand = engine._hands[engine._last_discarded_player]
        last_discard = discarder_hand.discards[-1] if discarder_hand.discards else None
        if last_discard is not None and getattr(last_discard, "_lab_riichi_discard", False):
            discarder_hand._lab_riichi_called = True
        discarder_hand.remove_last_discard(called_tile)
        engine._has_called_discard[engine._last_discarded_player] = True

    if call_type == "Chi":
        _hand_chi(hand, called_tile, mentsu[1:], callee)
        engine._interrupt_ippatsu(GameAction.CHI, acting_player=caller)
    elif call_type == "Pon":
        _hand_pon(hand, called_tile, mentsu[1:], callee)
        engine._interrupt_ippatsu(GameAction.PON, acting_player=caller)
        engine._update_pao_responsibility(caller, callee, hand.melds[-1])
    elif call_type == "AnKan":
        hand.kan(called_tile)
        engine._kan_count += 1
        engine._interrupt_ippatsu(GameAction.DECLARE_ANKAN, acting_player=caller)
    elif call_type == "MinKan":
        hand.kan(called_tile, called_from=callee)
        engine._kan_count += 1
        engine._interrupt_ippatsu(GameAction.KAN, acting_player=caller)
        engine._update_pao_responsibility(caller, callee, hand.melds[-1])
    elif call_type == "KaKan":
        hand.kan(called_tile)
        engine._kan_count += 1
        engine._interrupt_ippatsu(GameAction.KAN, acting_player=caller)
    else:
        raise ValueError(f"Unsupported Tenhou call type: {call_type}")

    engine._last_discarded_tile = None
    engine._last_discarded_player = None
    engine._last_drawn_tile = None
    engine._lab_pending_draw_wall = None
    engine._lab_last_discard_draw = None
    engine._incoming_actions = {}
    engine._current_player = caller
    if call_type in {"Chi", "Pon"} and hand.melds:
        engine._lab_kuikae = (caller, len(hand.discards), kuikae_forbidden_types(hand.melds[-1]))
    if call_type in {"AnKan", "MinKan", "KaKan"}:
        engine._waiting_for_actions = {}
        return True
    _set_turn_actions(engine, caller)
    return False


def _actual_scores(game: GameLog, round_index: int, data: dict[str, Any]) -> list[int]:
    if round_index + 1 < len(game.rounds):
        return list(game.rounds[round_index + 1][0]["data"]["scores"])
    return list(data.get("result", {}).get("scores", data.get("scores", [])))


def _record_win(engine: RuleEngine, game: GameLog, round_index: int, actors: list[int], data: dict[str, Any]) -> None:
    details = []
    for actor in actors:
        if data["winner"] == data.get("loser", data["winner"]):
            tile = engine._hands[actor].last_drawn_tile
            win = engine.check_win(actor, tile, is_rinshan=False) if tile else None
        else:
            tile = engine._last_discarded_tile
            win = engine.check_win(actor, tile, is_chankan=False, is_rinshan=False) if tile else None
        if win is not None:
            is_tsumo = bool(win.score_result.is_tsumo)
            breakdown = dora_breakdown(engine, actor, tile, is_tsumo)
            points = clean_win_points(win)
            details.append(
                {
                    "player": actor,
                    "han": win.han,
                    "fu": win.fu,
                    "points": points["points"],
                    "hand_points": points["hand_points"],
                    "honba_bonus": points["honba_bonus"],
                    "stick_bonus": points["stick_bonus"],
                    "dora": breakdown["dora"],
                    "ura": breakdown["ura"],
                    "aka": breakdown["aka"],
                    "riichi": bool(engine._hands[actor].is_riichi),
                    "yaku": [{"name": item.yaku.value, "han": item.han} for item in win.yaku],
                    "tsumo": is_tsumo,
                }
            )
        else:
            details.append(
                {
                    "player": actor,
                    "han": 0,
                    "fu": data["ten"]["fu"],
                    "points": data["ten"]["point"],
                    "hand_points": data["ten"]["point"],
                    "honba_bonus": 0,
                    "stick_bonus": 0,
                    "dora": 0,
                    "ura": 0,
                    "aka": 0,
                    "riichi": bool(engine._hands[actor].is_riichi),
                    "yaku": [],
                    "tsumo": data["winner"] == data.get("loser", data["winner"]),
                }
            )
    engine._phase = GamePhase.WINNING
    engine._game_state._scores = _actual_scores(game, round_index, data)
    engine._lab_terminal = {"winners": actors, "win_details": details, "ryuukyoku": None}
    engine._lab_last_result = None
    engine._waiting_for_actions = {}


def _record_draw_end(engine: RuleEngine, game: GameLog, round_index: int, data: dict[str, Any]) -> None:
    engine._phase = GamePhase.RYUUKYOKU
    engine._game_state._scores = _actual_scores(game, round_index, data)
    engine._lab_terminal = {"winners": [], "win_details": [], "ryuukyoku": "exhaustive_draw"}
    engine._lab_last_result = None
    engine._waiting_for_actions = {}


def _find_option(options: list[ActionSpec], kind: str, actor: int | None, tile: str | None) -> ActionSpec | None:
    return next(
        (
            option
            for option in options
            if option.kind == kind
            and option.actor == actor
            and (tile is None or option.tile == tile)
        ),
        None,
    )


def _direct_spec_from_event(event: dict[str, Any], actor: int, red: bool) -> ActionSpec | None:
    tag, data = event["tag"], event["data"]
    if tag == "DISCARD":
        key = tile_key(tile_from_id(data["tile"], red))
        return ActionSpec(id=f"turn:{actor}:discard:{key}", kind="discard", actor=actor, tile=key, label=f"Сбросить {key}")
    if tag == "DRAW":
        return ActionSpec(id=f"turn:{actor}:draw", kind="draw", actor=actor, label="Взять тайл")
    if tag == "CALL":
        kind = CALL_KIND[data["call_type"]]
        key = tile_key(tile_from_id(data["mentsu"][0], red))
        return ActionSpec(id=f"turn:{actor}:{kind}:{key}", kind=kind, actor=actor, tile=key, label=kind)
    return None


def _realized_turn_option(
    events: list[dict[str, Any]],
    event_index: int,
    engine: RuleEngine,
    options: list[ActionSpec],
    red: bool,
) -> str | None:
    next_index = _next_relevant(events, event_index + 1)
    if next_index is None:
        return None
    event = events[next_index]
    tag, data = event["tag"], event["data"]
    actor = engine._current_player
    if tag == "DISCARD" and data["player"] == actor:
        option = _find_option(options, "discard", actor, tile_key(tile_from_id(data["tile"], red)))
        return option.id if option else None
    if tag == "CALL" and data["caller"] == actor:
        direct = _direct_spec_from_event(event, actor, red)
        if direct:
            option = _find_option(options, direct.kind, actor, direct.tile)
            return option.id if option else None
    if tag == "AGARI" and data["winner"] == actor and data.get("loser", actor) == actor:
        option = _find_option(options, "tsumo", actor, None)
        return option.id if option else None
    if tag == "RYUUKYOKU":
        option = _find_option(options, "kyuushu", actor, None)
        return option.id if option else None
    return None


def _call_option_for_event(options: list[ActionSpec], data: dict[str, Any], red: bool) -> ActionSpec | None:
    actor = data["caller"]
    kind = CALL_KIND[data["call_type"]]
    key = tile_key(tile_from_id(data["mentsu"][0], red))
    sequence = [tile_key(tile_from_id(tile, red)) for tile in data["mentsu"][1:]] if kind == "chi" else []
    for option in options:
        if option.kind != kind or option.actors != [actor] or option.tile != key:
            continue
        response = option.payload.get("responses", {}).get(str(actor), {})
        if response.get("sequence", []) == sequence:
            return option
    return None


def _realized_call_option(
    events: list[dict[str, Any]],
    event_index: int,
    options: list[ActionSpec],
    red: bool,
) -> str | None:
    next_index = _next_relevant(events, event_index + 1)
    if next_index is None:
        return None
    event = events[next_index]
    tag, data = event["tag"], event["data"]
    if tag == "DRAW":
        option = _find_option(options, "pass", None, None)
        return option.id if option else None
    if tag == "CALL":
        option = _call_option_for_event(options, data, red)
        return option.id if option else None
    if tag == "AGARI":
        actors = [data["winner"]]
        index = next_index + 1
        while index < len(events) and events[index]["tag"] == "AGARI":
            actors.append(events[index]["data"]["winner"])
            index += 1
        for option in options:
            if option.kind == "ron" and sorted(option.actors) == sorted(actors):
                return option.id
    return None


def _paths_payload(
    game: GameLog,
    round_index: int,
    frame: DecisionFrame,
    frames: list[DecisionFrame],
    view_engine: RuleEngine,
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    initial_ids = list(getattr(frame.engine, "_lab_initial_live_ids", []))
    if not initial_ids:
        return {"available": False}
    id_index = {tile_id: index for index, tile_id in enumerate(initial_ids)}
    red = game.red_fives
    event_frames = {item.event_index: item.index for item in frames}

    def tile_payload(tile_id: int) -> dict[str, Any]:
        tile = tile_from_id(tile_id, red)
        return {"key": tile_key(tile), "red": tile.is_red_dora}

    initial_tiles = [tile_payload(tile_id) for tile_id in initial_ids]
    events = game.rounds[round_index]
    draws: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    rinshan: list[dict[str, Any]] = []
    wins: list[dict[str, Any]] = []
    expect_rinshan = False
    for event_index, event in enumerate(events):
        tag, data = event["tag"], event["data"]
        if tag == "DRAW":
            if expect_rinshan:
                rinshan.append(
                    {
                        "event_index": event_index,
                        "player": data["player"],
                        **tile_payload(data["tile"]),
                    }
                )
                expect_rinshan = False
                continue
            tile_id = data["tile"]
            wall_index = id_index.get(tile_id)
            if wall_index is not None:
                draws.append(
                    {
                        "event_index": event_index,
                        "frame": event_frames.get(event_index),
                        "player": data["player"],
                        "wall_index": wall_index,
                        **tile_payload(tile_id),
                    }
                )
        elif tag == "CALL":
            kind = data["call_type"]
            if kind in {"AnKan", "MinKan", "KaKan"}:
                expect_rinshan = True
            calls.append(
                {
                    "event_index": event_index,
                    "player": data["caller"],
                    "kind": kind,
                    "shift": kind in {"Chi", "Pon", "MinKan"},
                    "wall_index": len(draws),
                }
            )
        elif tag == "AGARI":
            wins.append(
                {
                    "event_index": event_index,
                    "player": data["winner"],
                    "kind": "ron" if data["winner"] != data.get("loser", data["winner"]) else "tsumo",
                }
            )
        elif tag == "RYUUKYOKU":
            wins.append({"event_index": event_index, "player": None, "kind": "ryuukyoku"})

    initial_count = len(initial_ids)
    actual_remaining = frame.engine._tile_set.remaining if frame.engine._tile_set else initial_count
    # Live-wall positions advance only on draws from the live wall. A kan's
    # rinshan draw shrinks the wall count but is not a position on the lines.
    actual_consumed = int(getattr(frame.engine, "_lab_live_draws", max(0, initial_count - actual_remaining)))
    view_remaining = view_engine._tile_set.remaining if view_engine._tile_set else initial_count
    view_consumed = int(getattr(view_engine, "_lab_live_draws", max(0, initial_count - view_remaining)))
    actual_draws_before = [draw for draw in draws if draw["event_index"] <= frame.event_index]
    last_actual_draw = actual_draws_before[-1] if actual_draws_before else None
    branch_calls = [
        {
            "event_index": None,
            "player": item.get("actor") if item.get("actor") is not None else (item.get("actors") or [None])[0],
            "kind": item.get("kind"),
            "shift": item.get("kind") in {"chi", "pon", "kan"},
            "wall_index": item.get("consumed", 0),
            "actual": False,
        }
        for item in trace
        if item.get("kind") in {"chi", "pon", "kan"}
    ]
    view_calls = [
        {**call, "actual": True}
        for call in calls
        if call["event_index"] <= frame.event_index
    ] + branch_calls
    branch_draws = []
    for step_index, item in enumerate(trace):
        if item.get("draw"):
            draw = dict(item["draw"])
            # Prefix length that shows the state right after this draw; the UI
            # uses it to walk back inside a user branch by clicking the tile.
            draw["path_index"] = step_index + 1
            branch_draws.append(draw)
    view_draws = [
        draw for draw in draws if draw["event_index"] <= frame.event_index
    ]
    for branch_draw in branch_draws:
        view_draws = [draw for draw in view_draws if draw["wall_index"] != branch_draw["wall_index"]]
        view_draws.append(branch_draw)
    view_draws.sort(key=lambda draw: draw["wall_index"])
    view_last_draw = view_draws[-1] if view_draws else last_actual_draw
    return {
        "available": True,
        "initial": initial_tiles,
        "dealer": frame.engine.game_state.dealer,
        "lines": 4,
        "draws": draws,
        "calls": calls,
        "rinshan": rinshan,
        "wins": wins,
        "actual": {
            "consumed": actual_consumed,
            "total": initial_count,
            "player": frame.engine._current_player,
            "last_draw": last_actual_draw,
            "terminal": frame.engine._phase != GamePhase.PLAYING,
            "description": frame.description,
            "kind": frame.kind,
            "event_index": frame.event_index,
        },
        "view": {
            "consumed": view_consumed,
            "total": initial_count,
            "player": view_engine._current_player,
            "terminal": view_engine._phase != GamePhase.PLAYING,
            "path": list(view_engine._lab_path),
            "calls": view_calls,
            "draws": view_draws,
            "branch_draws": branch_draws,
            "start_draw": last_actual_draw,
            "last_draw": view_last_draw,
        },
    }


def _option_weight(option: ActionSpec) -> int:
    evaluation = option.payload.get("evaluation") or {}
    votes = len(evaluation.get("best_schools") or [])
    states = len(evaluation.get("state_best") or [])
    return votes * 100 + states * 20


def _predict_probable_call(engine: RuleEngine, thresholds: dict[str, float]) -> dict[str, Any]:
    """Walk forward over school-preferred moves until a call is probable.

    Every player draw is evaluated by the school set; the walk branches over
    the discards marked best by at least one school (or state) and stops at
    the first discard window where a call is also a best move somewhere. The
    returned ``star_wall`` is the live-wall index of the tile whose draw led
    to that discard.
    """
    from .calls import evaluate_call_options
    from .schools import evaluate_options

    if engine._phase != GamePhase.PLAYING:
        return {"available": False}
    initial_count = len(getattr(engine, "_lab_initial_live_ids", []))
    if not initial_count:
        return {"available": False}
    cap = max(1, int(thresholds.get("common.branch_moves", 3)))
    state: dict[str, Any] = {"available": False}
    best_star: int | None = None
    nodes = 0

    def consider(current: RuleEngine, last_draw: int | None) -> bool:
        nonlocal best_star, state
        options = turn_options(current)
        if not options:
            return False
        kinds = {option.kind for option in options}
        if kinds & PREDICTION_CALL_KINDS:
            evaluate_call_options(current, options, thresholds)
            for option in options:
                if option.kind not in PREDICTION_CALL_KINDS:
                    continue
                evaluations = option.payload.get("evaluations") or (
                    [option.payload["evaluation"]] if option.payload.get("evaluation") else []
                )
                if not any(item.get("best_schools") for item in evaluations):
                    continue
                if last_draw is not None and (best_star is None or last_draw < best_star):
                    best_star = last_draw
                    best = next(item for item in evaluations if item.get("best_schools"))
                    state = {
                        "available": True,
                        "star_wall": last_draw,
                        "call": {
                            "player": best.get("actor"),
                            "kind": option.kind,
                            "label": option.label,
                        },
                    }
                return True
        return False

    def walk(current: RuleEngine, depth: int, last_draw: int | None) -> None:
        nonlocal nodes
        if nodes >= PREDICTION_NODE_LIMIT or depth > PREDICTION_MAX_STEPS:
            return
        if best_star is not None and last_draw is not None and last_draw >= best_star:
            return
        if current._phase != GamePhase.PLAYING:
            return
        nodes += 1
        options = turn_options(current)
        if not options:
            return
        kinds = {option.kind for option in options}
        if kinds & PREDICTION_CALL_KINDS or kinds == {"pass"}:
            if consider(current, last_draw):
                return
            pass_option = next((option for option in options if option.kind == "pass"), None)
            if pass_option is None:
                return
            child = clone_engine(current)
            live_before = int(getattr(current, "_lab_live_draws", 0))
            try:
                apply_action(child, pass_option)
            except Exception:
                return
            live_after = int(getattr(child, "_lab_live_draws", live_before))
            # pyriichi draws the next player's tile inside PASS, so the
            # follow-up discard belongs to a new live-wall position.
            next_draw = live_before if live_after > live_before else last_draw
            walk(child, depth + 1, next_draw)
            return
        if kinds == {"draw"}:
            child = clone_engine(current)
            live_before = int(getattr(current, "_lab_live_draws", 0))
            try:
                apply_action(child, options[0])
            except Exception:
                return
            live_after = int(getattr(child, "_lab_live_draws", live_before))
            drawn = live_before if live_after > live_before else None
            walk(child, depth + 1, drawn if drawn is not None else last_draw)
            return
        if "tsumo" in kinds or "kyuushu" in kinds:
            return
        evaluate_options(current, options, thresholds)
        candidates: list[tuple[int, ActionSpec]] = []
        for option in options:
            if option.kind not in {"discard", "riichi", "ankan", "kan"}:
                continue
            weight = _option_weight(option)
            if weight > 0:
                candidates.append((weight, option))
        if not candidates:
            fallback = next((option for option in options if option.kind == "discard"), None)
            if fallback is None:
                return
            candidates = [(0, fallback)]
        candidates.sort(key=lambda item: -item[0])
        for _, option in candidates[:cap]:
            child = clone_engine(current)
            live_before = int(getattr(current, "_lab_live_draws", 0))
            try:
                apply_action(child, option)
            except Exception:
                continue
            live_after = int(getattr(child, "_lab_live_draws", live_before))
            if option.kind in {"ankan", "kan"}:
                # The replacement tile comes from the dead wall, not the live
                # wall, so no live-wall position belongs to this discard.
                next_draw = None
            else:
                # A discard with no call window makes pyriichi draw the next
                # player's tile inside the same action.
                next_draw = live_before if live_after > live_before else last_draw
            walk(child, depth + 1, next_draw)

    start_draw = getattr(engine, "_lab_last_discard_draw", None)
    if start_draw is None and engine._last_drawn_tile is not None:
        start_draw = getattr(engine, "_lab_pending_draw_wall", None)
    walk(clone_engine(engine), 0, start_draw)
    return state


def _append_frame(
    frames: list[DecisionFrame],
    engine: RuleEngine,
    kind: str,
    event_index: int,
    description: str,
    realized: str | None,
) -> None:
    options = [] if engine._phase != GamePhase.PLAYING else turn_options(engine)
    snapshot = clone_engine(engine)
    snapshot._lab_path = []
    frames.append(
        DecisionFrame(
            index=len(frames),
            kind=kind,
            event_index=event_index,
            description=description,
            engine=snapshot,
            options=options,
            realized=realized,
        )
    )


def build_timeline(game: GameLog, round_index: int) -> RoundTimeline:
    events = game.rounds[round_index]
    engine = build_round_engine(game, round_index)
    frames: list[DecisionFrame] = []
    expect_rinshan = False
    pending_riichi = False
    red = game.red_fives
    index = 1

    while index < len(events):
        event = events[index]
        tag, data = event["tag"], event["data"]

        if tag == "DRAW":
            actor = data["player"]
            _record_draw(engine, data, rinshan=expect_rinshan)
            expect_rinshan = False
            options = turn_options(engine)
            realized = _realized_turn_option(events, index, engine, options, red)
            _append_frame(frames, engine, "turn", index, f"P{actor + 1}: выбор после взятия", realized)

        elif tag == "DISCARD":
            actor = data["player"]
            _record_discard(engine, data, riichi=pending_riichi)
            pending_riichi = False
            if _has_call_window(engine):
                options = call_options(engine)
                realized = _realized_call_option(events, index, options, red)
                key = tile_key(tile_from_id(data["tile"], red))
                _append_frame(frames, engine, "call", index, f"Ответы на сброс {key} от P{actor + 1}", realized)

        elif tag == "REACH" and data["step"] == 1:
            pending_riichi = True

        elif tag == "CALL":
            actor = data["caller"]
            if _has_call_window(engine):
                _mark_passed_ron(engine, {actor})
            rinshan = _record_call(engine, data)
            expect_rinshan = rinshan
            if engine._phase == GamePhase.PLAYING and not rinshan:
                options = turn_options(engine)
                realized = _realized_turn_option(events, index, engine, options, red)
                _append_frame(frames, engine, "turn", index, f"P{actor + 1}: выбор после объявления", realized)

        elif tag == "AGARI":
            actors = [data["winner"]]
            last_index = index
            if data["winner"] != data.get("loser", data["winner"]):
                while last_index + 1 < len(events) and events[last_index + 1]["tag"] == "AGARI":
                    last_index += 1
                    actors.append(events[last_index]["data"]["winner"])
            _mark_passed_ron(engine, set(actors))
            _record_win(engine, game, round_index, actors, data)
            _append_frame(frames, engine, "terminal", index, "Завершение раздачи", None)
            index = last_index

        elif tag == "RYUUKYOKU":
            _record_draw_end(engine, game, round_index, data)
            _append_frame(frames, engine, "terminal", index, "Пересдача", None)

        index += 1

    if not frames or frames[-1].engine._phase == GamePhase.PLAYING:
        _append_frame(frames, engine, "terminal", len(events) - 1, "Конец записи раздачи", None)
    return RoundTimeline(game=game, round_index=round_index, frames=frames)


class ReplayAnalyzer:
    """Builds decision timelines and keeps them in a bounded, thread-safe cache.

    Building a timeline for a full round takes several seconds, so results are
    also persisted to disk (``.cache/timelines``) and reused on the next start.
    """

    CACHE_VERSION = "riichi5"

    def __init__(self, cache_size: int = 2, cache_dir: str | Path | None = None) -> None:
        self.cache_size = cache_size
        self.cache_dir = Path(cache_dir) if cache_dir else Path(__file__).resolve().parent.parent / ".cache" / "timelines"
        self._cache: OrderedDict[tuple[str, int, int], RoundTimeline] = OrderedDict()
        self._prediction_cache: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
        self._lock = threading.RLock()
        self._pending: dict[tuple[str, int, int], threading.Lock] = {}

    def _disk_path(self, key: tuple[str, int, int]) -> Path:
        path, mtime, round_index = key
        stem = Path(path).stem
        safe = "".join(char if char.isalnum() or char in "-_." else "_" for char in stem)
        return self.cache_dir / f"{safe}.{mtime}.{round_index}.{self.CACHE_VERSION}.pickle"

    def _load_disk(self, key: tuple[str, int, int]) -> RoundTimeline | None:
        disk = self._disk_path(key)
        try:
            if not disk.is_file():
                return None
            with disk.open("rb") as handle:
                timeline = pickle.load(handle)
        except Exception:
            disk.unlink(missing_ok=True)
            return None
        if not isinstance(timeline, RoundTimeline) or not timeline.frames:
            disk.unlink(missing_ok=True)
            return None
        return timeline

    def _store_disk(self, key: tuple[str, int, int], timeline: RoundTimeline) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            disk = self._disk_path(key)
            temp = disk.with_suffix(".tmp")
            with temp.open("wb") as handle:
                pickle.dump(timeline, handle, protocol=pickle.HIGHEST_PROTOCOL)
            temp.replace(disk)
            for stale in self.cache_dir.glob(f"{disk.name.split('.')[0]}.*.pickle"):
                if stale.name != disk.name:
                    stale.unlink(missing_ok=True)
        except Exception:
            return

    def _build(self, game: GameLog, round_index: int) -> RoundTimeline:
        key = (str(game.path.resolve()), game.path.stat().st_mtime_ns, round_index)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            pending = self._pending.setdefault(key, threading.Lock())
        with pending:
            with self._lock:
                if key in self._cache:
                    self._cache.move_to_end(key)
                    return self._cache[key]
            timeline = self._load_disk(key)
            if timeline is None:
                timeline = build_timeline(game, round_index)
                self._store_disk(key, timeline)
            with self._lock:
                self._cache[key] = timeline
                while len(self._cache) > self.cache_size:
                    self._cache.popitem(last=False)
                self._pending.pop(key, None)
            return timeline

    def timeline(self, game: GameLog, round_index: int) -> RoundTimeline:
        return self._build(game, round_index)

    def summaries(self, game: GameLog, round_index: int) -> list[dict[str, Any]]:
        return [frame.summary() for frame in self.timeline(game, round_index).frames]

    def branch_engine(
        self,
        game: GameLog,
        round_index: int,
        frame_index: int,
        path: list[str],
        trace: list[dict[str, Any]] | None = None,
    ) -> RuleEngine:
        timeline = self.timeline(game, round_index)
        if not timeline.frames:
            raise ValueError("Round has no decision frames")
        frame_index = max(0, min(frame_index, len(timeline.frames) - 1))
        engine = clone_engine(timeline.frames[frame_index].engine)
        engine._lab_path = []

        for option_id in path:
            if engine._phase != GamePhase.PLAYING:
                break
            options = turn_options(engine)
            spec = next((option for option in options if option.id == option_id), None)
            if spec is None:
                raise ValueError(f"Branch option is not available: {option_id}")
            before = int(getattr(engine, "_lab_live_draws", 0))
            apply_action(engine, spec)
            after = int(getattr(engine, "_lab_live_draws", before))
            if trace is not None:
                entry = {
                    "option_id": option_id,
                    "kind": spec.kind,
                    "actor": spec.actor,
                    "actors": list(spec.actors),
                    "consumed": before,
                    "consumed_after": after,
                }
                if after > before and engine._last_drawn_tile:
                    drawn_actor, drawn = engine._last_drawn_tile
                    entry["draw"] = {
                        "key": tile_key(drawn),
                        "red": drawn.is_red_dora,
                        "wall_index": before,
                        "player": drawn_actor,
                    }
                trace.append(entry)
        return engine

    def branch_state(
        self,
        game: GameLog,
        round_index: int,
        frame_index: int,
        path: list[str],
        thresholds: dict[str, Any] | None = None,
        *,
        mortal_review: Any | None = None,
        reference_source: str = "proxy",
    ) -> dict[str, Any]:
        from .schools import evaluate_options, resolve_thresholds

        timeline = self.timeline(game, round_index)
        if not timeline.frames:
            raise ValueError("Round has no decision frames")
        frame_index = max(0, min(frame_index, len(timeline.frames) - 1))
        frame = timeline.frames[frame_index]
        trace: list[dict[str, Any]] = []
        engine = self.branch_engine(game, round_index, frame_index, path, trace=trace)
        options: list[ActionSpec] = []
        analysis: dict[str, Any] | None = None
        th = resolve_thresholds(thresholds)
        # A sidecar is valid only for the factual decision coordinates. Once
        # the user follows an alternative path, the state no longer matches
        # the sidecar; Phase 3 must evaluate that reconstructed state live.
        effective_mortal = mortal_review if not path else None
        if engine._phase == GamePhase.PLAYING:
            options = turn_options(engine)
            analysis = evaluate_options(
                engine,
                options,
                th,
                mortal_review=effective_mortal,
                round_index=round_index,
                event_index=frame.event_index,
                reference_source=reference_source if effective_mortal else "proxy",
            )
        payload = state_payload(
            engine,
            game.names,
            game.round_info(round_index),
            options=options,
            realized=frame.realized if not path else None,
            analysis=analysis,
        )
        paths = _paths_payload(game, round_index, frame, timeline.frames, engine, trace)
        if paths.get("available") and engine._phase == GamePhase.PLAYING:
            paths["prediction"] = self._prediction(game, round_index, frame_index, path, engine, th)
        payload.update(
            {
                "frame_index": frame_index,
                "frame_kind": frame.kind,
                "event_index": frame.event_index,
                "description": frame.description,
                "is_realized": not path,
                "branch_depth": len(path),
                "result": result_payload(engine),
                "paths": paths,
            }
        )
        return payload

    def _prediction(
        self,
        game: GameLog,
        round_index: int,
        frame_index: int,
        path: list[str],
        engine: RuleEngine,
        thresholds: dict[str, float],
    ) -> dict[str, Any]:
        key = (
            str(game.path.resolve()),
            game.path.stat().st_mtime_ns,
            round_index,
            frame_index,
            tuple(path),
            tuple(sorted(thresholds.items())),
        )
        with self._lock:
            cached = self._prediction_cache.get(key)
            if cached is not None:
                self._prediction_cache.move_to_end(key)
                return cached
        value = _predict_probable_call(engine, thresholds)
        with self._lock:
            self._prediction_cache[key] = value
            while len(self._prediction_cache) > 96:
                self._prediction_cache.popitem(last=False)
        return value
