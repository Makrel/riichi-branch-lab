# 15. Amae-koromo: индекс, рейтинговые полосы и пилот 100 игр

> Проверено 2026-12-12 на трёх локальных архивах
> `260601.tar.zst`, `260602.tar.zst`, `260603.tar.zst` (1–3 июня 2026).
> Данные локальные, `datasets/` исключён из Git; сырые логи не публиковать.

## 15.1. Что внутри архива

Дневной `tar.zst` содержит по две записи на игру:

- `*.json` — метаданные: `uuid`, `start_time`, `config.meta.mode_id`,
  `accounts[]` (`account_id`, `level.id`, `level.score`),
  `result.players[].grading_score`;
- `*.recordData` — полный protobuf `GameDetailRecords`.

В трёх архивах: **282 282 игры**, 1 129 128 строк игроков. Все игры
четырёхместные.

## 15.2. Рейтинговые полосы

MJS `level.score` — **локальный для ранга** счёт, его нельзя сравнивать
между Gold/Jade/Throne. Поэтому полосы определены по `level.id` major:

| Полоса | `level.id` major | Ранг |
|---|---|---|
| low | ≤3 | Gold / Expert (雀杰) |
| medium | 4 | Jade / Master (雀豪) |
| high | ≥5 | Throne / Saint / Celestial (雀圣/魂天) |

Распределение по трём архивам:

| major | игроков |
|---:|---:|
| 3 | 620 568 |
| 4 | 419 015 |
| 5 | 84 560 |
| 7 | 4 985 |

Полосы игроков: low 620 568, medium 419 015, high 89 545.

Категория игры (первое совпадение):

- **high** — есть хотя бы один high;
- **medium** — все игроки medium;
- **low** — есть хотя бы один low и нет high.

Категории игр: high 62 460, medium 42 511, low 177 311.

## 15.3. Пилот 100 игр

Стратифицированный отбор (seed 42), по 33–34 игры на архив:

| Категория | Игр |
|---|---:|
| high: есть high-игрок | 34 |
| medium: все medium | 33 |
| low: есть low, нет high | 33 |
| **всего** | **100** |

Архивы: 260601 — 34, 260602 — 33, 260603 — 33.

Фактические составы:

- high: 19 игр `high+3 medium`, 9 `2 high+2 medium`, 4 `3 high+1 medium`,
  2 all-high; режимы: Jade South 29, Jade East 4, Throne South 1;
- medium: все 33 — полностью Jade (South 27, East 6);
- low: 22 all-low, 10 `3 low+1 medium`, 1 `2 low+2 medium`; режимы:
  Gold South 17, Gold East 16.

Пути:

- `datasets/amae-koromo/pilot/manifest.json` — полный манифест;
- `datasets/amae-koromo/pilot/pilot_games.csv` — краткая таблица;
- `datasets/amae-koromo/pilot/games/<uuid>/<uuid>.json`;
- `datasets/amae-koromo/pilot/games/<uuid>/<uuid>.recordData`.

Извлечено 200 файлов, ~8,2 МБ.

## 15.4. Инфраструктура

### `tools/amae_select_pilot.py`

Стриминговый скан `tar.zst` без полной распаковки, классификация,
стратифицированный отбор и извлечение выбранных игр:

```bash
datasets/mortal-s42-src/.venv/Scripts/python.exe tools/amae_select_pilot.py \
  --archives-dir datasets/amae-koromo \
  --limit 100 --out-dir datasets/amae-koromo/pilot --seed 42
```

Для одной проверки без извлечения: `--scan-only`; конкретные архивы:
`--archives 260601.tar.zst ...`.

### `tools/amae_index.py`

SQLite-индекс метаданных для массовой работы (resume по архивам):

```bash
datasets/mortal-s42-src/.venv/Scripts/python.exe tools/amae_index.py \
  --archives-dir datasets/amae-koromo \
  --db datasets/amae-koromo/index.sqlite
```

Текущий индекс: **294 МБ**, таблицы `games` (282 282), `players`
(1 129 128), `archives`; индексы по `category`, `archive`, `major`, `band`,
`account_id`. Повторный запуск пропускает уже проиндексированные архивы;
`--summary-only` печатает сводку. Для 92 архивов индекс будет расти, но
позволит отбирать игры SQL-запросами без повторного чтения tar.

## 15.5. Конвертация `recordData` в mjlog

`recordData` — это protobuf-обёртка `.lq.GameDetailRecords` (version `210715`,
повторяющиеся `GameAction`), а не `RecordGame`: метаданные об игроках лежат
рядом в `.json`. Проектный `GameLog` читает Tenhou mjlog, поэтому пилот
проходит цепочку:

```
.json + .recordData
  -> синтетический ResGameRecord .pb
  -> tools/mjs_to_mjai_lite (Rust) -> .mjai.json
  -> tools/convert_mjai_to_mjlog.py:build_xml -> .mjlog
```

`tools/mjs_to_mjai_lite` — минимальный Apache-2.0-конвертер, адаптированный
из `NikkeTryHard/tenhou-to-mjai` (`tools/mjs_to_mjai_lite/LICENSE`). В нём
учтены особенности MJS: 14 тайлов дилера в `RecordNewRound` превращаются в
первый `tsumo`; `RecordNoTile` может не содержать очков (все не в тенпае);
вызванный тайл в `RecordChiPengGang` — последний, а его источник — последний
`froms`; `RecordAnGangAddGang.type` 3 = анкан, 2 = какан.

```bash
cd tools/mjs_to_mjai_lite && cargo build --release && cd ../..
python tools/amae_recorddata_convert.py \
  --pilot datasets/amae-koromo/pilot --force
```

Скрипт создаёт `pilot/pb/`, `pilot/mjai/` и `pilot/mjlog/`, а `.pb`
удаляет после успешной конвертации. Результат пилота: **100/100** игр,
88 871 событий; все логи загружаются `GameLog`, число раундов совпадает с
числом `RecordNewRound` в исходных `recordData` (4–18, в среднем 9,28).

> **Ограничение red-пятёрок.** `pyriichi.Tile.__eq__` сравнивает тайлы
> только по масти и рангу, поэтому при вызове чи/пона невозможно надёжно
> удалить именно красную пятёрку. Для пилота red-идентичность в mjlog
> отключена (`aka_flag=false`): ранги всех тайлов и остальные данные
> сохраняются, но Q-модель и replay видят пятёрки как обычные. Это надо
> исправить до выводов, чувствительных к красным дорa; для калибровки
> качества решений в пилоте ограничение приемлемо.

## 15.6. S42-sidecar пилота

```bash
datasets/mortal-s42-src/.venv/Scripts/python.exe tools/mortal_export.py \
  --runtime datasets/mortal-s42-src \
  --game-dir datasets/amae-koromo/pilot/mjlog \
  --out-dir datasets/amae-koromo/pilot/sidecars \
  --device cuda --workers 24 --batch-size 128
```

Экспорт использует `BatchEngine` из `tools/mortal_batch.py`: несколько игр
обрабатываются параллельно, а вызовы четырёх ботов разных игр сливаются в
один `react_batch`. Sidecar содержит Q по каждому варианту проекта
(`turn:*`, `call:*`), выбранное фактическое действие и приближения
(`riichi_tile`, `kan_type`). На CPU те же параметры работают, но медленнее;
фактический прогон пилота на CUDA: **100 игр, 53 850 решений, 818 с**
(24 параллельные игры, 3 840 батч-вызовов).

Сводка по sidecar (регрет = `max Q - Q фактического действия`, Q — не
вероятность):

```bash
python tools/amae_pilot_report.py \
  --pilot datasets/amae-koromo/pilot \
  --out datasets/amae-koromo/pilot/report.json
```

Результат пилота (отчёт `report.json`):

| Срез | Решений | Средний регрет | Top-1 Q | Top-2 Q |
|---|---:|---:|---:|---:|
| все решения с ≥2 вариантами | 51 437 | 0.4007 | 0.7345 | 0.9040 |
| high band | 8 536 | 0.2677 | 0.7779 | 0.9294 |
| medium band | 29 543 | 0.3715 | 0.7430 | 0.9097 |
| low band | 13 358 | 0.5503 | 0.6879 | 0.8751 |
| high категория игры | 19 203 | 0.3208 | 0.7572 | 0.9175 |
| medium категория игры | 17 301 | 0.3684 | 0.7480 | 0.9122 |
| low категория игры | 14 933 | 0.5410 | 0.6895 | 0.8771 |

Из 53 850 решений sidecar в отчёт вошли 51 437 с ≥2 вариантами
(2 413 — без выбора/с неполным набором; 53 пропущено экспортёром по
покрытию, 10 — без реакции). Средний регрет по игрокам (равный вес игрока,
не решения): high 0.2719 (57 игроков), medium 0.3819 (223), low 0.5789
(120). Bootstrap по игрокам (20 000 ресэмплов): low − high = +0.3073,
95% CI [0.2619; 0.3531]; medium − high = +0.1100, CI [0.0759; 0.1425];
low − medium = +0.1969, CI [0.1546; 0.2396].

Это **описательная** разница на пилоте, не доказательство H1: игроки
пересекаются между играми, Q не калиброван, а red-пятёрки отключены.
Основной вклад в разрыв дают сбросы: средний регрет discard 0.4774
(39 847 решений) против call 0.1309 (11 499); каны малочисленны
(37 + 54).

## 15.7. Ограничения и следующий шаг

- `level.score` не сравнивается между рангами; полосы — rank-tier, а не
  единая Elo-шкала.
- high-категория может содержать medium/low игроков (по определению
  «есть хотя бы один high»); medium — строго все medium; low — без high.
- В пилоте нет Bronze/Silver: их нет в этих архивах.
- Конвертация и S42-sidecar пилота выполнены; red-идентичность пока
  отключена (см. 15.5).
- Q — не вероятность: порог «точного решения» для S42 не откалиброван,
  поэтому в таблицах выше используются только регрет/ранги, без
  `exact_share`.
- Следующий шаг: сравнить Mortal-sidecar с akochan-прокси на одних и тех
  же решениях, откалибровать шкалу Q (порог/ранги) на независимой части
  пилота, исправить red-пятёрки в replay и затем масштабировать отбор через
  SQLite-индекс.