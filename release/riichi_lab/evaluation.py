from __future__ import annotations

from functools import lru_cache
from typing import Any

from mahjong.shanten import Shanten
from pyriichi.game_state import Wind
from pyriichi.rules import RuleEngine
from pyriichi.tiles import Suit, Tile

from . import houou_tables as ht
from .engine import ActionSpec
from .mjlog import tile_key

SUIT_INDEX = {Suit.MANZU: 0, Suit.PINZU: 1, Suit.SOUZU: 2, Suit.HONORS: 3}
TERMINALS_AND_HONORS = {0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33}
VALUE_HONORS = {31, 32, 33}


def tile_type(tile: Tile) -> int:
    if tile.suit == Suit.HONORS:
        return 27 + tile.rank - 1
    return SUIT_INDEX[tile.suit] * 9 + tile.rank - 1


def counts_34(tiles: list[Tile]) -> tuple[int, ...]:
    counts = [0] * 34
    for tile in tiles:
        counts[tile_type(tile)] += 1
    return tuple(counts)


@lru_cache(maxsize=50000)
def _shanten_cached(counts: tuple[int, ...], special_hands: bool) -> int:
    return Shanten.calculate_shanten(
        list(counts),
        use_chiitoitsu=special_hands,
        use_kokushi=special_hands,
    )


def hand_shanten(hand: Any) -> int:
    return _shanten_cached(counts_34(hand.tiles), not bool(hand.melds))


def _find_tile(tiles: list[Tile], key: str) -> Tile | None:
    return next((tile for tile in tiles if tile_key(tile) == key), None)


def _visible_counts(engine: RuleEngine, actor: int) -> tuple[int, ...]:
    tiles = list(engine._hands[actor].tiles)
    for player in range(4):
        tiles.extend(engine._hands[player].discards)
        for meld in engine._hands[player].melds:
            tiles.extend(meld.tiles)
    tiles.extend(engine.get_revealed_dora_indicators())
    return counts_34(tiles)


def _ukeire(
    counts: tuple[int, ...],
    base_shanten: int,
    visible_counts: tuple[int, ...],
    special_hands: bool,
) -> tuple[int, int, dict[str, int]]:
    if base_shanten < 0:
        return 0, 0, {}
    effective: dict[str, int] = {}
    for index in range(34):
        remaining = max(0, 4 - visible_counts[index])
        if remaining <= 0:
            continue
        improved = list(counts)
        improved[index] += 1
        if _shanten_cached(tuple(improved), special_hands) < base_shanten:
            effective[index] = remaining
    labels = []
    for index in effective:
        if index < 27:
            suit = "mps"[index // 9]
            labels.append(f"{index % 9 + 1}{suit}")
        else:
            labels.append("ESWNPFC"[index - 27])
    return sum(effective.values()), len(effective), dict(zip(labels, effective.values()))


def _honor_safety(index: int, visible: tuple[int, ...], actor: int, engine: RuleEngine) -> float:
    copies = visible[index]
    if copies >= 3:
        return ht.NO_THREAT_HONOR_SAFETY[3]
    if copies == 2:
        return ht.NO_THREAT_HONOR_SAFETY[2]
    if copies == 1:
        return ht.NO_THREAT_HONOR_SAFETY[1]
    round_wind = 27 + list(Wind).index(engine.game_state.round_wind)
    seat_wind = 27 + (actor - engine.game_state.dealer) % 4
    return 25.0 if index in VALUE_HONORS | {round_wind, seat_wind} else ht.NO_THREAT_HONOR_SAFETY[0]


def _dora_types(engine: RuleEngine) -> set[int]:
    return {tile_type(tile) for tile in engine.get_revealed_dora_tiles()}


def tile_danger(
    engine: RuleEngine,
    actor: int,
    index: int,
    player: int,
    visible: tuple[int, ...],
    *,
    dealer_mult: float | None = None,
    dora_mult: float | None = None,
    senki_penalty: float | None = None,
    ura_penalty: float | None = None,
) -> tuple[str, float, list[str]]:
    """Deal-in percent of tile ``index`` against one opponent.

    The class tables and multipliers come from ``houou_tables``; the reachable
    exceptions (genbutsu, temporary furiten) return exactly zero.
    """
    hand = engine._hands[player]
    notes: list[str] = []
    discards = hand.discards
    discard_types = {tile_type(tile) for tile in discards}
    if index in discard_types:
        return "100%", 0.0, [f"гэнбуцу P{player + 1}"]
    last_tile = engine._last_discarded_tile
    if last_tile is not None and tile_type(last_tile) == index and player != engine._last_discarded_player:
        return "100%", 0.0, ["временный фуритен"]

    rank = index % 9 + 1
    base = (index // 9) * 9 if index < 27 else None
    dealer_mult = ht.DEALER_MULT if dealer_mult is None else dealer_mult
    if dora_mult is None:
        dora_mult = ht.DORA_MULT_RIICHI if hand.is_riichi else ht.DORA_MULT_OPEN
    elif not hand.is_riichi:
        dora_mult = max(dora_mult, ht.DORA_MULT_OPEN)
    senki_penalty = ht.SENKI_PENALTY if senki_penalty is None else senki_penalty
    ura_penalty = ht.URA_PENALTY if ura_penalty is None else ura_penalty

    if index >= 27:
        label, danger = ht.HONOR_DANGER[visible[index]]
    elif rank == 1:
        suji = base + 3 in discard_types
        label, danger = ht.SUJI_DANGER[1] if suji else ht.NOSUJI_DANGER[1]
        if suji:
            notes.append(f"судзи P{player + 1}")
    elif rank == 9:
        suji = base + 5 in discard_types
        label, danger = ht.SUJI_DANGER[9] if suji else ht.NOSUJI_DANGER[9]
        if suji:
            notes.append(f"судзи P{player + 1}")
    elif rank in {2, 8}:
        suji = base + 4 in discard_types
        label, danger = ht.SUJI_DANGER[rank] if suji else ht.NOSUJI_DANGER[rank]
        if suji:
            notes.append(f"судзи P{player + 1}")
    elif rank in {3, 7}:
        endpoint = base + (5 if rank == 3 else 3)
        suji = endpoint in discard_types
        label, danger = ht.SUJI_DANGER[rank] if suji else ht.NOSUJI_DANGER[rank]
        if suji:
            notes.append(f"судзи P{player + 1}")
    else:
        endpoints = [base + (rank - 4), base + (rank + 2)]
        hits = sum(1 for endpoint in endpoints if 0 <= endpoint - base < 9 and endpoint in discard_types)
        if hits >= 2:
            label, danger = ht.FULL_SUJI_456
            notes.append(f"полное судзи P{player + 1}")
        elif hits == 1:
            label, danger = ht.HALF_SUJI_456
            notes.append(f"полусудзи P{player + 1}")
        else:
            label, danger = ht.NOSUJI_DANGER[rank]

    if index < 27:
        for k, targets in ht.KABE_TARGETS.items():
            if rank in targets and visible[base + k - 1] >= 4:
                danger *= ht.KABE_MULT
                notes.append(f"кабе P{player + 1}")
                break
        for tile in discards[:6]:
            d_index = tile_type(tile)
            if d_index >= 27 or d_index // 9 != index // 9:
                continue
            d_rank = d_index % 9 + 1
            if rank < 5 < d_rank and d_rank - rank <= 2:
                danger *= ht.SOTOGAWA_MULT
                notes.append(f"сотогава P{player + 1}")
                break
            if rank > 5 > d_rank and rank - d_rank <= 2:
                danger *= ht.SOTOGAWA_MULT
                notes.append(f"сотогава P{player + 1}")
                break
        for turn_no, tile in enumerate(discards):
            d_index = tile_type(tile)
            if d_index >= 27 or d_index // 9 != index // 9:
                continue
            gap = abs(d_index % 9 + 1 - rank)
            if turn_no < 6 and gap == 2:
                danger += senki_penalty
                notes.append("сэнки-судзи")
            elif turn_no >= 6 and gap == 1:
                danger += ura_penalty
                notes.append("ура-судзи")

    if index in _dora_types(engine):
        danger *= dora_mult
        notes.append("дора")
    if player == engine.game_state.dealer:
        danger *= dealer_mult
    return label, max(0.0, danger), notes


def _tile_safety(engine: RuleEngine, actor: int, tile: Tile, visible: tuple[int, ...]) -> tuple[float, list[str]]:
    index = tile_type(tile)
    threats = [
        player
        for player in range(4)
        if player != actor and (engine._hands[player].is_riichi or engine._hands[player].melds)
    ]
    if not threats:
        if index >= 27:
            return _honor_safety(index, visible, actor, engine), ["нет активных угроз"]
        rank = index % 9 + 1
        return ht.NO_THREAT_RANK_SAFETY[rank], ["нет активных угроз"]

    worst_danger = 0.0
    notes: list[str] = []
    for player in threats:
        hand = engine._hands[player]
        _, danger, detail = tile_danger(engine, actor, index, player, visible)
        if not hand.is_riichi:
            danger *= ht.open_threat_factor(len(hand.melds), len(hand.discards) + 1)
        worst_danger = max(worst_danger, danger)
        notes.extend(detail)
    if len(threats) > 1:
        notes.append(f"угроз: {len(threats)}")
    level = ht.safety_level_from_danger(worst_danger)
    notes.append(f"ур. безопасности {level}/6 ({ht.safety_level_name(level)})")
    safety = max(0.0, min(100.0, 100.0 - worst_danger))
    return safety, list(dict.fromkeys(notes))
