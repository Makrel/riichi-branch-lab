"""School and state evaluation for call-window decisions.

A call window is a different kind of decision: the actor either takes the
opponent's discard (ron / pon / chi / kan) or passes. The same school set is
used, but their inputs are the *resulting* hand after the call versus the
current hand on a pass.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pyriichi.rules import RuleEngine

if TYPE_CHECKING:
    from .mortal_review import MortalReview

from .engine import ActionSpec, apply_action, clone_engine, kuikae_forbidden_types, ranks
from .evaluation import _shanten_cached, _ukeire, counts_34, tile_type
from .mjlog import unique_tiles
from .schools import (
    SCHOOL_DEFS,
    STATE_DEFS,
    HandFacts,
    _hand_facts,
    _place_label,
    _value_profile,
    resolve_thresholds,
)

CALL_KINDS = {"pass", "ron", "pon", "chi", "kan"}
_STATE_PRIORITY = ["betaori", "formal", "mawashi", "push", "free", "sasikomi"]


@dataclass
class CallFacts:
    option_id: str
    kind: str
    actor: int
    label: str
    before_shanten: int
    after_shanten: int
    after_ukeire: int
    after_kinds: int
    value_han: int
    value_points: int
    before_points: int
    is_tenpai: bool
    reaches_tenpai: bool
    opens: bool
    speed_gain: float
    risk: float
    notes: list[str] = field(default_factory=list)


def _after_call_progress(
    engine: RuleEngine,
    actor: int,
    visible: tuple[int, ...],
    blocked_types: set[int] | None = None,
) -> tuple[int, int, int, list | None]:
    hand = engine._hands[actor]
    if not hand.tiles:
        return 8, 0, 0, None
    special = not hand.melds
    blocked = blocked_types or set()
    best_shanten = 8
    best_ukeire = 0
    best_kinds = 0
    best_remaining: list | None = None
    for tile in unique_tiles(hand.tiles):
        if tile_type(tile) in blocked:
            continue
        remaining = [candidate for candidate in hand.tiles if candidate is not tile]
        counts = counts_34(remaining)
        try:
            shanten = _shanten_cached(counts, special)
        except Exception:
            continue
        if shanten < best_shanten:
            best_shanten = shanten
            try:
                ukeire, kinds, _ = _ukeire(counts, shanten, visible, special)
            except Exception:
                ukeire, kinds = 0, 0
            best_ukeire, best_kinds, best_remaining = ukeire, kinds, remaining
        elif shanten == best_shanten and remaining:
            try:
                ukeire, kinds, _ = _ukeire(counts, shanten, visible, special)
            except Exception:
                continue
            if ukeire > best_ukeire:
                best_ukeire, best_kinds, best_remaining = ukeire, kinds, remaining
    return best_shanten, best_ukeire, best_kinds, best_remaining


def _pass_ukeire(engine: RuleEngine, actor: int, facts: HandFacts) -> int:
    hand = engine._hands[actor]
    counts = counts_34(hand.tiles)
    try:
        ukeire, _, _ = _ukeire(counts, facts.current_shanten, facts.visible, not hand.melds)
    except Exception:
        return 0
    return ukeire


def _call_value(engine: RuleEngine, actor: int, shanten: int, thresholds: dict[str, float],
                remaining: list | None = None) -> tuple[int, int, int, list[str]]:
    hand = engine._hands[actor]
    tiles = list(remaining if remaining is not None else hand.tiles)
    for meld in hand.melds:
        tiles.extend(meld.tiles)
    counts = counts_34(tiles)
    min_han, _, pot_han, pot_points, _, notes = _value_profile(
        engine, actor, tiles, counts, shanten, "discard", thresholds, tiles_include_melds=True
    )
    return min_han, pot_han, pot_points, notes


def _call_facts(engine: RuleEngine, actor: int, option: ActionSpec, facts: HandFacts,
                thresholds: dict[str, float]) -> CallFacts | None:
    kind = option.kind
    if kind == "pass":
        counts = counts_34(engine._hands[actor].tiles)
        try:
            ukeire, kinds, _ = _ukeire(counts, facts.current_shanten, facts.visible, not engine._hands[actor].melds)
        except Exception:
            ukeire, kinds = 0, 0
        return CallFacts(
            option_id=option.id, kind=kind, actor=actor, label=option.label,
            before_shanten=facts.current_shanten, after_shanten=facts.current_shanten,
            after_ukeire=ukeire, after_kinds=kinds, value_han=facts.min_han,
            value_points=facts.pot_points, before_points=facts.pot_points,
            is_tenpai=facts.tenpai, reaches_tenpai=False, opens=False,
            speed_gain=0.0, risk=0.0, notes=["пас: рука без изменений"],
        )
    if kind == "ron":
        tile = engine._last_discarded_tile
        try:
            win = engine.check_win(actor, tile) if tile is not None else None
        except Exception:
            win = None
        points = win.points if win is not None else max(facts.pot_points, 1000)
        return CallFacts(
            option_id=option.id, kind=kind, actor=actor, label=option.label,
            before_shanten=facts.current_shanten, after_shanten=-1,
            after_ukeire=0, after_kinds=0, value_han=win.han if win is not None else facts.pot_han,
            value_points=points, before_points=facts.pot_points,
            is_tenpai=True, reaches_tenpai=True, opens=False,
            speed_gain=100000.0, risk=0.0, notes=["рон: немедленная победа"],
        )
    try:
        child = clone_engine(engine)
        apply_action(child, option)
    except Exception:
        return None
    after_hand = child._hands[actor]
    meld = after_hand.melds[-1] if after_hand.melds else None
    blocked = kuikae_forbidden_types(meld) if meld is not None else set()
    after_shanten, after_ukeire, after_kinds, remaining = _after_call_progress(
        child, actor, facts.visible, blocked
    )
    min_han, pot_han, pot_points, notes = _call_value(child, actor, after_shanten, thresholds, remaining)
    is_tenpai = after_shanten == 0
    # Speed is measured against the pass option: a call that leaves the same
    # shanten and ukeire as the current hand earns nothing.
    speed_gain = (facts.current_shanten - after_shanten) * 100.0 + (
        after_ukeire - _pass_ukeire(engine, actor, facts)
    )
    if is_tenpai and not facts.tenpai:
        speed_gain += 60.0
    risk = 0.0
    if facts.threats.level:
        risk = facts.threats.level * 8.0 + 12.0 + max(0, 4 - facts.safe_reserve) * 2.0
    return CallFacts(
        option_id=option.id, kind=kind, actor=actor, label=option.label,
        before_shanten=facts.current_shanten, after_shanten=after_shanten,
        after_ukeire=after_ukeire, after_kinds=after_kinds,
        value_han=pot_han, value_points=pot_points, before_points=facts.pot_points,
        is_tenpai=is_tenpai, reaches_tenpai=is_tenpai and not facts.tenpai,
        opens=True, speed_gain=speed_gain, risk=risk,
        notes=list(dict.fromkeys(["открытая рука"] + notes)),
    )


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _call_school_eval(sid: str, cf: CallFacts, facts: HandFacts,
                      thresholds: dict[str, float]) -> tuple[float, bool, str, str]:
    """Return (score, forbidden, reason, mode) for one school/alternative."""
    threat = facts.threats.level
    tenpai = facts.tenpai
    strong = tenpai and facts.min_points >= thresholds["common.price_mid"]
    value_gain = cf.value_points - facts.pot_points
    speed = cf.speed_gain
    risk = cf.risk
    if cf.kind == "ron":
        if sid == "p3_place" and facts.is_last_round:
            after = list(facts.scores)
            after[cf.actor] += cf.value_points
            if ranks(after)[cf.actor] == 4:
                return -1e9, True, "место: рон оставляет нас 4-м", "betaori"
        return 1e6, False, f"рон: {cf.value_points} очк.", "push"
    if cf.kind == "pass":
        mode = "betaori" if threat else "free"
        return 0.0, False, f"пас: шантен {facts.current_shanten}, укэирэ {cf.after_ukeire}", mode

    forbidden = False
    reason = ""
    if sid == "s1_pairy":
        score = speed
        reason = f"скорость: шантен {cf.after_shanten}, укэирэ {cf.after_ukeire} (прирост {speed:+.0f})"
        mode = "push" if speed > 0 else "free"
    elif sid == "s2_first_strike":
        if threat and not tenpai:
            return -1e9, True, "первый удар: не в темпае → фолд", "betaori"
        score = speed
        reason = "первый удар: объявление ускоряет руку"
        mode = "push"
    elif sid == "v1_yaku":
        score = speed * 0.3 + value_gain * 0.5
        if value_gain < -1500 and not cf.reaches_tenpai:
            forbidden = True
            reason = "яку/форма: объявление ломает цель руки"
        else:
            reason = f"яку/форма: цена {cf.value_points} ({value_gain:+})"
        mode = "push" if score > 0 else "free"
    elif sid == "v2_rb1":
        if threat and not (tenpai and facts.min_points >= thresholds["v2.push_value"]):
            return -1e9, True, "RB1: не выполнены условия пуша", "betaori"
        if facts.min_points >= thresholds["v2.push_value"] and cf.value_points <= 2000:
            return -1e9, True, "RB1: падение 7700→2000 запрещено", "betaori"
        score = speed * 0.6 + max(-2000, value_gain) * 0.4
        reason = f"RB1: {facts.min_points}→{cf.value_points}, скорость {speed:.0f}"
        mode = "push"
    elif sid == "v3_invest":
        stack = max(5000, facts.scores[cf.actor])
        factor = max(0.5, min(2.0, thresholds["common.stack_ref"] / stack))
        score = speed * 0.4 + value_gain * 0.6 * factor - risk * 0.3
        reason = f"инвест: цена {cf.value_points} = {100.0 * cf.value_points / stack:.0f}% стека"
        mode = "push" if score > 0 else "betaori"
    elif sid in {"d1_betaori", "d2_reads"}:
        if threat and not tenpai:
            return -1e9, True, f"{'бетаори' if sid == 'd1_betaori' else 'чтения'}: угроза и нотэн → пас", "betaori"
        score = speed * 0.3 - risk * 0.5 if threat else speed
        reason = "защита: объявление допустимо только при темпае" if threat else "нет угроз: скорость"
        mode = "mawashi" if threat else "push"
    elif sid == "d3_three_modes":
        if threat and facts.opponent_value >= thresholds["d3.high_risk_value"]:
            return -1e9, True, "три режима: зона сброса → пас", "betaori"
        if threat and not (tenpai or strong):
            return -1e9, True, "три режима: слабая рука под угрозой → пас", "betaori"
        score = speed * 0.35 - risk * 0.4 if threat else speed
        reason = f"три режима: цена угрозы {facts.opponent_value}"
        mode = "mawashi" if threat else "push"
    elif sid == "akochan":
        score = speed * 0.6 + value_gain * 0.8 - risk * 0.8
        reason = f"EV: скорость {speed:.0f}, цена {value_gain:+}, риск {risk:.0f}"
        mode = "push" if score > 0 else "betaori"
    elif sid == "p3_place":
        if facts.is_last_round and facts.rank == 1 and (facts.gap_below or 0) >= thresholds["p3.small_gap"]:
            return -1e9, True, "место: лидеру нельзя открываться", "betaori"
        score = value_gain * 1.2 + speed * 0.3 - risk * 0.6
        reason = f"место {facts.rank}: нужная цена и риск"
        mode = "push" if score > 0 else "betaori"
    elif sid == "p4_nemata":
        if threat and not tenpai:
            return -1e9, True, "Нэмата: политика фолда", "betaori"
        score = speed * 0.8 + value_gain * 0.3
        reason = "Нэмата: политика атаки"
        mode = "push"
    elif sid == "p5_ladder":
        if facts.current_shanten >= 2:
            return -1e9, True, "лестница: 2-шантен и хуже → фолд", "betaori"
        score = speed * (0.5 if facts.current_shanten == 1 else 1.0) - risk * 0.5
        reason = f"лестница: шантен {facts.current_shanten}"
        mode = "mawashi" if facts.current_shanten == 1 else "push"
    elif sid == "zero":
        if threat and not (tenpai and (facts.min_points >= thresholds["zero.value_good_wait"] or facts.dangerous_suji >= thresholds["zero.dangerous_suji"])):
            return -1e9, True, "zeRo: стандарт против риичи → пас", "betaori"
        score = speed * 0.6 + value_gain * 0.4
        reason = f"zeRo: опасных судзи {facts.dangerous_suji}/18"
        mode = "push"
    elif sid == "asapin":
        attackers = len(facts.threats.likely_tenpai)
        if attackers >= 2 and not (tenpai and facts.min_points >= thresholds["common.price_mid"]):
            return -1e9, True, f"ASAPIN: атакующих {attackers} → пас", "betaori"
        score = speed * 0.7 + value_gain * 0.4 - risk * 0.4
        reason = f"ASAPIN: атакующих {attackers}"
        mode = "push" if attackers < 2 else "mawashi"
    elif sid == "kawamura":
        speed_task = (
            facts.dora_count >= thresholds["kawamura.speed_dora"]
            or facts.kyotaku >= thresholds["kawamura.sticks_trigger"]
            or (facts.is_last_round and facts.gap_above is not None and facts.gap_above <= thresholds["kawamura.oorasu_gap"])
        )
        control = facts.rank == 1 and (facts.is_last_round or facts.turn >= thresholds["common.turn_mid_end"])
        if control and not speed_task:
            return -1e9, True, "Кавамура: контроль стола → пас", "betaori"
        score = speed * (0.9 if speed_task else 0.4) + value_gain * 0.2 - risk * 0.2
        reason = f"Кавамура: задача {'скорость' if speed_task else 'ситуация'}"
        mode = "push" if speed_task or score > 0 else "mawashi"
    elif sid == "fukuchi":
        good_form = cf.is_tenpai or facts.tenpai
        dealer_threat = facts.opponent_value >= thresholds["common.riichi_value_dealer"]
        if good_form:
            threshold = thresholds["fukuchi.half_dealer"] if dealer_threat else thresholds["fukuchi.full_nodealer"] / 2.0
        else:
            threshold = thresholds["common.riichi_value_dealer"] if dealer_threat else thresholds["fukuchi.full_nodealer"]
        if threat and not (tenpai and facts.min_points >= threshold):
            return -1e9, True, "Фукути: цена ниже порога дуэли", "betaori"
        score = speed * 0.7 + value_gain * 0.5 - risk * 0.4
        reason = f"Фукути: цена {facts.min_points} против {threshold:.0f}"
        mode = "push"
    elif sid == "chinese":
        if threat and facts.current_shanten >= thresholds["chinese.safe_only_shanten"]:
            return -1e9, True, "кит. цикл: после темпая соперника — только безопасное", "betaori"
        score = speed * 0.6 + value_gain * 0.2 - risk * 0.3
        reason = f"кит. цикл: шантен {facts.current_shanten}"
        mode = "push" if not threat else "mawashi"
    elif sid == "atodzuke":
        score = speed * 0.8 + value_gain * 0.2 if speed > 0 else -40.0
        reason = "атодзуке: сохраняем варианты; объявление только при выигрыше темпа"
        mode = "free"
    elif sid in {
        "j1_akukan", "j2_janki", "j3_tsuchida", "j4_nakiyomi", "j5_tetsunaki",
        "j6_oi", "j7_hirasawa", "am1_reach", "am2_lpy", "r4_tesuji",
    }:
        if sid == "j6_oi" and facts.turn <= 1 and not (facts.dora_count or facts.red_count) and not tenpai:
            return -1e9, True, "Ранний фолд: первый ход без ценных тайлов", "betaori"
        if sid in {"j5_tetsunaki", "j7_hirasawa"}:
            score = speed * 0.6 + value_gain * 0.5 - risk * 0.3
            reason = "новая школа: звонок ради скорости/яку (эксперимент)"
        else:
            score = speed * 0.5 + value_gain * 0.4 - risk * 0.4
            reason = "новая школа: объявление по скорости/цене/риску (эксперимент)"
        mode = "push" if score > 0 else "free"
    else:
        score = speed - risk
        reason = "объявление"
        mode = "push" if score > 0 else "free"
    if cf.opens:
        # Opening the hand loses riichi and defence options. A call that only
        # breaks even must not outrank the pass.
        score -= 2.0
    return score, forbidden, reason, mode


def _call_state_analysis(alternatives: list[CallFacts], facts: HandFacts,
                         thresholds: dict[str, float], modes: dict[str, str]) -> dict[str, Any]:
    votes: dict[str, int] = {}
    for mode in modes.values():
        votes[mode] = votes.get(mode, 0) + 1
    for state in STATE_DEFS:
        votes.setdefault(state["id"], 0)
    current = max(votes, key=lambda sid: (votes[sid], -_STATE_PRIORITY.index(sid)))
    if votes[current] == 0:
        current = "free"
    active = [sid for sid in _STATE_PRIORITY if votes.get(sid, 0) > 0]
    if any(cf.reaches_tenpai for cf in alternatives) and "formal" not in active:
        active.append("formal")
    active = [sid for sid in _STATE_PRIORITY if sid in active]

    entries: dict[str, dict[str, Any]] = {}
    for state in STATE_DEFS:
        sid = state["id"]
        allowed: list[CallFacts] = []
        best: set[str] = set()
        if sid in {"free", "push"}:
            allowed = list(alternatives)
            ranked = sorted(
                alternatives,
                key=lambda cf: (cf.speed_gain, cf.value_points - facts.pot_points),
                reverse=True,
            )
            if ranked:
                best = {ranked[0].option_id}
        elif sid == "betaori":
            allowed = [cf for cf in alternatives if cf.kind == "pass"]
            best = {cf.option_id for cf in allowed}
        elif sid == "mawashi":
            allowed = [cf for cf in alternatives if cf.kind == "pass" or (cf.speed_gain > 0 and cf.risk <= 12.0)]
            candidates = [cf for cf in allowed if cf.kind != "pass"]
            if candidates:
                best = {max(candidates, key=lambda cf: cf.speed_gain - cf.risk).option_id}
            elif allowed:
                best = {allowed[0].option_id}
        elif sid == "formal":
            allowed = [cf for cf in alternatives if cf.kind == "pass" or cf.reaches_tenpai]
            candidates = [cf for cf in allowed if cf.reaches_tenpai]
            if candidates:
                best = {max(candidates, key=lambda cf: cf.after_ukeire).option_id}
            elif allowed:
                best = {allowed[0].option_id}
        entries[sid] = {
            "allowed": {cf.option_id for cf in allowed},
            "best": best,
            "active": sid in active,
            "reason": state["description"],
        }
    return {"votes": votes, "current": current, "active": active, "states": entries}


def _evaluate_actor(engine: RuleEngine, actor: int, alternatives: list[ActionSpec],
                    facts: HandFacts, thresholds: dict[str, float]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    facts_list: list[CallFacts] = []
    for option in alternatives:
        item = _call_facts(engine, actor, option, facts, thresholds)
        if item is not None:
            facts_list.append(item)
    if not facts_list:
        return {}, {}
    modes: dict[str, str] = {}
    scores: dict[str, dict[str, tuple[float, bool, str, str]]] = {}
    for school in SCHOOL_DEFS:
        sid = school["id"]
        scores[sid] = {
            item.option_id: _call_school_eval(sid, item, facts, thresholds)
            for item in facts_list
        }
        best_item = max(
            (item for item in facts_list if not scores[sid][item.option_id][1]),
            key=lambda item: scores[sid][item.option_id][0],
            default=None,
        )
        if best_item is not None:
            modes[sid] = scores[sid][best_item.option_id][3]
    states = _call_state_analysis(facts_list, facts, thresholds, modes)
    best_schools: dict[str, list[str]] = {item.option_id: [] for item in facts_list}
    payloads: dict[str, dict[str, Any]] = {}
    band = thresholds["common.ev_band"]
    for item in facts_list:
        school_payload: dict[str, dict[str, Any]] = {}
        for school in SCHOOL_DEFS:
            sid = school["id"]
            score, forbidden, reason, mode = scores[sid][item.option_id]
            valid = [cf for cf in facts_list if not scores[sid][cf.option_id][1]]
            best_score = max((scores[sid][cf.option_id][0] for cf in valid), default=score)
            if forbidden:
                verdict = "forbidden"
            elif abs(score - best_score) < 1e-6:
                verdict = "best"
                best_schools[item.option_id].append(sid)
            elif score >= best_score - band:
                verdict = "allowed"
            else:
                verdict = "risky"
            school_payload[sid] = {
                "verdict": verdict,
                "score": round(score, 2),
                "mode": mode,
                "reason": reason,
            }
        state_best = [sid for sid in states["active"] if item.option_id in states["states"][sid]["best"]]
        state_allowed = [sid for sid in states["active"] if item.option_id in states["states"][sid]["allowed"]]
        payloads[item.option_id] = {
            "actor": actor,
            "criteria": {
                "kind": item.kind,
                "action": item.label,
                "shanten": item.after_shanten,
                "ukeire": item.after_ukeire,
                "ukeire_kinds": item.after_kinds,
                "wait": "темпай" if item.is_tenpai else ("пас" if item.kind == "pass" else "после объявления"),
                "form_good": item.is_tenpai,
                "min_han": item.value_han,
                "min_points": item.value_points,
                "pot_han": item.value_han,
                "pot_points": item.value_points,
                "safety_rank": "открытая" if item.opens else "—",
                "danger": round(item.risk, 1),
                "safe_reserve": facts.safe_reserve,
                "threat": facts.threats.label,
                "place": _place_label(facts),
                "turn": facts.turn,
                "wall_left": facts.wall_left,
            },
            "schools": school_payload,
            "best_schools": best_schools[item.option_id],
            "state_best": state_best,
            "state_allowed": state_allowed,
            "notes": item.notes,
        }
    analysis = {
        "actor": actor,
        "kind": "call",
        "facts": {
            "turn": facts.turn,
            "wall_left": facts.wall_left,
            "rank": facts.rank,
            "scores": facts.scores,
            "gap_above": facts.gap_above,
            "gap_below": facts.gap_below,
            "is_last_round": facts.is_last_round,
            "current_shanten": facts.current_shanten,
            "tenpai": facts.tenpai,
            "safe_reserve": facts.safe_reserve,
            "dangerous_suji": facts.dangerous_suji,
            "min_points": facts.min_points,
            "pot_points": facts.pot_points,
            "threat": {
                "level": facts.threats.level,
                "label": facts.threats.label,
                "players": facts.threats.players,
                "riichi": facts.threats.riichi,
                "likely_tenpai": facts.threats.likely_tenpai,
                "value": facts.threats.opponent_value,
            },
        },
        "school_modes": modes,
        "state_votes": states["votes"],
        "current_state": states["current"],
        "active_states": states["active"],
        "thresholds": thresholds,
    }
    return payloads, analysis


def evaluate_call_options(engine: RuleEngine, options: list[ActionSpec],
                          thresholds: dict[str, Any] | None = None, *,
                          mortal_review: "MortalReview | None" = None,
                          round_index: int | None = None,
                          event_index: int | None = None,
                          reference_source: str = "auto") -> dict[str, Any]:
    from pyriichi.rules import GameAction

    th = resolve_thresholds(thresholds)
    pass_option = next((option for option in options if option.kind == "pass"), None)
    if pass_option is None:
        return _neutral_call_analysis(th)
    waiting = engine.waiting_for_actions
    call_actions = {GameAction.RON, GameAction.PON, GameAction.CHI, GameAction.PASS}
    actors = sorted(
        player for player, actions in waiting.items() if any(action in call_actions for action in actions)
    )
    evaluated: list[int] = []
    first_analysis: dict[str, Any] | None = None
    pass_evaluations: list[dict[str, Any]] = []
    multi_evaluations: dict[str, list[dict[str, Any]]] = {}
    any_single: dict[str, dict[str, Any]] = {}
    for actor in actors:
        alternatives = [pass_option]
        for option in options:
            if option.kind in {"ron", "pon", "chi", "kan"} and actor in (option.actors or ([option.actor] if option.actor is not None else [])):
                alternatives.append(option)
        if len(alternatives) <= 1:
            continue
        facts = _hand_facts(engine, actor, th)
        payloads, analysis = _evaluate_actor(engine, actor, alternatives, facts, th)
        if not payloads:
            continue
        if mortal_review is not None and round_index is not None and event_index is not None:
            decision = mortal_review.decision(round_index, event_index, actor)
            if decision is not None:
                option_ids = [option.id for option in alternatives]
                mortal_payloads = {
                    option_id: mortal_review.reference_payload(
                        round_index, event_index, actor, option_id
                    )
                    for option_id in option_ids
                    if option_id in decision.options
                }
                complete = len(mortal_payloads) == len(option_ids)
                for option in alternatives:
                    payload = payloads.get(option.id)
                    mortal_payload = mortal_payloads.get(option.id)
                    if payload is None or mortal_payload is None:
                        continue
                    payload["mortal"] = mortal_payload
                    if complete and reference_source in {"auto", "mortal"}:
                        payload["reference"] = mortal_payload
                    elif reference_source == "mortal":
                        payload["mortal_fallback"] = "sidecar missing or incomplete"
        evaluated.append(actor)
        if first_analysis is None:
            first_analysis = analysis
        for option in alternatives:
            payload = payloads.get(option.id)
            if payload is None:
                continue
            if option.kind == "pass":
                pass_evaluations.append(payload)
            elif len(option.actors or []) > 1:
                multi_evaluations.setdefault(option.id, []).append(payload)
            else:
                any_single[option.id] = payload
    for option_id, payload in any_single.items():
        option = next((item for item in options if item.id == option_id), None)
        if option is not None:
            option.payload["evaluation"] = payload
    for option_id, payloads in multi_evaluations.items():
        option = next((item for item in options if item.id == option_id), None)
        if option is not None:
            option.payload["evaluations"] = payloads
            option.payload["evaluation"] = payloads[0]
    if pass_evaluations:
        pass_option.payload["evaluations"] = pass_evaluations
        pass_option.payload["evaluation"] = pass_evaluations[0]
    if first_analysis is None:
        return _neutral_call_analysis(th)
    first_analysis["actors"] = evaluated
    return first_analysis


def _neutral_call_analysis(thresholds: dict[str, float]) -> dict[str, Any]:
    return {
        "actor": None,
        "kind": "call",
        "facts": None,
        "school_modes": {},
        "state_votes": {},
        "current_state": None,
        "active_states": [],
        "thresholds": thresholds,
        "actors": [],
    }