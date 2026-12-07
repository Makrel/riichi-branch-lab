from __future__ import annotations

from functools import lru_cache
from typing import Any

from mahjong.shanten import Shanten
from pyriichi.game_state import Wind
from pyriichi.rules import RuleEngine
from pyriichi.tiles import Suit, Tile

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
        return 95.0
    if copies == 2:
        return 75.0
    if copies == 1:
        return 55.0
    round_wind = 27 + list(Wind).index(engine.game_state.round_wind)
    seat_wind = 27 + (actor - engine.game_state.dealer) % 4
    return 25.0 if index in VALUE_HONORS | {round_wind, seat_wind} else 45.0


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
        return float({1: 60, 2: 50, 3: 42, 4: 32, 5: 28, 6: 32, 7: 42, 8: 50, 9: 60}[rank]), ["нет активных угроз"]

    safeties: list[float] = []
    notes: list[str] = []
    live_ratio = engine._tile_set.remaining / 70 if engine._tile_set else 0
    for player in threats:
        hand = engine._hands[player]
        discarded_types = {tile_type(discard) for discard in hand.discards}
        if hand.is_riichi and index in discarded_types:
            safeties.append(100.0)
            notes.append(f"гэнбуцу P{player + 1}")
            continue
        if index >= 27:
            safety = _honor_safety(index, visible, actor, engine)
        else:
            rank = index % 9 + 1
            safety = float({1: 55, 2: 45, 3: 35, 4: 25, 5: 20, 6: 25, 7: 35, 8: 45, 9: 55}[rank])
            if hand.is_riichi:
                middle_for = {1: 4, 7: 4, 2: 5, 8: 5, 3: 6, 9: 6}
                if rank in middle_for and middle_for[rank] + (index // 9) * 9 in discarded_types:
                    safety += 25
                    notes.append(f"судзи P{player + 1}")
                if rank in {4, 5, 6}:
                    endpoints = [value + (index // 9) * 9 for value in (rank - 3, rank + 3) if 1 <= value <= 9]
                    safe_endpoints = sum(1 for endpoint in endpoints if endpoint in discarded_types)
                    safety += 12 * safe_endpoints
                    if safe_endpoints:
                        notes.append(f"судзи P{player + 1}")
                if rank in {1, 2} and visible[index + 2] >= 4:
                    safety += 15
                    notes.append(f"кабэ P{player + 1}")
                if rank in {8, 9} and visible[index - 2] >= 4:
                    safety += 15
                    notes.append(f"кабэ P{player + 1}")
                safety -= (1 - live_ratio) * 15
                if player == engine.game_state.dealer:
                    safety -= 8
            else:
                safety -= 10
        safeties.append(safety)
    safety = min(safeties) if safeties else 50.0
    if len(threats) > 1:
        notes.append(f"угроз: {len(threats)}")
    return max(0.0, min(100.0, safety)), list(dict.fromkeys(notes))
