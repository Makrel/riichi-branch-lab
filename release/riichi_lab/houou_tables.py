"""Calibrated Houou statistics used by the analysis heuristics.

Values are selected numeric facts from the Houou replay analyses compiled by
``chienshyong/houou-statistics`` (893,440 Tenhou Houou hanchan, 2016-2020; the
fork of ``Euophrys/houou-analysis``, MIT) and the public ``wait_winrates``
table derived from Path of Houou (1.2M riichi hands). Only small numeric facts
are reproduced here, not the source tables. Provenance and caveats:
``research/13_bibliografiya_rasshirennyy_poisk.md``, section 13.2.3.

Percentages are deal-in / win rates in percent unless the name says otherwise.
"""

from __future__ import annotations

from bisect import bisect_left

# ---------------------------------------------------------------------------
# Danger of a tile against a riichi hand
# ---------------------------------------------------------------------------

# Visible copies of an honour tile -> (rank label, deal-in percent).
HONOR_DANGER: dict[int, tuple[str, float]] = {
    4: ("100%", 0.0),
    3: ("AAA", 0.3),
    2: ("A", 2.2),
    1: ("B", 4.9),
    0: ("B-", 6.2),
}

# Suji tile (the riichi player discarded the other end of the ryanmen).
SUJI_DANGER: dict[int, tuple[str, float]] = {
    1: ("A+", 1.9), 9: ("A+", 1.9),
    2: ("B+", 4.0), 8: ("B+", 4.0),
    3: ("B", 5.6), 7: ("B", 5.6),
    4: ("AAA", 2.4), 5: ("AAA", 2.4), 6: ("AAA", 2.4),
}

# No suji at all.
NOSUJI_DANGER: dict[int, tuple[str, float]] = {
    1: ("CC", 8.0), 9: ("CC", 8.0),
    2: ("DDD", 9.2), 8: ("DDD", 9.2),
    3: ("DD", 10.1), 7: ("DD", 10.1),
    4: ("D", 13.9), 5: ("D", 13.9), 6: ("D", 13.9),
}

HALF_SUJI_456 = ("C", 8.1)
FULL_SUJI_456 = ("AAA", 2.4)
KABE_MULT = 0.55
SOTOGAWA_MULT = 0.8

# Which tile makes a rank safe when all four copies are visible (wall).
KABE_TARGETS: dict[int, tuple[int, ...]] = {
    1: (2,), 2: (1, 3), 3: (1, 2), 4: (2, 6),
    5: (3, 7), 6: (4, 8), 7: (8, 9),
}

SENKI_PENALTY = 2.0  # early discard of the same suit, gap 2
URA_PENALTY = 1.5    # late discard of the same suit, gap 1
DEALER_MULT = 1.5
DORA_MULT_RIICHI = 1.5   # dora is ~50% more dangerous against riichi
DORA_MULT_OPEN = 1.8     # ... and ~80% more dangerous against open hands

# ---------------------------------------------------------------------------
# Cost of folding (points), Houou Betaori Cost sheet
# ---------------------------------------------------------------------------

BETAORI_VS_1_RIICHI_ND: dict[int, int] = {
    4: -2000, 6: -1900, 8: -1900, 10: -1900, 12: -1800, 14: -1700, 16: -1400, 18: -1500,
}
BETAORI_VS_1_RIICHI_DEALER: dict[int, int] = {
    4: -1200, 6: -1100, 8: -1100, 10: -1200, 12: -1200, 14: -1200, 16: -1300, 18: -1400,
}
BETAORI_VS_2_RIICHI_ND: dict[int, int] = {
    4: -1900, 6: -1800, 8: -1700, 10: -1700, 12: -1600, 14: -1500, 16: -1400, 18: -1400,
}
BETAORI_NO_RIICHI_ND = -1600
BETAORI_NO_RIICHI_DEALER = -1200
FOLD_COST_DEFAULT = 1800


def _interp(points: dict[int, int], turn: int) -> int:
    keys = sorted(points)
    if turn <= keys[0]:
        return points[keys[0]]
    if turn >= keys[-1]:
        return points[keys[-1]]
    lo = max(k for k in keys if k <= turn)
    hi = min(k for k in keys if k >= turn)
    if lo == hi:
        return points[lo]
    weight = (turn - lo) / (hi - lo)
    return int(round(points[lo] + (points[hi] - points[lo]) * weight))


def fold_cost_estimate(turn: int, riichi_count: int, dealer: bool) -> int:
    """Expected cost of folding, from the Houou Betaori Cost table."""
    if riichi_count <= 0:
        return BETAORI_NO_RIICHI_DEALER if dealer else BETAORI_NO_RIICHI_ND
    if riichi_count == 1:
        table = BETAORI_VS_1_RIICHI_DEALER if dealer else BETAORI_VS_1_RIICHI_ND
        return _interp(table, turn)
    return _interp(BETAORI_VS_2_RIICHI_ND, turn)


# Average value of a winning hand (points). Houou average win is ~5640;
# the dealer premium follows the 1.5x dealer multiplier used elsewhere.
RIICHI_VALUE_NODEALER = 5600
RIICHI_VALUE_DEALER = 8400

# ---------------------------------------------------------------------------
# Wait shape win rates (fraction), by number of visible outs
# Source: wait_winrates.csv (Path of Houou, 1.2M riichi hands).
# Lists are indexed by visible outs 0..N.
# ---------------------------------------------------------------------------

SANMENCHAN_WINRATE: dict[str, list[float]] = {
    "147": [0.775, 0.733, 0.688, 0.629, 0.570, 0.507, 0.440, 0.368, 0.311, 0.200, 0.300],
    "258": [0.754, 0.708, 0.657, 0.606, 0.551, 0.497, 0.440, 0.358, 0.304, 0.157, 0.231],
    "369": [0.772, 0.732, 0.687, 0.633, 0.574, 0.511, 0.441, 0.376, 0.302, 0.236, 0.286],
}
RYANMEN_WINRATE: dict[str, list[float]] = {
    "14": [0.664, 0.625, 0.572, 0.502, 0.421, 0.352, 0.266, 0.133],
    "25": [0.607, 0.559, 0.503, 0.440, 0.375, 0.294, 0.228, 0.103],
    "36": [0.581, 0.529, 0.469, 0.407, 0.345, 0.283, 0.193, 0.113],
    "47": [0.582, 0.529, 0.468, 0.405, 0.345, 0.279, 0.203, 0.102],
    "58": [0.608, 0.558, 0.501, 0.438, 0.372, 0.300, 0.196, 0.124],
    "69": [0.666, 0.624, 0.570, 0.502, 0.427, 0.345, 0.255, 0.136],
}
# Single wait by tile rank; index = visible outs 0..3.
SINGLE_WINRATE: dict[str, list[float]] = {
    "1": [0.688, 0.488, 0.461, 0.300],
    "2": [0.478, 0.416, 0.344, 0.189],
    "3": [0.434, 0.362, 0.281, 0.164],
    "4": [0.381, 0.304, 0.232, 0.128],
    "5": [0.357, 0.288, 0.216, 0.121],
    "6": [0.379, 0.306, 0.232, 0.109],
    "7": [0.434, 0.359, 0.274, 0.167],
    "8": [0.477, 0.412, 0.338, 0.201],
    "9": [0.579, 0.487, 0.470, 0.304],
    "Z": [0.507, 0.495, 0.568, 0.418],
}
HONOR_SHANPON_WINRATE = [0.647, 0.592, 0.486, 0.272]  # Z+Z, visible outs 0..3
GOOD_WAIT_WINRATE = 0.50


def _average(rows: list[list[float]]) -> list[float]:
    length = min(len(row) for row in rows)
    return [sum(row[i] for row in rows) / len(rows) for i in range(length)]


_SANMEN_AVG = _average(list(SANMENCHAN_WINRATE.values()))
_RYANMEN_AVG = _average(list(RYANMEN_WINRATE.values()))
_SINGLE_AVG = _average(list(SINGLE_WINRATE.values()))


def wait_winrate_proxy(kinds: int, live_copies: int) -> float:
    """Approximate win rate from width and live outs.

    The source tables index by *visible* outs, so a wider shape is normalized
    by its maximum width (2 kinds -> 8 copies, 3+ kinds -> 12, single -> 4).
    """
    if live_copies <= 0:
        return 0.0
    if kinds >= 3:
        visible = max(0, 4 * min(kinds, 3) - live_copies)
        table = _SANMEN_AVG
    elif kinds == 2:
        visible = max(0, 8 - live_copies)
        table = _RYANMEN_AVG
    else:
        visible = max(0, 4 - live_copies)
        table = _SINGLE_AVG
    return table[min(visible, len(table) - 1)]


# ---------------------------------------------------------------------------
# Open-hand tenpai chance (fraction) by number of calls and turn
# Source: Open Tenpai sheet, non-honitsu hands.
# ---------------------------------------------------------------------------

_OPEN_TENPAI_TURNS = [4, 8, 12, 16]
_OPEN_TENPAI: dict[int, list[float]] = {
    0: [0.0063, 0.0446, 0.1176, 0.1946],
    1: [0.0584, 0.1896, 0.4097, 0.6321],
    2: [0.1818, 0.3797, 0.5893, 0.7587],
    3: [0.5238, 0.6921, 0.8163, 0.8997],
}


def open_tenpai_chance(calls: int, turn: int) -> float:
    calls = max(0, min(3, int(calls)))
    turn = max(_OPEN_TENPAI_TURNS[0], min(_OPEN_TENPAI_TURNS[-1], int(turn)))
    row = _OPEN_TENPAI[calls]
    index = bisect_left(_OPEN_TENPAI_TURNS, turn)
    if index <= 0:
        return row[0]
    if index >= len(_OPEN_TENPAI_TURNS):
        return row[-1]
    lo, hi = index - 1, index
    weight = (turn - _OPEN_TENPAI_TURNS[lo]) / (_OPEN_TENPAI_TURNS[hi] - _OPEN_TENPAI_TURNS[lo])
    return row[lo] + (row[hi] - row[lo]) * weight


def open_threat_factor(calls: int, turn: int, base: float = 0.4) -> float:
    """Scale a caller's danger by their tenpai chance, anchored at 1 call/turn 8."""
    baseline = open_tenpai_chance(1, 8)
    factor = base * open_tenpai_chance(calls, turn) / baseline
    return max(0.05, min(1.0, factor))


# ---------------------------------------------------------------------------
# All Last: chance to finish 4th by score gap
# Source: All Last 4th sheet. Gaps 0, 1000, ..., 11000, 12000+.
# ---------------------------------------------------------------------------

ALL_LAST_GAPS = [0, 1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000, 11000, 12000]
ALL_LAST_4TH: dict[tuple[int, str], list[float]] = {
    (3, "dealer"):     [0.5078, 0.4254, 0.3379, 0.2578, 0.2033, 0.1643, 0.1455, 0.1272, 0.1088, 0.1000, 0.0955, 0.0840, 0.0334],
    (3, "4th_dealer"): [0.3045, 0.2677, 0.2475, 0.2168, 0.1846, 0.1775, 0.1467, 0.1495, 0.1341, 0.1272, 0.1134, 0.1023, 0.0671],
    (3, "4th_nd"):     [0.3549, 0.3323, 0.2769, 0.2173, 0.1800, 0.1629, 0.1437, 0.1203, 0.0946, 0.0867, 0.0649, 0.0630, 0.0250],
    (4, "dealer"):     [0.6252, 0.6713, 0.7033, 0.7318, 0.7679, 0.7796, 0.8128, 0.8120, 0.8364, 0.8415, 0.8616, 0.8653, 0.9105],
    (4, "3rd_dealer"): [0.4228, 0.5249, 0.6103, 0.6926, 0.7603, 0.8017, 0.8203, 0.8487, 0.8719, 0.8767, 0.8830, 0.9039, 0.9591],
    (4, "3rd_nd"):     [0.5776, 0.6137, 0.6783, 0.7447, 0.7855, 0.8052, 0.8261, 0.8517, 0.8818, 0.8889, 0.9148, 0.9173, 0.9651],
}


def all_last_fourth_chance(gap: int, position: int, relation: str) -> float:
    """Chance to finish 4th in All Last.

    ``position`` is 3 or 4; ``relation`` is ``dealer`` (I am dealer),
    ``4th_dealer``/``4th_nd`` (opponent in 4th) or ``3rd_dealer``/``3rd_nd``.
    """
    key = (4 if position == 4 else 3, relation)
    row = ALL_LAST_4TH.get(key) or ALL_LAST_4TH[(3, "4th_nd")]
    gap = max(0, min(12000, int(gap)))
    index = bisect_left(ALL_LAST_GAPS, gap)
    if index >= len(ALL_LAST_GAPS):
        return row[-1]
    if ALL_LAST_GAPS[index] == gap or index == 0:
        return row[index]
    lo, hi = index - 1, index
    span = ALL_LAST_GAPS[hi] - ALL_LAST_GAPS[lo]
    weight = (gap - ALL_LAST_GAPS[lo]) / span
    return row[lo] + (row[hi] - row[lo]) * weight


# ---------------------------------------------------------------------------
# Six-level safety scale derived from the calibrated danger bands
# ---------------------------------------------------------------------------

SAFETY_LEVEL_NAMES = {
    0: "нет угроз",
    1: "генбуцу",
    2: "почти безопасен",
    3: "судзи / сильное достоинство",
    4: "кабе / видимое достоинство",
    5: "полусудзи / слабое достоинство",
    6: "опасный",
}


def safety_level_from_danger(danger: float) -> int:
    if danger <= 0.05:
        return 1
    if danger <= 2.0:
        return 2
    if danger <= 5.0:
        return 3
    if danger <= 8.0:
        return 4
    if danger <= 11.0:
        return 5
    return 6


def safety_level_name(level: int) -> str:
    return SAFETY_LEVEL_NAMES.get(int(level), SAFETY_LEVEL_NAMES[6])


# ---------------------------------------------------------------------------
# No-threat display safety (kept separate from threat-based danger)
# ---------------------------------------------------------------------------

NO_THREAT_RANK_SAFETY = {1: 60.0, 2: 50.0, 3: 42.0, 4: 32.0, 5: 28.0, 6: 32.0, 7: 42.0, 8: 50.0, 9: 60.0}
NO_THREAT_HONOR_SAFETY = {3: 95.0, 2: 75.0, 1: 55.0, 0: 45.0}