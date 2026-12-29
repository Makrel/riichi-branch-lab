"""Calibrated Q-regret bands for Mortal reference verdicts.

These are distributional bands fitted on the low/medium-band decisions of the
1,000-game sample1000 set (700/300 split by games): allowed = p90 of human
regret, risky = p95, exact = Q-maximum.
They are not calibrated probabilities and do not turn Q into a school verdict.
"""
from __future__ import annotations

from typing import Any

EXACT_MAX = 0.0
ALLOWED_MAX = 1.6934
RISKY_MAX = 2.75
# Profile-only tolerance (not the UI verdict): p75 of human Q regret on the
# train split of sample1000 (tools/mortal_exact_calibrate.py). The proxy's
# 0.5 EV threshold is on a different scale.
PROFILE_EXACT_THRESHOLD = 0.1992

VERDICT_GLYPHS = {"best": "★", "allowed": "✓", "risky": "△", "forbidden": "✕"}


def classify(regret: float) -> str:
    if regret <= EXACT_MAX:
        return "best"
    if regret <= ALLOWED_MAX:
        return "allowed"
    if regret <= RISKY_MAX:
        return "risky"
    return "forbidden"


def payload(regret: float) -> dict[str, Any]:
    return {
        "verdict": classify(regret),
        "thresholds": {
            "exact": EXACT_MAX,
            "allowed": ALLOWED_MAX,
            "risky": RISKY_MAX,
        },
        "glyph": VERDICT_GLYPHS[classify(regret)],
    }