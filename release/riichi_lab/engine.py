from __future__ import annotations

import copy
import itertools
import random
from dataclasses import dataclass, field
from typing import Any, Iterable

from pyriichi.game_state import GameState, Wind
from pyriichi.hand import Hand, MeldType
from pyriichi.rules import GameAction, GamePhase, RuleEngine, RyuukyokuType
from pyriichi.rules_config import RulesetConfig
from pyriichi.tiles import Suit, Tile, TileSet

from . import fast_hand  # noqa: F401  (installs the fast tenpai scan)
from .mjlog import GameLog, tile_from_id, tile_glyph, tile_key, tile_sort_key, unique_tiles

_SUIT_BASE = {Suit.MANZU: 0, Suit.PINZU: 9, Suit.SOUZU: 18}


def tile_type_index(tile: Tile) -> int:
    if tile.suit == Suit.HONORS:
        return 27 + tile.rank - 1
    return _SUIT_BASE[tile.suit] + tile.rank - 1


# pyriichi appends the winning tile to the hand when counting dora. On tsumo
# the tile is already part of hand.tiles, so a dora on the drawn tile is
# counted twice. Replace the private helper with a corrected copy; the vendor
# package itself is left untouched.
def _count_dora_fixed(self: RuleEngine, player: int, winning_tile: Tile | None = None) -> int:
    if not self._tile_set:
        return 0
    hand = self._hands[player]
    all_tiles = list(hand.tiles)
    if winning_tile is not None:
        last_draw = self._last_drawn_tile
        is_tsumo = last_draw is not None and last_draw[0] == player and last_draw[1] == winning_tile
        if not is_tsumo:
            all_tiles.append(winning_tile)
    dora_count = 0
    for dora_tile in self.get_revealed_dora_tiles():
        dora_count += sum(tile == dora_tile for tile in all_tiles)
    if hand.is_riichi:
        try:
            indicators = self._tile_set.get_ura_dora_indicators(1 + self._kan_count)
        except Exception:
            indicators = []
        for indicator in indicators:
            ura_tile = self._tile_set.get_dora(indicator)
            dora_count += sum(tile == ura_tile for tile in all_tiles)
    for tile in all_tiles:
        if tile.is_red_dora:
            dora_count += 1
    return dora_count


RuleEngine._count_dora = _count_dora_fixed


def dora_breakdown(engine: RuleEngine, player: int, winning_tile: Tile | None,
                   is_tsumo: bool) -> dict[str, int]:
    """Split dora han into visible dora, ura dora and red fives."""
    result = {"dora": 0, "ura": 0, "aka": 0}
    if not engine._tile_set:
        return result
    hand = engine._hands[player]
    all_tiles = list(hand.tiles)
    if winning_tile is not None and not is_tsumo:
        all_tiles.append(winning_tile)
    dora_tiles = engine.get_revealed_dora_tiles()
    result["dora"] = sum(1 for tile in all_tiles if any(tile == dora for dora in dora_tiles))
    if hand.is_riichi:
        try:
            indicators = engine._tile_set.get_ura_dora_indicators(1 + engine._kan_count)
        except Exception:
            indicators = []
        ura_tiles = [engine._tile_set.get_dora(indicator) for indicator in indicators]
        result["ura"] = sum(1 for tile in all_tiles if any(tile == ura for ura in ura_tiles))
    result["aka"] = sum(1 for tile in all_tiles if tile.is_red_dora)
    return result


def clean_win_points(win: Any) -> dict[str, int]:
    """Separate the hand value from honba and riichi-stick bonuses."""
    score = getattr(win, "score_result", None)
    honba = int(getattr(score, "honba_bonus", 0) or 0)
    sticks = int(getattr(score, "riichi_sticks_bonus", 0) or 0)
    total = int(win.points)
    return {
        "points": total,
        "hand_points": max(0, total - honba - sticks),
        "honba_bonus": honba,
        "stick_bonus": sticks,
    }


def kuikae_forbidden_types(meld: Any) -> set[int]:
    """Tile types this meld's owner may not discard (Tenhou: kuikae nashi)."""
    called = getattr(meld, "called_tile", None)
    if called is None:
        return set()
    forbidden = {tile_type_index(called)}
    if meld.type == MeldType.CHI_MELD and called.suit != Suit.HONORS:
        tiles = sorted(meld.tiles, key=lambda item: item.rank)
        if len(tiles) == 3:
            low, high = tiles[0], tiles[-1]
            if called.rank == low.rank and high.rank < 9:
                forbidden.add(tile_type_index(Tile(called.suit, high.rank + 1)))
            elif called.rank == high.rank and low.rank > 1:
                forbidden.add(tile_type_index(Tile(called.suit, low.rank - 1)))
    return forbidden


def replenish_live_wall(engine: RuleEngine) -> None:
    """Move the live wall's last tile to the dead wall after a rinshan draw.

    Tenhou draws the replacement tile from the dead wall, but the live wall
    still shrinks by one: its last tile is moved into the dead wall. Without
    this the wall counter ends at 1 instead of 0 on kans.
    """
    tile_set = engine._tile_set
    if tile_set is not None and tile_set._tiles:
        tile_set._rinshan_tiles.append(tile_set._tiles.pop())


def tenhou_ruleset() -> RulesetConfig:
    return RulesetConfig(
        head_bump_only=False,
        allow_double_ron=True,
        allow_triple_ron=False,
        kiriage_mangan=False,
        open_tanyao_enabled=True,
        riichi_min_remaining_tiles=4,
    )


@dataclass
class ActionSpec:
    id: str
    kind: str
    actor: int | None = None
    tile: str | None = None
    label: str = ""
    actors: list[int] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "actor": self.actor,
            "actors": self.actors,
            "tile": self.tile,
            "label": self.label,
            "payload": self.payload,
        }


def _find_tile(tiles: Iterable[Tile], key: str | None) -> Tile | None:
    if key is None:
        return None
    return next((tile for tile in tiles if tile_key(tile) == key), None)


def _tile_dict(tile: Tile, last_draw: bool = False) -> dict[str, Any]:
    """Serialise one tile.

    ``last_draw`` marks the *instance* that was just drawn, so the UI can
    highlight exactly one tile even when the hand holds several copies of the
    same type (for example 5m 5m 5mr with a drawn 5m).
    """
    payload: dict[str, Any] = {"key": tile_key(tile), "glyph": tile_glyph(tile), "red": tile.is_red_dora}
    if last_draw:
        payload["last_draw"] = True
    return payload


def _meld_dict(meld: Any) -> dict[str, Any]:
    """Serialise a meld.

    ``called_index`` is the position of the claimed tile inside the sorted
    ``tiles`` list. Tile types are compared by value only (a pon is three
    identical tiles), so the claimed tile has to be identified by position:
    otherwise a client that matches by key marks all three tiles as claimed.
    """
    tiles = sorted(meld.tiles, key=tile_sort_key)
    called = meld.called_tile
    called_index: int | None = None
    if called is not None:
        called_index = next((index for index, tile in enumerate(tiles) if tile is called), None)
        if called_index is None:
            called_index = next((index for index, tile in enumerate(tiles) if tile == called), None)
    return {
        "type": meld.type.value,
        "tiles": [_tile_dict(tile) for tile in tiles],
        "called_from": meld.called_from,
        "called_index": called_index,
        "called_tile": _tile_dict(called) if called is not None else None,
    }


def _discards_payload(hand: Any) -> list[dict[str, Any]]:
    riichi_turn = getattr(hand, "_riichi_turn", None)
    result = []
    for index, tile in enumerate(hand.discards):
        payload = _tile_dict(tile)
        if getattr(tile, "_lab_riichi_discard", False) or (
            riichi_turn is not None
            and index == riichi_turn
            and not getattr(hand, "_lab_riichi_called", False)
        ):
            payload["riichi"] = True
        result.append(payload)
    return result


def build_round_engine(game: GameLog, round_index: int) -> RuleEngine:
    events = game.rounds[round_index]
    init = events[0]["data"]
    red_fives = game.red_fives
    initial_ids = [tile for hand in init["hands"] for tile in hand]
    normal_draws: list[int] = []
    rinshan_draws: list[int] = []
    dora_ids = [init["dora"]]
    ura_ids: list[int] = []
    expect_rinshan = False

    for event in events[1:]:
        tag, data = event["tag"], event["data"]
        if tag == "CALL" and data["call_type"] in {"AnKan", "MinKan", "KaKan"}:
            expect_rinshan = True
        elif tag == "DRAW":
            if expect_rinshan:
                rinshan_draws.append(data["tile"])
                expect_rinshan = False
            else:
                normal_draws.append(data["tile"])
        elif tag == "DORA":
            dora_ids.append(data["hai"])
        elif tag == "AGARI" and not ura_ids:
            # Ura indicators are only known after a win; they are fixed for the
            # whole round, so branch simulations can reuse them safely.
            ura_ids = [int(tile_id) for tile_id in data.get("ura_dora") or []][:5]

    if len(rinshan_draws) > 4 or len(dora_ids) > 5:
        raise ValueError("Unexpected dead-wall reveal count in Tenhou log")

    known = set(initial_ids + normal_draws + rinshan_draws + dora_ids + ura_ids)
    remaining_ids = [tile_id for tile_id in range(136) if tile_id not in known]
    seed = init["dices"]
    random.Random(seed[0] * 1000003 + seed[1] * 1009 + init["dora"]).shuffle(remaining_ids)

    dead_ids: list[int | None] = [None] * 14
    for index, tile_id in enumerate(rinshan_draws):
        dead_ids[index] = tile_id
    for index, tile_id in enumerate(dora_ids):
        dead_ids[4 + index] = tile_id
    for index, tile_id in enumerate(ura_ids):
        dead_ids[9 + index] = tile_id
    for index in range(14):
        if dead_ids[index] is None:
            dead_ids[index] = remaining_ids.pop()

    live_ids = normal_draws + remaining_ids
    if len(live_ids) != 70:
        raise ValueError(f"Reconstructed wall has {len(live_ids)} live tiles instead of 70")

    def make_tile(tile_id: int) -> Tile:
        return tile_from_id(tile_id, red_fives)

    engine = RuleEngine(num_players=4)
    ruleset = tenhou_ruleset()
    engine._game_state = GameState(initial_scores=init["scores"], num_players=4, ruleset=ruleset)
    game_state = engine._game_state
    round_number = init["round"]
    game_state.set_round(list(Wind)[round_number // 4 % 4], round_number % 4 + 1)
    game_state.set_dealer(int(init["oya"]))
    game_state._honba = init["combo"]
    game_state._riichi_sticks = init["reach"]

    tile_set = TileSet([make_tile(tile_id) for tile_id in range(136)])
    tile_set._tiles = [make_tile(tile_id) for tile_id in live_ids]
    tile_set._wall = [make_tile(tile_id) for tile_id in dead_ids if tile_id is not None]
    tile_set._rinshan_tiles = tile_set._wall[:4]
    tile_set._dora_indicators = tile_set._wall[4:9]
    tile_set._ura_dora_indicators = tile_set._wall[9:14]
    engine._tile_set = tile_set

    engine._hands = [
        Hand(sorted((make_tile(tile_id) for tile_id in hand), key=tile_sort_key))
        for hand in init["hands"]
    ]
    for hand in engine._hands:
        hand._lab_riichi_called = False
    engine._phase = GamePhase.PLAYING
    engine._current_player = int(init["oya"])
    engine._waiting_for_actions = {engine._current_player: [GameAction.DRAW]}
    engine._last_discarded_tile = None
    engine._last_discarded_player = None
    engine._last_drawn_tile = None
    engine._is_first_round = True
    engine._discard_history = []
    engine._kan_count = 0
    engine._turn_count = 0
    engine._is_first_turn_after_deal = True
    engine._pending_kan_tile = None
    engine._winning_players = []
    engine._ignore_suukan_sanra = False
    engine._furiten_permanent = {}
    engine._furiten_temp = {}
    engine._furiten_temp_round = {}
    engine._pao_daisangen = {}
    engine._pao_daisuushi = {}
    engine._has_called_discard = {player: False for player in range(4)}
    engine._incoming_actions = {}
    engine._riichi_ippatsu = {}
    engine._riichi_ippatsu_discard = {}
    engine._pending_riichi_discards = set()
    engine._lab_round_initial_scores = list(init["scores"])
    engine._lab_last_result = None
    engine._lab_terminal = None
    engine._lab_path: list[str] = []
    engine._lab_red_fives = red_fives
    engine._lab_kuikae = None
    engine._lab_pending_draw_wall = None
    engine._lab_last_discard_draw = None
    engine._lab_live_draws = 0
    engine._lab_round_index = round_index
    engine._lab_total_rounds = len(game.rounds)
    engine._lab_initial_live_ids = list(live_ids)
    return engine


def _response(actor: int, kind: str, tile: str | None, sequence: list[str] | None = None) -> dict[str, Any]:
    response: dict[str, Any] = {"kind": kind, "tile": tile}
    if sequence is not None:
        response["sequence"] = sequence
    return {"actor": actor, **response}


def _call_spec(
    kind: str,
    responses: list[dict[str, Any]],
    tile: str | None,
    label: str,
) -> ActionSpec:
    actors = sorted(response["actor"] for response in responses)
    suffix = "+".join(str(actor) for actor in actors) if actors else "all"
    return ActionSpec(
        id=f"call:{kind}:{suffix}:{tile or ''}",
        kind=kind,
        actor=actors[0] if len(actors) == 1 else None,
        actors=actors,
        tile=tile,
        label=label,
        payload={"responses": {str(response["actor"]): response for response in responses}},
    )


def call_options(engine: RuleEngine) -> list[ActionSpec]:
    waiting = engine.waiting_for_actions
    if not waiting:
        return []
    if not any(
        action in {GameAction.RON, GameAction.PON, GameAction.CHI, GameAction.PASS}
        for actions in waiting.values()
        for action in actions
    ):
        return []

    last_tile = engine._last_discarded_tile
    tile_label = tile_key(last_tile) if last_tile else "?"
    options = [_call_spec("pass", [], tile_label, "Никто не объявляет")]

    ron_players = [player for player, actions in waiting.items() if GameAction.RON in actions]
    for count in range(1, len(ron_players) + 1):
        for actors in itertools.combinations(ron_players, count):
            responses = [_response(actor, "ron", tile_label) for actor in actors]
            label = " + ".join(f"P{actor + 1}: рон" for actor in actors)
            options.append(_call_spec("ron", responses, tile_label, label))

    for player, actions in waiting.items():
        if GameAction.PON in actions:
            options.append(
                _call_spec(
                    "pon",
                    [_response(player, "pon", tile_label)],
                    tile_label,
                    f"P{player + 1}: пон {tile_label}",
                )
            )
        if GameAction.KAN in actions:
            options.append(
                _call_spec(
                    "kan",
                    [_response(player, "kan", tile_label)],
                    tile_label,
                    f"P{player + 1}: кан {tile_label}",
                )
            )
        if GameAction.CHI in actions:
            for sequence in engine.get_available_chi_sequences(player):
                actual_sequence = [
                    next(tile for tile in engine._hands[player].tiles if tile == expected)
                    for expected in sequence
                ]
                sequence_keys = [tile_key(tile) for tile in actual_sequence]
                options.append(
                    _call_spec(
                        "chi",
                        [_response(player, "chi", tile_label, sequence_keys)],
                        tile_label,
                        f"P{player + 1}: чи {tile_label} ({' '.join(sequence_keys)})",
                    )
                )
    return options


def turn_options(engine: RuleEngine, evaluate: bool = False, thresholds: dict[str, Any] | None = None) -> list[ActionSpec]:
    if engine._phase != GamePhase.PLAYING or not engine.waiting_for_actions:
        return []
    waiting = engine.waiting_for_actions
    if any(
        action in {GameAction.RON, GameAction.PON, GameAction.CHI, GameAction.PASS}
        for actions in waiting.values()
        for action in actions
    ):
        return call_options(engine)
    if len(waiting) != 1:
        return []

    actor, available = next(iter(waiting.items()))
    if GameAction.DRAW in available:
        return [ActionSpec(id=f"turn:{actor}:draw", kind="draw", actor=actor, label="Взять тайл")]

    hand = engine._hands[actor]
    options: list[ActionSpec] = []
    blocked_types: set[int] = set()
    kuikae = getattr(engine, "_lab_kuikae", None)
    if kuikae and kuikae[0] == actor and kuikae[1] == len(hand.discards):
        blocked_types = kuikae[2]
    if GameAction.DISCARD in available:
        tiles = [hand.last_drawn_tile] if hand.is_riichi and hand.last_drawn_tile else unique_tiles(hand.tiles)
        damaten_keys = {
            tile_key(tile) for tile in hand.tenpai_discards
        } if GameAction.DECLARE_RIICHI in available else set()
        for tile in tiles:
            if tile_type_index(tile) in blocked_types:
                continue
            key = tile_key(tile)
            label = f"Сбросить {key} (даматен)" if key in damaten_keys else f"Сбросить {key}"
            options.append(
                ActionSpec(
                    id=f"turn:{actor}:discard:{key}",
                    kind="discard",
                    actor=actor,
                    tile=key,
                    label=label,
                )
            )

    if GameAction.DECLARE_RIICHI in available:
        for tile in unique_tiles(hand.tenpai_discards):
            actual_tile = next(candidate for candidate in hand.tiles if candidate == tile)
            key = tile_key(actual_tile)
            options.append(
                ActionSpec(
                    id=f"turn:{actor}:riichi:{key}",
                    kind="riichi",
                    actor=actor,
                    tile=key,
                    label=f"Риичи + сброс {key}",
                )
            )

    if GameAction.KAN in available:
        seen: set[str] = set()
        for meld in hand.can_kan(None):
            if meld.type != MeldType.OPEN_KAN:
                continue
            tile = meld.called_tile or meld.tiles[0]
            actual_tile = next((candidate for candidate in hand.tiles if candidate == tile), tile)
            key = tile_key(actual_tile)
            if key in seen:
                continue
            seen.add(key)
            options.append(
                ActionSpec(
                    id=f"turn:{actor}:kan:{key}",
                    kind="kan",
                    actor=actor,
                    tile=key,
                    label=f"Добавить кан {key}",
                )
            )

    if GameAction.DECLARE_ANKAN in available:
        seen = set()
        for meld in hand.can_kan(None):
            if meld.type != MeldType.CLOSED_KAN:
                continue
            key = tile_key(meld.tiles[0])
            if key in seen:
                continue
            seen.add(key)
            options.append(
                ActionSpec(
                    id=f"turn:{actor}:ankan:{key}",
                    kind="ankan",
                    actor=actor,
                    tile=key,
                    label=f"Скрытый кан {key}",
                )
            )

    if GameAction.TSUMO in available:
        options.append(ActionSpec(id=f"turn:{actor}:tsumo", kind="tsumo", actor=actor, label="Цумо"))
    if GameAction.DECLARE_KYUUSHU_KYUUHAI in available:
        options.append(
            ActionSpec(
                id=f"turn:{actor}:kyuushu",
                kind="kyuushu",
                actor=actor,
                label="Девять терминалов — пересдача",
            )
        )
    if evaluate:
        from .schools import evaluate_options

        evaluate_options(engine, options, thresholds)
    return options


def _execute_response(engine: RuleEngine, response: dict[str, Any]) -> Any:
    actor = int(response["actor"])
    kind = response["kind"]
    if kind == "pass":
        return engine.execute_action(actor, GameAction.PASS)
    if kind == "ron":
        return engine.execute_action(actor, GameAction.RON)
    if kind == "pon":
        return engine.execute_action(actor, GameAction.PON)
    if kind == "kan":
        return engine.execute_action(actor, GameAction.KAN, tile=engine._last_discarded_tile)
    if kind == "chi":
        sequence_keys = response.get("sequence", [])
        sequence = [_find_tile(engine._hands[actor].tiles, sequence_key) for sequence_key in sequence_keys]
        if any(tile is None for tile in sequence):
            raise ValueError("Chi sequence is no longer available")
        return engine.execute_action(actor, GameAction.CHI, sequence=[tile for tile in sequence if tile is not None])
    raise ValueError(f"Unsupported call response: {kind}")


def apply_action(engine: RuleEngine, spec: ActionSpec) -> RuleEngine:
    if spec.payload.get("responses") or spec.kind == "pass":
        before_remaining = engine._tile_set.remaining if engine._tile_set else 0
        live_before = int(getattr(engine, "_lab_live_draws", 0))
        result = None
        for player in sorted(engine.waiting_for_actions):
            response = spec.payload["responses"].get(str(player))
            if response is None:
                result = engine.execute_action(player, GameAction.PASS)
            else:
                result = _execute_response(engine, response)
        responses = list((spec.payload.get("responses") or {}).values())
        for response in responses:
            if response.get("kind") in {"chi", "pon"}:
                caller = int(response["actor"])
                hand = engine._hands[caller]
                if hand.melds:
                    engine._lab_kuikae = (caller, len(hand.discards), kuikae_forbidden_types(hand.melds[-1]))
        after_remaining = engine._tile_set.remaining if engine._tile_set else before_remaining
        if any(response.get("kind") == "kan" for response in responses):
            replenish_live_wall(engine)
            engine._lab_pending_draw_wall = None
        elif after_remaining < before_remaining:
            # Passing a call window makes pyriichi draw the next player's tile.
            engine._lab_live_draws = live_before + 1
            engine._lab_pending_draw_wall = live_before
        else:
            engine._lab_pending_draw_wall = None
        engine._lab_last_discard_draw = None
        engine._lab_last_result = result
        engine._lab_path.append(spec.id)
        return engine

    actor = spec.actor
    if actor is None:
        raise ValueError("Action has no actor")
    kind = spec.kind
    before_remaining = engine._tile_set.remaining if engine._tile_set else 0
    live_before = int(getattr(engine, "_lab_live_draws", 0))
    if kind == "draw":
        result = engine.execute_action(actor, GameAction.DRAW)
    elif kind == "discard":
        tile = _find_tile(engine._hands[actor].tiles, spec.tile)
        if tile is None:
            raise ValueError("Discard tile is no longer available")
        result = engine.execute_action(actor, GameAction.DISCARD, tile=tile)
    elif kind == "riichi":
        tile = _find_tile(engine._hands[actor].tiles, spec.tile)
        if tile is None:
            raise ValueError("Riichi discard tile is no longer available")
        result = engine.execute_action(actor, GameAction.DECLARE_RIICHI, tile=tile)
    elif kind == "tsumo":
        result = engine.execute_action(actor, GameAction.TSUMO)
    elif kind == "kyuushu":
        result = engine.execute_action(actor, GameAction.DECLARE_KYUUSHU_KYUUHAI)
    elif kind == "ankan":
        tile = _find_tile(engine._hands[actor].tiles, spec.tile)
        if tile is None:
            raise ValueError("Ankan tile is no longer available")
        result = engine.execute_action(actor, GameAction.DECLARE_ANKAN, tile=tile)
    elif kind == "kan":
        tile = _find_tile(engine._hands[actor].tiles, spec.tile)
        if tile is None and engine._last_discarded_tile and tile_key(engine._last_discarded_tile) == spec.tile:
            tile = engine._last_discarded_tile
        result = engine.execute_action(actor, GameAction.KAN, tile=tile)
    else:
        raise ValueError(f"Unsupported direct action: {kind}")
    if result.rinshan_win is not None:
        result.winners = [actor]
        result.win_results = {actor: result.rinshan_win}
    after_remaining = engine._tile_set.remaining if engine._tile_set else before_remaining
    if kind == "draw":
        engine._lab_live_draws = live_before + 1
        engine._lab_pending_draw_wall = live_before
        engine._lab_last_discard_draw = None
    elif kind in {"discard", "riichi"}:
        if after_remaining < before_remaining:
            # No call window: pyriichi already drew the next player's tile.
            engine._lab_live_draws = live_before + 1
            engine._lab_pending_draw_wall = live_before
            engine._lab_last_discard_draw = None
        else:
            engine._lab_last_discard_draw = getattr(engine, "_lab_pending_draw_wall", None)
            engine._lab_pending_draw_wall = None
    elif kind in {"ankan", "kan"}:
        replenish_live_wall(engine)
        engine._lab_pending_draw_wall = None
        engine._lab_last_discard_draw = None
    engine._lab_last_result = result
    engine._lab_path.append(spec.id)
    return engine


def clone_engine(engine: RuleEngine) -> RuleEngine:
    cloned = copy.deepcopy(engine)
    cloned._lab_path = list(engine._lab_path)
    return cloned


def ranks(scores: list[int]) -> list[int]:
    order = sorted(range(len(scores)), key=lambda player: (-scores[player], player))
    result = [0] * len(scores)
    for rank, player in enumerate(order, start=1):
        result[player] = rank
    return result


def result_payload(engine: RuleEngine) -> dict[str, Any] | None:
    if engine._phase not in {GamePhase.WINNING, GamePhase.RYUUKYOKU, GamePhase.ENDED}:
        return None
    result = engine._lab_last_result
    scores = engine.game_state.scores
    initial = getattr(engine, "_lab_round_initial_scores", scores)
    payload: dict[str, Any] = {
        "phase": engine._phase.value,
        "scores": scores,
        "deltas": [score - start for score, start in zip(scores, initial)],
        "ranks": ranks(scores),
        "winners": [],
        "win_details": [],
        "ryuukyoku": None,
    }
    lab_terminal = getattr(engine, "_lab_terminal", None)
    if lab_terminal:
        payload["winners"] = lab_terminal.get("winners", [])
        payload["win_details"] = lab_terminal.get("win_details", [])
        payload["ryuukyoku"] = lab_terminal.get("ryuukyoku")
        return payload
    if result is not None and result.win_results:
        payload["winners"] = list(result.win_results)
        for player, win in result.win_results.items():
            is_tsumo = bool(win.score_result.is_tsumo)
            winning_tile = None
            if is_tsumo:
                if engine._last_drawn_tile and engine._last_drawn_tile[0] == player:
                    winning_tile = engine._last_drawn_tile[1]
            else:
                winning_tile = engine._last_discarded_tile
            breakdown = dora_breakdown(engine, player, winning_tile, is_tsumo)
            points = clean_win_points(win)
            payload["win_details"].append(
                {
                    "player": player,
                    "han": win.han,
                    "fu": win.fu,
                    "points": points["points"],
                    "hand_points": points["hand_points"],
                    "honba_bonus": points["honba_bonus"],
                    "stick_bonus": points["stick_bonus"],
                    "dora": breakdown["dora"],
                    "ura": breakdown["ura"],
                    "aka": breakdown["aka"],
                    "riichi": bool(engine._hands[player].is_riichi),
                    "yaku": [{"name": item.yaku.value, "han": item.han} for item in win.yaku],
                    "tsumo": is_tsumo,
                }
            )
    if result is not None and result.ryuukyoku is not None:
        payload["ryuukyoku"] = result.ryuukyoku.ryuukyoku_type.value if result.ryuukyoku.ryuukyoku_type else "unknown"
    elif engine._phase == GamePhase.RYUUKYOKU:
        payload["ryuukyoku"] = "exhaustive_draw"
    return payload


def state_payload(
    engine: RuleEngine,
    names: list[str],
    round_info: dict[str, Any],
    options: list[ActionSpec] | None = None,
    realized: str | None = None,
    analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if options is None:
        options = turn_options(engine)
        if engine._phase == GamePhase.PLAYING:
            from .schools import evaluate_options

            analysis = evaluate_options(engine, options, None)
    tile_set = engine._tile_set
    hands = []
    for player, hand in enumerate(engine._hands):
        drawn = hand.last_drawn_tile
        hands.append(
            {
                "player": player,
                "name": names[player],
                "tiles": [_tile_dict(tile, tile is drawn) for tile in sorted(hand.tiles, key=tile_sort_key)],
                "melds": [_meld_dict(meld) for meld in hand.melds],
                "discards": _discards_payload(hand),
                "riichi": hand.is_riichi,
                "last_draw": _tile_dict(hand.last_drawn_tile) if hand.last_drawn_tile else None,
                "tenpai": hand.is_tenpai(),
            }
        )
    return {
        "phase": engine._phase.value,
        "round": round_info,
        "scores": engine.game_state.scores,
        "current_player": engine._current_player,
        "wall": {
            "live": tile_set.remaining if tile_set else 0,
            "dead": tile_set.wall_remaining if tile_set else 0,
            "rinshan": len(tile_set._rinshan_tiles) if tile_set else 0,
        },
        "dora_markers": [_tile_dict(tile) for tile in engine.get_revealed_dora_indicators()],
        "hands": hands,
        "last_discard": _tile_dict(engine._last_discarded_tile) if engine._last_discarded_tile else None,
        "last_discard_player": engine._last_discarded_player,
        "waiting": {str(player): [action.value for action in actions] for player, actions in engine.waiting_for_actions.items()},
        "options": [option.to_dict() for option in options],
        "realized_option": realized,
        "result": result_payload(engine),
        "path": list(engine._lab_path),
        "analysis": analysis,
        "school_defs": _school_defs(),
        "meta_school_defs": _meta_school_defs(),
        "state_defs": _state_defs(),
    }


def _school_defs() -> list[dict[str, Any]]:
    from .schools import SCHOOL_DEFS

    return SCHOOL_DEFS


def _meta_school_defs() -> list[dict[str, Any]]:
    from .schools import META_SCHOOL_DEFS

    return META_SCHOOL_DEFS


def _state_defs() -> list[dict[str, Any]]:
    from .schools import STATE_DEFS

    return STATE_DEFS


def randomize_unseen_wall(engine: RuleEngine, rng: random.Random) -> None:
    tile_set = engine._tile_set
    if tile_set is None:
        return
    known_dora = list(tile_set._dora_indicators[: 1 + engine._kan_count])
    pool = list(tile_set._tiles) + list(tile_set._rinshan_tiles) + list(tile_set._wall)
    for indicator in known_dora:
        for index, tile in enumerate(pool):
            if tile is indicator:
                pool.pop(index)
                break
    rng.shuffle(pool)
    live_count = len(tile_set._tiles)
    rinshan_count = len(tile_set._rinshan_tiles)
    tile_set._tiles = pool[:live_count]
    tile_set._rinshan_tiles = pool[live_count : live_count + rinshan_count]
    dead = [None] * 14
    for index, indicator in enumerate(known_dora):
        dead[4 + index] = indicator
    remaining = pool[live_count + rinshan_count :]
    for index in range(14):
        if dead[index] is None:
            dead[index] = remaining.pop()
    tile_set._wall = [tile for tile in dead if tile is not None]
    tile_set._ura_dora_indicators = tile_set._wall[9:14]
