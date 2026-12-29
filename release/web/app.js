const $ = (id) => document.getElementById(id);
const state = {
  games: [],
  game: null,
  round: 0,
  frame: 0,
  path: [],
  pathLabels: [],
  focus: 0,
  timeline: [],
  data: null,
  activeTab: "stats",
  blackTiles: false,
  useMortal: false,
  useMortalLive: false,
  mortalBranches: null,
  mortalLiveError: "",
  mortalLiveLoading: false,
  mortalLiveKey: "",
  mortalLiveRequest: 0,
  schoolDefs: [],
  metaSchoolDefs: [],
  stateDefs: [],
  thresholdSchema: [],
  thresholdDefaults: {},
  thresholdOverrides: {},
  compliance: null,
  complianceStale: false,
  tableZoom: 1,
};
let stateRequest = 0;
let loadingCount = 0;
let thresholdTimer = null;
let pathsResizeTimer = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

async function api(url, options = {}) {
  const response = await fetch(url, options);
  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error(`HTTP ${response.status}`);
  }
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

async function withLoading(task) {
  loadingCount += 1;
  $("loading").hidden = false;
  try {
    return await task();
  } finally {
    loadingCount -= 1;
    if (loadingCount === 0) $("loading").hidden = true;
  }
}

function toast(message, error = false) {
  const node = $("toast");
  node.textContent = message;
  node.className = `toast${error ? " error" : ""}`;
  node.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { node.hidden = true; }, 4200);
}

function formatNumber(value, digits = 0) {
  return Number(value || 0).toLocaleString("ru-RU", { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

function formatDelta(value) {
  const number = Number(value || 0);
  return `${number > 0 ? "+" : ""}${formatNumber(number)}`;
}

async function loadConfig() {
  const payload = await api("/api/thresholds");
  state.thresholdSchema = payload.schema;
  state.thresholdDefaults = payload.defaults;
  state.schoolDefs = payload.schools;
  state.metaSchoolDefs = payload.meta_schools || [];
  state.stateDefs = payload.states;
  renderThresholds();
  renderLegend();
  renderSchoolDescriptions();
}

function thresholdValue(key) {
  return state.thresholdOverrides[key] ?? state.thresholdDefaults[key];
}

function renderThresholds() {
  const grid = $("thresholds-grid");
  grid.replaceChildren();
  const groups = new Map();
  for (const item of state.thresholdSchema) {
    if (!groups.has(item.group)) groups.set(item.group, []);
    groups.get(item.group).push(item);
  }
  for (const [group, items] of groups) {
    const box = el("div", "threshold-group");
    box.append(el("h4", "", group));
    const list = el("div", "threshold-items");
    for (const item of items) {
      const label = el("label", "threshold-field");
      label.title = item.label;
      label.append(el("span", "", item.label));
      const input = document.createElement("input");
      input.type = "number";
      input.min = String(item.min);
      input.max = String(item.max);
      input.step = String(item.step);
      input.value = String(thresholdValue(item.key));
      input.dataset.key = item.key;
      input.addEventListener("change", () => {
        const value = Number(input.value);
        if (!Number.isFinite(value)) return;
        if (Math.abs(value - state.thresholdDefaults[item.key]) < 1e-9) delete state.thresholdOverrides[item.key];
        else state.thresholdOverrides[item.key] = value;
        updateThresholdStatus();
        markComplianceStale();
        clearTimeout(thresholdTimer);
        thresholdTimer = setTimeout(() => { if (state.game) withLoading(() => loadState()); }, 350);
      });
      label.append(input);
      list.append(label);
    }
    box.append(list);
    grid.append(box);
  }
  updateThresholdStatus();
}

function updateThresholdStatus() {
  const count = Object.keys(state.thresholdOverrides).length;
  $("thresholds-status").textContent = count ? `изменено: ${count}` : "значения исследования";
}

function resetThresholds() {
  state.thresholdOverrides = {};
  renderThresholds();
  markComplianceStale();
  if (state.game) withLoading(() => loadState());
}

function makeBadge(def, kind, extra = "") {
  const node = el("span", `${kind}-glyph ${extra}`.trim(), def.glyph);
  node.style.setProperty("--badge-color", def.color);
  return node;
}

function schoolBadge(def, extra = "") {
  const node = makeBadge(def, "school", extra);
  node.title = def.status ? `${def.name} · ${def.status}` : def.name;
  return node;
}

function stateBadge(def, extra = "") {
  const node = makeBadge(def, "state", extra);
  node.title = `${def.name}: ${def.description}`;
  return node;
}

function renderLegend() {
  const node = $("legend-items");
  node.replaceChildren();
  const schoolTitle = el("div", "legend-title", "Школы");
  node.append(schoolTitle);
  for (const def of state.schoolDefs) {
    const row = el("div", "legend-entry");
    row.append(schoolBadge(def));
    row.append(el("span", "", def.status ? `${def.name} · ${def.status}` : def.name));
    row.title = def.description;
    node.append(row);
  }
  if (state.metaSchoolDefs.length) {
    node.append(el("div", "legend-title", "Мета-школы (не реализовано)"));
    for (const def of state.metaSchoolDefs) {
      const row = el("div", "legend-entry");
      row.append(schoolBadge(def));
      row.append(el("span", "", `${def.name} · ${def.status || "не реализовано"}`));
      row.title = def.description;
      node.append(row);
    }
  }
  node.append(el("div", "legend-title", "Состояния"));
  for (const def of state.stateDefs) {
    const row = el("div", "legend-entry");
    row.append(stateBadge(def));
    row.append(el("span", "", def.name));
    node.append(row);
  }
}

function renderSchoolDescriptions() {
  const node = $("school-descriptions");
  if (!node) return;
  node.replaceChildren();
  node.append(el("h3", "", "Подробно о школах"));
  const groups = [
    ["Школы", state.schoolDefs],
    ["Мета-школы", state.metaSchoolDefs],
  ];
  for (const [title, defs] of groups) {
    if (!defs.length) continue;
    node.append(el("h4", "", title));
    for (const def of defs) {
      const details = document.createElement("details");
      details.className = "school-description";
      const summary = document.createElement("summary");
      summary.append(schoolBadge(def, "tiny"));
      summary.append(el("span", "", def.status ? `${def.name} · ${def.status}` : def.name));
      details.append(summary);
      details.append(el("p", "", def.long_description || def.description));
      node.append(details);
    }
  }
}

async function loadGames(selectFirst = true) {
  const payload = await api("/api/games");
  state.games = payload.games;
  renderGames();
  const unsupported = state.games.filter((game) => game.supported === false).length;
  $("header-status").textContent = `${state.games.length} записей${unsupported ? ` · ${unsupported} не поддерж.` : ""} · локальный сервер`;
  if (selectFirst && !state.game) {
    const firstSupported = state.games.find((game) => game.supported !== false);
    if (firstSupported) await selectGame(firstSupported.file);
  }
}

function renderGames() {
  const list = $("games-list");
  list.replaceChildren();
  $("games-count").textContent = state.games.length;
  if (!state.games.length) {
    list.append(el("div", "empty-state", "В папке games пока нет записей."));
    return;
  }
  for (const game of state.games) {
    const supported = game.supported !== false;
    const button = el("button", `game-item${state.game?.file === game.file ? " active" : ""}${supported ? "" : " unsupported"}`);
    button.type = "button";
    button.append(el("strong", "", game.names.filter(Boolean).join(" · ") || game.file));
    button.append(el("span", "", supported
      ? `${game.rounds.length} раундов · ${game.event_count} событий · ${game.config["ton-nan"] ? "тоннан" : "хантя"}`
      : `${game.unsupported_reason || "Формат не поддерживается"} · ${game.file}`));
    button.addEventListener("click", () => {
      if (!supported) {
        toast(game.unsupported_reason || "Этот лог не поддерживается.", true);
        return;
      }
      selectGame(game.file);
    });
    list.append(button);
  }
}

async function loadCompliance(force = false) {
  if (!state.game) return;
  const params = new URLSearchParams({ file: state.game.file });
  if (Object.keys(state.thresholdOverrides).length) params.set("thresholds", JSON.stringify(state.thresholdOverrides));
  if (force) params.set("refresh", "1");
  $("compliance-count").textContent = "…";
  $("compliance-note").textContent = "Считаю все ходы всех раздач…";
  $("compliance-list").replaceChildren();
  try {
    const payload = await api(`/api/compliance?${params.toString()}`);
    state.compliance = payload;
    state.complianceStale = false;
    renderCompliance();
  } catch (error) {
    state.compliance = null;
    $("compliance-count").textContent = "—";
    $("compliance-note").textContent = `Не удалось рассчитать: ${error.message}`;
  }
}

function complianceBadge(entry) {
  const node = el("span", "school-glyph", entry.glyph);
  node.style.setProperty("--badge-color", entry.color);
  node.title = entry.status ? `${entry.name} · ${entry.status}` : entry.name;
  return node;
}

function renderCompliance() {
  const payload = state.compliance;
  const list = $("compliance-list");
  list.replaceChildren();
  if (!payload) {
    $("compliance-count").textContent = "—";
    return;
  }
  const total = payload.players.reduce((sum, player) => sum + player.decisions, 0);
  $("compliance-count").textContent = `${total} ходов`;
  const source = payload.cached ? "кэш" : `рассчитано за ${Number(payload.elapsed || 0).toFixed(1)} с`;
  $("compliance-note").textContent = state.complianceStale
    ? "Пороги изменены — нажмите «Пересчитать»."
    : `Совпадение реального хода с лучшим ходом школы · ходы после риичи исключены · ${source}.`;
  const players = [...payload.players].sort((a, b) => a.player - b.player);
  for (const player of players) {
    const card = el("div", "compliance-player");
    const head = el("div", "compliance-player-head");
    head.append(el("span", "compliance-player-name", `P${player.player + 1} · ${player.name}`));
    head.append(el("span", "compliance-decisions", `${player.decisions} ходов`));
    card.append(head);
    if (!player.top?.length || !player.decisions) {
      card.append(el("div", "compliance-empty", "Нет размеченных решений."));
    } else {
      let index = 0;
      for (const school of player.top) {
        index += 1;
        const row = el("div", "compliance-row");
        row.append(el("span", "compliance-rank", String(index)));
        row.append(complianceBadge(school));
        const main = el("div", "compliance-main");
        const label = el("div", "compliance-label");
        label.append(el("span", "", school.status ? `${school.short} · ${school.status}` : school.short));
        label.append(el("strong", "", `${school.percent.toFixed(1)}%`));
        main.append(label);
        const bar = el("div", "compliance-bar");
        const fill = el("span");
        fill.style.width = `${Math.max(0, Math.min(100, school.percent))}%`;
        fill.style.background = school.color;
        bar.append(fill);
        main.append(bar);
        row.append(main);
        row.title = `${school.name}: лучший ход ${school.matches} из ${player.decisions} (${school.percent}%); допустимый ход ${school.accepted_percent}%`;
        card.append(row);
      }
    }
    list.append(card);
  }
}

function markComplianceStale() {
  if (!state.compliance) return;
  state.complianceStale = true;
  renderCompliance();
}

async function selectGame(file) {
  const summary = state.games.find((game) => game.file === file);
  if (summary && summary.supported === false) {
    toast(summary.unsupported_reason || "Этот лог не поддерживается.", true);
    return;
  }
  await withLoading(async () => {
    state.game = await api(`/api/game?file=${encodeURIComponent(file)}`);
    state.round = 0;
    state.frame = 0;
    state.path = [];
    state.pathLabels = [];
    state.focus = 0;
    state.data = null;
    state.compliance = null;
    state.complianceStale = false;
    $("profile-result").replaceChildren(el("div", "empty-state", "Профиль ещё не рассчитан."));
    renderGameMeta();
    renderGames();
    await Promise.all([loadTimeline(), loadCompliance()]);
  });
}

function renderGameMeta() {
  const game = state.game;
  if (!game) return;
  $("game-id").textContent = game.game_id;
  $("game-title").textContent = game.names.join(" · ");
  $("source-link").href = game.source_url;
  $("source-link").textContent = "Открыть оригинал на Tenhou";
  $("source-link").hidden = false;

  const focus = $("focus-select");
  focus.replaceChildren();
  game.names.forEach((name, player) => {
    const option = el("option", "", `P${player + 1} · ${name}`);
    option.value = String(player);
    focus.append(option);
  });
  focus.value = String(state.focus);

  const roundSelect = $("round-select");
  roundSelect.replaceChildren();
  const tabs = $("round-tabs");
  tabs.replaceChildren();
  game.rounds.forEach((round, index) => {
    const option = el("option", "", `${round.label}${round.honba ? ` · ${round.honba} хонба` : ""}`);
    option.value = String(index);
    roundSelect.append(option);
    const button = el("button", `round-tab${index === state.round ? " active" : ""}`, round.label);
    button.type = "button";
    button.dataset.round = String(index);
    tabs.append(button);
  });
  roundSelect.value = String(state.round);
}

async function setRound(index) {
  if (!state.game || index < 0 || index >= state.game.rounds.length) return;
  state.round = index;
  state.frame = 0;
  state.path = [];
  state.pathLabels = [];
  state.data = null;
  $("round-select").value = String(index);
  document.querySelectorAll(".round-tab").forEach((button) => {
    button.classList.toggle("active", Number(button.dataset.round) === index);
  });
  await loadTimeline();
}

async function loadTimeline() {
  if (!state.game) return;
  await withLoading(async () => {
    const payload = await api(`/api/timeline?file=${encodeURIComponent(state.game.file)}&round=${state.round}`);
    state.timeline = payload.frames;
    state.frame = Math.max(0, Math.min(state.frame, state.timeline.length - 1));
    renderTimeline();
    await loadState();
  });
}

async function loadState() {
  if (!state.game) return;
  const requestId = ++stateRequest;
  const params = new URLSearchParams({
    file: state.game.file,
    round: String(state.round),
    frame: String(state.frame),
  });
  if (state.path.length) params.set("path", state.path.join(","));
  if (state.useMortal) params.set("mortal", "1");
  if (Object.keys(state.thresholdOverrides).length) params.set("thresholds", JSON.stringify(state.thresholdOverrides));
  const payload = await api(`/api/state?${params.toString()}`);
  if (requestId !== stateRequest) return;
  state.data = payload;
  renderState();
}

function renderState() {
  if (!state.data) return;
  $("decision-title").textContent = state.data.description;
  $("branch-badge").className = `badge ${state.data.is_realized ? "fact" : "alt"}`;
  $("branch-badge").textContent = state.data.is_realized ? "ФАКТ" : "ВЕТКА";
  $("turn-badge").textContent = state.data.phase === "playing" ? `Ход P${state.data.current_player + 1}` : "Финал";
  const analysis = state.data.analysis;
  const stateDef = analysis ? state.stateDefs.find((item) => item.id === analysis.current_state) : null;
  const stateNode = $("state-badge");
  stateNode.replaceChildren();
  if (stateDef) {
    stateNode.append(stateBadge(stateDef, "inline"));
    stateNode.append(el("span", "", stateDef.name));
    const votes = analysis.state_votes?.[stateDef.id] ?? 0;
    stateNode.title = `${stateDef.description} · голосов школ: ${votes}/${Object.values(analysis.state_votes || {}).reduce((a, b) => a + b, 0)}`;
  } else {
    stateNode.textContent = "Состояние —";
    stateNode.title = "Для этого кадра режим не вычисляется";
  }
  renderTable();
  renderPaths();
  renderOptions();
  renderPath();
  renderResult();
  renderTimeline();
  maybeLoadMortalLive();
  if (state.activeTab === "log") renderLogEvents();
}

const tileSuitNames = { m: "Man", p: "Pin", s: "Sou" };
const tileHonorNames = { E: "Ton", S: "Nan", W: "Shaa", N: "Pei", P: "Haku", F: "Hatsu", C: "Chun" };

function tileAsset(tile) {
  const red = Boolean(tile.red) || tile.key.endsWith("r");
  const key = red ? tile.key.slice(0, -1) : tile.key;
  const name = tileHonorNames[key] || `${tileSuitNames[key[1]]}${key[0]}${red ? "-Dora" : ""}`;
  const variant = state.blackTiles ? "Black" : "Regular";
  return `/assets/tiles/${variant}/${name}.png`;
}

function refreshTileTheme() {
  const legendTile = $("legend-tile-image");
  if (legendTile) legendTile.src = tileAsset({ key: "5pr", red: true });
  if (!state.data) return;
  renderTable();
  renderPaths();
  renderOptions();
}

// Масштаб только стола: колесо мыши с Ctrl (или pinch на тачпаде) над
// .mahjong-table. Обычный Ctrl+колесо вне стола оставлен браузеру (масштаб
// всей страницы).
function setTableZoom(value) {
  state.tableZoom = Math.round(Math.max(0.6, Math.min(1.8, value)) * 100) / 100;
  const table = $("mahjong-table");
  if (table) table.style.zoom = String(state.tableZoom);
  const label = $("table-zoom");
  if (label) label.textContent = `масштаб ${Math.round(state.tableZoom * 100)}%`;
}

function tileElement(tile, extra = "") {
  const node = el("span", `tile ${extra}`.trim());
  const image = document.createElement("img");
  image.src = tileAsset(tile);
  image.alt = "";
  image.draggable = false;
  node.append(image);
  return node;
}

function backTile() {
  return el("span", "tile back");
}

const meldKind = (meld) => String(Array.isArray(meld.type) ? meld.type[0] : meld.type);
const isSameTile = (a, b) => Boolean(a) && Boolean(b) && a.key === b.key && a.red === b.red;

// Слот объявленного тайла: 0 = слева, 1 = в центре, 2 = справа.
// Смещение 3 = камича (слева), 2 = визави (центр), 1 = шимоча (справа).
// Чи возможно только от камичи, поэтому его тайл всегда слева.
//
// Объявленный тайл определяется по индексу (meld.called_index), а не по
// значению: в поне все три тайла одинаковые, и сравнение по ключу пометило бы
// как объявленные все три (из-за этого поворачивались все тайлы мельда).
function orderedMeldTiles(meld, player) {
  const tiles = meld.tiles.slice();
  let calledIndex = Number.isInteger(meld.called_index) ? meld.called_index : -1;
  if (calledIndex < 0 || calledIndex >= tiles.length) {
    calledIndex = tiles.findIndex((tile) => isSameTile(tile, meld.called_tile));
  }
  if (calledIndex < 0 || meld.called_from === null || meld.called_from === undefined) {
    return tiles.map((tile) => ({ tile, slot: null }));
  }
  const called = tiles[calledIndex];
  const rest = tiles.filter((_, index) => index !== calledIndex);
  const offset = (meld.called_from - player + 4) % 4;
  let slot = offset === 3 ? 0 : offset === 2 ? 1 : 2;
  if (meldKind(meld).startsWith("chi")) slot = 0;
  rest.splice(slot, 0, called);
  return rest.map((tile, index) => ({ tile, slot: index === slot ? slot : null }));
}

// Сбросы читаются слева-направо в системе координат их владельца, по 6 в ряд.
// Для левого игрока это сверху вниз по экрану (столбцы уходят к центру вправо),
// для правого — снизу вверх (столбцы уходят к центру влево). Порядок столбцов
// задаёт CSS (grid-auto-flow), здесь — порядок тайлов внутри столбцов.
const DISCARD_ROW = 6;

function discardOrder(discards, position) {
  const entries = [];
  for (let start = 0; start < discards.length; start += DISCARD_ROW) {
    const row = discards.slice(start, start + DISCARD_ROW);
    if (position === "right") row.reverse();
    row.forEach((tile, index) => {
      entries.push({
        tile,
        // Правый игрок читает столбец снизу вверх, поэтому неполный ряд
        // должен прижиматься к нижнему краю экрана, а не к верхнему.
        gridRow: position === "right" ? DISCARD_ROW + 1 - row.length + index : null,
        gridColumn: position === "right" ? Math.floor(start / DISCARD_ROW) + 1 : null,
      });
    });
  }
  return entries;
}

function renderWallBacks(node, count) {
  node.replaceChildren();
  for (let index = 0; index < count; index += 1) node.append(el("span", "wall-back"));
}

function renderTable() {
  const data = state.data;
  if (!data || !state.game) return;
  $("round-wind").textContent = data.round.label;
  $("wall-count").textContent = data.wall.live;
  $("honba").textContent = `хонба ${data.round.honba}`;
  $("kyotaku").textContent = `риичи ${data.round.kyotaku}`;

  const centerScores = $("center-scores");
  centerScores.replaceChildren();
  data.scores.forEach((score, player) => {
    const wind = "ESWN"[(player - data.round.oya + 4) % 4];
    const node = el("div", `center-score${player === data.current_player ? " active" : ""}`);
    node.append(el("span", "", wind));
    node.append(el("strong", "", formatNumber(score)));
    centerScores.append(node);
  });

  const dora = $("dora-row");
  dora.replaceChildren();
  data.dora_markers.forEach((tile) => dora.append(tileElement(tile, "mini")));

  const rightCount = Math.min(18, Math.ceil(data.wall.live / 2));
  const bottomCount = Math.min(18, Math.floor(data.wall.live / 2));
  renderWallBacks($("wall-right-backs"), rightCount);
  renderWallBacks($("wall-bottom-backs"), bottomCount);
  $("wall-right-label").textContent = String(rightCount);
  $("wall-bottom-label").textContent = String(bottomCount);

  document.querySelectorAll(".discard-zone").forEach((zone) => zone.replaceChildren());
  const order = [state.focus, (state.focus + 1) % 4, (state.focus + 2) % 4, (state.focus + 3) % 4];
  const positions = ["bottom", "right", "top", "left"];
  order.forEach((player, index) => {
    const hand = data.hands[player];
    const position = positions[index];
    const seat = document.querySelector(`.seat-${position}`);
    seat.className = `seat seat-${position}${player === data.current_player ? " seat-current" : ""}`;
    seat.replaceChildren();

    const header = el("div", "seat-header");
    const name = el("div", "seat-name", `P${player + 1} · ${hand.name}`);
    const meta = el("div", "seat-meta");
    const wind = "ESWN"[(player - data.round.oya + 4) % 4];
    meta.append(el("span", "seat-wind", wind));
    meta.append(el("span", "seat-score", formatNumber(data.scores[player])));
    if (hand.riichi) meta.append(el("span", "riichi-stick"));
    header.append(name, meta);
    seat.append(header);

    const handNode = el("div", "hand");
    const reveal = $("show-hands").checked || player === state.focus;
    if (reveal) {
      // Признак взятого тайла приходит на конкретном экземпляре (tile.last_draw),
      // поэтому выдвигается только он, даже если в руке есть такие же тайлы.
      hand.tiles.forEach((tile) => {
        handNode.append(tileElement(tile, tile.last_draw ? "last-draw" : ""));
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

    const zone = document.querySelector(`.discard-${position}`);
    if (hand.discards.length) {
      const discards = el("div", "discards");
      const latestTile = player === data.last_discard_player ? hand.discards[hand.discards.length - 1] : null;
      discardOrder(hand.discards, position).forEach(({ tile, gridRow, gridColumn }) => {
        const extra = [tile === latestTile ? "latest" : "", tile.riichi ? "riichi-discard" : ""].filter(Boolean).join(" ");
        const node = tileElement(tile, extra);
        if (gridRow !== null) {
          node.style.gridRow = String(gridRow);
          node.style.gridColumn = String(gridColumn);
        }
        discards.append(node);
      });
      zone.append(discards);
    }
  });

  $("table-note").textContent = $("show-hands").checked
    ? "Аналитический режим: все руки видны."
    : `Режим P${state.focus + 1}: руки соперников скрыты.`;
  $("scores-line").textContent = data.scores.map((score, player) => `P${player + 1} ${formatNumber(score)}`).join(" · ");
}

const PATH_ACTUAL_COLOR = "#9bb7c9";
const PATH_VIEW_COLOR = "#f0c96b";
const PATH_CALL_LABELS = {
  Chi: "чи", Pon: "пон", MinKan: "минкан", KaKan: "какан", AnKan: "анкан",
  chi: "чи", pon: "пон", kan: "кан", ankan: "анкан", ron: "рон", pass: "пас",
};

function pathChip(text, className = "", title = "") {
  const chip = el("span", `path-chip ${className}`.trim(), text);
  if (title) chip.title = title;
  return chip;
}

function placePathsPlayhead(canvas, index, label, className) {
  if (index < 0) return;
  const tile = canvas.querySelector(`[data-index="${index}"]`);
  if (!tile) return;
  const canvasRect = canvas.getBoundingClientRect();
  const rect = tile.getBoundingClientRect();
  const line = el("div", `paths-playhead ${className}`.trim());
  line.style.left = `${rect.left - canvasRect.left + rect.width / 2}px`;
  line.append(el("span", "", label));
  canvas.append(line);
}

function drawPathsOverlay(canvas, svg, paths) {
  const canvasRect = canvas.getBoundingClientRect();
  const width = Math.max(canvas.scrollWidth, canvasRect.width);
  const height = Math.max(canvas.scrollHeight, canvasRect.height);
  svg.setAttribute("width", String(width));
  svg.setAttribute("height", String(height));
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.replaceChildren();
  const pointForIndex = (wallIndex) => {
    const tile = canvas.querySelector(`[data-index="${wallIndex}"]`);
    if (!tile) return null;
    const rect = tile.getBoundingClientRect();
    return {
      index: wallIndex,
      x: rect.left - canvasRect.left + rect.width / 2,
      y: rect.top - canvasRect.top + rect.height / 2,
    };
  };
  const drawPolyline = (list, color, opacity, dashed, width = 1.6) => {
    if (list.length < 2) return;
    const polyline = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    polyline.setAttribute("points", list.map((point) => `${point.x},${point.y}`).join(" "));
    polyline.setAttribute("fill", "none");
    polyline.setAttribute("stroke", color);
    polyline.setAttribute("stroke-width", String(width));
    polyline.setAttribute("stroke-linecap", "round");
    polyline.setAttribute("stroke-linejoin", "round");
    polyline.setAttribute("opacity", String(opacity));
    if (dashed) polyline.setAttribute("stroke-dasharray", "5 4");
    svg.append(polyline);
  };
  const consumed = paths.actual?.consumed ?? 0;
  const actualPoints = (paths.draws || [])
    .slice()
    .sort((a, b) => a.wall_index - b.wall_index)
    .map((draw) => pointForIndex(draw.wall_index))
    .filter(Boolean);
  const actualPast = actualPoints.filter((point) => point.index < consumed);
  const actualFuture = actualPoints.filter((point) => point.index >= consumed);
  drawPolyline(actualPast, PATH_ACTUAL_COLOR, 0.55, false);
  if (actualFuture.length) {
    const bridge = actualPast.length ? [actualPast[actualPast.length - 1], ...actualFuture] : actualFuture;
    drawPolyline(bridge, PATH_ACTUAL_COLOR, 0.2, true, 1.2);
  }
  if (paths.view?.path?.length) {
    const viewPoints = [];
    const addViewPoint = (index) => {
      if (!Number.isInteger(index)) return;
      const point = pointForIndex(index);
      if (point && !viewPoints.some((item) => item.index === index)) viewPoints.push(point);
    };
    if (paths.view.start_draw) addViewPoint(paths.view.start_draw.wall_index);
    for (const draw of paths.view.branch_draws || []) addViewPoint(draw.wall_index);
    const nextIndex = paths.view.consumed;
    if (!paths.view.terminal && Number.isInteger(nextIndex) && nextIndex < (paths.initial?.length || 0)) {
      addViewPoint(nextIndex);
    }
    viewPoints.sort((a, b) => a.index - b.index);
    drawPolyline(viewPoints, PATH_VIEW_COLOR, 0.9, true, 1.8);
  }
}

function renderPaths() {
  const canvas = $("player-paths");
  const status = $("paths-status");
  const notes = $("paths-notes");
  canvas.replaceChildren();
  status.replaceChildren();
  notes.replaceChildren();
  const paths = state.data?.paths;
  if (!paths || !paths.available) {
    canvas.append(el("div", "paths-empty", "Для этой раздачи пути стены недоступны."));
    return;
  }
  const initial = paths.initial || [];
  const total = initial.length;
  const drawsByIndex = new Map((paths.draws || []).map((draw) => [draw.wall_index, draw]));
  const viewDrawsByIndex = new Map((paths.view?.branch_draws || []).map((draw) => [draw.wall_index, draw]));
  const actual = paths.actual || {};
  const view = paths.view || {};
  const actualCurrent = actual.consumed > 0 ? actual.consumed - 1 : -1;
  const viewCurrent = view.consumed > 0 ? view.consumed - 1 : -1;
  const viewHasBranch = (view.path || []).length > 0;
  const prediction = paths.prediction || {};
  const starWall = Number.isInteger(prediction.star_wall) ? prediction.star_wall : null;
  const predictedCall = prediction.call || {};
  const predictedKind = PATH_CALL_LABELS[predictedCall.kind] || predictedCall.kind || "объявление";

  status.append(pathChip(
    `Факт: P${(actual.player ?? 0) + 1} · стена ${actual.consumed}/${total}${actual.terminal ? " · завершено" : ""}`,
    "actual",
    actual.description || "",
  ));
  const branchLabel = viewHasBranch ? ` · ${state.pathLabels.join(" → ")}` : " · совпадает с фактом до кадра";
  status.append(pathChip(
    `Просмотр: P${(view.player ?? 0) + 1} · стена ${view.consumed}/${total}${branchLabel}${view.terminal ? " · завершено" : ""}`,
    viewHasBranch ? "branch" : "",
  ));

  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.classList.add("paths-svg");
  canvas.append(svg);

  for (let lineIndex = 0; lineIndex < 4; lineIndex += 1) {
    const line = el("div", "wall-line");
    const basePlayer = ((paths.dealer ?? 0) + lineIndex) % 4;
    const label = el("div", "wall-line-label");
    label.append(el("span", `legend-dot p${basePlayer}`, `P${basePlayer + 1}`));
    label.append(el("span", "", `линия ${lineIndex + 1}`));
    const track = el("div", "wall-line-track");
    track.style.gridTemplateColumns = `repeat(${total}, 24px)`;
    for (let wallIndex = 0; wallIndex < total; wallIndex += 1) {
      if (wallIndex % 4 !== lineIndex) {
        track.append(el("span", "path-empty"));
        continue;
      }
      const tile = initial[wallIndex];
      const tileNode = tileElement({ key: tile.key, red: tile.red }, "path-tile");
      tileNode.dataset.index = String(wallIndex);
      const draw = drawsByIndex.get(wallIndex);
      if (draw) {
        tileNode.classList.add(`owner-${draw.player}`);
        tileNode.classList.add(wallIndex < actual.consumed ? "past" : "future");
        const owner = el("span", "path-owner");
        owner.title = `P${draw.player + 1}: взятие ${wallIndex + 1}${draw.event_index > actual.event_index ? " (будет)" : ""}`;
        tileNode.append(owner);
      } else {
        tileNode.classList.add("future");
      }
      const viewDraw = viewDrawsByIndex.get(wallIndex);
      if (viewDraw) {
        const viewOwner = el("span", `path-owner view view-owner-${viewDraw.player}`);
        viewOwner.title = `Пользовательский путь: P${viewDraw.player + 1}, взятие ${wallIndex + 1}`;
        tileNode.append(viewOwner);
      }
      if (wallIndex === viewCurrent) tileNode.classList.add("current");
      if (wallIndex === view.consumed && view.consumed < total) tileNode.classList.add("next");
      if (wallIndex === actualCurrent && wallIndex !== viewCurrent) tileNode.classList.add("actual-current");
      if (starWall !== null && viewCurrent >= 0
        && wallIndex >= Math.min(viewCurrent, starWall)
        && wallIndex <= Math.max(viewCurrent, starWall)) {
        tileNode.classList.add("predicted");
      }
      if (starWall !== null && wallIndex === starWall) {
        const star = el("span", "path-star", "★");
        star.title = predictedCall.player !== undefined && predictedCall.player !== null
          ? `Вероятно: P${predictedCall.player + 1} ${predictedKind} после этого взятия`
          : "Вероятное объявление после этого взятия";
        tileNode.append(star);
      }
      const branchStep = viewDraw && Number.isInteger(viewDraw.path_index) ? viewDraw.path_index : null;
      const inBranch = state.path.length > 0;
      let clickAction = null;
      let clickTitle = "";
      if (inBranch) {
        if (branchStep !== null) {
          if (branchStep < state.path.length) {
            clickAction = () => navigateWithinBranch(branchStep);
            clickTitle = `P${viewDraw.player + 1}: взятие ветки ${wallIndex + 1} · вернуться к ходу ${branchStep} ветки`;
          } else {
            clickTitle = `P${viewDraw.player + 1}: текущее взятие ветки`;
          }
        } else if (draw && Number.isInteger(draw.frame) && draw.frame < state.frame) {
          clickAction = () => navigateToWallFrame(draw.frame);
          clickTitle = `P${draw.player + 1}: взятие ${wallIndex + 1} · перейти к фактическому кадру ${draw.frame + 1}`;
        }
      } else if (draw && Number.isInteger(draw.frame)) {
        clickAction = () => navigateToWallFrame(draw.frame);
        clickTitle = `P${draw.player + 1}: взятие ${wallIndex + 1}${draw.event_index > actual.event_index ? " (ещё не случилось)" : ""} · перейти к кадру ${draw.frame + 1}`;
      }
      if (clickAction) {
        tileNode.classList.add("clickable");
        tileNode.title = clickTitle;
        tileNode.addEventListener("click", clickAction);
      } else if (clickTitle) {
        tileNode.title = clickTitle;
      }
      track.append(tileNode);
    }
    line.append(label, track);
    canvas.append(line);
  }

  placePathsPlayhead(canvas, viewCurrent, viewHasBranch ? "ветка" : "сейчас", viewHasBranch ? "branch" : "");
  if (actualCurrent !== viewCurrent && actualCurrent >= 0) {
    placePathsPlayhead(canvas, actualCurrent, "факт", "actual");
  }
  drawPathsOverlay(canvas, svg, paths);

  const actualEvent = actual.event_index ?? Number.MAX_SAFE_INTEGER;
  for (const call of paths.calls || []) {
    const future = call.event_index > actualEvent;
    const labelText = `P${call.player + 1} ${PATH_CALL_LABELS[call.kind] || call.kind}${call.shift ? " · сдвиг" : " · без сдвига"} · стена ${call.wall_index}`;
    notes.append(pathChip(labelText, `actual${future ? " future-call" : ""}`, future ? "Ещё не случилось в фактической партии" : "Фактическое объявление"));
  }
  for (const call of (view.calls || []).filter((item) => item.actual === false)) {
    notes.append(pathChip(
      `ветка: P${(call.player ?? 0) + 1} ${PATH_CALL_LABELS[call.kind] || call.kind} · сдвиг · стена ${call.wall_index}`,
      "branch",
      "Объявление в выбранной ветке просмотра",
    ));
  }
  for (const draw of paths.rinshan || []) {
    const future = draw.event_index > actualEvent;
    notes.append(pathChip(
      `P${draw.player + 1} риншан · ${draw.key}`,
      `rinshan${future ? " future-call" : ""}`,
      "Взятие из мёртвой стены; на линии не входит",
    ));
  }
  for (const win of paths.wins || []) {
    const text = win.player === null || win.player === undefined
      ? "пересдача"
      : `P${win.player + 1} ${win.kind === "ron" ? "рон" : "цумо"}`;
    notes.append(pathChip(text, `win${win.event_index > actualEvent ? " future-call" : ""}`));
  }
  if (view.terminal && !actual.terminal) {
    notes.append(pathChip("ветка: раздача завершена", "branch"));
  }
  if (viewHasBranch) {
    notes.append(pathChip("ветка: дальнейшие взятия не симулированы", "branch", "Показаны фактические будущие взятия; выбранная ветка — до текущего решения"));
  }
  if (starWall !== null && !view.terminal) {
    const label = `вероятное объявление: P${(predictedCall.player ?? 0) + 1} ${predictedKind} · стена ${starWall + 1}`;
    notes.append(pathChip(label, "branch", "Ходы от текущего до этого взятия предопределены лучшими ходами школ; затенение снято"));
  }
}

function scoreClass(value) {
  if (value >= 75) return "score-high";
  if (value >= 50) return "score-mid";
  return "score-low";
}

function optionTile(key) {
  if (!key) return null;
  return tileElement({ key, red: key.endsWith("r") }, "option-tile");
}

const MAX_SCHOOL_MARKS = 4;

function optionEvaluations(option) {
  const payload = option.payload || {};
  if (payload.evaluations?.length) return payload.evaluations;
  return payload.evaluation ? [payload.evaluation] : [];
}

function optionBadges(option) {
  const evaluations = optionEvaluations(option);
  const marks = el("div", "option-marks");
  if (!evaluations.length) return marks;
  const stateBox = el("div", "option-states");
  const schoolBox = el("div", "option-schools");
  const currentState = state.data.analysis?.current_state;
  const stateBest = new Set(evaluations.flatMap((evaluation) => evaluation.state_best || []));
  const stateAllowed = new Set(evaluations.flatMap((evaluation) => evaluation.state_allowed || []));
  for (const def of state.stateDefs) {
    if (!stateBest.has(def.id)) continue;
    const badge = stateBadge(def);
    badge.title = `Состояние «${def.name}» (не школа): лучший ход в этом состоянии. ${def.description}`;
    stateBox.append(badge);
  }
  if (currentState && stateAllowed.has(currentState) && !stateBest.has(currentState)) {
    const def = state.stateDefs.find((item) => item.id === currentState);
    if (def) {
      const badge = stateBadge(def, "muted");
      badge.title = `Состояние «${def.name}»: ход допустим в текущем состоянии`;
      stateBox.append(badge);
    }
  }
  const bestIds = new Set(evaluations.flatMap((evaluation) => evaluation.best_schools || []));
  const bestDefs = state.schoolDefs.filter((def) => bestIds.has(def.id));
  const chosen = [];
  const families = new Set();
  for (const def of bestDefs) {
    if (chosen.length >= MAX_SCHOOL_MARKS) break;
    if (families.has(def.family)) continue;
    chosen.push(def);
    families.add(def.family);
  }
  for (const def of bestDefs) {
    if (chosen.length >= MAX_SCHOOL_MARKS) break;
    if (!chosen.includes(def)) chosen.push(def);
  }
  for (const def of chosen) {
    const badge = schoolBadge(def);
    const verdict = evaluations.map((evaluation) => evaluation.schools?.[def.id]).find(Boolean);
    badge.title = `${def.name}: ${verdict?.reason || "лучший ход"}`;
    schoolBox.append(badge);
  }
  const hidden = bestDefs.filter((def) => !chosen.includes(def));
  if (hidden.length) {
    const more = el("span", "more-badge", `+${hidden.length}`);
    more.title = hidden.map((def) => def.name).join(" · ");
    schoolBox.append(more);
  }
  const reference = evaluations
    .map((evaluation) => evaluation.reference)
    .find((item) => item && /mortal/i.test(String(item.model || "")));
  if (reference && Number(reference.rank) === 1) {
    const badge = el("span", "reference-badge", "M");
    badge.title = `${reference.model}: Q ${formatNumber(reference.ev, 2)}; регрет ${formatNumber(reference.regret, 2)}; ранг ${reference.rank}/${reference.options}`;
    marks.append(badge);
  }
  const liveBranch = (state.mortalBranches?.branches || [])
    .find((branch) => branch.option === option.id);
  if (liveBranch && !liveBranch.skipped) {
    const badge = el("span", "live-badge", "L");
    badge.title = `Mortal live: ${liveBranchBest(liveBranch) || "Q получен"}`;
    marks.append(badge);
  }
  marks.append(stateBox, schoolBox);
  return marks;
}

function optionWeight(option) {
  const evaluations = optionEvaluations(option);
  if (!evaluations.length) return -1;
  const schools = new Set(evaluations.flatMap((evaluation) => evaluation.best_schools || [])).size;
  const states = new Set(evaluations.flatMap((evaluation) => evaluation.state_best || [])).size;
  return schools * 100 + states * 20;
}

function renderOptions() {
  const list = $("options-list");
  list.replaceChildren();
  const options = state.data.options || [];
  $("option-count").textContent = options.length;
  if (!options.length) {
    list.append(el("div", "empty-state", state.data.result ? "Ветка завершена. Результат показан ниже." : "Нет доступных действий."));
    renderEvaluation(options);
    return;
  }
  const sorted = options.some((option) => option.payload?.evaluation)
    ? [...options].sort((a, b) => optionWeight(b) - optionWeight(a))
    : options;
  sorted.forEach((option) => {
    const button = el("button", `option-button${state.data.is_realized && option.id === state.data.realized_option ? " realized" : ""}`);
    button.type = "button";
    const main = el("div", "option-main");
    const actor = option.actor ?? option.actors?.[0];
    if (actor !== null && actor !== undefined && !option.label.startsWith(`P${actor + 1}`)) {
      main.append(el("span", "actor-chip", option.actors?.length > 1 ? option.actors.map((value) => `P${value + 1}`).join("+") : `P${actor + 1}`));
    }
    const tile = optionTile(option.tile);
    if (tile) main.append(tile);
    main.append(el("span", "option-label", option.label));
    button.append(main);
    button.append(optionBadges(option));
    if (state.data.is_realized && option.id === state.data.realized_option) button.append(el("span", "badge fact", "ФАКТ"));
    button.addEventListener("click", () => chooseOption(option));
    list.append(button);
  });
  renderEvaluation(options);
}

const VERDICT_GLYPH = { best: "★", allowed: "✓", risky: "△", forbidden: "✕" };
const VERDICT_VALUE = { best: 3, allowed: 2, risky: 1, forbidden: 0 };

function dangerClass(danger) {
  if (danger >= 11) return "danger-high";
  if (danger >= 7) return "danger-mid";
  return "danger-low";
}

function evaluationRating(evaluation) {
  const schools = Object.values(evaluation.schools || {});
  const sum = schools.reduce((total, verdict) => total + (VERDICT_VALUE[verdict.verdict] ?? 0), 0);
  return sum + (evaluation.best_schools || []).length * 4;
}

function evaluationRows(options) {
  const rows = [];
  for (const option of options) {
    const payload = option.payload || {};
    if (payload.evaluations?.length) {
      for (const evaluation of payload.evaluations) {
        if (evaluation.criteria) rows.push({ option, evaluation });
      }
    } else if (payload.evaluation?.criteria) {
      rows.push({ option, evaluation: payload.evaluation });
    }
  }
  return rows;
}

function evaluationMoveLabel(option, evaluation) {
  const actor = evaluation.actor;
  if (evaluation.criteria?.kind === "pass") return `P${actor + 1} · пас`;
  if (actor === undefined || actor === null) return option.label;
  if (option.label.startsWith(`P${actor + 1}`)) return option.label;
  return `P${actor + 1} · ${option.label}`;
}

function renderEvaluation(options) {
  const node = $("evaluation-table");
  const title = $("evaluation-title");
  const rows = evaluationRows(options);
  const referenceModels = new Set(
    rows
      .map((row) => row.evaluation.reference?.model)
      .filter(Boolean)
      .map(String),
  );
  const mortalModel = [...referenceModels].find((model) => /mortal/i.test(model));
  const mortal = state.data?.mortal || {};
  const status = $("reference-status");
  if (status) {
    status.className = "reference-status";
    if (!mortal.requested) {
      status.textContent = "reference: akochan proxy";
    } else if (!state.data?.is_realized) {
      status.textContent = "Mortal: только фактический кадр; альтернативная ветка — Phase 3";
      status.classList.add("warn");
    } else if (mortalModel) {
      status.textContent = `reference: ${mortalModel}`;
      status.classList.add("mortal");
    } else if (mortal.available) {
      status.textContent = "Mortal sidecar есть, но Q для этого кадра не найдены — proxy";
      status.classList.add("warn");
    } else {
      status.textContent = "Mortal sidecar не найден — proxy";
      status.classList.add("warn");
    }
  }
  if (title) {
    title.textContent = `Оценки ходов · ${state.schoolDefs.length} школ${mortalModel ? ` · ${mortalModel}` : ""}`;
  }
  node.replaceChildren();
  $("evaluation-count").textContent = rows.length ? `оценок: ${rows.length}` : "";
  if (!rows.length) {
    node.append(el("div", "empty-state", "Оценки появятся на кадре выбора сброса или объявления."));
    return;
  }
  const table = el("table", "eval-table");
  const head = el("thead");
  const headRow = el("tr");
  const baseHeaders = [
    { label: "Ход", cls: "move-head" },
    { label: "Шантен", cls: "col-shanten" },
    { label: "Укэирэ", cls: "col-ukeire" },
    { label: "Цена\nмин.", cls: "header-wrap col-price" },
    { label: "Потен\nциал", cls: "header-wrap col-potential" },
    { label: "Форма", cls: "col-form" },
    { label: "Безо\nпасность", cls: "header-wrap col-safety" },
    { label: "Анпай", cls: "col-safe" },
    { label: "Угроза", cls: "col-threat" },
    { label: "Место+очки", cls: "place-head" },
    { label: "EV\nрегрет", cls: "header-wrap col-regret" },
    { label: "Mortal", cls: "header-wrap col-mortal" },
  ];
  for (const header of baseHeaders) {
    headRow.append(el("th", header.cls, header.label));
  }
  for (const def of state.schoolDefs) {
    const th = el("th", "school-head");
    th.append(schoolBadge(def, "tiny"));
    th.append(el("span", "school-head-name", def.short));
    th.title = `${def.name} — ${def.description}${def.status ? ` · ${def.status}` : ""}`;
    headRow.append(th);
  }
  headRow.append(el("th", "spacer"));
  head.append(headRow);
  table.append(head);
  const body = el("tbody");
  const sorted = [...rows].sort((a, b) => evaluationRating(b.evaluation) - evaluationRating(a.evaluation)
    || a.evaluation.criteria.shanten - b.evaluation.criteria.shanten
    || b.evaluation.criteria.ukeire - a.evaluation.criteria.ukeire);
  sorted.forEach(({ option, evaluation }) => {
    const criteria = evaluation.criteria;
    const row = el("tr", state.data.is_realized && option.id === state.data.realized_option ? "realized-row" : "");
    const move = el("td", "move-cell");
    move.append(el("div", "", evaluationMoveLabel(option, evaluation)));
    if (evaluation.notes?.length) move.append(el("small", "", evaluation.notes.slice(0, 3).join(" · ")));
    row.append(move);
    const shantenLabel = criteria.kind === "tsumo" ? "цумо"
      : (criteria.kind === "ankan" || criteria.kind === "kan") && criteria.shanten < 0 ? "цумо"
        : criteria.shanten < 0 ? "рон" : criteria.shanten;
    row.append(el("td", "", shantenLabel));
    const ukeire = el("td", "", `${criteria.ukeire}`);
    ukeire.append(el("small", "", `${criteria.ukeire_kinds} видов`));
    row.append(ukeire);
    const price = el("td", "", formatNumber(criteria.min_points));
    price.append(el("small", "", `${criteria.min_han} хан`));
    price.title = "Оценка минимальной гарантированной цены руки";
    row.append(price);
    const potential = el("td", "", formatNumber(criteria.pot_points));
    potential.append(el("small", "", `${criteria.pot_han} хан`));
    potential.title = "Потенциал яку, дор и формы";
    row.append(potential);
    const formLabel = criteria.kind === "pass" ? "пас"
      : criteria.kind === "ron" ? "рон"
        : criteria.kind === "tsumo" ? "цумо"
          : (criteria.kind === "ankan" || criteria.kind === "kan") ? "кан"
            : (criteria.form_good ? "хор." : "слаб.");
    const form = el("td", criteria.form_good ? "form-good" : "form-bad", formLabel);
    form.title = criteria.wait;
    row.append(form);
    const safety = el("td", dangerClass(criteria.danger), criteria.safety_rank);
    safety.append(el("small", "", `${criteria.danger.toFixed(1)}%`));
    safety.title = criteria.kind === "tsumo" || criteria.kind === "ron" ? "Немедленная победа"
      : criteria.kind === "ankan" || criteria.kind === "kan" ? "Оценка пути после кана: безопасность лучшего сброса после риншана"
        : criteria.kind === "chi" || criteria.kind === "pon" || criteria.kind === "pass" ? "Риск открытой руки"
          : "Ранг безопасности RB1 и оценка вероятности наброса";
    row.append(safety);
    row.append(el("td", "", criteria.safe_reserve));
    row.append(el("td", "threat-cell", criteria.threat));
    row.append(el("td", "place-cell", criteria.place));
    const reference = evaluation.reference;
    const regretCell = el("td", "regret-cell", "—");
    if (reference && Number.isFinite(Number(reference.regret))) {
      const regret = Number(reference.regret);
      regretCell.textContent = `${regret > 0 ? "+" : ""}${regret.toFixed(0)}`;
      regretCell.classList.add(regret <= 0.5 ? "regret-good" : regret <= 3 ? "regret-mid" : "regret-bad");
      regretCell.title = `Эталон ${reference.model}: EV ${formatNumber(reference.ev)}, лучший ${formatNumber(reference.best_ev)}, регрет ${formatNumber(reference.regret)}; место ${reference.rank}/${reference.options}, голосов школ ${(Number(reference.vote_share) * 100).toFixed(0)} %`;
      if (Number(reference.rank) === 1) row.classList.add("reference-best");
    }
    row.append(regretCell);
    const mortalVerdict = reference?.verdict;
    const mortalCell = el(
      "td",
      `mortal-verdict-cell${mortalVerdict ? ` verdict-${mortalVerdict}` : ""}`,
      mortalVerdict ? (VERDICT_GLYPH[mortalVerdict] || "—") : "—",
    );
    if (mortalVerdict) {
      mortalCell.title = `Mortal: ${mortalVerdict}; regret ${formatNumber(reference.regret, 2)} (порог allowed ${formatNumber(reference.thresholds?.allowed, 2)}, risky ${formatNumber(reference.thresholds?.risky, 2)})`;
    } else {
      mortalCell.title = "Mortal reference недоступен для этого решения";
    }
    row.append(mortalCell);
    for (const def of state.schoolDefs) {
      const verdict = evaluation.schools?.[def.id];
      if (!verdict) {
        row.append(el("td", "verdict-cell verdict-forbidden", "—"));
        continue;
      }
      const cell = el("td", `verdict-cell verdict-${verdict.verdict}`, VERDICT_GLYPH[verdict.verdict] || "—");
      cell.title = `${def.name}: ${verdict.reason} (режим ${verdict.mode}, счёт ${verdict.score})`;
      row.append(cell);
    }
    row.append(el("td", "spacer"));
    body.append(row);
  });
  table.append(body);
  node.append(table);
}

function liveOptionLabel(optionId) {
  const parts = String(optionId || "").split(":");
  if (parts[0] === "turn" && parts.length >= 3) {
    const actor = Number(parts[1]);
    return `P${Number.isFinite(actor) ? actor + 1 : "?"} · ${parts[2]}${parts[3] ? ` ${parts[3]}` : ""}`;
  }
  if (parts[0] === "call") {
    const rawActor = Number(parts[2]);
    const actor = Number.isInteger(rawActor) ? `P${rawActor + 1} · ` : "";
    return `${actor}${parts[1] || "call"}${parts[3] ? ` ${parts[3]}` : ""}`;
  }
  return String(optionId || "—");
}

function liveBranchBest(branch) {
  const answers = [];
  for (const [actor, options] of Object.entries(branch.options || {})) {
    const entries = Object.entries(options || {}).filter(([, item]) => item && Number.isFinite(Number(item.q)));
    if (!entries.length) continue;
    entries.sort((a, b) => Number(b[1].q) - Number(a[1].q));
    const [id, item] = entries[0];
    answers.push(`P${Number(actor) + 1}: ${liveOptionLabel(id)} · Q ${formatNumber(item.q, 2)}`);
  }
  return answers.join("; ");
}

function clearMortalLive() {
  state.mortalBranches = null;
  state.mortalLiveError = "";
  state.mortalLiveLoading = false;
  state.mortalLiveKey = "";
  state.mortalLiveRequest += 1;
  renderMortalLive();
}

function maybeLoadMortalLive() {
  if (!state.useMortalLive) {
    clearMortalLive();
    return;
  }
  const data = state.data;
  if (!data) {
    clearMortalLive();
    return;
  }
  if (data.is_realized !== true || data.frame_kind !== "turn") {
    state.mortalBranches = null;
    state.mortalLiveError = "Mortal live доступен только для фактического кадра текущего хода";
    state.mortalLiveLoading = false;
    state.mortalLiveRequest += 1;
    renderMortalLive();
    return;
  }
  const key = `${state.game?.file || ""}:${state.round}:${state.frame}`;
  if (state.mortalLiveKey === key && (state.mortalLiveLoading || state.mortalBranches || state.mortalLiveError)) return;
  state.mortalLiveKey = key;
  state.mortalBranches = null;
  state.mortalLiveError = "";
  state.mortalLiveLoading = true;
  state.mortalLiveRequest += 1;
  renderMortalLive();
  loadMortalLive(key, state.mortalLiveRequest);
}

async function loadMortalLive(key, requestId) {
  if (!state.game) return;
  try {
    const params = new URLSearchParams({
      file: state.game.file,
      round: String(state.round),
      frame: String(state.frame),
    });
    const payload = await api(`/api/mortal/branches?${params.toString()}`);
    if (requestId !== state.mortalLiveRequest || key !== state.mortalLiveKey) return;
    state.mortalBranches = payload;
    state.mortalLiveLoading = false;
    renderMortalLive();
    renderOptions();
  } catch (error) {
    if (requestId !== state.mortalLiveRequest || key !== state.mortalLiveKey) return;
    state.mortalBranches = null;
    state.mortalLiveLoading = false;
    state.mortalLiveError = error.message;
    renderMortalLive();
  }
}

function renderMortalLive() {
  const panel = $("mortal-live-panel");
  if (!panel) return;
  const status = $("mortal-live-status");
  const body = $("mortal-live-body");
  panel.hidden = !state.useMortalLive;
  if (!state.useMortalLive) return;
  body.replaceChildren();
  if (state.mortalLiveLoading) {
    status.textContent = "считаю 14 веток…";
    body.append(el("div", "empty-state", "Mortal live: батч веток выполняется в фоновом worker."));
    return;
  }
  if (state.mortalLiveError) {
    status.textContent = "недоступно";
    body.append(el("div", "empty-state", state.mortalLiveError));
    return;
  }
  const branches = state.mortalBranches?.branches || [];
  if (!branches.length) {
    status.textContent = state.mortalBranches?.skipped || "нет веток";
    return;
  }
  status.textContent = `${branches.length} веток · ${state.mortalBranches.model || "Mortal"}`;
  const currentOptions = new Map((state.data?.options || []).map((option) => [option.id, option]));
  for (const branch of branches) {
    const row = el("div", "mortal-live-row");
    const move = currentOptions.get(branch.option)?.label || liveOptionLabel(branch.option);
    row.append(el("div", "mortal-live-move", branch.option ? move : "—"));
    const answer = el("div", "mortal-live-answer");
    if (branch.skipped) {
      answer.append(el("span", "muted", branch.skipped));
    } else {
      const best = liveBranchBest(branch);
      answer.append(el("span", "", best || "Q не получен"));
      if (branch.call_window) answer.append(el("small", "muted", " · call window"));
    }
    row.append(answer);
    body.append(row);
  }
}

async function chooseOption(option) {
  if (!state.data || state.data.phase !== "playing") return;
  state.path.push(option.id);
  state.pathLabels.push(option.label);
  await withLoading(() => loadState());
}

function renderPath() {
  const node = $("branch-path");
  node.replaceChildren();
  if (!state.path.length) {
    node.append(el("span", "badge fact", "Фактическая ветка"));
    return;
  }
  state.pathLabels.forEach((label, index) => {
    const chip = el("span", "path-chip", `${index + 1}. ${label}`);
    node.append(chip);
  });
}

async function resetBranch() {
  state.path = [];
  state.pathLabels = [];
  await withLoading(() => loadState());
}

async function copyBranch() {
  const text = state.pathLabels.length ? state.pathLabels.join(" → ") : "Фактическая ветка";
  try {
    await navigator.clipboard.writeText(text);
    toast("Путь скопирован.");
  } catch {
    toast(text);
  }
}

function renderResult() {
  const card = $("result-card");
  const result = state.data.result;
  if (!result) {
    card.hidden = true;
    card.replaceChildren();
    return;
  }
  card.hidden = false;
  card.replaceChildren();
  const draw = Boolean(result.ryuukyoku);
  const winners = result.winners || [];
  card.append(el("h3", "", draw ? "Пересдача" : winners.length > 1 ? "Множественный рон" : "Завершение раздачи"));
  let outcome = "Нейтрально (без выплат)";
  if (winners.includes(state.focus)) outcome = "Победа";
  else if (draw) outcome = "Пересдача";
  else if (state.data.last_discard_player === state.focus) outcome = "Сброс в победу";
  card.append(el("p", "", `P${state.focus + 1}: ${outcome}`));
  card.append(el("div", "result-score", `${formatDelta(result.deltas[state.focus])} очков`));
  (result.win_details || []).forEach((detail) => {
    const yaku = detail.yaku.map((item) => `${item.name}${item.han > 1 ? ` ×${item.han}` : ""}`).join(", ");
    const dora = [];
    if (detail.dora) dora.push(`дора ×${detail.dora}`);
    if (detail.aka) dora.push(`красные ×${detail.aka}`);
    if (detail.riichi) dora.push(`ура ×${detail.ura || 0}`);
    const points = detail.hand_points ?? detail.points;
    card.append(el(
      "p",
      "",
      `P${detail.player + 1}: ${detail.han} хан / ${detail.fu} фу / ${formatNumber(points)}${yaku ? ` · ${yaku}` : ""}${dora.length ? ` · ${dora.join(" · ")}` : ""}`,
    ));
  });
  card.append(el("p", "", result.scores.map((score, player) => `P${player + 1} ${formatNumber(score)}`).join(" · ")));
}

function renderTimeline() {
  const total = state.timeline.length;
  $("frame-counter").textContent = total ? `${state.frame + 1} / ${total}` : "0 / 0";
  $("frame-description").textContent = total ? state.timeline[state.frame].description : "—";
  const slider = $("frame-slider");
  slider.max = String(Math.max(0, total - 1));
  slider.value = String(state.frame);
  slider.disabled = total <= 1;
  $("prev-frame").disabled = state.frame <= 0 && !state.path.length;
  $("next-frame").disabled = state.frame >= total - 1;

  const select = $("frame-select");
  select.replaceChildren();
  state.timeline.forEach((frame, index) => {
    const option = el("option", "", `${index + 1}. ${frame.description}${frame.realized_label ? ` · ${frame.realized_label}` : ""}`);
    option.value = String(index);
    select.append(option);
  });
  select.value = String(state.frame);
}

async function navigateFrame(delta) {
  if (delta < 0 && state.path.length) {
    state.path.pop();
    state.pathLabels.pop();
    await withLoading(() => loadState());
    return;
  }
  const next = Math.max(0, Math.min(state.timeline.length - 1, state.frame + delta));
  if (next === state.frame) return;
  state.frame = next;
  state.path = [];
  state.pathLabels = [];
  await withLoading(() => loadState());
}

// Клик по взятию в «Путях игроков»: в фактической ветке можно ходить в обе
// стороны, в пользовательской — только назад (будущее ветки не рассчитано).
async function navigateToWallFrame(targetFrame) {
  if (!Number.isInteger(targetFrame) || !state.timeline.length) return;
  if (targetFrame === state.frame) return;
  if (state.path.length && targetFrame > state.frame) return;
  state.frame = Math.max(0, Math.min(state.timeline.length - 1, targetFrame));
  state.path = [];
  state.pathLabels = [];
  await withLoading(() => loadState());
}

// Возврат внутри пользовательской ветки: оставляем первые pathIndex шагов
// (включая взятие, по которому кликнули); кадр-основание не меняется.
async function navigateWithinBranch(pathIndex) {
  if (!Number.isInteger(pathIndex) || pathIndex <= 0 || pathIndex >= state.path.length) return;
  state.path = state.path.slice(0, pathIndex);
  state.pathLabels = state.pathLabels.slice(0, pathIndex);
  await withLoading(() => loadState());
}

async function renderLogEvents() {
  if (!state.game) return;
  const payload = await api(`/api/events?file=${encodeURIComponent(state.game.file)}&round=${state.round}`);
  const node = $("log-events");
  node.replaceChildren();
  payload.events.forEach((event) => {
    const row = el("div", `log-event${event.index === state.data?.event_index ? " active" : ""}`);
    row.append(el("span", "", event.index));
    row.append(el("span", "", event.tag));
    row.append(el("span", "", event.text));
    node.append(row);
  });
}

function switchTab(tab) {
  state.activeTab = tab;
  document.querySelectorAll(".tab").forEach((button) => button.classList.toggle("active", button.dataset.tab === tab));
  ["stats", "profile", "rules", "log"].forEach((name) => { $(`tab-${name}`).hidden = name !== tab; });
  if (tab === "log") renderLogEvents();
}

function updateStatsMethod() {
  const schools = $("stats-method").value === "schools";
  $("samples-label").hidden = !schools;
  $("nodes-label").hidden = false;
  $("method-note").textContent = schools
    ? "Ветвление только по ходам, которые хотя бы одна школа или состояние считает лучшими (топ-ходы объединяются, до 3 ветвей на решение). При 1 сэмпле стена фиксирована по логу; больше сэмплов перемешивают только ненаблюдавшийся остаток. Ветви корня считаются параллельно в нескольких процессах (до 16). Пороги — из панели «Пороги школ»."
    : "Полный перебор легальных веток до завершения раздачи; ветви корня считаются параллельно. Если дерево больше лимита, результат помечается неполным; режим практичен в конце раздачи.";
}

async function runStats() {
  if (!state.game || !state.data) return;
  const button = $("run-stats");
  button.disabled = true;
  await withLoading(async () => {
    try {
      const method = $("stats-method").value;
      const payload = await api("/api/stats", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          file: state.game.file,
          round: state.round,
          frame: state.frame,
          path: state.path,
          method,
          samples: Number($("stats-samples").value),
          node_limit: Number($("stats-nodes").value),
          seed: Number($("stats-seed").value),
          thresholds: state.thresholdOverrides,
        }),
      });
      renderStats(payload);
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
}

function renderStats(result) {
  const node = $("stats-result");
  node.replaceChildren();
  const summary = el("div", "stats-summary");
  const methodLabel = result.method === "schools" ? "Школы · направленный перебор" : result.method === "exact" ? "Точный перебор" : "Монте-Карло";
  summary.append(el("span", "summary-chip", methodLabel));
  summary.append(el("span", "summary-chip", `${result.samples} исходов`));
  summary.append(el("span", "summary-chip", `${result.elapsed.toFixed(2)} с`));
  if (result.method === "schools") {
    summary.append(el("span", "summary-chip", `${result.nodes} узлов · до ${result.branch_moves} ветвей`));
  }
  if (result.workers && result.workers > 1) {
    summary.append(el("span", "summary-chip", `${result.workers} проц.`));
  }
  summary.append(el("span", "summary-chip", `seed ${result.seed}`));
  const overrides = Object.keys(state.thresholdOverrides).length;
  if (overrides) summary.append(el("span", "summary-chip", `порогов изменено: ${overrides}`));
  if (result.truncated) summary.append(el("span", "summary-chip warning", `Дерево не полное: лимит ${result.node_limit} узлов`));
  node.append(summary);

  const table = el("table", "stats-table");
  const thead = el("thead");
  const headerRow = el("tr");
  ["Игрок", "Победа", "Сброс в победу", "Пересдача", "Средний Δ", "1 место", "2 место", "3 место", "4 место"].forEach((label) => headerRow.append(el("th", "", label)));
  thead.append(headerRow);
  table.append(thead);
  const tbody = el("tbody");
  result.players.forEach((player) => {
    const row = el("tr");
    row.append(el("td", "", `P${player.player + 1} · ${player.name}`));
    const winCell = el("td", "bar-cell", `${(player.win_probability * 100).toFixed(1)}%`);
    const bar = el("div", "bar");
    const fill = el("span");
    fill.style.width = `${player.win_probability * 100}%`;
    bar.append(fill);
    winCell.append(bar);
    row.append(winCell);
    row.append(el("td", "", `${(player.deal_in_probability * 100).toFixed(1)}%`));
    row.append(el("td", "", `${(player.draw_probability * 100).toFixed(1)}%`));
    row.append(el("td", "", formatDelta(player.average_delta)));
    player.placements.forEach((probability) => row.append(el("td", "", `${(probability * 100).toFixed(1)}%`)));
    tbody.append(row);
  });
  table.append(tbody);
  node.append(table);
  const metricNote = result.method === "schools"
    ? "Среднее изменение очков в текущей раздаче; ветвление только по ходам, отмеченным школами или состояниями."
    : "Среднее изменение очков в текущей раздаче; перебор всех легальных ходов.";
  node.append(el("p", "fineprint", `${metricNote} Вероятности относятся к текущей раздаче и выбранной ветке.`));
}

function backtestTable(title, headers, rows) {
  const block = el("div", "backtest-block");
  block.append(el("h4", "", title));
  const table = el("table", "stats-table");
  const thead = el("thead");
  const headerRow = el("tr");
  headers.forEach((label) => headerRow.append(el("th", "", label)));
  thead.append(headerRow);
  table.append(thead);
  const tbody = el("tbody");
  rows.forEach((cells) => {
    const row = el("tr");
    cells.forEach((cell) => {
      if (cell instanceof Node) row.append(cell);
      else row.append(el("td", "", cell));
    });
    tbody.append(row);
  });
  table.append(tbody);
  block.append(table);
  return block;
}

async function runBacktest() {
  const button = $("run-backtest");
  button.disabled = true;
  await withLoading(async () => {
    try {
      const compare = $("backtest-compare").checked;
      const params = new URLSearchParams({ compare: compare ? "1" : "0" });
      if (Object.keys(state.thresholdOverrides).length) {
        params.set("thresholds", JSON.stringify(state.thresholdOverrides));
      }
      const payload = await api(`/api/backtest?${params.toString()}`);
      renderBacktest(payload);
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
}

function renderBacktest(payload) {
  const node = $("backtest-result");
  node.replaceChildren();
  $("backtest-count").textContent = `${payload.games} игр · ${payload.decisions} решений`;
  if (!payload.games) {
    node.append(el("div", "empty-state", "В локальном архиве нет поддерживаемых игр."));
    return;
  }
  const summary = el("div", "stats-summary");
  summary.append(el("span", "summary-chip", `${payload.games} игр`));
  summary.append(el("span", "summary-chip", `${payload.rounds} раздач`));
  summary.append(el("span", "summary-chip", `${payload.decisions} решений`));
  summary.append(el("span", "summary-chip", `${Number(payload.elapsed || 0).toFixed(1)} с`));
  if (payload.cached) summary.append(el("span", "summary-chip", "из кэша"));
  if (Number(payload.games) < 20 || Number(payload.decisions) < 20000) {
    summary.append(el("span", "summary-chip warning", "мало данных: дымовой тест"));
  }
  const overrides = Object.keys(state.thresholdOverrides).length;
  if (overrides) summary.append(el("span", "summary-chip", `порогов изменено: ${overrides}`));
  node.append(summary);

  node.append(backtestTable(
    "Опасность сброса",
    ["Уровень", "Сэмплов", "Набросов", "Факт", "Прогноз"],
    payload.danger.map((row) => [
      `${row.level} · ${row.name}`,
      formatNumber(row.samples),
      formatNumber(row.deals),
      `${Number(row.rate).toFixed(1)} %`,
      `${Number(row.predicted).toFixed(1)} %`,
    ]),
  ));
  node.append(backtestTable(
    "Форма ожидания",
    ["Ожидание", "Сэмплов", "Побед", "Факт", "Прогноз"],
    payload.wait.map((row) => [
      row.bucket,
      formatNumber(row.samples),
      formatNumber(row.wins),
      `${Number(row.rate).toFixed(1)} %`,
      `${Number(row.predicted).toFixed(1)} %`,
    ]),
  ));
  node.append(backtestTable(
    "Хорошая / слабая форма",
    ["Форма", "Сэмплов", "Побед", "Факт", "Прогноз"],
    payload.form.map((row) => [
      row.bucket,
      formatNumber(row.samples),
      formatNumber(row.wins),
      `${Number(row.rate).toFixed(1)} %`,
      `${Number(row.predicted).toFixed(1)} %`,
    ]),
  ));

  const legacy = payload.legacy_schools || {};
  const hasLegacy = Object.keys(legacy).length > 0;
  const headers = ["Школа", "Лучший ход", "Допустимый"];
  if (hasLegacy) headers.push("Старые пороги", "Δ лучший");
  const rows = payload.schools.map((school) => {
    const cells = [
      `${school.glyph} ${school.short}`,
      `${Number(school.percent).toFixed(1)} %`,
      `${Number(school.accepted_percent).toFixed(1)} %`,
    ];
    if (hasLegacy) {
      const old = Number((legacy[school.id] || {}).percent || 0);
      const delta = Number(school.percent) - old;
      const deltaClass = delta > 0.05 ? "delta-positive" : delta < -0.05 ? "delta-negative" : "";
      cells.push(`${old.toFixed(1)} %`);
      cells.push(el("td", deltaClass, `${delta > 0 ? "+" : ""}${delta.toFixed(1)} п.п.`));
    }
    return cells;
  });
  node.append(backtestTable("Согласие школ", headers, rows));
  node.append(el(
    "p",
    "fineprint",
    "Опасность считается только на сбросах при активной угрозе; процент побед — только на тэмпай-сбросах с живыми аутами. Фактические сбросы — выбор игрока: опасные тайлы реже сбрасывают, поэтому наблюдаемая доля может быть ниже прогноза; это аудит, а не контрфактическая оценка. Таблица wait_winrate построена по риичи-ожиданиям, а сюда попадают все тэмпай-сбросы, включая даматен, поэтому факт ниже прогноза. Δ ≈ 0 в сравнении порогов ожидаемо: меняются только четыре порога, форма и опасность общие, а на малом архиве большинство лучших ходов не меняется. Для калибровки нужен больший архив, а не 9 игр.",
  ));
}

async function runProfile() {
  if (!state.game) {
    toast("Сначала выберите игру.", true);
    return;
  }
  const button = $("run-profile");
  button.disabled = true;
  await withLoading(async () => {
    try {
      const params = new URLSearchParams({ file: state.game.file });
      if (state.useMortal) params.set("mortal", "1");
      if (Object.keys(state.thresholdOverrides).length) {
        params.set("thresholds", JSON.stringify(state.thresholdOverrides));
      }
      const payload = await api(`/api/profile?${params.toString()}`);
      renderProfile(payload);
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
}

function profileTopSchools(top) {
  const box = el("div", "profile-top");
  top.forEach((school) => {
    const chip = el("span", "summary-chip", `${school.glyph} ${school.short} · ${Number(school.percent).toFixed(1)} %`);
    chip.title = `${school.name}: лучший ход ${school.matches}/${school.percent} %, допустимый ${school.accepted_percent} %`;
    box.append(chip);
  });
  return box;
}

function profileQuality(quality) {
  const box = el("div", "profile-quality");
  box.append(el("span", "summary-chip", `ср. регрет ${Number(quality.avg_regret).toFixed(1)}`));
  box.append(el("span", "summary-chip", `точных ${Number(quality.exact_share).toFixed(1)} %`));
  box.append(el("span", "summary-chip", `потерь ${Number(quality.loss_share).toFixed(1)} %`));
  box.append(el("span", "summary-chip", `макс ${Number(quality.max_regret).toFixed(0)}`));
  return box;
}

function profileSituations(situations) {
  const table = el("table", "stats-table");
  const thead = el("thead");
  const head = el("tr");
  ["Ситуация", "Решений", "Топ-школа", "Ср. регрет", "Точных"].forEach((label) => head.append(el("th", "", label)));
  thead.append(head);
  table.append(thead);
  const body = el("tbody");
  situations.forEach((item) => {
    const row = el("tr");
    row.append(el("td", "", item.label));
    row.append(el("td", "", formatNumber(item.decisions)));
    const top = item.top?.[0];
    row.append(el("td", "", top ? `${top.glyph} ${top.short} · ${Number(top.percent).toFixed(1)} %` : "—"));
    row.append(el("td", "", Number(item.quality.avg_regret).toFixed(1)));
    row.append(el("td", "", `${Number(item.quality.exact_share).toFixed(1)} %`));
    body.append(row);
  });
  table.append(body);
  const box = el("div", "profile-situations");
  box.append(table);
  return box;
}

function renderProfile(payload) {
  const node = $("profile-result");
  node.replaceChildren();
  if (!payload.players?.length) {
    node.append(el("div", "empty-state", "В этой игре нет размеченных решений."));
    return;
  }
  const summary = el("div", "stats-summary");
  summary.append(el("span", "summary-chip", `${payload.games} игр`));
  summary.append(el("span", "summary-chip", `${payload.rounds} раздач`));
  summary.append(el("span", "summary-chip", `${payload.players.length} игроков`));
  summary.append(el("span", "summary-chip", `${Number(payload.elapsed || 0).toFixed(1)} с`));
  if (payload.cached) summary.append(el("span", "summary-chip", "из кэша"));
  node.append(summary);

  payload.players.forEach((player) => {
    const card = el("div", "profile-card");
    const head = el("div", "profile-head");
    const title = el("div");
    title.append(el("strong", "", `P${player.player + 1} · ${player.name}`));
    const meta = [];
    if (player.dan !== null && player.dan !== undefined) meta.push(`дан ${player.dan}`);
    if (player.rate !== null && player.rate !== undefined) meta.push(`рейт ${Number(player.rate).toFixed(1)}`);
    meta.push(`${player.games} игр`);
    meta.push(`${player.decisions} решений`);
    title.append(el("div", "muted", meta.join(" · ")));
    head.append(title);
    head.append(el("span", "summary-chip", `${player.situations.length} ситуаций`));
    card.append(head);
    card.append(profileTopSchools(player.top || []));
    card.append(profileQuality(player.quality));
    card.append(profileSituations(player.situations));
    node.append(card);
  });
  const referenceNote = state.useMortal
    ? "EV-регрет — разница между лучшей и выбранной EV; при наличии sidecar используется Mortal-S42, иначе akochan-прокси. Q Mortal — не вероятность победы."
    : "EV-регрет — разница между лучшей и выбранной EV по akochan-прокси; 0 означает лучший ход эталона.";
  node.append(el(
    "p",
    "fineprint",
    `${referenceNote} Это описательная метрика, не доказательство причинного эффекта. Профиль по одной игре — дымовой тест; для устойчивых выводов нужен архив и ранги игроков.`,
  ));
}

let mjsWatchTimer = null;

function stopMjsWatch() {
  if (mjsWatchTimer !== null) {
    clearInterval(mjsWatchTimer);
    mjsWatchTimer = null;
  }
}

function watchMjsImport() {
  stopMjsWatch();
  const known = new Set(state.games.map((game) => game.file));
  const started = Date.now();
  mjsWatchTimer = setInterval(async () => {
    if (Date.now() - started > 120000) {
      stopMjsWatch();
      $("mjs-status").textContent = "Импорт не получен. Проверьте, что userscript установлен и реплей открылся.";
      return;
    }
    try {
      const payload = await api("/api/games");
      const fresh = payload.games.filter((game) => !known.has(game.file));
      if (!fresh.length) return;
      stopMjsWatch();
      await loadGames(false);
      await selectGame(fresh[0].file);
      $("mjs-status").textContent = `Импортировано: ${fresh[0].file}`;
      toast(`Mahjong Soul импортирован: ${fresh[0].file}`);
    } catch {
      // Keep polling: the server can be busy while the replay is being saved.
    }
  }, 1500);
}

async function openMjsImport(event) {
  event.preventDefault();
  const value = $("mjs-url").value.trim();
  if (!value) return;
  let url;
  try {
    url = new URL(value);
  } catch {
    toast("Некорректная ссылка Mahjong Soul.", true);
    return;
  }
  const hosts = new Set([
    "game.maj-soul.com",
    "mahjongsoul.game.yo-star.com",
    "game.mahjongsoul.com",
    "majsoul.union-game.com",
  ]);
  if (!hosts.has(url.hostname) || !url.searchParams.get("paipu")) {
    toast("Нужна ссылка Mahjong Soul вида …?paipu=…", true);
    return;
  }
  let token;
  try {
    token = (await api("/api/import-token")).token;
  } catch (error) {
    toast(error.message, true);
    return;
  }
  const target = new URL(url.toString());
  target.hash = new URLSearchParams({
    branchlab: token,
    port: location.port || "8877",
  }).toString();
  window.open(target.toString(), "_blank", "noopener");
  $("mjs-status").textContent = "Реплей открыт. После загрузки игра появится в списке автоматически…";
  watchMjsImport();
}

async function uploadMjsFile(event) {
  const file = event.target.files && event.target.files[0];
  event.target.value = "";
  if (!file) return;
  await withLoading(async () => {
    try {
      const token = (await api("/api/import-token")).token;
      const text = await file.text();
      const payload = await api("/api/import-mjs", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Import-Token": token,
        },
        body: text,
      });
      await loadGames(false);
      await selectGame(payload.game.file);
      $("mjs-status").textContent = `Импортировано: ${payload.game.file}`;
      toast("Mahjong Soul импортирован.");
    } catch (error) {
      toast(error.message, true);
    }
  });
}

function bindEvents() {
  $("download-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const url = $("download-url").value.trim();
    if (!url) return;
    await withLoading(async () => {
      try {
        const payload = await api("/api/download", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url }),
        });
        $("download-url").value = "";
        await loadGames(false);
        await selectGame(payload.game.file);
        toast("Запись скачана и добавлена в games.");
      } catch (error) {
        toast(error.message, true);
      }
    });
  });

  $("mjs-open-form").addEventListener("submit", openMjsImport);
  $("mjs-file").addEventListener("change", uploadMjsFile);

  $("round-select").addEventListener("change", (event) => setRound(Number(event.target.value)));
  $("round-tabs").addEventListener("click", (event) => {
    const button = event.target.closest("[data-round]");
    if (button) setRound(Number(button.dataset.round));
  });
  $("focus-select").addEventListener("change", (event) => {
    state.focus = Number(event.target.value);
    renderTable();
    renderResult();
  });
  $("show-hands").addEventListener("change", renderTable);
  $("black-tiles").addEventListener("change", (event) => {
    state.blackTiles = event.target.checked;
    refreshTileTheme();
  });
  $("use-mortal").addEventListener("change", (event) => {
    state.useMortal = event.target.checked;
    if (state.game) withLoading(() => loadState());
  });
  $("use-mortal-live").addEventListener("change", (event) => {
    state.useMortalLive = event.target.checked;
    state.mortalLiveKey = "";
    if (state.game) withLoading(() => loadState());
  });
  $("prev-frame").addEventListener("click", () => navigateFrame(-1));
  $("next-frame").addEventListener("click", () => navigateFrame(1));
  $("frame-slider").addEventListener("change", async (event) => {
    state.frame = Number(event.target.value);
    state.path = [];
    state.pathLabels = [];
    await withLoading(() => loadState());
  });
  $("frame-select").addEventListener("change", async (event) => {
    state.frame = Number(event.target.value);
    state.path = [];
    state.pathLabels = [];
    await withLoading(() => loadState());
  });
  $("reset-branch").addEventListener("click", resetBranch);
  $("copy-branch").addEventListener("click", copyBranch);
  $("reset-thresholds").addEventListener("click", resetThresholds);
  $("refresh-compliance").addEventListener("click", () => withLoading(() => loadCompliance(true)));
  window.addEventListener("resize", () => {
    clearTimeout(pathsResizeTimer);
    pathsResizeTimer = setTimeout(() => {
      if (state.data?.paths) renderPaths();
    }, 180);
  });
  document.querySelectorAll(".tab").forEach((button) => button.addEventListener("click", () => switchTab(button.dataset.tab)));
  $("stats-method").addEventListener("change", updateStatsMethod);
  $("run-stats").addEventListener("click", runStats);
  $("run-backtest").addEventListener("click", runBacktest);
  $("run-profile").addEventListener("click", runProfile);
  $("mahjong-table").addEventListener("wheel", (event) => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    setTableZoom(state.tableZoom + (event.deltaY < 0 ? 0.08 : -0.08));
  }, { passive: false });

  document.addEventListener("keydown", (event) => {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(event.target.tagName)) return;
    if (event.key === "ArrowLeft") navigateFrame(-1);
    if (event.key === "ArrowRight") navigateFrame(1);
    if (event.key === "Escape") resetBranch();
  });
}

async function init() {
  bindEvents();
  state.blackTiles = $("black-tiles").checked;
  state.useMortal = $("use-mortal").checked;
  state.useMortalLive = $("use-mortal-live").checked;
  refreshTileTheme();
  updateStatsMethod();
  try {
    await withLoading(loadConfig);
    await withLoading(() => loadGames());
  } catch (error) {
    $("header-status").textContent = "Ошибка загрузки";
    toast(error.message, true);
  }
}

init();
