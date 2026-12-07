# Журнал правок (сессия 2): временные файлы + два бага UI

Файл ведётся пошагово, чтобы работу можно было прервать и продолжить без
повторного исследования. Статусы: `ГОТОВО` / `В РАБОТЕ` / `ОЖИДАЕТ`.

## Шаг 0. Анализ проекта (ГОТОВО, 2026-12-01)

Прочитано: `server.py`, `riichi_lab/{engine,replay,mjlog}.py`, `web/{app.js,styles.css,index.html}`,
`tests/*`, `docs/*`. Ключевые выводы:

- Архитектура: `server.py` (статика из `web/` + JSON API) → `riichi_lab/replay.py`
  собирает таймлайн раунда, `riichi_lab/engine.py::state_payload` отдаёт руки.
- Правки из `docs/03-ui-implementation.md` (пункты 1–3 прошлой сессии) уже применены
  к `web/`, но `docs/02` и `docs/README` всё ещё пишут, что они «не реализованы».
- В корне осталось много мусора прошлой сессии: `_*.py`, `_dom*.html`, `*.png`
  (скриншоты), `_chrome_profile/`, `unsloth-tmp/`, `web/_probe/`, `__pycache__/`.
  Ни один файл проекта на них не ссылается.

### Корневая причина обоих багов (одна)

И в мельде, и в руке «объявленный»/«только что взятый» тайл определяется
**сравнением значений** (`hand.last_draw.key === tile.key` в `app.js`), поэтому
- в поне все три одинаковых тайла получают класс `called` → поворачиваются все три;
- если в руке есть копии взятого тайла, все они получают `last-draw` → выдвигаются все.

Проверено данными: у P3 в раунде 2 игры `…0c0698fe` рука содержит `['5m','5mr','6m','7m','7m','7m','7p',…]`
и `last_draw = 5mr`; при сравнении по значению подсветку получают два тайла `5m`
(по ключу) и два `7m`. При поне `E E E` все три тайла — один и тот же ключ.

Решение: помечать **экземпляр** тайла на бэкенде (identity, `tile is last_drawn_tile`),
а не тип; фронт получает булев флаг на каждом тайле.

## Шаги

| # | Шаг | Статус | Результат |
|---|---|---|---|
| 1 | Журнал и план | ГОТОВО | этот файл |
| 2 | Удалить временные файлы прошлой сессии | ГОТОВО | удалено 18 `_*.py`, 2 `_dom*.html`, 14 `*.png`, `web/_probe/`, `_chrome_profile/`, `__pycache__/`. Остался пустой `unsloth-tmp/` (держит `unsloth-studio.exe`) |
| 3 | Бэкенд: пометка экземпляра тайла | ГОТОВО | `_tile_dict(tile, last_draw)` + `called_index` в `_meld_dict` |
| 4 | `app.js`: рука и мельды по флагу экземпляра | ГОТОВО | `tile.last_draw`, `meld.called_index` (с фолбэком) |
| 5 | `app.js`+`styles.css`: дискарды справа слева-направо | ГОТОВО | `discardOrder()` + `direction: rtl` |
| 6 | Проверка: тесты + проба | ЧАСТИЧНО | `unittest discover -s tests` — 20 тестов OK; визуально в браузере не проверено |
| 7 | Обновить `docs/00`, `02`, `03`, `04`, `README` | ГОТОВО | этот шаг |

## Шаг 2 — уборка (детали)

Удалено (ни один файл проекта на них не ссылался — проверено `findstr`):

- скрипты: `_shot.py`, `_shot2.py`, `_shots.py`, `_shots2.py`, `_dom.py`,
  `_dom2.py`, `_scan.py`, `_scan2.py`, `_geom.py`, `_list.py`, `_long.py`,
  `_mkprobe.py`, `_patchprobe.py`, `_srv.py`, `_warm.py`, `_warm2.py`;
- разметка/скриншоты: `_dom.html`, `_dom_probe.html`, `crop_*.png` (5 шт.),
  `c_*.png` (2), `p1_focus*.png`, `p2_round12.png`, `shot_table.png`,
  `ui_*.png` (3) — всего ~5 МБ;
- каталоги: `web/_probe/` (копия фронта для зондов), `_chrome_profile/`
  (headless-профиль), все `__pycache__/`.

Не удалось: `unsloth-tmp/` — каталог уже пуст, но `shutil.rmtree` даёт
`PermissionError [WinError 32]`: его держит процесс `unsloth-studio.exe`.

## Шаг 3 — бэкенд (что именно поменялось)

`riichi_lab/engine.py`:

```python
def _tile_dict(tile, last_draw=False):
    payload = {"key": ..., "glyph": ..., "red": ...}
    if last_draw:
        payload["last_draw"] = True
    return payload
```

в `state_payload()`:

```python
drawn = hand.last_drawn_tile
"tiles": [_tile_dict(tile, tile is drawn) for tile in sorted(hand.tiles, key=tile_sort_key)],
```

в `_meld_dict()` добавлен `called_index` — позиция объявленного тайла в уже
отсортированном `tiles` (сначала по идентичности, потом по значению как фолбэк
для синтетических мельдов движка).

Проверка на реальном раунде (`…0c0698fe`, раунд 2): флаг `last_draw` стоит
ровно на одном тайле P3 (`5mr`), у пона `E E E` от P4 — `called_index: 2`,
у чи `3p 4p 5p` — `called_index: 1`.

## Шаг 4 — фронт (что именно поменялось)

`web/app.js`:

- рука: `tileElement(tile, tile.last_draw ? "last-draw" : "")` — вместо
  сравнения `hand.last_draw.key === tile.key`;
- мельд: `orderedMeldTiles()` берёт `meld.called_index` (фолбэк на поиск по
  значению) и помечает слот сравнением **индексов**:
  `rest.map((tile, index) => ({ tile, slot: index === slot ? slot : null }))`;
- подсветка последнего сброса: по идентичности объекта (`tile === latestTile`),
  потому что для правого игрока порядок в DOM больше не совпадает с массивом.

## Шаг 5 — направление сбросов

- `web/app.js`: `DISCARD_ROW = 6` и `discardOrder(discards, position)` — для
  `right` переворачивает каждый блок из 6;
- `web/styles.css`: `.discard-right .discards { direction: rtl; }` и
  `.discard-right .discards .tile { direction: ltr; }` — порядок столбцов.

## Что осталось (продолжение с этого места)

1. Визуальная проверка в браузере (`start.bat`) — шаг 6 закрыт только тестами.
2. Тесты-регрессии на `called_index`, `last_draw`, `discardOrder` — см.
   `04-next-steps.md`.
3. Удалить `unsloth-tmp/` после остановки `unsloth-studio.exe`.
