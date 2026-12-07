"""Fast replacement for pyriichi's expensive tenpai-discard scan.

``Hand.add_tile`` eagerly calls ``calculate_tenpai_discards`` for every draw,
which brute-forces winning hands and dominates both timeline building and the
school-guided search. The project already has a cached shanten calculator, so
the same predicate can be answered with 14 cached lookups instead of a full
winning-hand search.
"""
from __future__ import annotations

from pyriichi.hand import Hand


def _fast_calculate_tenpai_discards(self) -> list:
    if any(not meld.is_concealed() for meld in self._melds):
        # Only open melds (chi/pon/open kan) prevent riichi. A closed kan keeps
        # the hand concealed and must still produce riichi discards.
        return []
    # Lazy import: evaluation imports engine, which imports this module.
    from .evaluation import _shanten_cached, counts_34, tile_type
    from .mjlog import unique_tiles

    counts = counts_34(self._tiles)
    # Only scan when a discard is actually pending: with m melds the hand
    # holds 14-3m concealed tiles before the discard (11 for one closed kan).
    # pyriichi also calls this right after Hand.kan(), where the rinshan tile
    # has not been drawn yet (10 tiles) — there is nothing to discard then.
    if len(self._tiles) != 14 - 3 * len(self._melds):
        return []
    # Chiitoitsu/kokushi are impossible once any meld (including a closed kan)
    # exists; the shanten calculator treats the missing groups as open melds.
    special = not self._melds
    result = []
    for tile in unique_tiles(self._tiles):
        index = tile_type(tile)
        if counts[index] <= 0:
            continue
        reduced = list(counts)
        reduced[index] -= 1
        if _shanten_cached(tuple(reduced), special) == 0:
            result.append(tile)
    return result


def install() -> None:
    if getattr(Hand, "_lab_fast_tenpai", False):
        return
    Hand.calculate_tenpai_discards = _fast_calculate_tenpai_discards
    Hand._lab_fast_tenpai = True


install()