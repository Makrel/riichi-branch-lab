from __future__ import annotations

import json
import zlib
from pathlib import Path
from typing import Any

RED_TYPES = {4, 13, 22}
SUIT_OFFSETS = {"m": 0, "p": 9, "s": 18}
HONOR_TYPES = {"E": 27, "S": 28, "W": 29, "N": 30, "P": 31, "F": 32, "C": 33}
HONOR_NAMES = "ESWNPFC"
PAYLOAD_FORMAT = "branchlab/majsoul-actions"


def _canonical(text: str) -> tuple[str, int, bool]:
    text = str(text).strip()
    if not text:
        raise ValueError("empty tile")
    suit = text[-1].lower()
    red = False
    if text[0] == "0" and suit in SUIT_OFFSETS:
        red = True
        base = "5" + suit
    elif text.endswith("r") and len(text) >= 3:
        red = True
        base = text[:-1]
    else:
        base = text
    if len(base) == 2 and base[0] in "123456789" and base[1].lower() in SUIT_OFFSETS:
        tile_type = SUIT_OFFSETS[base[1].lower()] + int(base[0]) - 1
        base = base.lower()
    elif len(base) == 2 and base[0] in "1234567" and base[1].lower() == "z":
        tile_type = 26 + int(base[0])
        base = HONOR_NAMES[tile_type - 27]
    elif base == "0z":
        tile_type = 31
        base = "P"
    elif base.upper() in HONOR_TYPES:
        tile_type = HONOR_TYPES[base.upper()]
        base = base.upper()
    else:
        raise ValueError(f"unknown tile: {text}")
    if red and tile_type not in RED_TYPES:
        raise ValueError(f"red tile is not a five: {text}")
    canonical = f"5{base[1]}r" if red and tile_type in RED_TYPES else base
    return canonical, tile_type, red


def _code_to_type(code: int) -> tuple[int, bool]:
    if 11 <= code <= 19:
        return code - 11, False
    if 21 <= code <= 29:
        return 9 + code - 21, False
    if 31 <= code <= 39:
        return 18 + code - 31, False
    if 41 <= code <= 47:
        return 27 + code - 41, False
    if code == 51:
        return 4, True
    if code == 52:
        return 13, True
    if code == 53:
        return 22, True
    raise ValueError(f"unknown tenhou tile code: {code}")


def _type_text(tile_type: int, red: bool) -> str:
    if tile_type < 9:
        return f"{tile_type + 1}m"
    if tile_type < 18:
        return f"{tile_type - 8}p"
    if tile_type < 27:
        return f"{tile_type - 17}s"
    name = HONOR_NAMES[tile_type - 27]
    if red:
        raise ValueError("honor cannot be red")
    return name


class TilePool:
    def __init__(self, aka: bool = True) -> None:
        self.aka = aka
        self.free = [[0, 1, 2, 3] for _ in range(34)]
        self.text: dict[int, str] = {}

    def _take(self, tile_type: int, red: bool) -> int:
        free = self.free[tile_type]
        if not free:
            raise ValueError("more than four copies of a tile")
        if red:
            copy = 0 if 0 in free else free[-1]
        elif self.aka and tile_type in RED_TYPES:
            normal = [value for value in free if value != 0]
            copy = normal[0] if normal else free[-1]
        else:
            copy = free[0]
        free.remove(copy)
        return tile_type * 4 + copy

    def new(self, text: str) -> int:
        canonical, tile_type, red = _canonical(text)
        tile_id = self._take(tile_type, red)
        self.text[tile_id] = canonical
        return tile_id

    def new_code(self, code: int) -> int:
        tile_type, red = _code_to_type(code)
        tile_id = self._take(tile_type, red)
        base = _type_text(tile_type, red)
        self.text[tile_id] = f"5{base[1]}r" if red and tile_type in RED_TYPES else base
        return tile_id

    def take(self, hand: list[int], text: str, avoid: int | None = None) -> int:
        canonical, tile_type, _ = _canonical(text)
        exact = [tile_id for tile_id in hand if self.text.get(tile_id) == canonical]
        if not exact:
            exact = [tile_id for tile_id in hand if tile_id >> 2 == tile_type]
        if not exact:
            raise ValueError(f"tile {text} is not in hand")
        if avoid is not None and len(exact) > 1:
            alternatives = [tile_id for tile_id in exact if tile_id != avoid]
            if alternatives:
                exact = alternatives
        tile_id = exact[0]
        hand.remove(tile_id)
        return tile_id


class RoundBuilder:
    def __init__(self, game_id: str, action: dict[str, Any]) -> None:
        self.game_id = game_id
        self.action = action
        self.kyoku = int(action["kyoku"])
        self.dealer = int(action.get("dealer", self.kyoku % 4))
        self.honba = int(action.get("honba", 0))
        self.kyotaku = int(action.get("kyotaku", 0))
        self.start_scores = [int(value) for value in action["scores"]]
        self.hands: list[list[int]] = [[], [], [], []]
        self.melds: list[list[tuple[str, list[int]]]] = [[], [], [], []]
        self.pool = TilePool(aka=True)
        self.events: list[dict[str, Any]] = []
        self.dora_texts: list[str] = []
        self.dora_ids: list[int] = []
        self.ura_ids: list[int] = []
        self.reach_count = [0, 0, 0, 0]
        self.pending_reach: int | None = None
        self.last_draw: list[int | None] = [None, None, None, None]
        self.last_discard: tuple[int, int] | None = None
        self.last_kan_tile: int | None = None
        self.last_kan_actor: int | None = None
        self.first_discard = [True, True, True, True]
        self.result_events: list[dict[str, Any]] = []
        self.final_scores: list[int] | None = None

    def emit(self, tag: str, data: dict[str, Any]) -> None:
        self.events.append({"tag": tag, "data": data})

    def scores_before(self) -> list[int]:
        return [
            score - 1000 * self.reach_count[player]
            for player, score in enumerate(self.start_scores)
        ]

    def kyotaku_now(self) -> int:
        return self.kyotaku + sum(self.reach_count)

    def accept_pending(self) -> None:
        if self.pending_reach is not None:
            player = self.pending_reach
            self.pending_reach = None
            self.reach_count[player] += 1
            self.emit("REACH", {"player": player, "step": 2})

    def seed(self) -> list[int]:
        value = int(zlib.crc32(f"{self.game_id}:{self.kyoku}".encode("utf-8")))
        return [value % 6 + 1, (value >> 8) % 6 + 1]

    def apply_doras(self, texts: list[str]) -> None:
        for text in texts:
            canonical, _, _ = _canonical(text)
            if canonical in self.dora_texts:
                continue
            tile_id = self.pool.new(canonical)
            self.dora_texts.append(canonical)
            self.dora_ids.append(tile_id)
            self.emit("DORA", {"hai": tile_id})

    def init(self) -> None:
        hands = self.action_hands()
        for player in range(4):
            if len(hands[player]) < 13:
                raise ValueError("less than 13 tiles in a starting hand")
            self.hands[player] = [self.pool.new(text) for text in hands[player][:13]]
        dora_texts = [str(text) for text in self.action.get("dora") or []]
        if not dora_texts:
            raise ValueError("round has no dora indicator")
        first_dora = self.pool.new(dora_texts[0])
        self.dora_texts = [_canonical(dora_texts[0])[0]]
        self.dora_ids = [first_dora]
        self.emit(
            "INIT",
            {
                "oya": str(self.dealer),
                "scores": list(self.start_scores),
                "hands": [list(hand) for hand in self.hands],
                "round": self.kyoku,
                "combo": self.honba,
                "reach": self.kyotaku,
                "dices": self.seed(),
                "dora": first_dora,
            },
        )
        for text in dora_texts[1:]:
            self.apply_doras([text])
        extra = hands[self.dealer][13:]
        if extra:
            tile_id = self.pool.new(extra[0])
            self.hands[self.dealer].append(tile_id)
            self.last_draw[self.dealer] = tile_id
            self.emit("DRAW", {"player": self.dealer, "tile": tile_id})

    def action_hands(self) -> list[list[str]]:
        hands = self.action.get("hands") or []
        if len(hands) != 4:
            raise ValueError("expected four starting hands")
        return [[str(text) for text in hand] for hand in hands]

    def deal(self, action: dict[str, Any]) -> None:
        self.accept_pending()
        self.apply_doras([str(text) for text in action.get("doras") or []])
        player = int(action["seat"])
        tile_id = self.pool.new(str(action["tile"]))
        self.hands[player].append(tile_id)
        self.last_draw[player] = tile_id
        self.last_discard = None
        self.last_kan_tile = None
        self.last_kan_actor = None
        self.emit("DRAW", {"player": player, "tile": tile_id})

    def discard(self, action: dict[str, Any]) -> None:
        player = int(action["seat"])
        text = str(action["tile"])
        drawn = self.last_draw[player]
        tsumogiri = bool(action.get("tsumogiri"))
        if self.first_discard[player] and player == self.dealer and drawn is not None:
            canonical, _, _ = _canonical(text)
            if self.pool.text.get(drawn) == canonical:
                tsumogiri = True
        if tsumogiri and drawn is not None:
            canonical, _, _ = _canonical(text)
            if self.pool.text.get(drawn) == canonical:
                tile_id = drawn
                self.hands[player].remove(tile_id)
            else:
                tile_id = self.pool.take(self.hands[player], text, avoid=drawn)
        else:
            tile_id = self.pool.take(self.hands[player], text, avoid=drawn)
        self.first_discard[player] = False
        if bool(action.get("riichi")):
            self.emit("REACH", {"player": player, "step": 1})
            self.pending_reach = player
        self.last_draw[player] = None
        self.last_discard = (player, tile_id)
        self.last_kan_tile = None
        self.last_kan_actor = None
        self.emit("DISCARD", {"player": player, "tile": tile_id})
        self.apply_doras([str(text) for text in action.get("doras") or []])

    def call(self, action: dict[str, Any]) -> None:
        self.accept_pending()
        player = int(action["seat"])
        call_type = int(action["call_type"])
        texts = [str(text) for text in action.get("tiles") or []]
        if self.last_discard is None:
            raise ValueError("call without a preceding discard")
        discarder, called_id = self.last_discard
        if not texts:
            raise ValueError("call without tiles")
        called_text = texts[-1]
        canonical, _, _ = _canonical(called_text)
        if self.pool.text.get(called_id) != canonical:
            raise ValueError("call tile does not match the last discard")
        consumed = [self.pool.take(self.hands[player], text) for text in texts[:-1]]
        mentsu = [called_id] + consumed
        if call_type == 0:
            kind = "Chi"
        elif call_type == 1:
            kind = "Pon"
        elif call_type == 2:
            kind = "MinKan"
            self.last_kan_tile = called_id
            self.last_kan_actor = player
        else:
            raise ValueError(f"unknown call type: {call_type}")
        self.melds[player].append((kind, mentsu))
        self.last_discard = None
        self.last_draw[player] = None
        self.emit("CALL", {"caller": player, "callee": discarder, "call_type": kind, "mentsu": mentsu})

    def kan(self, action: dict[str, Any]) -> None:
        player = int(action["seat"])
        kan_type = int(action["kan_type"])
        text = str(action["tile"])
        canonical, tile_type, _ = _canonical(text)
        if kan_type == 3:
            available = [tile_id for tile_id in self.hands[player] if tile_id >> 2 == tile_type]
            if len(available) < 4:
                raise ValueError("ankan without four tiles in hand")
            taken = available[:4]
            for tile_id in taken:
                self.hands[player].remove(tile_id)
            mentsu = [taken[0]]
            kind = "AnKan"
        elif kan_type == 2:
            added = self.pool.take(self.hands[player], text)
            pon = next(
                (
                    (index, tiles)
                    for index, (kind, tiles) in enumerate(self.melds[player])
                    if kind == "Pon" and tiles[0] >> 2 == tile_type
                ),
                None,
            )
            if pon is None:
                raise ValueError("kakan without a matching pon")
            index, tiles = pon
            self.melds[player][index] = ("KaKan", tiles + [added])
            mentsu = [added]
            kind = "KaKan"
            self.last_kan_tile = added
        else:
            raise ValueError(f"unknown kan type: {kan_type}")
        self.last_kan_actor = player
        self.last_discard = None
        self.last_draw[player] = None
        self.emit("CALL", {"caller": player, "callee": player, "call_type": kind, "mentsu": mentsu})

    def close(self, kyoku: list[Any] | None, final_scores: list[int] | None) -> None:
        result = kyoku[16] if kyoku and len(kyoku) > 16 else None
        if kyoku and len(kyoku) > 3:
            self.ura_ids = [self.pool.new_code(int(code)) for code in kyoku[3]]
        if result:
            status = str(result[0])
            if status == "和了":
                self.finish_hule(result)
            elif status in {"流局", "流し満貫"}:
                self.accept_pending()
                self.finish_draw(result)
            else:
                self.accept_pending()
                self.finish_abort(status)
        final = final_scores if final_scores is not None else self.final_scores
        if final is not None:
            for event in self.result_events:
                event["result"] = {"scores": list(final), "uma": []}

    def finish_hule(self, result: list[Any]) -> None:
        ura = self.ura_ids
        scores = self.scores_before()
        kyotaku = self.kyotaku_now()
        total = [0, 0, 0, 0]
        index = 1
        while index + 1 < len(result):
            deltas = result[index]
            detail = result[index + 1]
            if not isinstance(deltas, list) or len(deltas) != 4:
                raise ValueError("invalid hule deltas")
            if not isinstance(detail, list) or len(detail) < 2:
                raise ValueError("invalid hule detail")
            winner = int(detail[0])
            from_who = int(detail[1])
            if winner == from_who:
                tile_id = self.last_draw[winner]
                hand = list(self.hands[winner])
            else:
                if self.last_kan_tile is not None and self.last_kan_actor == from_who:
                    tile_id = self.last_kan_tile
                elif self.last_discard is not None:
                    tile_id = self.last_discard[1]
                else:
                    raise ValueError("ron without a discard")
                hand = list(self.hands[winner]) + [tile_id]
            if tile_id is None:
                raise ValueError("win without a winning tile")
            gains = [int(value) for value in deltas]
            data: dict[str, Any] = {
                "winner": winner,
                "fromWho": from_who,
                "hand": sorted(hand),
                "machi": [tile_id],
                "dora": list(self.dora_ids),
                "ura_dora": list(ura),
                "yaku": [],
                "yakuman": [],
                "ten": {"fu": 30, "point": max(gains[winner], 0), "limit": 0},
                "ba": {"combo": self.honba, "reach": kyotaku},
                "scores": scores,
                "gains": gains,
            }
            if winner != from_who:
                data["loser"] = from_who
            self.emit("AGARI", data)
            self.result_events.append(data)
            for player in range(4):
                total[player] += gains[player]
            index += 2
        self.final_scores = [scores[player] + total[player] for player in range(4)]

    def finish_draw(self, result: list[Any]) -> None:
        deltas = result[1] if len(result) > 1 and isinstance(result[1], list) else [0, 0, 0, 0]
        scores = self.scores_before()
        data = {
            "hands": [sorted(hand) for hand in self.hands],
            "ba": {"combo": self.honba, "reach": self.kyotaku_now()},
            "scores": scores,
            "gains": [int(value) for value in deltas],
        }
        self.emit("RYUUKYOKU", data)
        self.result_events.append(data)
        self.final_scores = [scores[player] + int(deltas[player]) for player in range(4)]

    def finish_abort(self, status: str) -> None:
        scores = self.scores_before()
        data = {
            "hands": [sorted(hand) for hand in self.hands],
            "ba": {"combo": self.honba, "reach": self.kyotaku_now()},
            "scores": scores,
            "gains": [0, 0, 0, 0],
            "reason": status,
        }
        self.emit("RYUUKYOKU", data)
        self.result_events.append(data)
        self.final_scores = list(scores)


def _names(head: dict[str, Any]) -> list[str]:
    names = [str(name) for name in head.get("names") or []]
    while len(names) < 4:
        names.append(f"P{len(names)}")
    return names[:4]


def build_majsoul_game(payload: dict[str, Any], path: Path) -> tuple[str, str, dict[str, Any], list[list[dict[str, Any]]]]:
    if payload.get("format") != PAYLOAD_FORMAT:
        raise ValueError("unsupported JSON game format")
    head = payload.get("head") or {}
    actions = payload.get("actions") or []
    tenhou = payload.get("tenhou") or {}
    kyokus = tenhou.get("log") or []
    game_id = str(head.get("uuid") or path.stem)
    source_url = str(head.get("url") or f"https://game.maj-soul.com/1/?paipu={game_id}")
    names = _names(head)
    mode = int(head.get("mode") or 0)
    meta = {
        "GO": {
            "table": "majsoul",
            "config": {
                "red": True,
                "kui": True,
                "ton-nan": mode == 2,
                "sanma": False,
                "soku": False,
            },
            "lobby": 0,
        },
        "UN": [
            {"name": name, "dan": -1, "rate": 0.0, "sex": "C"}
            for name in names
        ],
        "TAIKYOKU": {"oya": str(int(next((action for action in actions if action.get("type") == "new_round"), {}).get("dealer", 0)))},
    }
    rounds: list[list[dict[str, Any]]] = []
    current: RoundBuilder | None = None
    result_index = 0

    def close_current() -> None:
        nonlocal current, result_index
        if current is None:
            return
        final = None
        if result_index == len(kyokus) - 1:
            sc = head.get("sc") or []
            if len(sc) >= 8:
                final = [int(sc[2 * player]) for player in range(4)]
        kyoku = kyokus[result_index] if result_index < len(kyokus) else None
        current.close(kyoku, final)
        rounds.append(current.events)
        result_index += 1
        current = None

    for action in actions:
        kind = action.get("type")
        if kind == "new_round":
            close_current()
            current = RoundBuilder(game_id, action)
            current.init()
        elif kind == "deal" and current is not None:
            current.deal(action)
        elif kind == "discard" and current is not None:
            current.discard(action)
        elif kind == "call" and current is not None:
            current.call(action)
        elif kind == "kan" and current is not None:
            current.kan(action)
        else:
            continue
    close_current()

    if not rounds:
        raise ValueError("MJS log has no rounds")
    return game_id, source_url, meta, rounds


def load_majsoul_payload(path: Path) -> tuple[str, str, dict[str, Any], list[list[dict[str, Any]]]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return build_majsoul_game(payload, path)