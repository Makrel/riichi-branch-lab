# Документация Riichi Branch Lab

Собрано в ходе аудита и починки (2026-12-01). Актуально на конец сессии 2.

> **Раскладка (2026-12-07).** Всё, что нужно для запуска, перенесено в `release/`:
> `start.bat`, `server.py`, `requirements.txt`, `riichi_lab/`, `vendor/`, `web/`, `games/`.
> Папка `release/` самодостаточна: её можно скопировать на другой компьютер
> (нужен Python 3 в PATH) и запустить `start.bat` — venv и зависимости
> восстановятся автоматически. В корне остаются только документация
> (`docs/`), локальные исследования (`research/`, `_research/`, `inputs/`,
> `subagent-results/`; в Git не входят) и тесты (`tests/`, запуск из корня: `python -m unittest discover -s tests`).

| Файл | Содержание |
|---|---|
| [00-overview.md](00-overview.md) | Карта кода, API, ключевые инварианты (вкл. п. 6–8 — экземпляр тайла, `called_index`, направление сбросов) |
| [01-server-reliability.md](01-server-reliability.md) | Почему падал сервер: причины, воспроизведения, замеры, что исправлено |
| [02-table-ui-orientation.md](02-table-ui-orientation.md) | Правила ориентации тайлов и мельдов, направление сбросов (п. 4) и выдвижение взятого тайла (п. 5) + источники |
| [03-ui-implementation.md](03-ui-implementation.md) | Первоначальный план правок UI — **уже применён и частично перекрыт** сессией 2 |
| [04-next-steps.md](04-next-steps.md) | Чеклист: что сделано в обеих сессиях и что осталось |
| [05-worklog.md](05-worklog.md) | Пошаговый журнал сессии 2 (уборка + два бага) для продолжения с места обрыва |
| [06-goal-and-roadmap.md](06-goal-and-roadmap.md) | Цель проекта: «интуиция» как устойчивый положительный остаток качества решений; гипотезы H1–H4, данные/ранги, шаги A–E и критерий успеха |
| [07-glossary.md](07-glossary.md) | Самодостаточный словарь терминов риичи, аналитики проекта, школ, данных и UI; правило пополнения |
| [08-mortal-integration.md](08-mortal-integration.md) | Варианты интеграции Mortal, sidecar-формат, этапы, стопоры и лицензионные ограничения |
| [09-tenhou-lower-lobbies.md](09-tenhou-lower-lobbies.md) | Что доступно по логам Tokujou/Joukyuu, tier-коды, инструмент `tools/tenhou_raw.py`, правила Tenhou и ранги в XML-архиве |
| [10-mahjong-soul-ranks.md](10-mahjong-soul-ranks.md) | Mahjong Soul: комнаты/ранги, публичные архивы Jade/Throne, Gold/Silver/Bronze, поля protobuf и ToS-ограничения |
| [11-identity-and-ranks.md](11-identity-and-ranks.md) | Шаг C: dan/rate из XML-баз, `name_key` как псевдо-ID, join MJAI по `game_id`, ограничения H1/H3/H4 |
| [12-low-rank-tenhou-sources.md](12-low-rank-tenhou-sources.md) | Почему массовый сбор низкоранговых логов Tenhou невозможен: nodocchi, WebSocket-наблюдатель, арифметика объёма и легальные альтернативы |
| [13-riichi-city-low-rooms.md](13-riichi-city-low-rooms.md) | Riichi City Star/Moon: официальная Log Library только Galaxy/Sun, отдельные логи по ID, отсутствие массового источника и ограничения ToS |
| [14-sustained-failure-corpus.md](14-sustained-failure-corpus.md) | Корпус «устойчивый неуспех»: 10 тыс.–2 млн логов опытных слабых игроков через нижний процентиль MJS Gold, арифметика и ограничения |
| [15-amae-pilot.md](15-amae-pilot.md) | Amae-koromo: рейтинговые полосы low/medium/high, пилот 100 игр, стриминговый селектор, SQLite-индекс и конвертация `recordData → mjlog` для S42 |
| [16-environment-restore.md](16-environment-restore.md) | Полное восстановление рабочего окружения на новом ПК: приложение, тесты, данные, Python 3.12/Mortal-S42, Rust-конвертер и типовые ошибки |

## Коротко о состоянии

- Сервер починен и проверен (эксклюзивный порт, MIME, блокировки, дисковый кэш).
- Пункты 1–3 интерфейса из сессии 1 **применены** к `web/`.
- В сессии 2 исправлены два бага:
  - **сбросы правого игрока** выкладывались справа-налево — теперь
    слева-направо в системе координат игрока (`discardOrder()` + `direction: rtl`);
  - **при поне поворачивались все тайлы**, а при взятии тайла выдвигались все
    его копии в руке — теперь и мельд, и рука адресуют **экземпляр** тайла
    (`called_index`, `"last_draw": true`).
- Причина обоих багов одна: сравнение тайлов **по значению** вместо экземпляра.
- Amae-пилот: 100 игр сконвертированы в mjlog, S42-sidecar готов
  (53 850 решений); по полосам high/medium/low средний Q-регрет
  0.2677/0.3715/0.5503, bootstrap-разницы значимы; softmax-калибровка
  Q: τ=1.1515. Детали — `15-amae-pilot.md`.
- B2 UI-reference: переключатель «Mortal S42» в веб-интерфейсе,
  reference-статус, бейдж `M`, колонка Mortal с полосами
  best/allowed/risky/forbidden и `/api/state?mortal=1` для фактического
  кадра. Live-ветки текущего хода: «Mortal live», `/api/mortal/branches`,
  persistent S42 worker и бейдж `L`; произвольный путь ветки пока не
  поддержан.
- Amae-индекс расширен до **92 архивов**: 8 608 937 игр, 34,4 млн строк
  игроков, 9,7 ГБ SQLite. `tools/amae_corpus_select.py` отбирает low/medium
  по числу игр и нижнему процентилю `grading_score`; смоук-отбор — 10 тыс.
  игроков / 100 тыс. UUID. Для проверки подготовлена `sample1000`
  (500 low + 500 medium), конвертированная в mjlog; S42-sidecar и
  компактный SQLite-индекс строятся локально.
- Тесты: `release\.venv\Scripts\python.exe -m unittest discover -s tests`
  из корня — 146 тестов, OK (3 пропуска — тесты на санма-логи, если
  подходящего примера нет). Тестов-регрессий именно на два старых бага
  пока нет (см. `04-next-steps.md`).
