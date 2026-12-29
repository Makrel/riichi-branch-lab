# 08. Интеграция Mortal: варианты, план и стопоры

> Статус: Phase 2 (offline sidecar) **внедрена для пилота 2026-12-12**;
> S42 runtime собран и проверен локально (Python 3.12 + Rust GNU + MinGW,
> без Docker/MSVC). Sidecar-генератор и mapping ходов/риичи/канов/объявлений
> работают; на 100 играх amae-koromo получено 53 850 решений, выполнена
> поведенческая калибровка softmax-температуры Q, калибровка Q-полос
> best/allowed/risky/forbidden (p90/p95 human regret) и отдельный
> `exact_threshold` для профиля (p75 Q-регрета = 0,1992). Red-пятёрки
> исправлены в replay/конвертере; остались масштаб на Gold-корпус и полный
> произвольный путь Phase 3. Полный отчёт с официальными ссылками:
> `subagent-results/20261210-mortal-integration/01-web-mortal-integration.md`.

## 8.1. Зачем Mortal проекту

Цель проекта — измерять **устойчивый остаток качества решений** игрока
относительно эталонной политики. Текущий эталон `akochan-ev-proxy` объясним,
но эвристичен и не покрывает объявления. Mortal нужен как более сильный
эталон:

1. Даёт Q/policy по легальным ходам в конкретном состоянии.
2. Позволяет считать regret выбранного хода и сравнивать игроков.
3. Позже может быть политикой оппонентов в контрфактических ветках.

Критично: Q Mortal — **не калиброванные вероятности**. По FAQ автора целевая
величина — `Φ_{k+1} − Φ_k`, дельта EV рейтинг-поинтов между кюoku, а не EV
раунда и не «вероятность победы». Q вне лучшего действия может быть неточным;
Mortal оптимизирован для игры, а не для ревью. Для метрик использовать argmax
и `π_τ = softmax(Q/τ)`, а не абсолютные Q.

## 8.2. Варианты интеграции

| Вариант | Что нужно | Плюсы | Минусы | Блокеры |
|---|---|---|---|---|
| **A. haor/Mortal-S42 в Python 3.12** (рекомендуемый генератор) | CPython 3.12, Rust + C/C++ linker, `torch>=2.6,<3`, `numpy>=1.26,<3`; пакет HF ~44 МБ | Официальный `engine.react_batch([obs],[mask],None)` → Q[46]; веса Apache-2.0; `inference.py`, `build_runtime.py`, хеши | Нужна сборка `libriichi`; Python 3.15 проекта не подходит; документация inference на китайском (есть EN README) | Изолированный venv/Docker 3.12; Rust/MSVC |
| **B. xzhe121/Mortal-S42-onnx** | ONNX-файл ~43.7 МБ + **энкодер** `libriichi.obs_repr`; onnxruntime | Нет torch; CPU; контракт `obs/mask/q`; сверен с PyTorch (ΔQ ≤ 9.5e-6) | ONNX не содержит encoder; версии onnxruntime/Python не указаны | onnxruntime 1.30–1.32 — wheels cp311–cp314, Python 3.15 не поддержан |
| **C. Mortal core (upstream)** | Python 3.12, Rust `libriichi`, torch; сборка Docker/локально | Эталонная реализация, mjai-бот с `meta.q_values` | AGPL-3.0-or-later, тяжёлая сборка; официальных весов нет | Нет официальных весов; публичного Docker-образа нет |
| **D. mjai-reviewer CLI + Mortal** | Сборка Rust-ревьюера и Mortal, веса, `--json` | Готовый per-decision JSON: action, q_value, prob, best/actual, rating | Docker-образ reviewer устарел (только akochan); нужна сборка обоих | Те же веса; mapping в наши id |
| **E. Offline sidecar** | JSON от A/B/D | Развязка от runtime; Python 3.15 читает без модели; reproducible | Нужен генератор; mapping и валидация | Пока нет данных |

### Рекомендуемый путь

**A → E → (опционально B)**: сгенерировать S42-ревью на выборке в изолированном
Python 3.12/Docker, сохранить sidecar, интегрировать его в `profile`/`backtest`.
Live-UI через ONNX — только если понадобится и когда будет решён encoder.
Вариант C не встраивать: AGPL и сложность не дают преимуществ. D — ускоренная
проверка идей, но тоже требует весов. Внешний `mjai.ekyu.moe` для архива не
использовать: нет машиночитаемого Q-API и логи уходят наружу.

## 8.3. Проверенные факты по моделям

### haor/Mortal-S42 (Apache-2.0 веса)

- HF: `https://huggingface.co/haor/Mortal-S42`, commit `524981f21a929e3c3b269f65af79b84163bd02ca`.
- Файлы: `weights/s42-inference.pth` (SHA-256
  `e5f6955b6f19007fd65315e53291b36994493046bc118b991b959e9dc596d660`),
  `inference.py`, `build_runtime.py`, `requirements.txt`, `runtime/` (снапшот
  `libriichi` + `mortal/engine.py`, `mortal/model.py`), `SHA256SUMS.txt`,
  `NOTICE`.
- Вход модели: `obs (1012, 34) float32`, `mask (46,) bool`; 46 действий:
  0–33 обычные сбросы, 34–36 красные 5m/5p/5s, 37 риичи, 38–40 чи,
  41 пон, 42 кан, 43 хора, 44 рюйкёку/кюсюкюхай, 45 пас.
- Инференс: `engine.react_batch([obs], [mask], None)`; нелегальные действия
  `-inf`; для полного Q отключить quick_eval. Карточка рекомендует не собирать
  obs вручную, а гнать `mjai → libriichi.mjai.Bot → Brain → DQN`.
- Установка (из карточки): `python -m pip install -r requirements.txt`,
  `python build_runtime.py`, `python inference.py --smoke --device cpu`.
- Требования: CPython 3.12, Rust, C/C++ linker; CPU проверен с Python 3.12 и
  PyTorch 2.13; CUDA не тестировалась авторами.
- Ограничения: только 4-игроковый ханчан; Q — относительные action scores,
  не вероятности; S42 vs H20 — Δavg rank −0.0167, CI [−0.042, +0.009],
  статистически не значимо.

### 8.3.1. Публичные чекпоинты: 298k и 582500 (проверка 2026-12-11)

Полный отчёт с хешами, API-метаданными и ссылками:
`subagent-results/20261211-mortal-checkpoints/01-web-mortal-checkpoints.md`.

| Чекпоинт | Лицензия / формат | Происхождение | Опубликованная оценка | Роль |
|---|---|---|---|---|
| `VoidShine/mortal-298k` | AGPL-3.0; `mortal_298k.pth`, 130 774 416 B, SHA-256 `bfb3a6c0…47d8`; полный training-checkpoint | Mortal v4, 192×40, obs (1012,34), 46 действий; base training 298k optimizer steps; CQL `min_q_weight=3`; данные не публичны | Только самозаявленные «83–92 % similarity» и «S+ MAKA» без протокола/CI. arXiv 2610.34791 называет его «strongest publicly available Mortal checkpoint» с оговоркой «no independent rating» | Кандидат №1 на A/B |
| `Yuchen1457/mortal-582500` | AGPL-3.0; `mortal_582500.pth`, 130 786 031 B, SHA-256 `738e0d6e…ea20`; полный training-checkpoint | Continuation той же Mortal v4 192×40; 582 500 шагов; база — «Mortal V4 298k baseline» (точный хеш не закреплён); нет config/кода/данных | **Для самого 582500 strength-оценки нет.** Числа 2.410 vs 2.520 — про другой, 20k-continuation, 256 игр/сторону, fixed seeds; автор сам пишет «not statistically sufficient» | Кандидат №2, только после A/B 298k |
| `haor/Mortal-S42` | Apache-2.0 на веса; inference-only `.pth` 43 670 035 B; runtime AGPL | Fine-tune lineage `stable 380k → H20k → S42.8k`; 192×40; документированные данные/протокол | 1v3 reciprocal 10k игр/направление, seed-block CI; S42−H20k = −0.0167 [−0.0422, +0.0088]; 2v2 CI включают 0 | Эталон №1: лицензия + loader + протокол |

**Вывод:** «582500 лучше 298k/S42» **не доказано**. Это более поздний
continuation той же архитектуры, но:
- ни одной strength-оценки именно для файла 582500 нет;
- «больше шагов ⇒ сильнее» опровергается даже линией S42: поздний fine-tune
  не дал значимого прироста к родителю;
- прямых сравнений 298k↔S42 или 582500↔S42 нет; метрики разных lineage
  несопоставимы;
- сторонний академический источник (препринт, один автор) называет сильным
  именно 298k, но и он не имеет независимого рейтинга.

**Совместимость:** `inference.py` S42 принимает только state с ключами
`{'mortal','current_dqn'}`; полные training-checkpoints 298k/582500 содержат
`aux_net`, optimizer, scaler и др. и будут отвергнуты без **stripping**. Есть
сторонний Space, который загрузил все три одним V4-рантаймом, но там же
расхождение 650/652 тензоров и 10 787 456/10 835 631 параметров — проверять
локально `torch.load(..., weights_only=True)` и `load_state_dict(strict=True)`.

**Q-шкала:** у 298k `cql.min_q_weight=3`, у S42-lineage — 5; абсолютные Q и
разброс между чекпоинтами несопоставимы. Нормировку/порог regret считать
отдельно для каждого чекпоинта, не шарить константы.

**Рекомендация:** оставить S42 эталоном; 298k — первый кандидат на A/B;
582500 — только если 298k покажет прирост. Для различения чекпоинтов нужно
≥10k игр/направление и seed-clustered CI, а не 256 игр.

### xzhe121/Mortal-S42-onnx

- HF: `https://huggingface.co/xzhe121/Mortal-S42-onnx`.
- `model.onnx` SHA-256
  `30381bf21389e2d25d3edf48fed11bf772336ef3daeee67d1bdae7fb9dd30cb4`.
- Входы: `obs float32 [batch,1012,34]`, `mask bool [batch,46]`; выход
  `q float32 [batch,46]`, нелегальные `-inf`. Opset 18, dynamic batch.
- ONNX не включает encoder; нужен `libriichi`/точная реимплементация
  `obs_repr` (1012 плоскостей).

### mjai-reviewer (Apache-2.0)

- CLI: `mjai-reviewer -e mortal --json -i log.json -a 3` (локальный
  tenhou.net/6-файл), `-u` для Tenhou URL, `-t` для log id.
- JSON: `Review{rating, kyokus[].entries[]}`; `Entry` содержит `expected`,
  `actual`, `is_equal`, `actual_index`, `details[]: {action, q_value, prob}`;
  `prob = softmax(Q/τ)`, `--temperature` по умолчанию 0.1.
- Docker-образ reviewer **не поддерживается и содержит только akochan**;
  для Mortal нужен отдельный образ/сборка Mortal.
- Для Mortal: `--mortal-exe ./mortal/mortal`, `--mortal-cfg ./mortal/config.toml`.

### Mortal upstream

- Официальных весов нет: автор в gist (2022-08-19) писал, что не планирует
  публиковать модель; причина — риск ботов-читеров. Официальный Docker-образ
  не публикуется.
- Сборка: Python 3.12, `cargo build -p libriichi --lib --release`, копирование
  `libriichi.so`/`libriichi.pyd` в `mortal/`; Docker:
  `docker build -t mortal:latest .`,
  `docker run -i --rm -v /path/to/model/dir:/mnt mortal 2 < log.json`.
  В `meta` — `q_values`, `mask_bits`, `is_greedy` и др.

### 8.3.2. Локальный runtime S42 (сделано 2026-12-12)

Рабочий обход без Docker/Visual Studio:

- Python **3.12.15** через `uv` (user-space), venv
  `datasets/mortal-s42-src/.venv`; `torch 2.15.0+cpu`, `numpy`.
- Rust **1.100.1 GNU** через rustup в `datasets/toolchains`; линкер —
  portable MinGW-w64 GCC 16.2 (winlibs).
- `libriichi` собран как `riichi.dll` → `libriichi.cp312-win_amd64.pyd`
  (24 МБ) командой без `mimalloc`:
  `cargo build --release -p libriichi --no-default-features --features pymod`.
- Веса `s42-inference.pth` SHA-256
  `e5f6955b…d596d660` — **совпал**.
- `python inference.py --smoke --device cpu` — **pass** (тензоры + mjai).
- Реальная игра (локальный Tenhou-лог, 612 событий): 97 решений, у всех
  есть `meta.q_values` + `mask_bits`; восстановление полного Q[46]
  возможно. Время: ~2.3 с загрузка модели, **~3.3 с/игра** на CPU.

Это не официальная MSVC-сборка: в `runtime/Cargo.toml` локально убран
отсутствующий в HF-снапшоте `exe-wrapper` и отключён `mimalloc`; при
распространении runtime действует AGPL-3.0. Если нужна эталонная сборка —
Docker/WSL2 или VS C++ Build Tools (нужен администратор).

**Осталось до sidecar-потока:** экспортёр MJAI → Q → `ActionSpec.id`.
Сложность не в запуске модели, а в mapping:

- сбросы 0–33 и красные 34–36 — прямые;
- риичи 37 — отдельное событие + следующий сброс, а у нас опция
  `turn:actor:riichi:tile`;
- чи/пон/кан/цумо/кюсюкюхай 38–44 — отдельный mapping;
- S42 только 4p hanchan, без 3p/тонпу.

### 8.3.3. Производительность CPU/GPU (2026-12-12)

Железо: RTX 3060 Ti 8 ГБ, драйвер с CUDA 13.4; в S42 venv стоит
`torch 2.14.1+cu130`. `inference.py --smoke --device cuda` — **pass**.

Реальная игра через одиночный `Session.react` (612 событий, 97 решений):

| Устройство | Время игры | Комментарий |
|---|---:|---|
| CPU | **2,76 с** | один CPU-процесс, после загрузки модели |
| CUDA | **4,71 с** | GPU-оверхед на каждый одиночный вызов; медленнее CPU |

Синтетический `engine.react_batch` (чистая модель, без событий/логики игры):

| Batch | CPU, решений/с | CUDA, решений/с |
|---:|---:|---:|
| 1 | 40 | 24 |
| 8 | 131 | 189 |
| 16 | 223 | 372 |
| 32 | 330 | 714 |
| 64 | 467 | 1 372 |
| 128 | 576 | **2 695** |

Вывод:

- **Одиночный GPU-запуск не ускоряет S42** — на 3060 Ti он медленнее CPU
  из-за launch overhead.
- GPU раскрывается только на **батчах**: при 128 наблюдениях ~2 695
  решений/с против 576 на CPU (×4,7); это model-only, без учёта
  MJAI/событий и I/O.
- Для sidecar-потока выгоднее либо CPU с несколькими процессами, либо
  отдельный batch-harness (несколько игр/решений в одном `react_batch`).
  Текущий `Session.react` батчинг не использует.
- CPU: 10 тыс. игр ≈ 9 ч; 100 тыс. ≈ 4 суток; 1 млн ≈ 38 суток; 2 млн ≈
  76 суток (3,3 с/игра, один процесс). GPU в одиночном режиме хуже; для
  1–2 млн нужен именно batched GPU/несколько процессов.

### 8.3.4. Batch-harness (сделано 2026-12-12)

Добавлен `tools/mortal_batch.py`: несколько игр/мест идут параллельно, их
вызовы `react_batch` собираются в общий батч. События скармливаются
**реальные**; harness не подменяет розыгрыш, а только снимает Q на решениях.

```bat
datasets\mortal-s42-src\.venv\Scripts\python.exe tools\mortal_batch.py ^
  --runtime datasets\mortal-s42-src --game-dir release\games ^
  --games 10 --repeat 20 --max-events 60 ^
  --device cuda --workers 64 --batch-size 64 --max-wait-ms 10
```

Замеры (10 игр × 20 повторов, 60 событий, 4 места на игру):

| Режим | Workers | Avg batch | Max seen | Decisions/s |
|---|---:|---:|---:|---:|
| CPU | 40 | 27,0 | 43 | 179,5 |
| GPU | 40 | 27,4 | 43 | 276,2 |
| GPU | 64 | 35,5 | 71 | **347,8** |
| 1 GPU-сессия | 1 | 1 | 1 | ~21 (медленнее CPU) |

На 10 играх/8 воркерах средний батч был всего ~5, и GPU не давал выигрыша.
Вывод: **GPU включать только при большом числе одновременных игр**; для
10 тыс. игр нужен пул воркеров, для 1–2 млн — ещё и оптимизация
MJAI/кодирования, потому что реальный harness далёк от synthetic 2 695
решений/с.

## 8.4. Sidecar-формат и mapping

Реализован `release/riichi_lab/mortal_review.py` (schema_version 1):

```json
{
  "schema_version": 1,
  "model": "mortal-s42",
  "game_id": "2020081120gm-00a9-0000-7285bef8",
  "decisions": [
    {
      "round": 0,
      "event_index": 12,
      "actor": 1,
      "chosen": "turn:1:discard:5m",
      "options": {
        "turn:1:discard:5m": {"q": 0.42, "policy": 0.31},
        "turn:1:riichi:5m": {"q": 0.38},
        "turn:1:discard:7p": {"q": 0.10, "policy": 0.5}
      }
    }
  ]
}
```

Ключи `options` — `ActionSpec.id` проекта. `regret = best_q − chosen_q`,
ранг — внутри решения; валидатор отвергает NaN, дубликаты, `chosen` вне
options и policy вне `[0,1]`.

Экспортёр из `mjai-reviewer --json` или S42 должен:

1. Взять исходный mjlog/mjai и определить решение (`round`, `event_index`,
   `actor`).
2. Получить состояние проекта (`turn_options`/`evaluate_options`) и
   сопоставить действия Mortal (46) с `ActionSpec.id`.
3. Сохранить полные Q/legal mask и `chosen`; policy считать как
   `softmax(Q/τ)`, не хранить мягкие вероятности как «истину».
4. Записать `model`, commit модели, SHA-256 весов, версию образа и seed.

Главный риск — mapping: 46 действий Mortal ≠ наши `ActionSpec.id`, особенно
риичи, чи/пон/кан и красные пятёрки. Без проверки coverage regret будет
неверным.

### 8.4.1. Экспортёр sidecar (сделано 2026-12-12)

`tools/mortal_export.py` прогоняет **реальные** MJAI-события через четыре
S42 `Bot`, снимает `q_values`/`mask_bits`, восстанавливает Q[46] и пишет
`release/mortal-reviews/<game_id>.json`. Сейчас экспортируются:

- сбросы (0–36);
- риичи (37, Q общий для всех тайлов риичи — помечено `riichi_tile`);
- кан/анкан (42, тип кана не различается — помечено `kan_type`);
- окна объявлений: pass 45, pon 41, chi 38–40, ron 43, kan 42.

Проверка на локальной игре:

- 368 решений, `coverage=0`;
- среди опций: сбросы, риичи, chi/pon/kan/ron/pass;
- sidecar валиден (`load_mortal_review`), профиль с
  `mortal_dir=release/mortal-reviews`, `reference_source="auto"` получает
  `reference.model="mortal-s42"` и Q-регрет.

Пилот на 10 локальных файлах: **6340 решений**, `no_reaction=0`,
`not_decision=0`, `coverage` пропустил только 2 кадра; риичи/каны/окна
объявлений теперь входят в sidecar. `evaluate_call_options` принимает
Mortal-sidecar и добавляет `reference` в окна объявлений; профиль учитывает
их в общем `quality`.

Пример:

```bat
datasets\mortal-s42-src\.venv\Scripts\python.exe tools\mortal_export.py ^
  --runtime datasets\mortal-s42-src ^
  --game-dir release\games ^
  --out-dir release\mortal-reviews --device cpu
```

Пилот amae-koromo (100 игр, 100 sidecar): **53 850 решений**, 51 437 из
них с ≥2 вариантами; CUDA-батч (24 игры, batch 128) — 818 с.
Конвертация `recordData → mjlog` и команды: `docs/15-amae-pilot.md`.
Краткий результат по полосам (средний регрет Q): high 0.2677, medium
0.3715, low 0.5503; подробности и bootstrap — в `docs/15-amae-pilot.md`.

Ограничения: `riichi_tile` и `kan_type` — приближения (S42 выдаёт Q
декларации/кана без тайловой конкретики). Для профиля откалиброван
отдельный `exact_threshold` **0,1992** (p75 Q-регрета на train `sample1000`,
`tools/mortal_exact_calibrate.py`; holdout exact share 0,7497); это не
вердиктный `best=0` и не proxy-порог 0,5 EV. Red-пятёрки теперь
сохраняются в replay и MJS-конвертере (`aka_flag=true`); исторические
sidecar'ы пилота/sample1000 были экспортированы до этого исправления и
помечены как red-off в отчётах. Следующие шаги — перенос на Gold-корпус и
сравнение с proxy на одних решениях.

## 8.5. План

### Фаза 0 — подготовка (сделано)

- Аудит: Python 3.15.2; нет onnxruntime/torch/mortal/libriichi; Docker 29.8.1
  есть; локальных весов нет.
- Sidecar + валидатор + 5 тестов; документ с вариантами/стопорами.
- Уточнены официальные источники, хеши, Q-контракт и ограничения.

### Фаза 1 — S42 на выборке (частично сделано 2026-12-12)

- ✅ Runtime S42 собран и проверен без Docker: Python 3.12 + Rust GNU +
  MinGW; smoke и реальная игра проходят, Q/mask доступны.
- ✅ Sidecar-генератор: сбросы, риичи, каны и окна объявлений
  экспортируются (`tools/mortal_export.py`); `evaluate_call_options`
  принимает Mortal-reference.
- ✅ 100 игр amae-koromo → sidecar: 53 850 решений, 51 437 с ≥2
  вариантами; mapping объяснён, smoke воспроизводим; `coverage` пропустил
  53 кадра, `no_reaction` — 10.
- ✅ Поведенческая калибровка Q: softmax-температура τ=1.1515 на
  кросс-валидации по играм (docs/15 §15.7); top-1 0.7345.
- ✅ `sample1000`: 1 000 low/medium игр из 10 архивов, 548 608 решений,
  S42 64 workers 4 403,8 с; компактный SQLite-индекс 118 МБ;
  Q-полосы перекалиброваны на 700/300 split.
- ✅ `exact_threshold` для profile откалиброван (`0,1992`, p75 train
  `sample1000`, holdout exact share 0,7497); red-пятёрки исправлены в
  replay/конвертере. Остался масштаб на Gold-корпус.
- ⏳ Производительность: 3.3 с/игра CPU; для 10 тыс. достаточно, для
  1–2 млн нужен batch/GPU/несколько процессов.
- A/B-порядок: S42 как эталон → `VoidShine/mortal-298k` как кандидат №1 →
  `Yuchen1457/mortal-582500` только если 298k дал прирост.

### Фаза 2 — offline-интеграция (частично сделано 2026-12-12)

- `evaluate_options(..., mortal_review=..., round_index=..., event_index=...,
  reference_source="auto"|"proxy"|"mortal")`:
  - sidecar покрывает все оценённые опции → `reference.model = model` из
    sidecar, Q/regret/rank/policy берутся оттуда;
  - sidecar отсутствует/неполный → остаётся `akochan-ev-proxy`, а в
    `reference` появляется `mortal_fallback`; частичные Q доступны в
    `evaluation.mortal`;
  - `exact_threshold` переносится в reference: для Mortal — значение из
    sidecar, иначе калиброванный default `0,1992`; не смешивать с
    прокси-порогом 0.5.
- `compute_style_profile(..., mortal_dir=..., reference_source="auto")`
  загружает `release/mortal-reviews/<game_id>.json` (или `.review.json`).
- `GET /api/profile?file=...&mortal=1` использует sidecar; без флага
  поведение прежнее (proxy). Каталог можно переопределить
  `RIICHI_MORTAL_REVIEWS`.
- ✅ B2 UI-reference: `GET /api/state?mortal=1` загружает sidecar для
  **фактического** кадра и передаёт `mortal_review`, `round_index` и
  `event_index` в `evaluate_options`. В UI добавлен переключатель
  «Mortal S42», отдельный reference-статус, бейдж `M` на лучшем
  Mortal-ходе в «Ветках решения» и колонка EV-регрет с моделью.
- Для альтернативной ветки (`path` не пуст) offline-sidecar намеренно
  отключён: состояние уже не совпадает с фактическими координатами.
  UI показывает «Mortal: только фактический кадр; альтернативная ветка —
  Phase 3», а reference остаётся akochan-proxy.
- ✅ Q-полосы best/allowed/risky/forbidden откалиброваны на pilot
  (p90/p95 human regret; `release/riichi_lab/mortal_verdicts.py`) и
  показаны отдельной колонкой Mortal в таблице; это не школьный вердикт.
- ✅ Red-пятёрки: `Hand.chi/Hand.pon` в replay удаляют точный физический
  тайл по red-aware ключу; MJS-конвертер снова ставит `aka_flag=true`.
  `tools/mortal_export.py` также принимает `--game-list` для выборок.
- ✅ Сравнение Mortal vs proxy оформлено (`tools/mortal_vs_proxy.py`,
  `docs/15` §15.7.1): на 5 играх пилота 1 757 решений, same_best 0.6972,
  Spearman 0.5740; модели не взаимозаменяемы. S42 — основной
  reference/regret-эталон для профилей и H1–H4, proxy — быстрый fallback,
  альтернативные ветки до Phase 3 и прогоны без GPU-бюджета; шкалы и
  пороги не смешиваются.
- Остаётся масштабировать Gold-корпус и расширить сравнение на
  не-сбросовые решения.

### Фаза 3 — live/batched UI для восстановленного состояния

- ✅ MVP 2026-12-13: `tools/mortal_branch_worker.py` в Python 3.12 +
  `release/server.py` держат persistent worker. Для фактического кадра
  текущего хода 14 вариантов оцениваются батчем: prefix MJAI, synthetic
  `dahai`/`reach`, затем `tsumo` следующего игрока; для call-окна
  возвращается Q пас/chi/pon. API: `GET /api/mortal/branches`.
  UI: переключатель «Mortal live», панель ответа следующего игрока и
  бейдж `L`.
- Замеры: первый запрос ~3,2–3,3 с (загрузка S42), повторный на том же
  кадре ~0,02 с из кэша; на 12 ветках warm worker ~0,15 с. Это model +
  project replay для текущего хода, не полный путь альтернативной ветки.
- ⏳ Полная Phase 3: восстановленный произвольный путь/несколько шагов,
  кэш `(model_hash, state_hash, actor_set)`, fallback на proxy и
  нагрузочное тестирование при 14/196 ветках. Offline-sidecar для
  `path` по-прежнему не применяется, пока worker не умеет полный путь.
- Acceptance полной версии: задержка < 2–4 с, сервер не блокируется,
  Q для всех вариантов включая pass/chi/pon/kan/riichi.

### Фаза 4 — контрфактические ветки

- Mortal как reference/opponent policy, парные сиды, TOST.
- Только после проверки mapping и калибровки regret.

## 8.6. Стопоры

1. **Python 3.15** — S42 требует 3.12. **Решено для runtime:** отдельный
   venv 3.12 через `uv`, обмен JSON/sidecar; Docker не обязателен.
2. **Веса.** S42 Apache-2.0; `s42-inference.pth` скачан, SHA-256 совпал.
   Хранить локально, не перепубликовывать.
3. **Encoder/ONNX.** ONNX — только сеть; для S42 runtime используется
   собранный `libriichi` (GNU/MinGW). ONNX-путь остаётся опциональным.
4. **Action mapping.** 46 действий ↔ `ActionSpec.id`; без него regret
   неверный. Сбросы прямые, риичи/объявления — отдельная работа.
5. **Официальных весов Mortal нет.** Использовать community S42; upstream
   веса не публикуются.
6. **Q не калиброваны.** Семантика ΔΦ рейтинг-поинтов; использовать argmax и
   softmax(Q/τ), не абсолютные Q.
7. **Лицензии/ToS.** Веса S42 — Apache-2.0; `runtime/` и Mortal — AGPL-3.0;
   `mjai-reviewer` — Apache-2.0. Tenhou: официального англ. ToS о логах не
   найдено; Tenhou отказал Mortal в AI-аккаунте. Логи/производные веса не
   публиковать.
8. **Правила.** Mortal — Tenhou 4p; S42 обучен на Tenhou + MJSoul A+; число
   красных пятёрок в MJSoul/Tenhou в карточках не зафиксировано — проверить
   вручную.
9. **Производительность.** CPU ~2,8–3,3 с/игра; одиночный GPU медленнее
   CPU, но batch-128 на GPU даёт ×4,7 model-only throughput. Для 1–2 млн
   нужен batched GPU/несколько процессов, а не `Session.react` по одному.
10. **Воспроизводимость.** model commit/hash, версия образа, seed, τ,
    coverage mapping.

## 8.7. Что проверить вручную

- [ ] `s42-inference.pth` загружается механизмом Mortal main-repo/config.toml
      (карточка этого не обещает).
- [ ] Smoke S42 на вашей машине: `build_runtime.py` под MSVC/Rust,
      `inference.py --smoke`.
- [ ] Число красных пятёрок в MJSoul A+ и Tenhou Houou.
- [ ] Появление cp315-колёс onnxruntime (`pip index versions onnxruntime`).
- [ ] Q ONNX vs S42 на ваших позициях.
- [ ] AGPL-обязательства при распространении runtime/Mortal-кода.
- [ ] Официальная японская редакция ToS Tenhou по логам.

## 8.8. Что не делать

- Не встраивать Mortal core AGPL в код без необходимости.
- Не отправлять логи на внешний `mjai.ekyu.moe` без согласия.
- Не считать Q вероятностью победы.
- Не калибровать пороги по Q без сравнения с исходами.
- Не строить live-UI до проверки mapping и sidecar на выборке.