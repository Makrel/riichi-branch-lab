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

После ручной докачки и индексации всех 92 дневных архивов (260601–260831)
полный индекс содержит **8 608 937 игр**, **34 435 748 строк игроков** и
**9,7 ГБ SQLite**. Категории игр: high 1 897 541, medium 1 304 636,
low 5 406 760; полосы игроков: low 18 832 385, medium 12 886 099,
high 2 717 264. Это уже достаточный объём для отбора корпуса, хотя
`level.score` по-прежнему rank-local.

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

Текущий индекс: **9,7 ГБ**, таблицы `games` (8 608 937), `players`
(34 435 748), `archives` (92); индексы по `category`, `archive`, `major`,
`band`, `account_id` и covering-index для отбора корпуса. Повторный запуск
пропускает уже проиндексированные архивы; `--summary-only` печатает сводку.
DMF/DMFr — артефакты загрузчика; на момент финальной сводки их в каталоге
не было, и в индекс они не входят.

Отбор корпуса по индексу:

```bash
python tools/amae_corpus_select.py \
  --db datasets/amae-koromo/index.sqlite \
  --out-dir datasets/amae-koromo/corpus \
  --min-games 100 --bottom-pct 0.2 --bands low,medium
```

Смоук-отбор на полном индексе дал 10 000 игроков (по 5 000 low/medium),
среднее число игр 100+ и 100 000 UUID в `games.txt` при `--max-games
100000`; это локальный артефакт, не публикуется.

### 15.4.1. Выборка 1 000 игр и компактный индекс

Для масштабирования Q-калибровки добавлен
`tools/amae_sample_extract.py`: он выбирает low/medium игры из 10
равномерно распределённых архивов (500 + 500), извлекает только нужные
`.json`/`.recordData` и пишет pilot-совместимый манифест.

```bash
datasets/mortal-s42-src/.venv/Scripts/python.exe tools/amae_sample_extract.py \
  --db datasets/amae-koromo/index.sqlite \
  --targets datasets/amae-koromo/corpus/targets.json \
  --out-dir datasets/amae-koromo/sample1000 --games 1000 --archives 10
python tools/amae_recorddata_convert.py --pilot datasets/amae-koromo/sample1000 --force
```

Проверенный прогон: **1 000 игр** (500 low + 500 medium, 10 архивов),
2 000 исходных файлов; конвертация `recordData → mjlog` — **1 мин 40 с**,
1000/1000 успешно. S42-sidecar для выборки запускается с 64 воркерами (в 1,8–2 раза
быстрее ранее использовавшихся 24 воркеров). Фактический прогон:
**548 608 решений, 4 403,8 с (73,4 мин)**, 1000/1000 игр.

```bash
datasets/mortal-s42-src/.venv/Scripts/python.exe tools/mortal_export.py \
  --runtime datasets/mortal-s42-src \
  --game-dir datasets/amae-koromo/sample1000/mjlog \
  --out-dir datasets/amae-koromo/sample1000/sidecars \
  --device cuda --workers 64 --batch-size 128 --skip-existing
```

`--skip-existing` позволяет продолжить прерванный прогон. Прогресс —
`sample1000/sidecars.log`.

Для S42-экспорта добавлены `--limit` и `--skip-existing` (resume после
остановки). `tools/mortal_sidecar_index.py` строит компактный SQLite-индекс:
метаданные игры + одна строка на решение (`chosen`, `best`, `regret`,
`rank`, `verdict`); полные Q остаются в JSON. Это позволяет анализировать
корпус SQL-запросами без загрузки всех sidecar’ов.

```bash
release/.venv/Scripts/python.exe tools/mortal_sidecar_index.py \
  --sidecar-dir datasets/amae-koromo/sample1000/sidecars \
  --out datasets/amae-koromo/sample1000/sidecars.sqlite
```

Индекс выборки: **118 МБ**, 1 000 игр, **548 608 решений**; полные JSON
sidecar’ов остаются в `sample1000/sidecars/`. Резервный partial-индекс для
проверки инструмента — `sidecars_partial.sqlite` (можно удалить).

### 15.4.2. Корпус профилей 10 000 игроков

Зафиксированная ранее выборка `profile-cohorts/selected_players.json`
разворачивается в равномерный по числу партий корпус:

```bash
python tools/mjs_profile_corpus.py \
  --db datasets/amae-koromo/index.sqlite \
  --selected datasets/amae-koromo/profile-cohorts/selected_players.json \
  --out-dir datasets/amae-koromo/profile-cohorts/corpus \
  --games-per-player 20 --workers 16
```

Для каждого из 10 000 аккаунтов детерминированно (blake2b-64 от
`<seed>:<account_id>:<uuid>`) выбрано по 20 игр из всех архивных партий;
получилось **200 000 слотов**, **198 023 уникальные игры** (часть игр
общая для нескольких выбранных игроков), все метаданные найдены. Полный
объём архива для этих 10 000 — 3 337 303 строки `players`. Оценка по
размерам `sample1000` и замеру S42 (64 workers, CUDA): raw ~15,3 ГБ,
mjlog ~1,0 ГБ, sidecar ~62,6 ГБ, S42 ~242 ч (~10 суток), proxy-профиль
~633 CPU-часа на одном ядре. Файлы: `account_games.json/.csv`,
`games.json`, `sampled_games.txt`, `summary.json`. Оценка показывает, что
для полного прогона 20 игр/игрока нужен отдельный бюджет; пилот и
последующий полноценный анализ стоит масштабировать поэтапно.

### 15.4.3. Пилот профилей 3 × 30 игроков

`tools/mjs_profile_pilot_prepare.py` из первых 300 игроков каждой
категории (уже рандомизированных по `rank_in_category`) выбирает по 30
игроков с ≥10 играми в 10 равномерно распределённых архивах и по 10
детерминированно выбранных игр на игрока:

```bash
datasets/mortal-s42-src/.venv/Scripts/python.exe tools/mjs_profile_pilot_prepare.py \
  --db datasets/amae-koromo/index.sqlite \
  --selected datasets/amae-koromo/profile-cohorts/selected_players.json \
  --out-dir datasets/amae-koromo/profile-pilot \
  --players-per-category 30 --games-per-player 10 --archives 10 \
  --candidate-pool-per-category 300 --workers 1
```

Результат: **90 игроков, 894 уникальные игры** (из 10 архивов), 1 788
извлечённых членов; конвертация `894/894` успешна, red-пятёрки включены
(`aka_flag=true`). Для S42 сформирована подвыборка **300 игр**
(`s42_game_list.txt`: по 10 игроков каждой категории). Пилотный профиль
считается `tools/mjs_profile_pilot_analyze.py`: он агрегирует профили по
`account_id` через manifest, а не по нестабильному имени игрока, и
ограничивает каждого игрока его собственными sampled играми.

### 15.5. Конвертация `recordData` в mjlog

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

> **Red-пятёрки (исправлено).** `pyriichi.Tile.__eq__` сравнивает тайлы
> только по масти и рангу, поэтому штатные `Hand.chi`/`Hand.pon` могли
> удалить из руки не ту пятёрку (красную вместо обычной или наоборот).
> В `release/riichi_lab/replay.py` вызовы чи/пона теперь удаляют точный
> физический тайл по red-aware ключу (`tile_key`), а конвертер
> `tools/amae_recorddata_convert.py` выставляет `aka_flag=true` (источник
> Rust-конвертера также обновлён). Исторические sidecar'ы пилота и
> `sample1000` были получены до исправления с `aka_flag=false`; новые
> конвертации и пилотный корпус используют red-пятёрки корректно. Тесты:
> `tests/test_red_fives.py`. Дополнительно `synthetic_pb` теперь сортирует
> `accounts` по `seat`: в исходном MJS JSON порядок массива не совпадает с
> местами (проверено на `sample1000`), поэтому в старых mjlog `UN`-имена
> могли быть привязаны не к своему месту; координаты решений/Q по seat не
> менялись.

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

## 15.7. Калибровка температуры Q

Q Mortal — не вероятность, поэтому для будущего UI/reference полезно
зафиксировать поведенческую температуру softmax:

```bash
python tools/mortal_calibrate.py \
  --pilot datasets/amae-koromo/pilot \
  --out datasets/amae-koromo/pilot/calibration.json
```

Скрипт делит **игры**, а не отдельные решения, на 5 фолдов и подбирает
`tau` минимизацией `mean[-log p(chosen | Q, tau)]` на train; top-1 не
зависит от `tau` и приводится как argmax-базлайн. Результат пилота:

| Срез | Решений | tau* | NLL | Top-1 |
|---|---:|---:|---:|---:|
| все | 51 437 | 1.1515 | 0.7039 | 0.7345 |
| high band | 8 536 | 1.0013 | 0.5725 | 0.7779 |
| medium band | 29 543 | 1.1515 | 0.6752 | 0.7430 |
| low band | 13 358 | 1.3242 | 0.8342 | 0.6879 |

Чем ниже `tau`, тем более детерминированной выглядит поведенческая политика;
у high-полосы она ожидаемо ближе к argmax, у low — мягче. Это **не**
калибровка вероятности победы и не `exact_threshold`: для UI-вердиктов
Mortal всё ещё нужен отдельный согласованный порог/ранговая политика.
Подробный JSON с фолдами и разрезами по типам решений — `calibration.json`
(локальный артефакт, в Git не входит).

### 15.7.1. Mortal против akochan-прокси

Для проверки reference-слоя добавлен `tools/mortal_vs_proxy.py`: на тех же
фактических решениях он сравнивает лучший вариант, ранги и Spearman-корреляцию
значений (сырые шкалы EV/Q не сравниваются).

```bash
release/.venv/Scripts/python.exe tools/mortal_vs_proxy.py \
  --pilot datasets/amae-koromo/pilot --limit 2 \
  --out datasets/amae-koromo/pilot/proxy_vs_mortal_2.json
```

На двух играх (580 решений): **same_best = 0.7172**, средний
Spearman = **0.5828**. На пяти играх пилота (1 757 решений; отчёт
`proxy_vs_mortal_5.json`): **same_best = 0.6972**, Spearman **0.5740**;
Mortal-лучший вариант в среднем на ранге **1.80** в proxy-ранжировании,
proxy-лучший — на ранге **2.13** в Mortal. По полосам: high same_best
0.6984 / Spearman 0.5628 (567 решений); medium 0.6966 / 0.5793 (1 190).
Почти все сравнимые решения — сбросы (1 750 из 1 757), поэтому
риичи/кан/окна объявлений этим смоуком не проверены.

Вывод для архитектуры: модели **не взаимозаменяемы** — совпадение
лучшего хода <70% и умеренная корреляция. **S42** используем как основной
reference/regret для профилей качества и H1–H4 (при наличии sidecar и
ресурсов GPU/батча), **akochan-proxy** — как быстрый fallback при
отсутствии/неполном sidecar, для альтернативных веток до Phase 3 и для
массовых прогонов без GPU-бюджета. В UI/отчётах всегда сохраняем
`reference.model` и не смешиваем Q-порог `0,1992` с proxy-порогом `0,5 EV`.
Для окончательного решения по H1 сравнение нужно расширить на большее
число игр и типов решений (особенно объявления).

### 15.7.1a. Калибровка `exact_threshold` для профиля

Вердиктная полоса `best` по-прежнему равна `regret=0`, а `allowed/risky`
— p90/p95 человеческого Q-регрета. Для полей профиля
`exact_share/loss_share` нужен отдельный допустимый допуск: прокси-порог
0,5 EV нельзя переносить на шкалу Q. Добавлен
`tools/mortal_exact_calibrate.py`; он берёт те же 700/300 игр
`sample1000`, все 523 312 пригодных решений (с выбранным действием и ≥2
вариантами) и считает `exact_threshold = p75` Q-регрета на train:

```bash
release/.venv/Scripts/python.exe tools/mortal_exact_calibrate.py \
  --pilot datasets/amae-koromo/sample1000 \
  --out datasets/amae-koromo/sample1000/exact_calibration.json
```

Результат: threshold **0,1992**, train exact share **0,7498**, holdout
**0,7497** (365 696 / 157 616 решений). Это распределительный допуск
«практически лучшего хода», не вероятность победы. Значение встроено в
`release/riichi_lab/mortal_verdicts.py` как `PROFILE_EXACT_THRESHOLD` и
подставляется в `MortalReview.reference_payload`, если sidecar не содержит
явного `exact_threshold`; вердиктная полоса `best` при этом остаётся 0.
Отчёт: `datasets/amae-koromo/sample1000/exact_calibration.json`.

### 15.7.2. Q → вердикт: калиброванные полосы

Добавлен `tools/mortal_verdict_calibrate.py`. Правило сознательно
**распределительное**, а не «вероятность победы»:

- `best` — regret = 0 (выбран Q-максимум);
- `allowed` — regret ≤ p90 человеческих выборов;
- `risky` — p90 < regret ≤ p95;
- `forbidden` — regret > p95.

Пороги обучались на 700 играх (99 633 решения) low/medium-выборки
`sample1000` и проверены на 300 играх (44 640 решений):

| Полоса | Порог regret | Доля (holdout) | Win rate | Deal-in rate |
|---|---:|---:|---:|---:|
| best | 0 | 71,99 % | 20,76 % | 15,42 % |
| allowed | ≤ 1,6934 | 18,13 % | 15,53 % | 17,07 % |
| risky | ≤ 2,7500 | 4,95 % | 15,83 % | 17,28 % |
| forbidden | > 2,7500 | 4,92 % | 14,89 % | 19,03 % |

Это описательная проверка: решения внутри раздачи коррелируют, а исход
раздачи не равен качеству отдельного хода. Но направление полезное:
`forbidden` имеет повышенную долю набросов. Пороги встроены в
`release/riichi_lab/mortal_verdicts.py` и показываются в таблице
«Критерии…» отдельной колонкой **Mortal**; это не школьный вердикт и не
29-я школа.

```bash
release/.venv/Scripts/python.exe tools/mortal_verdict_calibrate.py \
  --pilot datasets/amae-koromo/sample1000 \
  --out datasets/amae-koromo/sample1000/verdict_calibration.json
```

### 15.7.3. Пилот профилей 3 × 30 игроков

На пилоте (90 игроков, 894 игры, 8 135 раундовых задач, 0 ошибок)
`tools/mjs_profile_pilot_analyze.py` посчитал proxy-профили по
`account_id` с фиксированными 10 играми на игрока:

| Категория | Игроки | Игры | Решения | Средний regret игрока | Exact share | Loss share |
|---|---:|---:|---:|---:|---:|---:|
| Неуспешные | 30 | 300 | 27 213 | 142,25 | 66,38 % | 33,62 % |
| Средние | 30 | 300 | 28 329 | 151,10 | 66,35 % | 33,65 % |
| Успешные | 30 | 300 | 36 648 | 146,96 | 67,14 % | 32,86 % |

Bootstrap по игрокам (5 000 ресэмплов): неуспешные − средние = −8,86
(95% CI [−17,67; −0,22]); средние − успешные = +4,14
([−3,55; 12,28]); неуспешные − успешные = −4,71
([−12,98; 3,56]). Для proxy-шкалы это **не подтверждает H1**: успешные
не имеют отчётливо меньшего regret, а разница неуспешные/средние мала и
не в ожидаемую сторону. Пилот валидирует пайплайн и показывает, что
эвристический proxy не годится для вывода H1 без Mortal-S42 и контроля
состава ситуаций; отчёт — `datasets/amae-koromo/profile-pilot/profile_proxy.json`.

На подвыборке 300 игр (по 10 игроков × 10 игр на категорию; 2 883
раундовых задачи, 0 ошибок) сравнены обе шкалы на одних играх. S42
sidecars: 174 602 решения, 300/300 игр, ошибок нет.

| Категория (Mortal subset) | Игроки | Игры | Решения | Средний Q-regret | Медиана | Exact share (0,1992) |
|---|---:|---:|---:|---:|---:|---:|
| Неуспешные | 10 | 100 | 11 631 | 0,62 | 0,6 | 71,11 % |
| Средние | 10 | 100 | 13 536 | 0,92 | 0,6 | 74,23 % |
| Успешные | 10 | 100 | 15 462 | 0,46 | 0,2 | 85,01 % |

Bootstrap Q-regret: неуспешные − средние = −0,30 ([−0,90; 0,11]);
средние − успешные = +0,46 ([−0,12; 1,13]); неуспешные − успешные =
+0,16 ([−0,21; 0,44]) — из-за всего 10 игроков на категорию интервалы
широкие и включают 0. **Направление для успешных ожидаемое** (ниже
regret, выше exact share), в отличие от proxy на той же подвыборке
(148,22 / 154,48 / 146,89; exact 65,99 / 65,95 / 67,10 %); это
пилотный описательный сигнал в пользу S42, но не доказательство H1.
Отчёты: `profile_proxy_subset.json`, `profile_mortal_subset.json`.

## 15.8. Ограничения и следующий шаг

- `level.score` не сравнивается между рангами; полосы — rank-tier, а не
  единая Elo-шкала.
- high-категория может содержать medium/low игроков (по определению
  «есть хотя бы один high»); medium — строго все medium; low — без high.
- В пилоте нет Bronze/Silver: их нет в этих архивах.
- Конвертация и S42-sidecar пилота выполнены; red-пятёрки исправлены в
  replay/конвертере (см. 15.5), но исторические sidecar'ы пилота и
  `sample1000` были экспортированы до исправления.
- Q — не вероятность: порог «точного решения» для профиля откалиброван
  отдельно (`exact_threshold=0,1992`, см. 15.7.1a); он не меняет
  вердиктную полосу `best=0` и не смешивается с proxy-порогом 0,5 EV.
- B2 UI-reference выполнен: `/api/state?mortal=1`, переключатель Mortal S42,
  reference-статус и бейдж `M` для фактического кадра; альтернативные ветки
  намеренно остаются на proxy до Phase 3.
- Профильный корпус 10 000 игроков (20 игр/игрока, 198 023 уникальные
  игры) и пилот 3 × 30 игроков (894 игры; 300 игр с S42-sidecar)
  зафиксированы; см. 15.4.2–15.4.3 и 15.7.3. Пилот — описательный
  (10 игроков на категорию в Mortal-подвыборке), поэтому bootstrap-интервалы
  широкие; для H1–H4 нужен расширенный прогон. Live-ветки текущего хода
  работают через `/api/mortal/branches`; полный произвольный путь —
  отдельная доработка worker.