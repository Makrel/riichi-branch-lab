# Готовый код правок UI (пункты 1–3)

> **Статус: применено.** Код из этого документа уже внесён в `web/`.
> Сессия 2 исправила две вещи, которые здесь были неверны:
> 1. `return rest.map((tile, slot) => ... isSameTile(tile, called))` в п. 4 —
>    помечало как объявленные **все** одинаковые тайлы (в поне — все три).
>    Теперь используется `meld.called_index`. См. `02-table-ui-orientation.md`, п. 3.
> 2. Направление сбросов для правого игрока в п. 1 (было «сверху вниз» для
>    обеих боковых зон). Теперь — `discardOrder()` + `direction: rtl`.
>    См. `02-table-ui-orientation.md`, п. 4.
> Остальное (`.seat-body`, `.meld .tile.called`, список тестов в п. 6) —
> в силе. Документ хранится как история решения, править его не нужно.

Копировать в файлы как есть. Ничего из существующих селекторов и функций,
зафиксированных тестами, не удаляется.

## 1. `web/styles.css` — дискарды

Найти и заменить блок:

```css
.discards { display: grid; grid-template-columns: repeat(6, auto); gap: 2px; padding: 5px 6px; border-radius: 7px; background: #07131dcc; border: 1px solid #71869644; box-shadow: 0 4px 12px #0004; }
.discard-left .discards, .discard-right .discards { grid-template-columns: repeat(3, auto); }
.discards .tile { width: 25px; height: 35px; }
```

на:

```css
.discards { display: grid; grid-template-columns: repeat(6, auto); gap: 2px; padding: 5px 6px; border-radius: 7px; background: #07131dcc; border: 1px solid #71869644; box-shadow: 0 4px 12px #0004; }
/* боковые: 6 в ряд в системе координат игрока => 6 строк, набор колонками */
.discard-left .discards, .discard-right .discards {
  grid-template-columns: auto; grid-template-rows: repeat(6, auto); grid-auto-flow: column; }
.discards .tile { width: 25px; height: 35px; }
.discard-left .discards .tile, .discard-right .discards .tile { width: 35px; height: 25px; }
.discard-left .discards .tile img, .discard-right .discards .tile img {
  position: absolute; left: 50%; top: 50%; width: 25px; height: 35px; }
.discard-left .discards .tile img { transform: translate(-50%, -50%) rotate(90deg); }
.discard-right .discards .tile img { transform: translate(-50%, -50%) rotate(-90deg); }
```

И сдвинуть зоны (было 108px):

```css
.discard-left { left: 96px; top: 50%; transform: translateY(-50%); }
.discard-right { right: 96px; top: 50%; transform: translateY(-50%); }
```

## 2. `web/styles.css` — места и мельды

Добавить (и расширить места под мельды):

```css
.seat-bottom { width: min(88%, 760px); }
.seat-top { width: min(76%, 660px); }
.seat-body { display: flex; gap: 10px; }
.seat-bottom .seat-body { align-items: flex-end; justify-content: center; }
.seat-top .seat-body { flex-direction: row-reverse; align-items: flex-start; justify-content: center; }
.seat-left .seat-body, .seat-right .seat-body { flex-direction: column; gap: 4px; }
.seat-bottom .melds, .seat-top .melds { margin-top: 0; flex-wrap: nowrap; }
```

## 3. `web/styles.css` — повёрнутый объявленный тайл

Добавить в конец (существующий `.tile.called` оставить, но убрать `outline`):

```css
.meld .tile.called { outline: none; filter: drop-shadow(0 0 2px #d6b56e); }
/* низ/верх: рука вертикальна -> объявленный тайл горизонтален */
.seat-bottom .meld .tile.called, .seat-top .meld .tile.called { width: 43px; height: 31px; }
.seat-bottom .meld .tile.called img, .seat-top .meld .tile.called img {
  position: absolute; left: 50%; top: 50%; width: 31px; height: 43px;
  transform: translate(-50%, -50%) rotate(90deg); }
/* лево/право: рука уже повёрнута -> объявленный тайл возвращаем в вертикаль */
.seat-left .meld .tile.called, .seat-right .meld .tile.called { width: 31px; height: 43px; }
.seat-left .meld .tile.called img, .seat-right .meld .tile.called img {
  transform: translate(-50%, -50%); }
```

## 4. `web/app.js` — хелперы (добавить рядом с `tileElement`)

```js
const meldKind = (meld) => String(Array.isArray(meld.type) ? meld.type[0] : meld.type);
const isSameTile = (a, b) => Boolean(a) && Boolean(b) && a.key === b.key && a.red === b.red;

// Слот объявленного тайла: 0 = слева, 1 = в центре, 2 = справа.
// offset 3 = камича (слева), 2 = визави (центр), 1 = шимоча (справа).
function orderedMeldTiles(meld, player) {
  const tiles = meld.tiles.slice();
  const calledIndex = tiles.findIndex((tile) => isSameTile(tile, meld.called_tile));
  if (calledIndex < 0 || meld.called_from === null || meld.called_from === undefined) {
    return tiles.map((tile) => ({ tile, slot: null }));
  }
  const called = tiles[calledIndex];
  const rest = tiles.filter((_, index) => index !== calledIndex);
  const offset = (meld.called_from - player + 4) % 4;
  let slot = offset === 3 ? 0 : offset === 2 ? 1 : 2;
  if (meldKind(meld).startsWith("chi")) slot = 0; // чи всегда от камичи
  rest.splice(slot, 0, called);
  return rest.map((tile) => ({ tile, slot: isSameTile(tile, called) ? slot : null }));
}
```

## 5. `web/app.js` — `renderTable()`

Заменить блок с `const handNode = ...` до конца `if (hand.melds.length) { ... }` на:

```js
const handNode = el("div", "hand");
const reveal = $("show-hands").checked || player === state.focus;
if (reveal) {
  hand.tiles.forEach((tile) => {
    const isLast = hand.last_draw && hand.last_draw.key === tile.key && tile.red === hand.last_draw.red;
    handNode.append(tileElement(tile, isLast ? "last-draw" : ""));
  });
} else {
  for (let count = 0; count < hand.tiles.length; count += 1) handNode.append(backTile());
}

const body = el("div", "seat-body");
body.append(handNode);

if (hand.melds.length) {
  const melds = el("div", "melds");
  hand.melds.forEach((meld) => {
    const meldNode = el("div", "meld");
    orderedMeldTiles(meld, player).forEach(({ tile, slot }) => {
      const cls = slot === null ? "" : `called called-${["left", "mid", "right"][slot]}`;
      meldNode.append(tileElement(tile, cls));
    });
    melds.append(meldNode);
  });
  body.append(melds);
}
seat.append(body);
```

## 6. Тесты

Существующие `tests/test_visuals.py` должны остаться зелёными (проверяемые строки
не меняются). Добавить проверки новых правил:

```python
def test_side_discards_rotate_and_wrap_six(self):
    css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    self.assertIn(".discard-left .discards .tile img { transform: translate(-50%, -50%) rotate(90deg); }", css)
    self.assertIn(".discard-right .discards .tile img { transform: translate(-50%, -50%) rotate(-90deg); }", css)
    self.assertIn("grid-auto-flow: column;", css)

def test_meld_body_layout(self):
    css = (ROOT / "web" / "styles.css").read_text(encoding="utf-8")
    self.assertIn(".seat-top .seat-body { flex-direction: row-reverse", css)
    self.assertIn(".seat-bottom .seat-body { align-items: flex-end", css)

def test_called_tile_rotation_relative_to_hand(self):
    script = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    self.assertIn("orderedMeldTiles", script)
    self.assertIn("(meld.called_from - player + 4) % 4", script)
```

## Проверка вручную

1. Запустить `start.bat`, открыть игру, выставить `Игрок внизу = P1`.
2. Проверить: у P2 (справа) и P4 (слева) тайлы в дискарде повёрнуты и идут по 6.
3. Открыть раздачу с объявлениями (в тестовых играх есть чи и поны — см.
   `docs/02-table-ui-orientation.md`) и убедиться, что боковой тайл стоит
   на месте источника и повёрнут относительно руки.
4. Прогнать `python -m unittest discover tests`.
