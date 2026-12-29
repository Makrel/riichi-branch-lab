from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "release"
sys.path.insert(0, str(ROOT))

from pyriichi.hand import Hand
from pyriichi.tiles import Suit, Tile

from riichi_lab.replay import _hand_chi, _hand_pon


def filler(count: int = 9) -> list[Tile]:
    return [Tile(Suit.HONORS, 1 + (index % 7)) for index in range(count)]


class RedFiveReplayTests(unittest.TestCase):
    def test_chi_keeps_red_five_when_normal_five_is_consumed(self):
        red = Tile(Suit.MANZU, 5, is_red_dora=True)
        normal = Tile(Suit.MANZU, 5)
        hand = Hand([
            Tile(Suit.MANZU, 4), red, normal, Tile(Suit.MANZU, 6),
            *filler(),
        ])
        called = Tile(Suit.MANZU, 3)
        _hand_chi(hand, called, [Tile(Suit.MANZU, 4), Tile(Suit.MANZU, 5)], 3)
        self.assertEqual(sum(tile.is_red_dora for tile in hand.tiles), 1)
        self.assertEqual(sum(tile.is_red_dora for tile in hand.melds[0].tiles), 0)
        self.assertTrue(any(tile.is_red_dora for tile in hand.tiles))

    def test_pon_removes_exact_red_and_normal_fives(self):
        red = Tile(Suit.MANZU, 5, is_red_dora=True)
        n1 = Tile(Suit.MANZU, 5)
        n2 = Tile(Suit.MANZU, 5)
        hand = Hand([red, n1, n2, *filler(10)])
        called = Tile(Suit.MANZU, 5)
        _hand_pon(hand, called, [red, n1], 1)
        self.assertEqual(sum(tile.is_red_dora for tile in hand.tiles), 0)
        self.assertEqual(sum(tile.is_red_dora for tile in hand.melds[0].tiles), 1)
        remaining = [tile for tile in hand.tiles if tile.suit == Suit.MANZU and tile.rank == 5]
        self.assertEqual(len(remaining), 1)
        self.assertFalse(remaining[0].is_red_dora)

    def test_pon_keeps_red_five_when_normal_fives_are_consumed(self):
        red = Tile(Suit.MANZU, 5, is_red_dora=True)
        n1 = Tile(Suit.MANZU, 5)
        n2 = Tile(Suit.MANZU, 5)
        hand = Hand([red, n1, n2, *filler(10)])
        called = Tile(Suit.MANZU, 5)
        _hand_pon(hand, called, [n1, n2], 1)
        self.assertEqual(sum(tile.is_red_dora for tile in hand.tiles), 1)
        self.assertEqual(sum(tile.is_red_dora for tile in hand.melds[0].tiles), 0)


if __name__ == "__main__":
    unittest.main()
