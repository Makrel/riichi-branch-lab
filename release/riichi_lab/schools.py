"""School-specific move algorithms and live thresholds.

Every approach from the research report is expressed as three pieces:
mode classification (a state id), per-tile admissibility, and a ranking score.
The module is self-contained on top of the primitives in ``evaluation.py``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from pyriichi.game_state import Wind
from pyriichi.hand import MeldType
from pyriichi.rules import RuleEngine
from pyriichi.tiles import Suit, Tile

from . import houou_tables as ht
from .engine import ActionSpec, apply_action, clean_win_points, clone_engine, ranks
from .evaluation import (
    TERMINALS_AND_HONORS,
    VALUE_HONORS,
    _shanten_cached,
    _tile_safety,
    _ukeire,
    _visible_counts,
    counts_34,
    hand_shanten,
    tile_danger,
    tile_type,
)
from .mjlog import tile_key, unique_tiles
from .mortal_review import MortalReview

# ---------------------------------------------------------------------------
# Threshold schema (editable live from the UI)
# ---------------------------------------------------------------------------

THRESHOLD_SCHEMA: list[dict[str, Any]] = [
    # common
    {"key": "common.good_wait_min_kinds", "group": "Общие", "label": "Хорошая форма: мин. видов", "default": 2, "min": 1, "max": 4, "step": 1},
    {"key": "common.good_wait_min_copies", "group": "Общие", "label": "Хорошая форма: мин. живых копий", "default": 5, "min": 1, "max": 12, "step": 1},
    {"key": "common.price_mid", "group": "Общие", "label": "Порог цены 5200", "default": 5200, "min": 500, "max": 20000, "step": 100},
    {"key": "common.price_haneman", "group": "Общие", "label": "Ханеман 12000", "default": 12000, "min": 2000, "max": 40000, "step": 500},
    {"key": "common.turn_early_end", "group": "Общие", "label": "Конец ранней фазы (ход)", "default": 6, "min": 1, "max": 12, "step": 1},
    {"key": "common.turn_mid_end", "group": "Общие", "label": "Конец средней фазы (ход)", "default": 12, "min": 4, "max": 18, "step": 1},
    {"key": "common.formal_turn_max", "group": "Общие", "label": "Поздняя граница темпая", "default": 14, "min": 8, "max": 18, "step": 1},
    {"key": "common.fold_cost", "group": "Общие", "label": "Стоимость фолда (EV)", "default": 1800, "min": 0, "max": 4000, "step": 100},
    {"key": "common.riichi_value_nodealer", "group": "Общие", "label": "Средняя риичи (не-дилер)", "default": 5600, "min": 1000, "max": 12000, "step": 500},
    {"key": "common.riichi_value_dealer", "group": "Общие", "label": "Средняя риичи (дилер)", "default": 8400, "min": 2000, "max": 20000, "step": 500},
    {"key": "common.dealer_danger_mult", "group": "Общие", "label": "Множитель опасности дилера", "default": 1.5, "min": 1.0, "max": 2.5, "step": 0.1},
    {"key": "common.dora_danger_mult", "group": "Общие", "label": "Множитель опасности доры", "default": 1.5, "min": 1.0, "max": 3.0, "step": 0.1},
    {"key": "common.open_danger_factor", "group": "Общие", "label": "Опасность открытой руки", "default": 0.4, "min": 0.1, "max": 1.0, "step": 0.05},
    {"key": "common.safe_reserve", "group": "Общие", "label": "Нужный запас анпай", "default": 2, "min": 1, "max": 5, "step": 1},
    {"key": "common.ev_band", "group": "Общие", "label": "Полоса безразличия EV", "default": 500, "min": 100, "max": 2000, "step": 50},
    {"key": "common.risk_cap", "group": "Общие", "label": "Допустимый риск наброса", "default": 0.25, "min": 0.05, "max": 0.6, "step": 0.01},
    {"key": "common.stack_ref", "group": "Общие", "label": "Эталонный стек", "default": 25000, "min": 10000, "max": 40000, "step": 1000},
    {"key": "common.open_tenpai_melds", "group": "Общие", "label": "Сеты для вероятного темпая", "default": 2, "min": 1, "max": 4, "step": 1},
    {"key": "common.open_tenpai_turn", "group": "Общие", "label": "Ход вероятного темпая", "default": 8, "min": 3, "max": 16, "step": 1},
    {"key": "common.branch_moves", "group": "Статистика", "label": "Веток на решение", "default": 3, "min": 1, "max": 6, "step": 1},
    # S2
    {"key": "s2.push_shanten", "group": "S1–S2 · Скорость", "label": "Пуш от шантена", "default": 0, "min": 0, "max": 2, "step": 1},
    # V1
    {"key": "v1.flush_tiles", "group": "V1–V3 · Цена", "label": "Порог одноцвета (тайлов)", "default": 8, "min": 6, "max": 12, "step": 1},
    {"key": "v1.chiitoi_pairs", "group": "V1–V3 · Цена", "label": "Порог читойцу (пар)", "default": 5, "min": 4, "max": 7, "step": 1},
    {"key": "v2.push_value", "group": "V1–V3 · Цена", "label": "RB1: дорогая рука", "default": 7700, "min": 2000, "max": 20000, "step": 100},
    {"key": "v2.max_danger_tenpai", "group": "V1–V3 · Цена", "label": "RB1: риск из темпая %", "default": 14.5, "min": 4, "max": 20, "step": 0.5},
    {"key": "v2.max_danger_1away", "group": "V1–V3 · Цена", "label": "RB1: риск из 1-шантена %", "default": 9.5, "min": 3, "max": 16, "step": 0.5},
    {"key": "v2.max_danger_2away", "group": "V1–V3 · Цена", "label": "RB1: риск из 2-шантена %", "default": 8.0, "min": 2, "max": 14, "step": 0.5},
    {"key": "v2.dama_min_value", "group": "V1–V3 · Цена", "label": "RB1: дама от цены", "default": 7700, "min": 2000, "max": 20000, "step": 100},
    {"key": "v2.dama_upgrade_turn", "group": "V1–V3 · Цена", "label": "RB1: доращивание до хода", "default": 8, "min": 2, "max": 14, "step": 1},
    {"key": "v2.dama_upgrade_kinds", "group": "V1–V3 · Цена", "label": "RB1: видов улучшения", "default": 6, "min": 2, "max": 12, "step": 1},
    # D
    {"key": "d1.min_safe_tiles", "group": "D1–D3 · Защита", "label": "Мин. безопасных у бетаори", "default": 2, "min": 1, "max": 5, "step": 1},
    {"key": "d2.senki_penalty", "group": "D1–D3 · Защита", "label": "Штраф сэнки-судзи %", "default": 2.0, "min": 0, "max": 6, "step": 0.5},
    {"key": "d2.ura_penalty", "group": "D1–D3 · Защита", "label": "Штраф ура-судзи %", "default": 1.5, "min": 0, "max": 6, "step": 0.5},
    {"key": "d3.high_risk_value", "group": "D1–D3 · Защита", "label": "Урата: зона сброса", "default": 5200, "min": 1000, "max": 16000, "step": 100},
    {"key": "d3.low_risk_value", "group": "D1–D3 · Защита", "label": "Урата: низкий риск", "default": 3900, "min": 500, "max": 12000, "step": 100},
    {"key": "state.mawashi_max_danger", "group": "D1–D3 · Защита", "label": "Маваши: макс. риск %", "default": 8.0, "min": 2, "max": 15, "step": 0.5},
    # P
    {"key": "p1.agari_scale", "group": "EV и место", "label": "akochan: масштаб P(агари)", "default": 0.55, "min": 0.2, "max": 0.9, "step": 0.05},
    {"key": "p1.agari_decay", "group": "EV и место", "label": "akochan: затухание по шантену", "default": 0.55, "min": 0.2, "max": 1.0, "step": 0.05},
    {"key": "p3.needed_max_hand", "group": "EV и место", "label": "Место: достижимая цена", "default": 12000, "min": 2000, "max": 32000, "step": 1000},
    {"key": "p3.small_gap", "group": "EV и место", "label": "Место: малый разрыв", "default": 8000, "min": 1000, "max": 20000, "step": 500},
    {"key": "p4.wide_ukeire", "group": "EV и место", "label": "Нэмата: широкий приём", "default": 16, "min": 4, "max": 32, "step": 1},
    {"key": "p4.high_value", "group": "EV и место", "label": "Нэмата: высокая цена", "default": 5200, "min": 1000, "max": 16000, "step": 100},
    {"key": "p5.max_danger_1shanten", "group": "EV и место", "label": "Лестница: риск 1-шантена %", "default": 11.0, "min": 3, "max": 18, "step": 0.5},
    # books
    {"key": "zero.dangerous_suji", "group": "Книжные школы", "label": "zeRo: опасных судзи", "default": 10, "min": 2, "max": 18, "step": 1},
    {"key": "zero.value_good_wait", "group": "Книжные школы", "label": "zeRo: цена с хорошей формой", "default": 2600, "min": 1000, "max": 12000, "step": 100},
    {"key": "zero.value_bad_wait", "group": "Книжные школы", "label": "zeRo: цена с плохой формой", "default": 5200, "min": 1000, "max": 16000, "step": 100},
    {"key": "asapin.formal_turn", "group": "Книжные школы", "label": "ASAPIN: формальный темпай", "default": 11, "min": 6, "max": 16, "step": 1},
    {"key": "asapin.dora_turn", "group": "Книжные школы", "label": "ASAPIN: +ходов за дору", "default": 1, "min": 0, "max": 3, "step": 1},
    {"key": "kawamura.speed_dora", "group": "Книжные школы", "label": "Кавамура: дор для скорости", "default": 2, "min": 1, "max": 5, "step": 1},
    {"key": "kawamura.oorasu_gap", "group": "Книжные школы", "label": "Кавамура: отрыв в орасу", "default": 500, "min": 100, "max": 5000, "step": 100},
    {"key": "kawamura.sticks_trigger", "group": "Книжные школы", "label": "Кавамура: риичи-палок", "default": 2, "min": 1, "max": 5, "step": 1},
    {"key": "kawamura.enough_points", "group": "Книжные школы", "label": "Кавамура: достаточно очков", "default": 25000, "min": 10000, "max": 40000, "step": 1000},
    {"key": "fukuchi.half_dealer", "group": "Книжные школы", "label": "Фукути: половина дилера", "default": 4500, "min": 1000, "max": 12000, "step": 100},
    {"key": "fukuchi.full_nodealer", "group": "Книжные школы", "label": "Фукути: полная цена не-дилера", "default": 5000, "min": 1000, "max": 16000, "step": 100},
    {"key": "fukuchi.last_place_discount", "group": "Книжные школы", "label": "Фукути: скидка последнего", "default": 0.75, "min": 0.5, "max": 1.0, "step": 0.05},
    {"key": "fukuchi.lead_premium", "group": "Книжные школы", "label": "Фукути: надбавка лидера", "default": 1.25, "min": 1.0, "max": 2.0, "step": 0.05},
    # states
    {"key": "state.formal_turn", "group": "Состояния", "label": "Формальный темпай с хода", "default": 12, "min": 6, "max": 18, "step": 1},
    {"key": "state.sasikomi_max_cost", "group": "Состояния", "label": "Сасикоми: макс. цена наброса", "default": 12000, "min": 1000, "max": 32000, "step": 1000},
    {"key": "akochan.speed_modify", "group": "Прочие школы", "label": "akochan: буст скорости", "default": 0.2, "min": 0, "max": 1.0, "step": 0.05},
    {"key": "chinese.max_shanten_attack", "group": "Прочие школы", "label": "Кит. цикл: атака до шантена", "default": 1, "min": 0, "max": 2, "step": 1},
    {"key": "chinese.safe_only_shanten", "group": "Прочие школы", "label": "Кит. цикл: фолд от шантена", "default": 2, "min": 1, "max": 3, "step": 1},
    {"key": "atodzuke.pair_weight", "group": "Прочие школы", "label": "Атодзуке: вес пары", "default": 3.0, "min": 0, "max": 10, "step": 0.5},
    # new experimental schools
    {"key": "j3.pair_weight", "group": "Новые школы", "label": "Цутида: вес пары", "default": 3.0, "min": 0, "max": 10, "step": 0.5},
    {"key": "j4.suji_bonus", "group": "Новые школы", "label": "Чтение звонков: бонус судзи", "default": 20, "min": 0, "max": 60, "step": 5},
    {"key": "j6.fold_shanten", "group": "Новые школы", "label": "Ои: шантен для раннего фолда", "default": 2, "min": 1, "max": 3, "step": 1},
    {"key": "j7.mangan_points", "group": "Новые школы", "label": "Хирасава: порог мангана", "default": 8000, "min": 1000, "max": 16000, "step": 500},
    {"key": "am1.form_bonus", "group": "Новые школы", "label": "Reach: бонус хорошей формы", "default": 30, "min": 0, "max": 100, "step": 5},
    {"key": "am2.sakigiri_start", "group": "Новые школы", "label": "LPY: начало сакигири (ход)", "default": 6, "min": 1, "max": 12, "step": 1},
    {"key": "am2.sakigiri_end", "group": "Новые школы", "label": "LPY: конец сакигири (ход)", "default": 8, "min": 2, "max": 14, "step": 1},
    {"key": "am2.keten_turn", "group": "Новые школы", "label": "LPY: кейтен (ход)", "default": 12, "min": 6, "max": 18, "step": 1},
    {"key": "am2.deal_in_gate", "group": "Новые школы", "label": "LPY: допустимый риск пуша %", "default": 14.2, "min": 5, "max": 25, "step": 0.5},
    {"key": "am2.dama_middle", "group": "Новые школы", "label": "LPY: очки в середине для дамы", "default": 3000, "min": 0, "max": 10000, "step": 500},
    {"key": "am2.betaori_gate", "group": "Новые школы", "label": "LPY: риск бетаори %", "default": 11.0, "min": 4, "max": 20, "step": 0.5},
    {"key": "r4.ukeire_band", "group": "Новые школы", "label": "Тесудзи: разрыв уке-ирэ", "default": 1, "min": 0, "max": 4, "step": 1},
]

DEFAULT_THRESHOLDS: dict[str, float] = {item["key"]: float(item["default"]) for item in THRESHOLD_SCHEMA}
_SCHEMA_BY_KEY = {item["key"]: item for item in THRESHOLD_SCHEMA}


def resolve_thresholds(overrides: dict[str, Any] | None) -> dict[str, float]:
    values = dict(DEFAULT_THRESHOLDS)
    if not overrides:
        return values
    for key, raw in overrides.items():
        schema = _SCHEMA_BY_KEY.get(str(key))
        if schema is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        value = max(float(schema["min"]), min(float(schema["max"]), value))
        values[str(key)] = value
    return values


# ---------------------------------------------------------------------------
# Approach and state definitions
# ---------------------------------------------------------------------------

SCHOOL_DEFS: list[dict[str, str]] = [
    {"id": "s1_pairy", "name": "Паёри: чистая эффективность", "short": "Паёри", "glyph": "≫", "color": "#5ee0b5", "family": "S", "description": "Шантен → живое укэирэ → форма; цена и защита только как tie-breaker."},
    {"id": "s2_first_strike", "name": "Первый удар (Хориути)", "short": "Удар", "glyph": "⚑", "color": "#7fe08a", "family": "S", "description": "Поляризация: первый темпай — атака до конца, иначе полный фолд."},
    {"id": "v1_yaku", "name": "Школа яку и формы", "short": "Яку", "glyph": "♦", "color": "#ffd166", "family": "V", "description": "Цель руки (якухай, таняо, флеш, читойцу) задаёт допустимые сбросы."},
    {"id": "v2_rb1", "name": "Чиба / Riichi Book 1", "short": "RB1", "glyph": "¥", "color": "#ffb35c", "family": "V", "description": "Пороги 5200/7700, «2 из 3», ранги безопасности сброса по шантену."},
    {"id": "v3_invest", "name": "Инвестмаджонг (R2)", "short": "Инвест", "glyph": "↗", "color": "#f4a261", "family": "V", "description": "Цена руки как доля стека: короткий стек повышает готовность пушить."},
    {"id": "d1_betaori", "name": "Бетаори (Умаикейки/Осамуко)", "short": "Бетаори", "glyph": "▣", "color": "#6fa8ff", "family": "D", "description": "«Тэнай — дави, нотэн — фолди»; безопасность по рангам и пяти слоям."},
    {"id": "d2_reads", "name": "Школа чтений (судзи/кабе)", "short": "Чтения", "glyph": "◉", "color": "#8ecae6", "family": "D", "description": "Угроза по паттернам дискарда; выбор тайла по скорректированной опасности."},
    {"id": "d3_three_modes", "name": "Три режима (пуш/маваши/бетаори)", "short": "3 режима", "glyph": "☰", "color": "#a0c4ff", "family": "D", "description": "Пуш ↔ маваши ↔ бетаори по цене угрозы и запасу безопасных."},

    {"id": "p3_place", "name": "Турнирно-местовая школа", "short": "Место", "glyph": "♜", "color": "#ff8fab", "family": "P", "description": "Нужная цена по разрывам очков; защита места, формальный темпай."},
    {"id": "p4_nemata", "name": "Школа политики (Нэмата)", "short": "Нэмата", "glyph": "П", "color": "#b388ff", "family": "P", "description": "Сначала политика (максимум атаки или максимум фолда), потом сброс."},
    {"id": "p5_ladder", "name": "Шантен-лестница (beginners.biz)", "short": "Лестница", "glyph": "≡", "color": "#9aa0ff", "family": "P", "description": "Темпай — пуш; 1-шантен — максимум один опасный; 2+ — фолд."},
    {"id": "zero", "name": "zeRo: стандарт + чек-лист", "short": "zeRo", "glyph": "⓪", "color": "#e4e4e4", "family": "B", "description": "Стандартное решение против риичи; 18 судзи, порог 10 опасных."},
    {"id": "asapin", "name": "ASAPIN: число атакующих", "short": "ASAPIN", "glyph": "A", "color": "#ff6f6f", "family": "B", "description": "1/2/3 атакующих = режимы; формальный темпай 12–15 ходов."},
    {"id": "kawamura", "name": "Кавамура: тип задачи", "short": "Кавамура", "glyph": "Кв", "color": "#4dd0e1", "family": "B", "description": "Скорость / контроль стола / ситуативная эффективность по триггерам."},
    {"id": "fukuchi", "name": "Фукути: оси-хики", "short": "Фукути", "glyph": "Ф", "color": "#ff5c8a", "family": "B", "description": "4 параметра; пуш из темпая при цене ≥ половины средней руки."},
    {"id": "akochan", "name": "akochan: EV-MDP и флаги", "short": "akochan", "glyph": "◬", "color": "#9be37a", "family": "A", "description": "argmax EV сброса против EV фолда и явный флаг скорости."},
    {"id": "chinese", "name": "Китайский цикл: фазовая защита", "short": "Кит. цикл", "glyph": "Ц", "color": "#ffa94d", "family": "D", "description": "Атака до темпая при хороших формах; после темпая соперника — только безопасные тайлы."},
    {"id": "atodzuke", "name": "Атодзуке: вариативность", "short": "Атодзуке", "glyph": "◌", "color": "#b0e0a8", "family": "S", "description": "Откладывает фиксацию яку: сохраняет пары, якухаи и опции смены плана."},
    {"id": "j1_akukan", "name": "Пространственный стиль (Андо)", "short": "Простор", "glyph": "Пс", "color": "#8fd3ff", "family": "S", "description": "Порядок заходов как цель: при мёртвой руке — смена темпа и безопасный сброс."},
    {"id": "j2_janki", "name": "Школа «Демон-воробей» (Сакураи)", "short": "Демон", "glyph": "Д", "color": "#c3a6ff", "family": "M", "description": "Состояние поля: поле пар, тихая/бурная раздача; форма поля важнее абстрактного EV."},
    {"id": "j3_tsuchida", "name": "Система Цутиды", "short": "Цутида", "glyph": "Цт", "color": "#ffd166", "family": "V", "description": "Пары и суй-ранги A–D; ранги ожидания 1/9 > 2/5/8 > 4/6 > 3/7."},
    {"id": "j4_nakiyomi", "name": "Теоремы чтения звонков (Ямамото)", "short": "Чтение", "glyph": "Ч", "color": "#8ecae6", "family": "D", "description": "Сужение ожиданий по звонкам: отрицание опасности, а не только ранги."},
    {"id": "j5_tetsunaki", "name": "Железный звонок (Хориути)", "short": "Железный", "glyph": "Ж", "color": "#ffb35c", "family": "S", "description": "Слом готового менцу ради яку/красной доры; звонок как информационный канал."},
    {"id": "j6_oi", "name": "Ои Такахару / RMU: ранний фолд", "short": "Ои", "glyph": "О", "color": "#ff8fab", "family": "P", "description": "Фолд с первого хода при пустой раздаче; 4-е место и форма выплат."},
    {"id": "j7_hirasawa", "name": "Хирасава Гэнки: учебник звонков", "short": "Хирасава", "glyph": "У", "color": "#4dd0e1", "family": "S", "description": "32 правила звонка; кейтен, 6 блоков, запрет второго звона по якухаю, «манган виден — беги»."},
    {"id": "am1_reach", "name": "Reach Mahjong (Barr/Nelson)", "short": "Reach", "glyph": "R", "color": "#7fe08a", "family": "S", "description": "A/B уке-ирэ + лестница таацу 4→1 как tie-breaker."},
    {"id": "am2_lpy", "name": "LPY / Riichi Nomi NYC", "short": "LPY", "glyph": "L", "color": "#d98cff", "family": "P", "description": "18 судзи, окно сакигири, кейтен 3-го ряда, дама-пороги, south 2."},
    {"id": "r4_tesuji", "name": "Тесудзи / Лига (уке-ирэ + яку)", "short": "Тесудзи", "glyph": "Т", "color": "#b0e0a8", "family": "V", "description": "«Коллекция ситуаций»: малый разрыв уке-ирэ → сохранять яку и хорошее ожидание."},
]

META_SCHOOL_DEFS: list[dict[str, str]] = [
    {"id": "e1_ema", "name": "EMA/WRC 2025", "short": "EMA/WRC", "glyph": "E", "color": "#9aa0ff", "family": "P", "description": "Регламент: uma 15/5, no red5, kiriage, no agari-yame. Оценивает слой 0–1, не тайл.", "status": "не реализовано"},
    {"id": "e2_mers", "name": "MERS (EMA)", "short": "MERS", "glyph": "M", "color": "#c79bff", "family": "P", "description": "Рейтинг: base rank, веса, decay, «5 + 80%». Сезонная цель, не тайл.", "status": "не реализовано"},
    {"id": "e3_dmjl", "name": "DMJL (Германия)", "short": "DMJL", "glyph": "D", "color": "#d98cff", "family": "P", "description": "Средний за ханчан + freeze; Dutch/Swiss-посев. Сезонная цель.", "status": "не реализовано"},
    {"id": "e4_ffmj", "name": "FFMJ (Франция)", "short": "FFMJ", "glyph": "F", "color": "#ffb35c", "family": "P", "description": "Top-3/4 из 6–8, drop-worst; сезонная цель.", "status": "не реализовано"},
    {"id": "e5_nmb", "name": "NMB (Нидерланды)", "short": "NMB", "glyph": "N", "color": "#ffd166", "family": "P", "description": "Best-5-of-6, пропуск = 0; сезонная цель.", "status": "не реализовано"},
    {"id": "e6_ukma", "name": "UKMA / MUKRS", "short": "UKMA", "glyph": "U", "color": "#8ecae6", "family": "P", "description": "День-дублирование, top-80% + top-8, top-3% селекция.", "status": "не реализовано"},
    {"id": "e7_wrl", "name": "World Riichi League", "short": "WRL", "glyph": "W", "color": "#6fa8ff", "family": "P", "description": "μ/σ-рейтинг, confidence как маркер режима; формулы не опубликованы.", "status": "не реализовано"},
    {"id": "am3_arml", "name": "ARML (США)", "short": "ARML", "glyph": "◈", "color": "#ff8fab", "family": "P", "description": "Скользящая ума по составу стола; «лига vs турнир».", "status": "не реализовано"},
    {"id": "am4_ara", "name": "ARA / USPML / RNO", "short": "ARA", "glyph": "AR", "color": "#f4a261", "family": "P", "description": "RNO-регламент, basengo 1500, Q-points, μ/σ; среда, не тайл.", "status": "не реализовано"},
    {"id": "r1_rr", "name": "RR / CRR (Россия)", "short": "RR", "glyph": "РР", "color": "#ff6f6f", "family": "P", "description": "Формула 0,5A+0,5B, топ-4 с общим знаменателем, десем.", "status": "не реализовано"},
    {"id": "r2_rrc", "name": "Регламент RRC v2.0", "short": "RRC", "glyph": "RC", "color": "#ff5c8a", "family": "P", "description": "Ума 30/10, акадоры, без запада/агарияме/тоби, чомбо −40000.", "status": "не реализовано"},
    {"id": "r3_pantheon", "name": "Mahjong Pantheon", "short": "Pantheon", "glyph": "Π", "color": "#9be37a", "family": "P", "description": "ratingDelta и условная ума по числу минусовых игроков.", "status": "не реализовано"},
    {"id": "r5_duplicate", "name": "Дубликатный риичи", "short": "Дубликат", "glyph": "D2", "color": "#b388ff", "family": "P", "description": "Отклонение от среднего по той же раздаче, IMP.", "status": "не реализовано"},
    {"id": "r6_cup", "name": "Кубок «Японского дома»", "short": "Кубок", "glyph": "К", "color": "#ffa94d", "family": "P", "description": "Среднее место → очки → дисперсия; без умы/оки.", "status": "не реализовано"},
]

SCHOOL_LONG_DESCRIPTIONS: dict[str, str] = {
    "s1_pairy": "Чистая эффективность ставит в центр скорость руки: сначала сравнивается шантен, затем живое укэирэ, затем качество формы. Цена и безопасность не игнорируются, но используются как tie-breaker, когда эффективность вариантов близка. Школа хорошо работает в спокойных раздачах и как база для сравнения; в обороне она уступает специализированным подходам.",
    "s2_first_strike": "Поляризация: как только рука достигает темпая, игрок атакует до конца; если темпая нет, переходит в полный фолд. Идея в том, что полумеры чаще стоят дороже, чем решительный выбор. Школа требует дисциплины и хорошей оценки момента первого темпая; она плохо переносит частые изменения плана.",
    "v1_yaku": "Цель руки задаёт допустимые сбросы: если собирается танъяо, флеш, чиитойцу или конкретный якухай, тайлы вне цели могут быть запрещены. Школа полезна в руках с сильной заявленной целью и в условиях, где цена важнее скорости. Риск — слишком ранняя фиксация цели и потеря гибкости.",
    "v2_rb1": "Пороги 5200/7700, правило «2 из 3» и ранги безопасности по шантену. Школа формализует, когда риичи или даматен и когда пуш или фолд оправданы ценой и формой. Она опирается на таблицы и хорошо объяснима; на нестандартных правилах пороги нужно пересматривать.",
    "v3_invest": "Цена руки измеряется как доля стека: короткий стек повышает готовность пушить, большой — снижает. Школа связывает решения с риском банкротства и турнирной ценой ошибки. Она особенно полезна в турнирах с умой и окой; в свободной игре эффект слабее.",
    "d1_betaori": "Принцип «тэнай — дави, нотэн — фолди»: при готовой руке игрок атакует, без темпая уходит в безопасные тайлы. Безопасность раскладывается по рангам и слоям судзи и кабе. Школа сильна в защите от риичи, но может слишком рано сдавать перспективную руку.",
    "d2_reads": "Угроза оценивается по паттернам сбросов, объявлений и порядку реки, а не только по формальным судзи. Школа корректирует опасность тайла и выбирает сброс по чтению оппонента. Она выигрывает там, где формальные таблицы грубы, но зависит от качества чтения и может ошибаться на нестандартных игроках.",
    "d3_three_modes": "Пуш, маваши и бетаори выбираются по цене угрозы, запасу безопасных тайлов и возможности сохранить руку. Школа не поляризует решение, а ищет промежуточный режим. Она практична в смешанных столах; риск — размывание границ между режимами.",
    "p3_place": "Нужная цена руки выводится из разрывов очков и турнирной цели; защита места и формальный темпай могут быть важнее чистой EV. Школа особенно сильна в орасу и матчах с умой и окой. Вне турнирного контекста её приоритеты могут выглядеть консервативными.",
    "p4_nemata": "Сначала выбирается политика — максимальная атака или максимальный фолд, — и только потом конкретный сброс. Школа борется с полумерами и требует быстро пересматривать политику при смене угрозы. Она хорошо объясняет крайние решения, но менее точна в промежуточных.",
    "p5_ladder": "Темпай — пуш; 1-шантен — максимум один опасный сброс; 2+ — фолд. Лестница формализует компромисс между скоростью и риском. Она проста и устойчива, но не учитывает цену руки и место так тонко, как турнирные школы.",
    "zero": "Стандартное решение против риичи плюс чек-лист из 18 судзи и порога «10 опасных». Школа учит быстро принимать решение по шаблону и проверять его чек-листом. Она хороша для тренировки дисциплины, но её числа требуют калибровки под правила.",
    "asapin": "Число атакующих 1/2/3 задаёт режим; формальный темпай наступает в районе 12–15 ходов с поправкой на доры. Школа связывает решение с числом угроз и временем. Она хорошо работает в динамичных раздачах, но требует аккуратной оценки «атакующего».",
    "kawamura": "Тип задачи определяется триггерами: скорость, контроль стола, ситуативная эффективность. Внутри задачи школа задаёт свои приоритеты сброса. Она гибка, но менее алгоритмична, чем табличные школы.",
    "fukuchi": "Четыре параметра — цена, качество формы, близость к темпаю и очки или место — задают режим. Пуш из темпая в рянмен оправдан, когда цена не меньше половины средней руки соперника. Школа сильна в объяснении push/fold; числовые пороги зависят от регламента.",
    "akochan": "Школа повторяет логику EV-поиска: сравнивает EV сброса с EV фолда и учитывает явный флаг скорости. Она ближе всего к машинной оценке, но в проекте используется как эвристический прокси. Её решения чувствительны к параметрам EV-модели.",
    "chinese": "Фазовая защита: до темпая атака при хороших формах, после темпая соперника — только безопасные тайлы. Школа делит раздачу на фазы и меняет допустимость сбросов. Она полезна как консервативная рамка, но может недооценивать позднюю контратаку.",
    "atodzuke": "Откладывает фиксацию яку, сохраняя пары, якухаи и опции смены плана. Школа ценит вариативность выше немедленной скорости. Она хороша в руках с неопределённой целью, но может замедлять очевидные решения.",
    "j1_akukan": "Пространственный стиль Андо смотрит на порядок заходов и поток стола. При мёртвой руке он меняет темп и выбирает безопасный сброс. Школа трудно формализуема и в проекте используется как эвристика; её выводы требуют осторожности.",
    "j2_janki": "«Демон-воробей» Сакураи оценивает состояние поля: поле пар, тихая или бурная раздача. Форма поля важнее абстрактного EV; решения меняются в зависимости от того, держит ли стол пары. Школа плохо проверяема числами и остаётся экспериментальной.",
    "j3_tsuchida": "Система Цутиды строит игру вокруг пар и суй-рангов A–D. Ожидания ранжируются 1/9 > 2/5/8 > 4/6 > 3/7, а пары рассматриваются как ресурс. Школа даёт конкретные правила, но расходится с классической эффективностью.",
    "j4_nakiyomi": "Теоремы чтения звонков Ямамото сужают ожидания по типу объявления, форме источника и порядку сбросов. Они не просто повышают ранг опасности, а снимают запрет с тайлов, которые чтением исключены. Школа сильна в объяснении, но требует контекста и может ошибаться на нестандартных звонках.",
    "j5_tetsunaki": "«Железный звонок» Хориути ломает готовый менцу ради яку или красной доры. Звонок рассматривается и как ускорение, и как информационный канал; школа допускает агрессивные открытия. Она повышает темп, но ухудшает защиту и предсказуемость.",
    "j6_oi": "Ои и RMU допускают ранний фолд с первого хода, если рука пустая, а выплаты и место делают риск невыгодным. Школа ставит место и форму выплат выше чистой скорости. Она особенно уместна в турнирах с умой; в свободной игре может быть слишком пассивной.",
    "j7_hirasawa": "Хирасава формализует 32 правила звонка: кейтен, шесть блоков, запрет второго звона по якухаю, «манган виден — беги». Школа учит оценивать, что даёт объявление и что оно отнимает. Она практична, но часть правил контекстна и требует проверки.",
    "am1_reach": "Reach Mahjong использует A/B укэирэ и лестницу таацу 4→1 как tie-breaker. Школа близка к чистой эффективности, но добавляет турнирную дисциплину. Она хорошо работает как база, но не заменяет защиты.",
    "am2_lpy": "LPY и Riichi Nomi NYC опираются на 18 судзи, окно сакигири, кейтен третьего ряда, дама-пороги и south 2. Школа смешивает эффективность, защиту и турнирные приоритеты. Она практична для американских правил, но не все пороги переносимы.",
    "r4_tesuji": "Тесудзи и Лига сохраняют яку и хорошее ожидание, если разрыв укэирэ мал. Школа не гонится за максимальным укэирэ ценой потери ценности. Она полезна в руках с хрупким яку, но может недооценивать чистое ускорение.",
}

META_SCHOOL_LONG_DESCRIPTIONS: dict[str, str] = {
    "e1_ema": "EMA и WRC — турнирный регламент: ума 15/5, отсутствие красных, кириаге, без агари-яме. Он задаёт целевую функцию места и правила, а не выбор тайла. В проекте это мета-школа уровня 0–1.",
    "e2_mers": "MERS — рейтинг EMA: база по местам, веса, затухание и формула «5 + 80 %». Он превращает серию турниров в сезонный рейтинг. Для проекта это пример целевой функции сезона.",
    "e3_dmjl": "DMJL — немецкая лига: средний результат за ханчан плюс freeze и посев. Она сглаживает дисперсию и поощряет стабильность. Для проекта это сезонная мета-школа.",
    "e4_ffmj": "FFMJ — французская мета: top-3/4 из 6–8 с отбросом худшего. Она вознаграждает пиковые результаты и наказывает провалы. Для проекта это пример рейтинговой цели.",
    "e5_nmb": "NMB — нидерландская система best-5-of-6, пропуск = 0. Она требует регулярности и наказывает отсутствие. Для проекта это сезонная цель.",
    "e6_ukma": "UKMA и MUKRS — день-дублирование, top-80 % + top-8, top-3 % селекция. Система сочетает массовость и элитный отбор. Для проекта это мета-школа отбора.",
    "e7_wrl": "World Riichi League использует μ/σ-рейтинг и confidence; формулы не опубликованы. Он задаёт байесовскую рамку силы и неопределённости. Для проекта это мета-школа с ограниченной проверяемостью.",
    "am3_arml": "ARML — американская лига со скользящей умой по составу стола и различием «лига vs турнир». Она учитывает силу поля, а не только место. Для проекта это пример адаптивной мета-школы.",
    "am4_ara": "ARA, USPML и RNO — американский контур: RNO-регламент, basengo 1500, Q-points, μ/σ. Это среда и рейтинг, а не правило тайла. Для проекта это мета-школа места.",
    "r1_rr": "RR и CRR — российский рейтинг: формула 0,5A+0,5B, топ-4 с общим знаменателем, десем. Он связывает турниры в национальный рейтинг. Для проекта это мета-школа места.",
    "r2_rrc": "RRC — российский регламент: ума 30/10, акадоры, без запада, агари-яме и тоби, чомбо −40000. Он задаёт конкретную целевую функцию ханчана. Для проекта это профиль правил.",
    "r3_pantheon": "Mahjong Pantheon — платформа и рейтинг: ratingDelta и условная ума по числу минусовых игроков; пресет rrc v1.5. Она соединяет регламент и обсчёт. Для проекта это инструментальная мета-школа.",
    "r5_duplicate": "Дубликатный риичи сравнивает результат с копией той же раздачи и считает отклонение в IMP. Он убирает раздачу-лотерею и измеряет решение. Для проекта это мета-школа сравнения.",
    "r6_cup": "Кубок «Японского дома» использует среднее место → очки → дисперсию, без умы и оки. Он ранжирует по стабильности места. Для проекта это историческая мета-школа.",
}

for _school in SCHOOL_DEFS:
    _school["long_description"] = SCHOOL_LONG_DESCRIPTIONS[_school["id"]]
for _meta in META_SCHOOL_DEFS:
    _meta["long_description"] = META_SCHOOL_LONG_DESCRIPTIONS[_meta["id"]]

STATE_DEFS: list[dict[str, str]] = [
    {"id": "free", "name": "Свободная игра", "glyph": "✧", "color": "#7fd6a1", "description": "Нет явной угрозы; максимизируем скорость и цену."},
    {"id": "push", "name": "Пуш", "glyph": "▲", "color": "#ff8f6b", "description": "Полная атака: допустимы все сбросы, приоритет — скорость/цена."},
    {"id": "mawashi", "name": "Маваши", "glyph": "◐", "color": "#f0c96b", "description": "Гибрид: сбрасываем судзи и безопаснее, сохраняя темпай."},
    {"id": "betaori", "name": "Бетаори", "glyph": "▼", "color": "#6fa8ff", "description": "Полный фолд: только безопасные тайлы."},
    {"id": "formal", "name": "Формальный темпай", "glyph": "◇", "color": "#c79bff", "description": "Держим темпай ради ничьей/ренчана; сбросы не ухудшают шантен."},
    {"id": "sasikomi", "name": "Сасикоми", "glyph": "⇄", "color": "#ff6f9e", "description": "Наброс не меняет наше место в финальной раздаче."},
]
_STATE_BY_ID = {state["id"]: state for state in STATE_DEFS}


# ---------------------------------------------------------------------------
# Facts shared by all schools
# ---------------------------------------------------------------------------

@dataclass
class ThreatInfo:
    players: list[int]
    riichi: list[int]
    open_hands: list[int]
    likely_tenpai: list[int]
    level: int
    label: str
    opponent_value: int
    primary_riichi: int | None


@dataclass
class HandFacts:
    actor: int
    turn: int
    wall_left: int
    scores: list[int]
    ranks: list[int]
    rank: int
    gap_above: int | None
    gap_below: int | None
    dealer: int
    is_last_round: bool
    kyotaku: int
    honba: int
    current_shanten: int
    tenpai: bool
    riichi: bool
    concealed: bool
    threats: ThreatInfo
    safe_reserve: int
    dora_count: int
    red_count: int
    pairs: int
    triplets: int
    yakuhai_triplets: int
    yakuhai_pairs: int
    max_suit: int
    flush_suit: int | None
    all_simples: bool
    dangerous_suji: int
    opponent_value: int
    min_han: int
    min_points: int
    pot_han: int
    pot_points: int
    value_honors: tuple[int, ...]
    visible: tuple[int, ...]


@dataclass
class TileFacts:
    option_id: str
    kind: str
    key: str
    tile: Tile | None
    shanten: int
    ukeire: int
    ukeire_kinds: int
    wait_label: str
    form_good: bool
    form_score: float
    min_han: int
    min_points: int
    pot_han: int
    pot_points: int
    safety_score: float
    safety_rank: str
    danger: float
    same_original: int = 1
    notes: list[str] = field(default_factory=list)
    dora: bool = False
    red: bool = False
    wait_winrate: float = 0.0
    safety_level: int = 6


@dataclass
class SchoolVerdict:
    verdict: str
    score: float
    mode: str
    reason: str


SAFE_RESERVE_DANGER = 6.0
POINTS_BY_HAN = {0: 0, 1: 1000, 2: 2000, 3: 5200, 4: 7700, 5: 8000, 6: 12000, 7: 12000, 8: 16000, 9: 16000, 10: 16000, 11: 24000, 12: 24000, 13: 32000}


def _points_for_han(han: int, dealer: bool) -> int:
    base = POINTS_BY_HAN.get(min(13, max(0, int(han))), 0)
    if dealer and base:
        base = int(round(base * 1.5 / 100.0)) * 100
    return base


def _dora_types(engine: RuleEngine) -> set[int]:
    return {tile_type(tile) for tile in engine.get_revealed_dora_tiles()}


def _hand_shape(engine: RuleEngine, actor: int, tiles: list[Tile], counts: tuple[int, ...]) -> dict[str, Any]:
    dora_types = _dora_types(engine)
    round_wind = 27 + list(Wind).index(engine.game_state.round_wind)
    seat_wind = 27 + (actor - engine.game_state.dealer) % 4
    yakuhai = VALUE_HONORS | {round_wind, seat_wind}
    dora_count = sum(counts[index] for index in dora_types)
    red_count = sum(1 for tile in tiles if tile.is_red_dora)
    pairs = sum(1 for value in counts if value >= 2)
    triplets = sum(1 for value in counts if value >= 3)
    yakuhai_triplets = sum(1 for index in yakuhai if counts[index] >= 3)
    yakuhai_pairs = sum(1 for index in yakuhai if counts[index] == 2)
    terminals = sum(counts[index] for index in TERMINALS_AND_HONORS)
    suit_counts = [sum(counts[index:index + 9]) for index in (0, 9, 18)]
    max_suit = max(suit_counts)
    taatsu = 0
    kanchan = 0
    for base in (0, 9, 18):
        for rank in range(2, 9):
            if counts[base + rank - 1] and counts[base + rank]:
                taatsu += 1
        for rank in range(1, 8):
            if counts[base + rank - 1] and counts[base + rank + 1]:
                kanchan += 1
    return {
        "dora_count": dora_count,
        "red_count": red_count,
        "pairs": pairs,
        "triplets": triplets,
        "yakuhai_triplets": yakuhai_triplets,
        "yakuhai_pairs": yakuhai_pairs,
        "terminals": terminals,
        "all_simples": terminals == 0,
        "suit_counts": suit_counts,
        "max_suit": max_suit,
        "taatsu": taatsu,
        "kanchan": kanchan,
        "closed": engine._hands[actor].is_concealed,
    }


def _value_profile(engine: RuleEngine, actor: int, tiles: list[Tile], counts: tuple[int, ...],
                   shanten: int, kind: str, thresholds: dict[str, float],
                   tiles_include_melds: bool = False) -> tuple[int, int, int, int, float, list[str]]:
    shape = _hand_shape(engine, actor, tiles, counts)
    closed = shape["closed"]
    dora_count = shape["dora_count"]
    red_count = shape["red_count"]
    melds = engine._hands[actor].melds
    has_chi = any(meld.type == MeldType.CHI_MELD for meld in melds)
    meld_triplets = 0 if tiles_include_melds else sum(
        1 for meld in melds if meld.type in {MeldType.PON_MELD, MeldType.OPEN_KAN, MeldType.CLOSED_KAN}
    )
    # A chi blocks toitoi completely. A hand with only pairs (no actual
    # triplet) is chiitoi territory, not "toitoi potential".
    toitoi_potential = (
        not has_chi
        and shape["triplets"] + meld_triplets >= 1
        and shape["triplets"] + meld_triplets + shape["pairs"] >= 4
    )
    base = dora_count + red_count + shape["yakuhai_triplets"]
    if closed:
        base += 1
    if shape["all_simples"]:
        base += 1
    if closed and shape["pairs"] >= int(thresholds["v1.chiitoi_pairs"]) and shanten <= 2:
        base = max(base, 2 + dora_count + red_count)
    min_han = max(0, min(13, int(base)))
    pot_han = min_han
    if closed and shape["pairs"] >= int(thresholds["v1.chiitoi_pairs"]):
        pot_han += 2
    if toitoi_potential:
        pot_han += 2
    if shape["max_suit"] >= int(thresholds["v1.flush_tiles"]):
        pot_han += 3 if shape["max_suit"] >= 10 else 2
    elif closed and shape["taatsu"] >= 2 and shape["triplets"] == 0:
        pot_han += 1
    if shape["yakuhai_pairs"]:
        pot_han += 1
    pot_han = max(min_han, min(13, int(pot_han)))
    if kind == "riichi":
        min_han = min(13, min_han + 1)
        pot_han = min(13, pot_han + 1)
    dealer = engine.game_state.dealer == actor
    min_points = _points_for_han(min_han, dealer)
    pot_points = _points_for_han(pot_han, dealer)
    notes: list[str] = []
    if dora_count:
        notes.append(f"дора ×{dora_count}")
    if red_count:
        notes.append(f"красные ×{red_count}")
    if shape["yakuhai_triplets"]:
        notes.append(f"якухай ×{shape['yakuhai_triplets']}")
    if shape["all_simples"]:
        notes.append("таняо")
    if shape["max_suit"] >= int(thresholds["v1.flush_tiles"]):
        notes.append("потенциал флеша")
    if shape["pairs"] >= int(thresholds["v1.chiitoi_pairs"]):
        notes.append("читойцу")
    if toitoi_potential:
        notes.append("тойтой")
    if kind == "riichi":
        notes.append("риичи +1 хан")
    return min_han, min_points, pot_han, pot_points, pot_han - min_han + (0.5 if shape["taatsu"] >= 2 else 0), notes


def _danger_for_player(engine: RuleEngine, actor: int, index: int, player: int, visible: tuple[int, ...],
                       thresholds: dict[str, float]) -> tuple[str, float, list[str]]:
    return tile_danger(
        engine, actor, index, player, visible,
        dealer_mult=thresholds["common.dealer_danger_mult"],
        dora_mult=thresholds["common.dora_danger_mult"],
        senki_penalty=thresholds["d2.senki_penalty"],
        ura_penalty=thresholds["d2.ura_penalty"],
    )


def _safety_profile(engine: RuleEngine, actor: int, tile: Tile, visible: tuple[int, ...],
                    threats: ThreatInfo, thresholds: dict[str, float]) -> tuple[str, float, list[str], float]:
    safety_score, safety_notes = _tile_safety(engine, actor, tile, visible)
    if threats.level == 0:
        return "—", 0.0, safety_notes, safety_score
    index = tile_type(tile)
    worst_rank, worst_danger, notes = "100%", 0.0, []
    for player in threats.players:
        label, danger, detail = _danger_for_player(engine, actor, index, player, visible, thresholds)
        if not engine._hands[player].is_riichi:
            hand = engine._hands[player]
            danger *= ht.open_threat_factor(
                len(hand.melds), len(hand.discards) + 1,
                base=thresholds["common.open_danger_factor"],
            )
        if danger >= worst_danger:
            worst_rank, worst_danger, notes = label, danger, detail
    return worst_rank, min(100.0, worst_danger), list(dict.fromkeys(safety_notes + notes)), safety_score


def _dangerous_suji(discards: list[Tile]) -> int:
    types = {tile_type(tile) for tile in discards}
    verified = 0
    for base in (0, 9, 18):
        for a, b in ((1, 4), (4, 7), (2, 5), (5, 8), (3, 6), (6, 9)):
            if base + a - 1 in types or base + b - 1 in types:
                verified += 1
    return max(0, 18 - verified)


def _threat_info(engine: RuleEngine, actor: int, turn: int, thresholds: dict[str, float]) -> ThreatInfo:
    riichi_players: list[int] = []
    open_hands: list[int] = []
    likely: list[int] = []
    value = 0
    for player in range(4):
        if player == actor:
            continue
        hand = engine._hands[player]
        if hand.is_riichi:
            riichi_players.append(player)
            likely.append(player)
        if hand.melds:
            open_hands.append(player)
            meld_count = len(hand.melds)
            if (
                meld_count >= int(thresholds["common.open_tenpai_melds"])
                or meld_count >= 3
                or (meld_count >= 1 and len(hand.discards) >= int(thresholds["common.open_tenpai_turn"]))
                or (meld_count >= 1 and ht.open_tenpai_chance(meld_count, turn) >= 0.5)
            ):
                likely.append(player)
    players = sorted(set(riichi_players) | set(open_hands))
    for player in players:
        if engine._hands[player].is_riichi:
            hand_value = thresholds["common.riichi_value_dealer"] if player == engine.game_state.dealer else thresholds["common.riichi_value_nodealer"]
        else:
            hand_value = 1000 + 1500 * len(engine._hands[player].melds)
            if player == engine.game_state.dealer:
                hand_value = int(hand_value * 1.5)
        value = max(value, int(hand_value))
    if not players:
        level, label = 0, "нет угроз"
    elif len(riichi_players) >= 2:
        level = 4
        label = f"риичи ×{len(riichi_players)}"
    elif len(riichi_players) == 1 and open_hands:
        level = 3
        label = f"риичи P{riichi_players[0] + 1} + открытые"
    elif len(riichi_players) == 1:
        level = 2
        label = f"риичи P{riichi_players[0] + 1}"
    else:
        level = 1
        label = f"открытые ×{len(open_hands)}"
    return ThreatInfo(
        players=players,
        riichi=riichi_players,
        open_hands=open_hands,
        likely_tenpai=sorted(set(likely)),
        level=level,
        label=label,
        opponent_value=value,
        primary_riichi=riichi_players[0] if riichi_players else None,
    )


def _hand_facts(engine: RuleEngine, actor: int, thresholds: dict[str, float]) -> HandFacts:
    hand = engine._hands[actor]
    scores = list(engine.game_state.scores)
    order = ranks(scores)
    our_rank = order[actor]
    higher = [score for player, score in enumerate(scores) if order[player] < our_rank]
    lower = [score for player, score in enumerate(scores) if order[player] > our_rank]
    gap_above = (min(higher) - scores[actor]) if higher else None
    gap_below = (scores[actor] - max(lower)) if lower else None
    visible = _visible_counts(engine, actor)
    threats = _threat_info(engine, actor, len(hand.discards) + 1, thresholds)
    counts = counts_34(hand.tiles)
    shape = _hand_shape(engine, actor, hand.tiles, counts)
    current_shanten = hand_shanten(hand)
    min_han, min_points, pot_han, pot_points, _, _ = _value_profile(
        engine, actor, hand.tiles, counts, current_shanten, "discard", thresholds
    )
    safe_reserve = 0
    for tile in hand.tiles:
        _, danger, _, _ = _safety_profile(engine, actor, tile, visible, threats, thresholds)
        if threats.level == 0 or danger <= SAFE_RESERVE_DANGER:
            safe_reserve += 1
    primary = threats.primary_riichi
    dangerous_suji = _dangerous_suji(engine._hands[primary].discards) if primary is not None else 18
    round_index = int(getattr(engine, "_lab_round_index", -1))
    total_rounds = int(getattr(engine, "_lab_total_rounds", 0))
    is_last_round = total_rounds > 0 and round_index == total_rounds - 1
    return HandFacts(
        actor=actor,
        turn=len(hand.discards) + 1,
        wall_left=int(engine._tile_set.remaining if engine._tile_set else 0),
        scores=scores,
        ranks=order,
        rank=our_rank,
        gap_above=gap_above,
        gap_below=gap_below,
        dealer=engine.game_state.dealer,
        is_last_round=is_last_round,
        kyotaku=engine.game_state._riichi_sticks,
        honba=engine.game_state._honba,
        current_shanten=current_shanten,
        tenpai=current_shanten == 0,
        riichi=hand.is_riichi,
        concealed=hand.is_concealed,
        threats=threats,
        safe_reserve=safe_reserve,
        dora_count=shape["dora_count"],
        red_count=shape["red_count"],
        pairs=shape["pairs"],
        triplets=shape["triplets"],
        yakuhai_triplets=shape["yakuhai_triplets"],
        yakuhai_pairs=shape["yakuhai_pairs"],
        max_suit=shape["max_suit"],
        flush_suit=(shape["suit_counts"].index(shape["max_suit"]) if shape["max_suit"] >= int(thresholds["v1.flush_tiles"]) else None),
        all_simples=shape["all_simples"],
        dangerous_suji=dangerous_suji,
        opponent_value=threats.opponent_value,
        min_han=min_han,
        min_points=min_points,
        pot_han=pot_han,
        pot_points=pot_points,
        value_honors=tuple(sorted(
            VALUE_HONORS | {
                27 + list(Wind).index(engine.game_state.round_wind),
                27 + (actor - engine.game_state.dealer) % 4,
            }
        )),
        visible=visible,
    )


# ---------------------------------------------------------------------------
# Shared ranking helpers
# ---------------------------------------------------------------------------

def _eff_score(f: TileFacts) -> float:
    return -f.shanten * 1000.0 + f.ukeire * 10.0 + f.form_score * 6.0 + f.pot_han * 4.0 + f.safety_score * 0.05


def _eff_key(f: TileFacts) -> tuple:
    return (f.shanten, -f.ukeire, -f.form_score, -f.pot_han, -f.safety_score)


def _safe_score(f: TileFacts) -> float:
    return (100.0 - min(100.0, f.danger)) * 10.0 + f.safety_score * 0.5 - f.pot_points * 0.001


def _value_score(f: TileFacts) -> float:
    return f.pot_points + f.min_points * 0.5 + f.ukeire * 2.0 - f.shanten * 50.0


def _verdict_map(raw: list[TileFacts], score_fn: Callable[[TileFacts], float],
                 allowed_fn: Callable[[TileFacts], bool], mode: str,
                 reason_fn: Callable[[TileFacts, str], str],
                 soft_fn: Callable[[TileFacts], bool] | None = None) -> dict[str, SchoolVerdict]:
    scored = {f.option_id: float(score_fn(f)) for f in raw}
    allowed_ids = {f.option_id for f in raw if allowed_fn(f)}
    if not allowed_ids:
        allowed_ids = {f.option_id for f in raw}
    best_value = max(scored[oid] for oid in allowed_ids)
    result: dict[str, SchoolVerdict] = {}
    for f in raw:
        oid = f.option_id
        score = scored[oid]
        if oid in allowed_ids and abs(score - best_value) < 1e-6:
            verdict = "best"
        elif oid in allowed_ids:
            verdict = "allowed"
        elif soft_fn is not None and soft_fn(f):
            verdict = "risky"
        else:
            verdict = "forbidden"
        result[oid] = SchoolVerdict(verdict, round(score, 2), mode, reason_fn(f, verdict))
    return result


def _agari_probability(f: TileFacts, facts: HandFacts, th: dict[str, float]) -> float:
    base = pow(2.718281828, -th["p1.agari_decay"] * max(0, f.shanten))
    turns_left = max(1.0, facts.wall_left / 4.0)
    norm = max(6.0, 18.0 - 2.0 * max(0, f.shanten))
    probability = th["p1.agari_scale"] * base
    probability *= 0.55 + 0.45 * min(1.0, f.ukeire / norm)
    probability *= 0.6 + 0.4 * min(1.0, turns_left / 10.0)
    return max(0.01, min(0.7, probability))


def _deal_in_probability(f: TileFacts, facts: HandFacts, th: dict[str, float]) -> float:
    if facts.threats.level == 0:
        return 0.0
    extra = 1.0 + 0.35 * max(0, len(facts.threats.players) - 1)
    return min(0.6, f.danger / 100.0 * extra)


def _ev_value(f: TileFacts, facts: HandFacts, th: dict[str, float]) -> float:
    p_win = _agari_probability(f, facts, th)
    p_deal = _deal_in_probability(f, facts, th)
    our_value = max(500.0, (f.min_points + f.pot_points) / 2.0)
    if f.kind == "riichi":
        our_value += 1000.0
    return p_win * (our_value + th["common.fold_cost"]) - p_deal * facts.opponent_value - th["common.fold_cost"]


def _riichi_reason(f: TileFacts, base: str) -> str:
    return base + (" · риичи" if f.kind == "riichi" else "")


# ---------------------------------------------------------------------------
# S1. Pairy: pure efficiency
# ---------------------------------------------------------------------------

def _school_s1(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    mode = "free"
    return mode, _verdict_map(
        raw, _eff_score, lambda f: True, mode,
        lambda f, v: f"шантен {f.shanten}, укэирэ {f.ukeire} ({f.ukeire_kinds} видов)",
    )


# ---------------------------------------------------------------------------
# S2. First strike (Horiuchi): full attack or full fold
# ---------------------------------------------------------------------------

def _school_s2(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "push"
    elif facts.current_shanten <= int(th["s2.push_shanten"]):
        mode = "push"
    else:
        mode = "betaori"
    if mode == "push":
        return mode, _verdict_map(
            raw, _eff_score, lambda f: True, mode,
            lambda f, v: f"первый удар: шантен {f.shanten}, укэирэ {f.ukeire}",
        )
    return mode, _verdict_map(
        raw, _safe_score, lambda f: f.danger <= 8.0 or f.safety_rank == "100%", mode,
        lambda f, v: f"полный фолд: опасность {f.danger:.1f}% (ранг {f.safety_rank})",
        soft_fn=lambda f: f.danger <= 12.0,
    )


# ---------------------------------------------------------------------------
# V1. Yaku and shape
# ---------------------------------------------------------------------------

def _school_v1(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    mode = "free"
    flush_suit = facts.flush_suit
    chiitoi = facts.concealed and facts.pairs >= int(th["v1.chiitoi_pairs"])
    yakuhai = facts.yakuhai_triplets + facts.yakuhai_pairs > 0

    def allowed(f: TileFacts) -> bool:
        if f.tile is None:
            return True
        index = tile_type(f.tile)
        if flush_suit is not None and index < 27 and index // 9 == flush_suit:
            return False
        if chiitoi and f.same_original == 2:
            return False
        if yakuhai and index in facts.value_honors and f.same_original >= 2:
            return False
        return True

    def reason(f: TileFacts, verdict: str) -> str:
        target = "флеш" if flush_suit is not None else "читойцу" if chiitoi else "якухай" if yakuhai else "гибкая форма"
        base = f"цель: {target}; потенциал {f.pot_han} хан / {f.pot_points} очк."
        if verdict == "forbidden":
            base += "; сброс ломает цель"
        return _riichi_reason(f, base)

    def score(f: TileFacts) -> float:
        # With a flush target, numbered tiles outside the suit cannot join a
        # honitsu/chinitsu, while honour tiles can (honitsu). Dropping the
        # off-suit numbers is therefore aligned with the hand's value: rank
        # them by value/shape, not by short-term ukeire of a dead-end block.
        base = _value_score(f)
        if flush_suit is not None and f.tile is not None:
            index = tile_type(f.tile)
            if index < 27 and index // 9 != flush_suit:
                base = f.pot_points + f.min_points * 0.5 - f.shanten * 50.0 + f.pot_points * 0.03
        return base + (30 if flush_suit is None else 0)

    return mode, _verdict_map(raw, score, allowed, mode, reason, soft_fn=lambda f: f.dora)


# ---------------------------------------------------------------------------
# V2. Chiba / Riichi Book 1
# ---------------------------------------------------------------------------

def _school_v2(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "free"
    else:
        push_conditions = [
            facts.current_shanten == 0,
            facts.min_points >= th["v2.push_value"],
            any(f.form_good for f in raw),
        ]
        low_value = facts.min_points < th["common.price_mid"]
        bad_form = not any(f.form_good for f in raw)
        chiitoi = facts.concealed and facts.pairs >= 5
        if chiitoi:
            mode = "betaori"
        elif facts.current_shanten == 0:
            mode = "push" if sum(push_conditions) >= 2 else "betaori"
        elif facts.current_shanten == 1:
            mode = "push" if facts.min_points >= th["v2.push_value"] and not bad_form else "betaori"
        else:
            mode = "betaori"

    def allowed(f: TileFacts) -> bool:
        if mode == "free" or mode == "push":
            if facts.current_shanten <= 0:
                return f.danger <= th["v2.max_danger_tenpai"]
            if facts.current_shanten == 1:
                if f.danger > th["v2.max_danger_1away"] and facts.min_points < th["common.price_haneman"]:
                    return False
                return True
            return f.danger <= th["v2.max_danger_2away"]
        return f.danger <= th["v2.max_danger_2away"]

    def score(f: TileFacts) -> float:
        if mode == "betaori":
            return _safe_score(f)
        base = _eff_score(f) + f.min_points * 0.02
        if f.kind == "riichi":
            extra_han = f.min_han > 1
            riichi_ok = extra_han or f.form_good or facts.dealer == facts.actor
            if facts.min_points >= th["common.price_haneman"]:
                riichi_ok = False
            base += 120 if riichi_ok else -160
            if f.wait_winrate and f.wait_winrate <= 0.40:
                base -= 25
        else:
            if facts.min_points >= th["v2.dama_min_value"]:
                base += 60
            if facts.turn <= th["v2.dama_upgrade_turn"] and f.ukeire_kinds >= th["v2.dama_upgrade_kinds"]:
                base += 40
            if f.wait_winrate >= 0.55:
                base += 25
        return base

    def reason(f: TileFacts, verdict: str) -> str:
        base = f"{mode}: цена {f.min_points}, форма {'хор.' if f.form_good else 'слаб.'}, риск {f.danger:.1f}%"
        return _riichi_reason(f, base)

    return mode, _verdict_map(raw, score, allowed, mode, reason, soft_fn=lambda f: f.danger <= 16.0)


# ---------------------------------------------------------------------------
# V3. Investment school: hand value as a share of the stack
# ---------------------------------------------------------------------------

def _school_v3(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    stack = max(5000, facts.scores[facts.actor])
    factor = max(0.5, min(2.0, th["common.stack_ref"] / stack))
    effective = facts.pot_points * factor

    def score(f: TileFacts) -> float:
        return _value_score(f) * factor + _safe_score(f) * 0.15

    if facts.threats.level == 0:
        mode = "free"
        allowed = lambda f: True
    else:
        mode = "push" if effective >= th["common.price_mid"] else "betaori"
        if mode == "push":
            allowed = lambda f: f.danger <= th["common.risk_cap"] * 100.0
        else:
            allowed = lambda f: f.danger <= 8.0

    def reason(f: TileFacts, verdict: str) -> str:
        share = 100.0 * f.pot_points / stack
        return _riichi_reason(f, f"цена {f.pot_points} = {share:.1f}% стека; режим {mode}")

    return mode, _verdict_map(raw, score, allowed, mode, reason, soft_fn=lambda f: f.danger <= 12.0)


# ---------------------------------------------------------------------------
# D1. Betaori school
# ---------------------------------------------------------------------------

def _school_d1(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "free"
    elif facts.current_shanten <= 0 or facts.safe_reserve == 0:
        mode = "push"
    else:
        mode = "betaori"

    if mode in {"free", "push"}:
        return mode, _verdict_map(
            raw, _eff_score, lambda f: True, mode,
            lambda f, v: _riichi_reason(f, f"тэнай/нет безопасности → пуш; укэирэ {f.ukeire}"),
        )
    safe_sorted = sorted(raw, key=lambda f: f.danger)[:max(1, int(th["d1.min_safe_tiles"]))]
    safe_ids = {f.option_id for f in safe_sorted}

    return mode, _verdict_map(
        raw, _safe_score, lambda f: f.danger <= 7.0 or f.option_id in safe_ids or f.safety_level <= 3, mode,
        lambda f, v: f"фолд: ур. {f.safety_level}/6, ранг {f.safety_rank}, опасность {f.danger:.1f}%, запас анпай {facts.safe_reserve}",
        soft_fn=lambda f: f.danger <= 10.0,
    )


# ---------------------------------------------------------------------------
# D2. Reading school: suji/kabe and discard patterns
# ---------------------------------------------------------------------------

def _school_d2(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "free"
        return mode, _verdict_map(
            raw, _eff_score, lambda f: True, mode,
            lambda f, v: f"нет угроз: максимум укэирэ {f.ukeire}",
        )
    mode = "betaori"
    # TileFacts.danger already includes senki/ura penalties via _danger_for_player.
    best_danger = min(f.danger for f in raw)
    gate = max(8.0, best_danger + 4.0)

    def allowed(f: TileFacts) -> bool:
        return f.danger <= gate

    return mode, _verdict_map(
        raw, lambda f: _safe_score(f), allowed, mode,
        lambda f, v: f"чтение: ур. {f.safety_level}/6, опасность {f.danger:.1f}% (ранг {f.safety_rank})",
        soft_fn=lambda f: f.danger <= gate + 4.0,
    )


# ---------------------------------------------------------------------------
# D3. Three modes: push / mawashi / betaori
# ---------------------------------------------------------------------------

def _school_d3(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "push"
    elif facts.opponent_value >= th["d3.high_risk_value"] and not (
        facts.current_shanten == 0 and facts.min_points >= th["d3.high_risk_value"]
    ):
        mode = "betaori"
    elif facts.opponent_value <= th["d3.low_risk_value"] and (
        facts.current_shanten == 0 or facts.pot_points >= th["common.price_mid"]
    ):
        mode = "push"
    elif facts.current_shanten == 0 and facts.safe_reserve >= int(th["common.safe_reserve"]):
        mode = "mawashi"
    else:
        mode = "betaori"

    def allowed(f: TileFacts) -> bool:
        if mode == "push":
            return True
        if mode == "mawashi":
            return f.danger <= th["state.mawashi_max_danger"] and f.shanten <= facts.current_shanten
        return f.danger <= 8.0 or f.safety_level <= 4

    def score(f: TileFacts) -> float:
        if mode == "push":
            return _eff_score(f) + f.pot_points * 0.02
        if mode == "mawashi":
            return f.ukeire * 3.0 + _safe_score(f) * 0.5
        return _safe_score(f)

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"режим {mode}: ур. {f.safety_level}/6, риск {f.danger:.1f}%, цена угрозы {facts.opponent_value}",
        soft_fn=lambda f: f.danger <= 12.0,
    )


# ---------------------------------------------------------------------------
# Shared EV helpers (used by akochan)
# ---------------------------------------------------------------------------

def _ev_context(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[dict[str, float], float, float]:
    evs = {f.option_id: _ev_value(f, facts, th) for f in raw}
    min_danger = min(f.danger for f in raw)
    fold_ev = -th["common.fold_cost"]
    if facts.threats.level:
        fold_ev -= min_danger / 100.0 * facts.opponent_value
    return evs, fold_ev, max(evs.values())


# ---------------------------------------------------------------------------
# P3. Placement school
# ---------------------------------------------------------------------------

def _school_p3(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    needed = (facts.gap_above + 1) if facts.gap_above is not None else 0
    last_fourth: float | None = None
    if facts.is_last_round and facts.rank in {3, 4}:
        other_rank = 4 if facts.rank == 3 else 3
        other_player = next((player for player in range(4) if facts.ranks[player] == other_rank), None)
        if facts.dealer == facts.actor:
            relation = "dealer"
        elif other_player is not None and facts.dealer == other_player:
            relation = "4th_dealer" if facts.rank == 3 else "3rd_dealer"
        else:
            relation = "4th_nd" if facts.rank == 3 else "3rd_nd"
        gap = (facts.gap_below if facts.rank == 3 else facts.gap_above) or 0
        last_fourth = ht.all_last_fourth_chance(gap, facts.rank, relation)
    if not facts.is_last_round:
        mode = "free"
        if facts.threats.level and facts.rank == 1 and facts.gap_below is not None and facts.gap_below >= th["p3.small_gap"]:
            mode = "betaori"
    elif facts.rank == 1:
        mode = "betaori" if (facts.gap_below or 0) >= th["p3.small_gap"] else "mawashi"
    elif facts.rank == 4:
        mode = "push"
    elif facts.rank == 3 and last_fourth is not None and last_fourth >= 0.65:
        mode = "push"
    elif facts.rank == 3 and last_fourth is not None and last_fourth <= 0.25:
        mode = "betaori"
    elif needed <= th["p3.needed_max_hand"]:
        mode = "push"
    elif facts.tenpai:
        mode = "formal"
    else:
        mode = "betaori"

    def allowed(f: TileFacts) -> bool:
        if mode == "push":
            return True
        if mode == "formal":
            return f.shanten <= facts.current_shanten
        if mode == "mawashi":
            return f.shanten <= facts.current_shanten and f.danger <= th["state.mawashi_max_danger"]
        return f.danger <= 8.0

    def score(f: TileFacts) -> float:
        if mode == "push":
            return f.pot_points * 1.5 + _eff_score(f) * 0.4
        if mode == "formal":
            return f.ukeire * 2.0 + _safe_score(f) * 0.6
        return _safe_score(f)

    def reason(f: TileFacts, verdict: str) -> str:
        need = f"; нужно {needed} очк." if needed else ""
        p4 = f"; P(4-е) {last_fourth:.0%}" if last_fourth is not None else ""
        return f"место {facts.rank}, режим {mode}{need}{p4}"

    return mode, _verdict_map(raw, score, allowed, mode, reason, soft_fn=lambda f: f.danger <= 12.0)


# ---------------------------------------------------------------------------
# P4. Nemata: policy before tile
# ---------------------------------------------------------------------------

def _school_p4(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "push"
    elif facts.tenpai:
        conditions = [True, any(f.form_good for f in raw), facts.min_points >= th["common.price_mid"]]
        mode = "push" if sum(conditions) >= 1 else "betaori"
    elif (
        facts.current_shanten == 1
        and max(f.ukeire for f in raw) >= th["p4.wide_ukeire"]
        and facts.pot_points >= th["p4.high_value"]
        and facts.turn <= th["common.turn_mid_end"]
    ):
        mode = "push"
    else:
        mode = "betaori"

    def allowed(f: TileFacts) -> bool:
        return True if mode == "push" else f.danger <= 8.0

    def score(f: TileFacts) -> float:
        ease = f.ukeire * 2.0 + f.form_score * 4.0 + f.pot_han * 3.0 - f.shanten * 30.0
        return ease if mode == "push" else _safe_score(f)

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"политика: {'атака до максимума' if mode == 'push' else 'фолд до максимума'}; легкость {f.ukeire}",
        soft_fn=lambda f: f.danger <= 11.0,
    )


# ---------------------------------------------------------------------------
# P5. Shanten ladder
# ---------------------------------------------------------------------------

def _school_p5(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "push"
    elif facts.current_shanten == 0:
        mode = "push"
    elif facts.current_shanten == 1:
        mode = "mawashi"
    else:
        mode = "betaori"

    def allowed(f: TileFacts) -> bool:
        if mode == "push":
            return True
        if mode == "mawashi":
            return f.danger <= th["p5.max_danger_1shanten"]
        return f.danger <= 8.0

    def score(f: TileFacts) -> float:
        if mode == "betaori":
            return _safe_score(f)
        return _eff_score(f) - f.danger * 1.5

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"лестница: шантен {facts.current_shanten}; риск сброса {f.danger:.1f}%",
        soft_fn=lambda f: f.danger <= 13.0,
    )


# ---------------------------------------------------------------------------
# zeRo: standard decision + 18-suji checklist
# ---------------------------------------------------------------------------

def _school_zero(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "free"
    else:
        good_form = any(f.form_good for f in raw)
        required = th["zero.value_good_wait"] if good_form else th["zero.value_bad_wait"]
        risky_suji = facts.dangerous_suji >= th["zero.dangerous_suji"]
        if facts.tenpai and (facts.min_points >= required or risky_suji):
            mode = "push"
        elif facts.current_shanten == 1 and risky_suji and facts.pot_points >= th["common.price_mid"]:
            mode = "push"
        else:
            mode = "betaori"

    def allowed(f: TileFacts) -> bool:
        return True if mode in {"free", "push"} else f.danger <= 7.5

    def score(f: TileFacts) -> float:
        return _eff_score(f) if mode in {"free", "push"} else _safe_score(f)

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"zeRo: опасных судзи {facts.dangerous_suji}/18; стандарт {mode}",
        soft_fn=lambda f: f.danger <= 10.5,
    )


# ---------------------------------------------------------------------------
# ASAPIN: number of attackers + formal tenpai timing
# ---------------------------------------------------------------------------

def _school_asapin(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    attackers = len(facts.threats.likely_tenpai)
    formal_turn = min(th["common.formal_turn_max"], th["asapin.formal_turn"] + th["asapin.dora_turn"] * facts.dora_count)
    risk_cap = th["common.risk_cap"] * 100.0
    if attackers >= 3:
        mode = "betaori"
    elif attackers == 2:
        mode = "betaori" if not (facts.tenpai and facts.min_points >= th["common.price_mid"]) else "push"
    elif attackers == 1:
        if facts.tenpai:
            mode = "push" if min(f.danger for f in raw) <= risk_cap else ("mawashi" if facts.safe_reserve else "push")
        elif facts.turn >= formal_turn:
            mode = "formal"
        else:
            mode = "push"
    else:
        mode = "free"

    def allowed(f: TileFacts) -> bool:
        if mode in {"free", "push"}:
            return f.danger <= risk_cap or facts.threats.level == 0
        if mode == "formal":
            return f.shanten <= facts.current_shanten
        if mode == "mawashi":
            return f.danger <= th["state.mawashi_max_danger"] and f.shanten <= facts.current_shanten
        return f.danger <= 7.5

    def score(f: TileFacts) -> float:
        if mode in {"free", "push"}:
            return _eff_score(f)
        if mode == "formal":
            return f.ukeire * 2.0 + _safe_score(f) * 0.5
        if mode == "mawashi":
            return f.ukeire * 2.0 + _safe_score(f) * 0.6
        return _safe_score(f)

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"ASAPIN: атакующих {attackers}, формальный темпай с {formal_turn:.0f}-го хода",
        soft_fn=lambda f: f.danger <= 12.0,
    )


# ---------------------------------------------------------------------------
# Kawamura: task type
# ---------------------------------------------------------------------------

def _school_kawamura(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    speed = (
        facts.dora_count >= th["kawamura.speed_dora"]
        or facts.kyotaku >= th["kawamura.sticks_trigger"]
        or (facts.is_last_round and facts.gap_above is not None and facts.gap_above <= th["kawamura.oorasu_gap"])
    )
    control = (
        facts.rank == 1
        and (facts.is_last_round or facts.turn >= th["common.turn_mid_end"])
        and (facts.gap_below or 0) >= th["p3.small_gap"]
    )
    if speed and not control:
        mode = "push"
    elif control:
        mode = "betaori"
    elif facts.threats.level == 0:
        mode = "free"
    else:
        mode = "mawashi"

    def allowed(f: TileFacts) -> bool:
        if mode in {"push", "free"}:
            return True
        if mode == "mawashi":
            return f.danger <= 8.0
        return f.danger <= 7.0

    def score(f: TileFacts) -> float:
        if mode == "push":
            base = _eff_score(f)
            if facts.scores[facts.actor] >= th["kawamura.enough_points"] and f.dora and f.shanten >= facts.current_shanten:
                base += 80.0
            return base
        if mode == "mawashi":
            return _eff_score(f) * 0.5 + _safe_score(f) * 0.5
        return _safe_score(f)

    task = "скорость" if mode == "push" and speed else "контроль" if mode == "betaori" else "ситуация"
    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"Кавамура: задача «{task}»",
        soft_fn=lambda f: f.danger <= 11.0,
    )


# ---------------------------------------------------------------------------
# Fukuchi: 4 parameters and the duel EV model
# ---------------------------------------------------------------------------

def _school_fukuchi(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "free"
    else:
        good_form = any(f.form_good for f in raw)
        dealer_threat = facts.opponent_value >= th["common.riichi_value_dealer"]
        if good_form:
            threshold = th["fukuchi.half_dealer"] if dealer_threat else th["fukuchi.full_nodealer"] / 2.0
        else:
            threshold = th["common.riichi_value_dealer"] if dealer_threat else th["fukuchi.full_nodealer"]
        if facts.rank == 4:
            threshold *= th["fukuchi.last_place_discount"]
        elif facts.rank == 1 and facts.is_last_round:
            threshold *= th["fukuchi.lead_premium"]
        if facts.tenpai and facts.min_points >= threshold:
            mode = "push"
        elif facts.current_shanten == 1 and facts.min_points >= threshold * 1.5 and max(f.ukeire for f in raw) >= 16:
            mode = "push"
        else:
            mode = "betaori"

    def allowed(f: TileFacts) -> bool:
        return True if mode in {"free", "push"} else f.danger <= 8.0

    def score(f: TileFacts) -> float:
        return _eff_score(f) + f.min_points * 0.05 if mode in {"free", "push"} else _safe_score(f)

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"Фукути: цена {f.min_points} против средней руки {facts.opponent_value}",
        soft_fn=lambda f: f.danger <= 12.0,
    )


# ---------------------------------------------------------------------------
# akochan: EV-MDP approximation with an explicit speed flag
# ---------------------------------------------------------------------------

def _school_akochan(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    evs, fold_ev, best_ev = _ev_context(raw, facts, th)
    diff = best_ev - fold_ev
    mode = "push" if diff >= th["common.ev_band"] else "betaori"

    def allowed(f: TileFacts) -> bool:
        return True if mode == "push" else f.danger <= 8.0

    def score(f: TileFacts) -> float:
        return evs[f.option_id] + f.ukeire * th["akochan.speed_modify"]

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"akochan: EV {evs[f.option_id]:+.0f}, флаг {'push' if mode == 'push' else 'betaori'} (фолд {fold_ev:+.0f})",
        soft_fn=lambda f: f.danger <= 12.0,
    )


# ---------------------------------------------------------------------------
# Chinese cycle: phase defence and open-hand tenpai reading
# ---------------------------------------------------------------------------

def _school_chinese(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    hopeless = (
        (facts.current_shanten >= 3 and facts.turn >= th["common.turn_early_end"])
        or (facts.current_shanten >= 2 and facts.turn >= th["common.turn_mid_end"])
    )
    if facts.threats.level == 0 and not hopeless:
        mode = "push"
    elif hopeless:
        mode = "betaori"
    elif facts.current_shanten <= int(th["chinese.max_shanten_attack"]) and any(f.form_good for f in raw):
        mode = "push"
    elif facts.current_shanten >= int(th["chinese.safe_only_shanten"]):
        mode = "betaori"
    else:
        mode = "mawashi"

    def allowed(f: TileFacts) -> bool:
        if mode == "push":
            return True
        if mode == "mawashi":
            return f.danger <= th["state.mawashi_max_danger"] and f.shanten <= facts.current_shanten
        return f.danger <= 8.0

    def score(f: TileFacts) -> float:
        if mode == "push":
            return _eff_score(f)
        if mode == "mawashi":
            return f.ukeire * 2.0 + _safe_score(f) * 0.6
        return _safe_score(f)

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"кит. цикл: шантен {facts.current_shanten}, форма {'хор.' if any(x.form_good for x in raw) else 'слаб.'}, урон {f.danger:.1f}%",
        soft_fn=lambda f: f.danger <= 12.0,
    )


# ---------------------------------------------------------------------------
# Atodzuke: keep the option alive
# ---------------------------------------------------------------------------

def _school_atodzuke(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    mode = "free"

    def score(f: TileFacts) -> float:
        value = _eff_score(f)
        if f.same_original >= 2:
            value += th["atodzuke.pair_weight"] * 10.0
        if f.dora:
            value -= 30.0
        return value

    return mode, _verdict_map(
        raw, score, lambda f: True, mode,
        lambda f, v: f"атодзуке: сохраняем пары/якухай; шантен {f.shanten}, укэирэ {f.ukeire}",
        soft_fn=lambda f: f.dora,
    )


def _suji_wait_rank(f: TileFacts) -> str:
    if f.tile is None:
        return "—"
    index = tile_type(f.tile)
    if index >= 27:
        return "достоинство"
    rank = index % 9 + 1
    if rank in (1, 9):
        return "1/9"
    if rank in (2, 5, 8):
        return "2/5/8"
    if rank in (4, 6):
        return "4/6"
    return "3/7"


# ---------------------------------------------------------------------------
# J1. Пространственный стиль (Андо) — experimental
# ---------------------------------------------------------------------------

def _school_j1_akukan(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    dead = facts.current_shanten >= 2 and facts.min_points < th["common.price_mid"]
    if facts.threats.level and dead:
        mode = "betaori"
        return mode, _verdict_map(
            raw, _safe_score, lambda f: f.danger <= 8.0, mode,
            lambda f, v: f"Пространственный стиль: рука вне плана — меняем порядок заходов; риск {f.danger:.1f}%",
            soft_fn=lambda f: f.danger <= 12.0,
        )
    mode = "push" if facts.threats.level else "free"
    return mode, _verdict_map(
        raw, _eff_score, lambda f: True, mode,
        lambda f, v: f"Пространственный стиль: контроль порядка заходов; шантен {f.shanten}, укэирэ {f.ukeire}",
    )


# ---------------------------------------------------------------------------
# J2. Школа «Демон-воробей» (Сакураи) — experimental
# ---------------------------------------------------------------------------

def _school_j2_janki(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.pairs >= 4:
        mode = "push"
        return mode, _verdict_map(
            raw, lambda f: _value_score(f) + facts.pairs * 4.0, lambda f: True, mode,
            lambda f, v: f"Демон-воробей: поле пар ({facts.pairs} пар); целимся в форму поля",
        )
    if facts.threats.level and facts.rank == 1 and facts.is_last_round:
        mode = "betaori"
        return mode, _verdict_map(
            raw, _safe_score, lambda f: f.danger <= 8.0, mode,
            lambda f, v: f"Демон-воробей: тихая раздача/лидер — держим поле; риск {f.danger:.1f}%",
            soft_fn=lambda f: f.danger <= 11.0,
        )
    mode = "free"
    return mode, _verdict_map(
        raw, _eff_score, lambda f: True, mode,
        lambda f, v: f"Демон-воробей: бурная/тихая раздача по доре и рекам; шантен {f.shanten}",
    )


# ---------------------------------------------------------------------------
# J3. Система Цутиды — experimental
# ---------------------------------------------------------------------------

def _school_j3_tsuchida(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    pair_bonus = th["j3.pair_weight"] * 10.0
    best_ukeire = max(f.ukeire for f in raw)

    def score(f: TileFacts) -> float:
        base = _eff_score(f)
        if f.same_original >= 2:
            base += pair_bonus
        rank = _suji_wait_rank(f)
        if rank == "1/9":
            base += 8.0
        elif rank == "2/5/8":
            base += 4.0
        elif rank == "4/6":
            base -= 2.0
        else:
            base -= 6.0
        if best_ukeire - f.ukeire <= 1:
            base += f.pot_points * 0.03
        return base

    mode = "free"
    return mode, _verdict_map(
        raw, score, lambda f: True, mode,
        lambda f, v: f"Цутида: пар {facts.pairs}, ранг ожидания {_suji_wait_rank(f)}",
    )


# ---------------------------------------------------------------------------
# J4. Теоремы чтения звонков (Ямамото) — experimental
# ---------------------------------------------------------------------------

def _school_j4_nakiyomi(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "free"
        return mode, _verdict_map(
            raw, _eff_score, lambda f: True, mode,
            lambda f, v: f"Чтение звонков: нет угроз; шантен {f.shanten}",
        )
    open_read = bool(facts.threats.open_hands)
    bonus = th["j4.suji_bonus"]

    def score(f: TileFacts) -> float:
        base = _safe_score(f)
        text = " ".join(f.notes)
        if "гэнбуцу" in text:
            base += bonus * 1.5
        if "судзи" in text:
            base += bonus
        if "сотагава" in text:
            base += bonus * 0.5
        return base

    def allowed(f: TileFacts) -> bool:
        return f.danger <= (9.0 if open_read else 8.0) or f.safety_rank == "100%"

    mode = "betaori"
    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"Чтение звонков: {'открытые' if open_read else 'риичи'}; ранг {f.safety_rank}, риск {f.danger:.1f}%",
        soft_fn=lambda f: f.danger <= 12.0,
    )


# ---------------------------------------------------------------------------
# J5. Железный звонок (Хориути) — experimental
# ---------------------------------------------------------------------------

def _school_j5_tetsunaki(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    value_ready = facts.dora_count >= 2 or facts.yakuhai_triplets > 0 or facts.red_count > 0
    if value_ready:
        mode = "push"
        return mode, _verdict_map(
            raw, lambda f: _value_score(f) + f.ukeire * 2.0, lambda f: True, mode,
            lambda f, v: f"Железный звонок: цена {f.pot_points}, дор {facts.dora_count}; слом формы допустим",
        )
    if facts.threats.level:
        mode = "betaori"
        return mode, _verdict_map(
            raw, _safe_score, lambda f: f.danger <= 8.0, mode,
            lambda f, v: f"Железный звонок: нет яку/цены — фолд; риск {f.danger:.1f}%",
            soft_fn=lambda f: f.danger <= 12.0,
        )
    mode = "free"
    return mode, _verdict_map(
        raw, _eff_score, lambda f: True, mode,
        lambda f, v: f"Железный звонок: собираем форму; шантен {f.shanten}",
    )


# ---------------------------------------------------------------------------
# J6. Ои Такахару / RMU: ранний фолд — experimental
# ---------------------------------------------------------------------------

def _school_j6_oi(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.is_last_round and facts.rank == 4:
        mode = "push"
        return mode, _verdict_map(
            raw, lambda f: f.pot_points * 1.5 + _eff_score(f) * 0.4, lambda f: True, mode,
            lambda f, v: "Ои: 4-е место в орасу — максимум цены",
        )
    fold_reason = ""
    if facts.is_last_round and facts.rank == 1:
        fold_reason = "орасу, топ: ранний фолд"
    elif facts.turn <= 1 and facts.dora_count == 0 and facts.red_count == 0 and facts.current_shanten >= th["j6.fold_shanten"]:
        fold_reason = "первый ход, нет красных/дор"
    elif facts.threats.level and facts.current_shanten >= 2:
        fold_reason = "рука далеко, угроза"
    if fold_reason:
        mode = "betaori"
        return mode, _verdict_map(
            raw, _safe_score, lambda f: f.danger <= 8.0, mode,
            lambda f, v: f"Ранний фолд: {fold_reason}; риск {f.danger:.1f}%",
            soft_fn=lambda f: f.danger <= 11.0,
        )
    mode = "free" if not facts.threats.level else "push"
    return mode, _verdict_map(
        raw, _eff_score, lambda f: True, mode,
        lambda f, v: f"Ои/RMU: шантен {f.shanten}, укэирэ {f.ukeire}",
    )


# ---------------------------------------------------------------------------
# J7. Хирасава Гэнки: учебник звонков — experimental
# ---------------------------------------------------------------------------

def _school_j7_hirasawa(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.tenpai and facts.min_han == 0:
        mode = "formal"
        return mode, _verdict_map(
            raw, lambda f: f.ukeire * 2.0 + _safe_score(f) * 0.5,
            lambda f: f.shanten <= facts.current_shanten, mode,
            lambda f, v: "Хирасава: кейтен без яку — держим темпай",
        )
    if facts.pot_points >= th["j7.mangan_points"] or facts.dora_count >= 2:
        mode = "push"
        return mode, _verdict_map(
            raw, lambda f: _eff_score(f) + f.pot_points * 0.03, lambda f: True, mode,
            lambda f, v: "Хирасава: манган/2 доры — бежим изо всех сил",
        )
    if facts.threats.level:
        mode = "mawashi" if facts.tenpai else "betaori"
        return mode, _verdict_map(
            raw, lambda f: _eff_score(f) * 0.4 + _safe_score(f) * 0.6,
            lambda f: f.danger <= (10.0 if facts.tenpai else 8.0), mode,
            lambda f, v: f"Хирасава: 6 блоков/осторожно; риск {f.danger:.1f}%",
            soft_fn=lambda f: f.danger <= 12.0,
        )
    mode = "free"
    return mode, _verdict_map(
        raw, _eff_score, lambda f: True, mode,
        lambda f, v: f"Хирасава: собираем форму; шантен {f.shanten}",
    )


# ---------------------------------------------------------------------------
# AM1. Reach Mahjong — experimental
# ---------------------------------------------------------------------------

def _school_am1_reach(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    bonus = th["am1.form_bonus"]

    def score(f: TileFacts) -> float:
        base = _eff_score(f)
        if f.form_good:
            base += bonus
        if f.same_original >= 2:
            base += 8.0
        if f.shanten == 0 and f.ukeire_kinds >= 2:
            base += 10.0
        return base

    mode = "free"
    return mode, _verdict_map(
        raw, score, lambda f: True, mode,
        lambda f, v: f"Reach: A/B + таацу {f.wait_label}",
    )


# ---------------------------------------------------------------------------
# AM2. LPY / Riichi Nomi NYC — experimental
# ---------------------------------------------------------------------------

def _school_am2_lpy(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    if facts.threats.level == 0:
        mode = "free"
        return mode, _verdict_map(
            raw, _eff_score, lambda f: True, mode,
            lambda f, v: f"LPY: нет угроз; шантен {f.shanten}",
        )
    turn = facts.turn
    if facts.tenpai and turn <= th["am2.sakigiri_end"]:
        mode = "push"
        gate = th["am2.deal_in_gate"]
        score_fn = lambda f: _eff_score(f) + f.pot_points * 0.02
        allowed = lambda f: f.danger <= gate
    elif turn >= th["am2.keten_turn"] and not facts.tenpai:
        mode = "formal"
        gate = 8.0
        score_fn = lambda f: f.ukeire * 2.0 + _safe_score(f) * 0.5
        allowed = lambda f: f.shanten <= facts.current_shanten
    elif th["am2.sakigiri_start"] <= turn <= th["am2.sakigiri_end"]:
        mode = "mawashi"
        gate = th["am2.deal_in_gate"]
        score_fn = lambda f: _eff_score(f) * 0.5 + _safe_score(f) * 0.5
        allowed = lambda f: f.danger <= gate and f.shanten <= facts.current_shanten
    else:
        mode = "betaori"
        gate = th["am2.betaori_gate"]
        score_fn = lambda f: _safe_score(f)
        allowed = lambda f: f.danger <= gate or f.safety_rank == "100%"
    middle = facts.kyotaku * 1000 + facts.honba * 300

    def score(f: TileFacts) -> float:
        base = score_fn(f)
        text = " ".join(f.notes)
        if "сотагава" in text:
            base += 15.0
        if mode == "push" and f.kind == "riichi" and middle >= th["am2.dama_middle"] and f.min_han <= 1:
            base -= 80.0
        return base

    return mode, _verdict_map(
        raw, score, allowed, mode,
        lambda f, v: f"LPY: ход {turn}, риск {f.danger:.1f}%, режим {mode}",
        soft_fn=lambda f: f.danger <= gate + 4.0,
    )


# ---------------------------------------------------------------------------
# R4. Тесудзи / Лига: уке-ирэ + сохранение яку — experimental
# ---------------------------------------------------------------------------

def _school_r4_tesuji(raw: list[TileFacts], facts: HandFacts, th: dict[str, float]) -> tuple[str, dict[str, SchoolVerdict]]:
    best_ukeire = max(f.ukeire for f in raw)
    band = th["r4.ukeire_band"]

    def score(f: TileFacts) -> float:
        base = _eff_score(f)
        if best_ukeire - f.ukeire <= band:
            base += f.pot_points * 0.05
            if f.form_good:
                base += 20.0
        return base

    mode = "free"
    return mode, _verdict_map(
        raw, score, lambda f: True, mode,
        lambda f, v: f"Тесудзи: уке-ирэ {f.ukeire}; сохраняем яку/ожидание",
    )


SCHOOL_FUNCS: list[tuple[str, Callable[[list[TileFacts], HandFacts, dict[str, float]], tuple[str, dict[str, SchoolVerdict]]]]] = [
    ("s1_pairy", _school_s1),
    ("s2_first_strike", _school_s2),
    ("v1_yaku", _school_v1),
    ("v2_rb1", _school_v2),
    ("v3_invest", _school_v3),
    ("d1_betaori", _school_d1),
    ("d2_reads", _school_d2),
    ("d3_three_modes", _school_d3),

    ("p3_place", _school_p3),
    ("p4_nemata", _school_p4),
    ("p5_ladder", _school_p5),
    ("zero", _school_zero),
    ("asapin", _school_asapin),
    ("kawamura", _school_kawamura),
    ("fukuchi", _school_fukuchi),
    ("akochan", _school_akochan),
    ("chinese", _school_chinese),
    ("atodzuke", _school_atodzuke),
    ("j1_akukan", _school_j1_akukan),
    ("j2_janki", _school_j2_janki),
    ("j3_tsuchida", _school_j3_tsuchida),
    ("j4_nakiyomi", _school_j4_nakiyomi),
    ("j5_tetsunaki", _school_j5_tetsunaki),
    ("j6_oi", _school_j6_oi),
    ("j7_hirasawa", _school_j7_hirasawa),
    ("am1_reach", _school_am1_reach),
    ("am2_lpy", _school_am2_lpy),
    ("r4_tesuji", _school_r4_tesuji),
]

_STATE_PRIORITY = ["betaori", "formal", "mawashi", "push", "free", "sasikomi"]


# ---------------------------------------------------------------------------
# Facts per discard option
# ---------------------------------------------------------------------------

def _tile_facts(engine: RuleEngine, actor: int, option: ActionSpec, facts: HandFacts,
                thresholds: dict[str, float]) -> TileFacts | None:
    hand = engine._hands[actor]
    tile = next((candidate for candidate in hand.tiles if tile_key(candidate) == option.tile), None)
    if tile is None:
        return None
    remaining = [candidate for candidate in hand.tiles if candidate is not tile]
    counts = counts_34(remaining)
    special = not hand.melds
    shanten = _shanten_cached(counts, special)
    ukeire, kinds, _ = _ukeire(counts, shanten, facts.visible, special)
    min_han, min_points, pot_han, pot_points, form_potential, value_notes = _value_profile(
        engine, actor, remaining, counts, shanten, option.kind, thresholds
    )
    shape = _hand_shape(engine, actor, remaining, counts)
    if shanten == 0:
        wait_winrate = ht.wait_winrate_proxy(kinds, ukeire)
        form_good = wait_winrate >= ht.GOOD_WAIT_WINRATE or (
            kinds >= int(thresholds["common.good_wait_min_kinds"])
            and ukeire >= int(thresholds["common.good_wait_min_copies"])
        )
        wait_label = f"{kinds} вид. / {ukeire} жив. · {wait_winrate:.0%}"
        form_score = max(wait_winrate * 10.0, kinds * 2.0 + ukeire * 0.5)
    else:
        wait_winrate = 0.0
        form_good = False
        wait_label = f"до темпая {shanten} · тацу {shape['taatsu']}"
        form_score = shape["taatsu"] + shape["kanchan"] * 0.5
    safety_rank, danger, safety_notes, safety_score = _safety_profile(
        engine, actor, tile, facts.visible, facts.threats, thresholds
    )
    safety_level = ht.safety_level_from_danger(danger) if facts.threats.level else 0
    dora_types = _dora_types(engine)
    index = tile_type(tile)
    notes = list(dict.fromkeys(value_notes + [wait_label] + safety_notes))
    if shanten == 0:
        notes.append("тэнай")
    return TileFacts(
        option_id=option.id,
        kind=option.kind,
        key=option.tile or tile_key(tile),
        tile=tile,
        shanten=shanten,
        ukeire=ukeire,
        ukeire_kinds=kinds,
        wait_label=wait_label,
        form_good=form_good,
        form_score=form_score + form_potential * 0.1,
        min_han=min_han,
        min_points=min_points,
        pot_han=pot_han,
        pot_points=pot_points,
        safety_score=safety_score,
        safety_rank=safety_rank,
        danger=danger,
        same_original=counts_34(hand.tiles)[index],
        notes=notes,
        dora=index in dora_types,
        red=tile.is_red_dora,
        wait_winrate=wait_winrate,
        safety_level=safety_level,
    )


def _kan_facts(engine: RuleEngine, actor: int, option: ActionSpec, facts: HandFacts,
               thresholds: dict[str, float]) -> TileFacts | None:
    """Evaluate a kan as a path: declare, draw rinshan, discard the best tile.

    The kan itself never discards, so ``tile`` stays ``None`` (tile-based
    school rules such as the flush target stay neutral). Shanten, ukeire,
    value and safety describe the best forced discard after the rinshan draw;
    the value profile sees the new kan dora indicator.
    """
    child = clone_engine(engine)
    try:
        apply_action(child, option)
    except Exception:
        return None
    hand = child._hands[actor]
    if not hand.tiles:
        return None
    rinshan_win = bool(getattr(getattr(child, "_lab_last_result", None), "rinshan_win", None))
    if not rinshan_win and child._phase.value != "playing":
        return None
    special = not hand.melds
    visible = _visible_counts(child, actor)
    best: tuple[int, int, int, list, object] | None = None
    if not rinshan_win:
        for tile in unique_tiles(hand.tiles):
            remaining = [candidate for candidate in hand.tiles if candidate is not tile]
            counts = counts_34(remaining)
            try:
                shanten = _shanten_cached(counts, special)
                ukeire, kinds, _ = _ukeire(counts, shanten, visible, special)
            except Exception:
                continue
            candidate = (shanten, -ukeire, -kinds, remaining, tile)
            if best is None or candidate[:3] < best[:3]:
                best = candidate
        if best is None:
            return None
        shanten, neg_ukeire, neg_kinds, remaining, discard_tile = best
        ukeire, kinds = -neg_ukeire, -neg_kinds
    else:
        shanten, ukeire, kinds = -1, 0, 0
        remaining = list(hand.tiles)
        discard_tile = hand.last_drawn_tile or hand.tiles[-1]
    tiles_all = list(remaining)
    for meld in hand.melds:
        tiles_all.extend(meld.tiles)
    counts_all = counts_34(tiles_all)
    min_han, min_points, pot_han, pot_points, form_potential, value_notes = _value_profile(
        child, actor, tiles_all, counts_all, max(0, shanten), option.kind, thresholds,
        tiles_include_melds=True,
    )
    shape = _hand_shape(child, actor, tiles_all, counts_all)
    if shanten == 0:
        wait_winrate = ht.wait_winrate_proxy(kinds, ukeire)
        form_good = wait_winrate >= ht.GOOD_WAIT_WINRATE or (
            kinds >= int(thresholds["common.good_wait_min_kinds"])
            and ukeire >= int(thresholds["common.good_wait_min_copies"])
        )
        wait_label = f"после кана: {kinds} вид. / {ukeire} жив. · {wait_winrate:.0%}"
        form_score = max(wait_winrate * 10.0, kinds * 2.0 + ukeire * 0.5)
    elif shanten > 0:
        wait_winrate = 0.0
        form_good = False
        wait_label = f"после кана: до темпая {shanten} · тацу {shape['taatsu']}"
        form_score = shape["taatsu"] + shape["kanchan"] * 0.5
    else:
        wait_winrate = 1.0
        form_good = True
        wait_label = "риншан-цумо"
        form_score = 100.0
    safety_rank, danger, safety_notes, safety_score = _safety_profile(
        child, actor, discard_tile, visible, facts.threats, thresholds
    )
    safety_level = ht.safety_level_from_danger(danger) if facts.threats.level else 0
    lead = (
        "риншан-цумо после кана"
        if rinshan_win
        else f"кан {option.tile}: после риншана лучший сброс {tile_key(discard_tile)}"
    )
    notes = list(dict.fromkeys([lead] + value_notes + [wait_label] + safety_notes))
    if shanten == 0:
        notes.append("тэнай")
    index = tile_type(discard_tile)
    return TileFacts(
        option_id=option.id,
        kind=option.kind,
        key=option.tile or tile_key(discard_tile),
        tile=None,
        shanten=shanten,
        ukeire=ukeire,
        ukeire_kinds=kinds,
        wait_label=wait_label,
        form_good=form_good,
        form_score=form_score + form_potential * 0.1,
        min_han=min_han,
        min_points=min_points,
        pot_han=pot_han,
        pot_points=pot_points,
        safety_score=safety_score,
        safety_rank=safety_rank,
        danger=danger,
        same_original=counts_all[index],
        notes=notes,
        wait_winrate=wait_winrate,
        safety_level=safety_level,
        dora=index in _dora_types(child),
        red=bool(getattr(discard_tile, "is_red_dora", False)),
    )


# ---------------------------------------------------------------------------
# States: admissibility of a discard under each tactical mode
# ---------------------------------------------------------------------------

def _top_ids(raw: list[TileFacts], candidates: list[TileFacts], key: Callable[[TileFacts], Any]) -> set[str]:
    if not candidates:
        return set()
    best_key = min(key(f) for f in candidates)
    return {f.option_id for f in candidates if key(f) == best_key}


def _state_analysis(raw: list[TileFacts], facts: HandFacts, thresholds: dict[str, float],
                    modes: dict[str, str]) -> dict[str, Any]:
    votes: dict[str, int] = {}
    for mode in modes.values():
        votes[mode] = votes.get(mode, 0) + 1
    for state in STATE_DEFS:
        votes.setdefault(state["id"], 0)

    sasikomi_active = False
    if facts.is_last_round and facts.threats.level and facts.rank != 4:
        after = list(facts.scores)
        after[facts.actor] -= facts.opponent_value
        after_rank = ranks(after)[facts.actor]
        sasikomi_active = after_rank == facts.rank and facts.opponent_value <= thresholds["state.sasikomi_max_cost"]
    formal_active = votes.get("formal", 0) > 0 or facts.turn >= thresholds["state.formal_turn"]

    current = max(votes, key=lambda sid: (votes[sid], -_STATE_PRIORITY.index(sid)))
    if votes[current] == 0:
        current = "free"
    active = [sid for sid in _STATE_PRIORITY if votes.get(sid, 0) > 0]
    if sasikomi_active:
        active.append("sasikomi")
    if formal_active and "formal" not in active:
        active.append("formal")
    active = [sid for sid in _STATE_PRIORITY if sid in active]

    entries: dict[str, dict[str, Any]] = {}
    kan_kinds = {"ankan", "kan"}
    discards_only = [f for f in raw if f.kind not in kan_kinds]
    for state in STATE_DEFS:
        sid = state["id"]
        allowed: list[TileFacts] = []
        best: set[str] = set()
        reason = state["description"]
        if sid in {"free", "push"}:
            allowed = list(raw)
            best = _top_ids(raw, raw, _eff_key)
            if sid == "push":
                best = _top_ids(raw, raw, lambda f: (-(f.pot_points + f.ukeire * 20), f.shanten))
        elif sid == "mawashi":
            allowed = [f for f in discards_only if f.danger <= thresholds["state.mawashi_max_danger"] and f.shanten <= facts.current_shanten]
            if not allowed:
                safest = sorted(discards_only, key=lambda f: f.danger)[:2]
                allowed = safest
            best = _top_ids(raw, allowed, lambda f: (-f.ukeire, f.shanten, f.danger))
            reason = "судзи и безопаснее, не ломая текущий шантен"
        elif sid == "betaori":
            allowed = [f for f in discards_only if f.danger <= 8.0]
            if not allowed:
                allowed = sorted(discards_only, key=lambda f: f.danger)[:2]
            best = _top_ids(raw, allowed, lambda f: (f.danger, -f.safety_score))
            reason = "только безопасные сбросы; цена наброса вторична"
        elif sid == "formal":
            if facts.tenpai:
                allowed = [f for f in discards_only if f.shanten == 0]
            else:
                allowed = [f for f in discards_only if f.shanten <= facts.current_shanten]
            if not allowed:
                allowed = sorted(discards_only, key=lambda f: (f.shanten, f.danger))[:2]
            best = _top_ids(raw, allowed, lambda f: (f.danger, f.shanten))
            reason = "держать темпай; выбираем самый безопасный из сохраняющих шантен"
        elif sid == "sasikomi":
            if sasikomi_active:
                allowed = [f for f in discards_only if f.danger >= 8.0]
                best = _top_ids(raw, allowed, lambda f: (-f.danger, f.min_points))
            reason = "намеренный наброс не меняет место"
        entries[sid] = {
            "allowed": {f.option_id for f in allowed},
            "best": best,
            "active": sid in active,
            "reason": reason,
        }
    return {
        "votes": votes,
        "current": current,
        "active": active,
        "states": entries,
    }


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def _neutral_analysis() -> dict[str, Any]:
    return {
        "actor": None,
        "facts": None,
        "school_modes": {},
        "state_votes": {},
        "current_state": None,
        "active_states": [],
        "thresholds": DEFAULT_THRESHOLDS,
    }


def _tsumo_payload(engine: RuleEngine, option: ActionSpec, facts: HandFacts,
                   active_states: list[str]) -> dict[str, Any] | None:
    actor = option.actor
    if actor is None:
        return None
    hand = engine._hands[actor]
    tile = hand.last_drawn_tile
    try:
        win = engine.check_win(actor, tile) if tile is not None else None
    except Exception:
        win = None
    if win is None:
        return None
    points = clean_win_points(win)["hand_points"]
    reason = f"цумо: {points} очк."
    school_payload = {
        item["id"]: {
            "verdict": "best",
            "score": 1_000_000.0,
            "mode": "push",
            "reason": reason,
        }
        for item in SCHOOL_DEFS
    }
    state_ids = list(active_states)
    return {
        "actor": actor,
        "criteria": {
            "kind": "tsumo",
            "action": option.label,
            "shanten": -1,
            "ukeire": 0,
            "ukeire_kinds": 0,
            "wait": "цумо",
            "form_good": True,
            "min_han": win.han,
            "min_points": points,
            "pot_han": win.han,
            "pot_points": points,
            "safety_rank": "—",
            "danger": 0.0,
            "safe_reserve": facts.safe_reserve,
            "threat": facts.threats.label,
            "place": _place_label(facts),
            "turn": facts.turn,
            "wall_left": facts.wall_left,
        },
        "schools": school_payload,
        "best_schools": [item["id"] for item in SCHOOL_DEFS],
        "state_best": state_ids,
        "state_allowed": state_ids,
        "notes": [reason],
        "reference": {
            "model": "immediate-win",
            "ev": points,
            "best_ev": points,
            "regret": 0.0,
            "rank": 1,
            "options": 1,
            "best_option": option.id,
            "vote_share": 1.0,
        },
    }


def evaluate_options(engine: RuleEngine, options: list[ActionSpec],
                     thresholds: dict[str, Any] | None = None, *,
                     mortal_review: MortalReview | None = None,
                     round_index: int | None = None,
                     event_index: int | None = None,
                     reference_source: str = "auto") -> dict[str, Any]:
    th = resolve_thresholds(thresholds)
    tsumo_options = [option for option in options if option.kind == "tsumo"]
    discard_options = [option for option in options if option.kind in {"discard", "riichi"}]
    kan_options = [option for option in options if option.kind in {"ankan", "kan"}]
    if not discard_options:
        if any(option.kind in {"pass", "ron", "pon", "chi", "kan"} for option in options):
            from .calls import evaluate_call_options

            return evaluate_call_options(
                engine, options, thresholds,
                mortal_review=mortal_review,
                round_index=round_index,
                event_index=event_index,
                reference_source=reference_source,
            )
        for option in tsumo_options:
            if option.actor is None:
                continue
            payload = _tsumo_payload(
                engine, option, _hand_facts(engine, option.actor, th), []
            )
            if payload is not None:
                option.payload["evaluation"] = payload
        return _neutral_analysis()

    actor = discard_options[0].actor
    if actor is None:
        return _neutral_analysis()
    mortal_round = round_index if round_index is not None else getattr(engine, "_lab_round_index", None)
    mortal_decision = None
    if mortal_review is not None and mortal_round is not None and event_index is not None:
        mortal_decision = mortal_review.decision(mortal_round, event_index, actor)
    facts = _hand_facts(engine, actor, th)
    raw: list[TileFacts] = []
    by_option: dict[str, TileFacts] = {}
    for option in discard_options:
        item = _tile_facts(engine, actor, option, facts, th)
        if item is None:
            continue
        raw.append(item)
        by_option[option.id] = item
    for option in kan_options:
        item = _kan_facts(engine, actor, option, facts, th)
        if item is None:
            continue
        raw.append(item)
        by_option[option.id] = item
    if not raw:
        return _neutral_analysis()

    modes: dict[str, str] = {}
    verdicts: dict[str, dict[str, SchoolVerdict]] = {}
    for school_id, func in SCHOOL_FUNCS:
        mode, result = func(raw, facts, th)
        modes[school_id] = mode
        verdicts[school_id] = result
    # A kan opens a new dora for the table; in defensive/formal modes it must
    # not outrank an actual safe discard. Only push/free may crown it.
    kan_ids = {item.option_id for item in raw if item.kind in {"ankan", "kan"}}
    defensive_modes = {"betaori", "mawashi", "formal"}
    for school_id, result in verdicts.items():
        if modes.get(school_id) not in defensive_modes:
            continue
        for option_id in kan_ids:
            verdict = result.get(option_id)
            if verdict is not None and verdict.verdict == "best":
                verdict.verdict = "allowed"
                verdict.reason += " · кан не сравнивается в защитном режиме"
    states = _state_analysis(raw, facts, th, modes)

    best_schools: dict[str, list[str]] = {item.option_id: [] for item in raw}
    for school_id, result in verdicts.items():
        for option_id, verdict in result.items():
            if verdict.verdict == "best":
                best_schools[option_id].append(school_id)

    # Reference decision-quality model: Mortal sidecar when the caller
    # explicitly supplies a reviewed decision, otherwise the akochan-style EV
    # proxy already used by the akochan school. A Mortal sidecar is only used
    # as the reference when it covers every evaluated option; otherwise the
    # proxy stays in place and the Mortal values remain available per option.
    proxy_scores = {item.option_id: _ev_value(item, facts, th) for item in raw}
    mortal_payloads: dict[str, dict[str, Any]] = {}
    if mortal_review is not None and mortal_decision is not None and mortal_round is not None:
        for item in raw:
            payload = mortal_review.reference_payload(
                mortal_round, int(event_index), actor, item.option_id
            )
            if payload is not None:
                mortal_payloads[item.option_id] = payload
    mortal_complete = bool(mortal_decision) and set(mortal_payloads) == set(by_option)
    use_mortal = (
        reference_source in {"auto", "mortal"}
        and mortal_decision is not None
        and mortal_complete
    )

    if use_mortal:
        reference_scores = {oid: float(payload["ev"]) for oid, payload in mortal_payloads.items()}
        best_reference = max(reference_scores.values())
        reference_order = sorted(reference_scores, key=lambda oid: (-reference_scores[oid], oid))
        reference_rank = {oid: index + 1 for index, oid in enumerate(reference_order)}
        reference_best = reference_order[0] if reference_order else None
        reference_source_label = "mortal-sidecar"
    else:
        reference_scores = proxy_scores
        best_reference = max(reference_scores.values())
        reference_order = sorted(reference_scores, key=lambda oid: (-reference_scores[oid], oid))
        reference_rank = {oid: index + 1 for index, oid in enumerate(reference_order)}
        reference_best = reference_order[0] if reference_order else None
        reference_source_label = "akochan-ev-proxy"

    evaluated_options = discard_options + kan_options
    for option in evaluated_options:
        item = by_option.get(option.id)
        if item is None:
            continue
        state_best = [sid for sid in states["active"] if option.id in states["states"][sid]["best"]]
        state_allowed = [sid for sid in states["active"] if option.id in states["states"][sid]["allowed"]]
        school_payload = {
            sid: {
                "verdict": verdicts[sid][option.id].verdict,
                "score": verdicts[sid][option.id].score,
                "mode": verdicts[sid][option.id].mode,
                "reason": verdicts[sid][option.id].reason,
            }
            for sid in verdicts
        }
        if use_mortal:
            reference = dict(mortal_payloads[option.id])
            reference["vote_share"] = round(
                len(best_schools[option.id]) / max(1, len(SCHOOL_DEFS)), 3
            )
        else:
            reference = {
                "model": "akochan-ev-proxy",
                "ev": round(reference_scores[option.id], 1),
                "best_ev": round(best_reference, 1),
                "regret": round(best_reference - reference_scores[option.id], 1),
                "rank": reference_rank[option.id],
                "options": len(raw),
                "best_option": reference_best,
                "vote_share": round(len(best_schools[option.id]) / max(1, len(SCHOOL_DEFS)), 3),
                "source": "akochan-ev-proxy",
                "exact_threshold": 0.5,
            }
            if reference_source == "mortal":
                reference["mortal_fallback"] = "sidecar missing or incomplete"
        option.payload["evaluation"] = {
            "actor": actor,
            "criteria": {
                "kind": item.kind,
                "shanten": item.shanten,
                "ukeire": item.ukeire,
                "ukeire_kinds": item.ukeire_kinds,
                "wait": item.wait_label,
                "wait_winrate": round(item.wait_winrate, 3),
                "form_good": item.form_good,
                "min_han": item.min_han,
                "min_points": item.min_points,
                "pot_han": item.pot_han,
                "pot_points": item.pot_points,
                "safety_rank": item.safety_rank,
                "safety_level": item.safety_level,
                "danger": round(item.danger, 1),
                "safe_reserve": facts.safe_reserve,
                "threat": facts.threats.label,
                "place": _place_label(facts),
                "turn": facts.turn,
                "wall_left": facts.wall_left,
            },
            "schools": school_payload,
            "best_schools": best_schools[option.id],
            "state_best": state_best,
            "state_allowed": state_allowed,
            "notes": item.notes,
            "shanten": item.shanten,
            "ukeire": item.ukeire,
            "value_han": item.min_han,
            "safety": round(item.safety_score, 1),
            "reference": reference,
        }
        if option.id in mortal_payloads:
            option.payload["evaluation"]["mortal"] = mortal_payloads[option.id]

    tsumo_attached = False
    for option in tsumo_options:
        if option.actor is None:
            continue
        tsumo_facts = facts if option.actor == actor else _hand_facts(engine, option.actor, th)
        payload = _tsumo_payload(engine, option, tsumo_facts, states["active"])
        if payload is not None:
            option.payload["evaluation"] = payload
            tsumo_attached = True

    if tsumo_attached:
        for option in evaluated_options:
            evaluation = option.payload.get("evaluation")
            if not evaluation:
                continue
            for verdict in evaluation.get("schools", {}).values():
                if verdict.get("verdict") == "best":
                    verdict["verdict"] = "allowed"
            evaluation["best_schools"] = []
            evaluation["state_best"] = []
            evaluation["notes"] = ["доступно цумо"] + list(evaluation.get("notes") or [])

    return {
        "actor": actor,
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
            "min_han": facts.min_han,
            "pot_han": facts.pot_han,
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
        "state_votes": {sid: states["votes"].get(sid, 0) for sid in states["votes"]},
        "current_state": states["current"],
        "active_states": states["active"],
        "thresholds": {key: th[key] for key in th},
    }


def _place_label(facts: HandFacts) -> str:
    base = f"{facts.rank}-й из 4"
    if facts.gap_above is not None:
        base += f", −{facts.gap_above} до выше"
    elif facts.gap_below is not None:
        base += f", +{facts.gap_below} до ниже"
    if facts.is_last_round:
        base += " · орасу"
    return base
