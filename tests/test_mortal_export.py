from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "release"))

from tools.mortal_export import (
    call_option_index,
    chi_index,
    discard_index,
    q_vector,
    turn_option_index,
)
from riichi_lab.engine import ActionSpec


class MortalExportHelpersTests(unittest.TestCase):
    def test_q_vector_expands_compact_values(self):
        full = q_vector({"q_values": [1.5, 2.5], "mask_bits": (1 << 0) | (1 << 45)})
        self.assertIsNotNone(full)
        self.assertEqual(full[0], 1.5)
        self.assertEqual(full[45], 2.5)
        self.assertIsNone(full[1])
        self.assertEqual(len(full), 46)

    def test_q_vector_rejects_mismatch_and_non_finite(self):
        self.assertIsNone(q_vector({"q_values": [1.0], "mask_bits": 1 << 0 | 1 << 1}))
        self.assertIsNone(q_vector({"q_values": [float("nan")], "mask_bits": 1}))
        self.assertIsNone(q_vector({"q_values": [1.0], "mask_bits": "1"}))

    def test_discard_index(self):
        self.assertEqual(discard_index("1m"), 0)
        self.assertEqual(discard_index("5mr"), 34)
        self.assertEqual(discard_index("5pr"), 35)
        self.assertEqual(discard_index("5sr"), 36)
        self.assertEqual(discard_index("E"), 27)
        self.assertEqual(discard_index("F"), 32)
        self.assertIsNone(discard_index(None))
        self.assertIsNone(discard_index("?"))

    def test_call_and_turn_indices(self):
        def option(**kwargs):
            return ActionSpec(id=kwargs.pop("id"), kind=kwargs.pop("kind"),
                              actor=kwargs.pop("actor", None), tile=kwargs.pop("tile", None),
                              payload=kwargs.pop("payload", {}))

        low = option(
            id="call:chi:2:7m", kind="chi", actor=2, tile="7m",
            payload={"responses": {"2": {"sequence": ["8m", "9m"]}}},
        )
        high = option(
            id="call:chi:2:9m", kind="chi", actor=2, tile="9m",
            payload={"responses": {"2": {"sequence": ["7m", "8m"]}}},
        )
        self.assertEqual(chi_index(low, 2), 38)
        self.assertEqual(chi_index(high, 2), 40)
        self.assertEqual(call_option_index(option(id="p", kind="pass")), 45)
        self.assertEqual(call_option_index(option(id="r", kind="ron")), 43)
        self.assertEqual(call_option_index(option(id="pon", kind="pon")), 41)
        self.assertEqual(call_option_index(option(id="kan", kind="kan")), 42)
        self.assertEqual(turn_option_index(option(id="d", kind="discard", tile="5mr")), 34)
        self.assertEqual(turn_option_index(option(id="r", kind="riichi", tile="5m")), 37)
        self.assertEqual(turn_option_index(option(id="k", kind="ankan", tile="5m")), 42)


if __name__ == "__main__":
    unittest.main()