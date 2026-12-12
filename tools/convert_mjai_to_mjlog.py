#!/usr/bin/env python3
"""Convert Tenhou MJAI logs from the Hugging Face shards to Tenhou .mjlog XML.

Input : *.mjai.json.zst (one JSON event per line, zstd-compressed)
Output: *.mjlog (gzip-compressed Tenhou XML by default, --plain for raw XML)

The analyzer reads Tenhou XML through release/vendor/mjlog2mjai. The MJAI
shards omit several Tenhou-only fields (yaku, fu/points, dice, full win hand),
so this converter reconstructs the game state and emits the fields the
analyzer actually consumes: INIT/DRAW/DISCARD/CALL/REACH/DORA/AGARI/RYUUKYOKU,
including ura indicators, scores and the final owari.

Examples:
  python tools/convert_mjai_to_mjlog.py datasets/tenhou-houou-mjai/tenhou-houou-2009 --limit 20
  python tools/convert_mjai_to_mjlog.py --dest datasets/tenhou-houou-mjai/mjlog --jobs 16
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sqlite3
import sys
import time
import urllib.parse
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

try:
    from compression import zstd as _zstd
except ImportError:  # Python < 3.14
    try:
        import zstandard as _zstd  # type: ignore[no-redef]
    except ImportError:
        _zstd = None

try:
    import orjson as _orjson
except ImportError:
    _orjson = None

INPUT_SUFFIX = ".mjai.json.zst"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SRC = PROJECT_ROOT / "datasets" / "tenhou-houou-mjai"
DEFAULT_DEST = PROJECT_ROOT / "datasets" / "tenhou-houou-mjai" / "mjlog"

SUIT_OFFSETS = {"m": 0, "p": 9, "s": 18}
HONOR_TYPES = {"E": 27, "S": 28, "W": 29, "N": 30, "P": 31, "F": 32, "C": 33}
RED_TYPES = {4, 13, 22}
DRAW_LETTERS = "TUVW"
DISCARD_LETTERS = "DEFG"
WINDS = "ESWN"

_RANK_DB: str | None = None
_RANK_CONN: sqlite3.Connection | None = None


def init_rank_db(path: str | Path | None) -> None:
    global _RANK_DB, _RANK_CONN
    if _RANK_CONN is not None:
        _RANK_CONN.close()
    _RANK_DB = str(path) if path else None
    _RANK_CONN = None


def lookup_rank(game_id: str) -> tuple[list[int], list[float], list[str]] | None:
    global _RANK_CONN
    if not _RANK_DB:
        return None
    if _RANK_CONN is None:
        _RANK_CONN = sqlite3.connect(f"file:{_RANK_DB}?mode=ro", uri=True)
    try:
        rows = _RANK_CONN.execute(
            "SELECT seat, dan, rate, sex FROM player_games WHERE game_id = ? ORDER BY seat",
            (game_id,),
        ).fetchall()
    except sqlite3.Error:
        return None
    if not rows:
        return None
    dan = [-1] * 4
    rate = [1500.0] * 4
    sex = ["C"] * 4
    for seat, dan_value, rate_value, sex_value in rows:
        seat = int(seat)
        if 0 <= seat < 4:
            dan[seat] = int(dan_value)
            rate[seat] = float(rate_value)
            sex[seat] = str(sex_value or "C")
    return dan, rate, sex


def decompress(data: bytes) -> bytes:
    if _zstd is None:
        raise RuntimeError(
            "zstd is unavailable: use Python 3.14+ or pip install zstandard"
        )
    if hasattr(_zstd, "ZstdDecompressor"):
        return _zstd.ZstdDecompressor().decompress(data)
    return _zstd.decompress(data)


def loads(line: str) -> dict:
    return _orjson.loads(line) if _orjson is not None else json.loads(line)


def tile_type_and_red(text: str) -> tuple[int, bool]:
    red = text.endswith("r")
    base = text[:-1] if red else text
    if len(base) == 2 and base[0] in "123456789" and base[1] in SUIT_OFFSETS:
        return SUIT_OFFSETS[base[1]] + int(base[0]) - 1, red
    if base in HONOR_TYPES:
        return HONOR_TYPES[base], red
    raise ValueError(f"unknown tile: {text}")


class TilePool:
    """Assigns the 136 physical tile ids exactly once per game."""

    def __init__(self, aka: bool) -> None:
        self.aka = aka
        self.free = [[0, 1, 2, 3] for _ in range(34)]
        self.text: dict[int, str] = {}

    def new(self, text: str) -> int:
        tile_type, red = tile_type_and_red(text)
        free = self.free[tile_type]
        if red:
            copy = 0 if 0 in free else free[-1]
        elif self.aka and tile_type in RED_TYPES:
            non_red = [copy for copy in free if copy != 0]
            copy = non_red[0] if non_red else free[-1]
        else:
            copy = free[0]
        free.remove(copy)
        tile_id = tile_type * 4 + copy
        self.text[tile_id] = text
        return tile_id


def take_tile(hand: list[int], text: str, pool: TilePool, avoid: int | None) -> int:
    exact = [tile_id for tile_id in hand if pool.text.get(tile_id) == text]
    if not exact:
        tile_type, _ = tile_type_and_red(text)
        exact = [tile_id for tile_id in hand if tile_id >> 2 == tile_type]
    if not exact:
        raise ValueError(f"tile {text} is not in hand {[pool.text[t] for t in hand]}")
    if avoid is not None and len(exact) > 1:
        alternatives = [tile_id for tile_id in exact if tile_id != avoid]
        if alternatives:
            exact = alternatives
    tile_id = exact[0]
    hand.remove(tile_id)
    return tile_id


def encode_chi(ids: list[int], called: int, caller: int, callee: int) -> int:
    ids = sorted(ids)
    types = [tile_id >> 2 for tile_id in ids]
    suit, rank = divmod(types[0], 9)
    encoded = suit * 7 + rank
    position = types.index(called >> 2)
    copies = [tile_id & 3 for tile_id in ids]
    relative = (callee - caller) % 4
    return (
        ((encoded * 3 + position) << 10)
        | (copies[0] << 3)
        | (copies[1] << 5)
        | (copies[2] << 7)
        | (1 << 2)
        | relative
    )


def encode_pon(ids: list[int], called: int, caller: int, callee: int) -> int:
    ids = sorted(ids)
    tile_type = ids[0] >> 2
    copies = [tile_id & 3 for tile_id in ids]
    unused = next(copy for copy in range(4) if copy not in copies)
    position = ids.index(called)
    relative = (callee - caller) % 4
    return ((tile_type * 3 + position) << 9) | (unused << 5) | (1 << 3) | relative


def encode_minkan(called: int, caller: int, callee: int) -> int:
    return (called << 8) | ((callee - caller) % 4)


def encode_ankan(ids: list[int]) -> int:
    return ids[0] << 8


def encode_kakan(old_ids: list[int], added: int) -> int:
    tile_type = old_ids[0] >> 2
    return ((tile_type * 3) << 9) | ((added & 3) << 5) | (1 << 4)


def attr_escape(value: object) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def render_event(tag: str, attrs: dict[str, object] | None) -> str:
    if not attrs:
        return f"<{tag}/>"
    body = " ".join(f'{key}="{attr_escape(value)}"' for key, value in attrs.items())
    return f"<{tag} {body}/>"


class RoundState:
    def __init__(
        self,
        scores: list[int],
        honba: int,
        kyotaku: int,
        oya: int,
        hands: list[list[int]],
        dora_id: int,
    ) -> None:
        self.events: list[tuple[str, dict[str, object] | None]] = []
        self.start_scores = list(scores)
        self.honba = honba
        self.kyotaku_start = kyotaku
        self.oya = oya
        self.hands = hands
        self.melds: list[list[tuple[str, list[int]]]] = [[], [], [], []]
        self.dora_ids = [dora_id]
        self.ura_ids: list[int] = []
        self.reach_count = [0, 0, 0, 0]
        self.last_draw: list[int | None] = [None, None, None, None]
        self.last_discard: tuple[int, int] | None = None
        self.last_kan_tile: int | None = None
        self.last_kan_actor: int | None = None
        self.result_attrs: dict[str, object] | None = None
        self.final_scores: list[int] | None = None

    def emit(self, tag: str, attrs: dict[str, object] | None = None) -> None:
        self.events.append((tag, attrs))

    def scores_before_result(self) -> list[int]:
        return [
            score - 1000 * self.reach_count[player]
            for player, score in enumerate(self.start_scores)
        ]

    def kyotaku_now(self) -> int:
        return self.kyotaku_start + sum(self.reach_count)


class GameBuilder:
    def __init__(self, events: list[dict], game_id: str,
                 rank: tuple[list[int], list[float], list[str]] | None = None) -> None:
        self.events = events
        self.game_id = game_id
        self.rank = rank
        start = next((event for event in events if event.get("type") == "start_game"), {})
        self.names = [str(name) for name in start.get("names") or []]
        self.aka = bool(start.get("aka_flag", True))
        self.kyoku_first = int(start.get("kyoku_first", 0))
        self.pool = TilePool(self.aka)
        self.rounds: list[RoundState] = []
        self.current: RoundState | None = None
        self.first_oya: int | None = None
        self.last_result_group: list[dict[str, object]] | None = None
        self.last_result_scores: list[int] | None = None

    def build(self) -> str:
        index = 0
        while index < len(self.events):
            event = self.events[index]
            event_type = event.get("type")
            if event_type == "hora":
                group = [event]
                index += 1
                while index < len(self.events) and self.events[index].get("type") == "hora":
                    group.append(self.events[index])
                    index += 1
                self.handle_hora(group)
                continue
            if event_type == "start_kyoku":
                self.handle_start_kyoku(event)
            elif event_type == "tsumo":
                self.handle_tsumo(event)
            elif event_type == "dahai":
                self.handle_dahai(event)
            elif event_type in {"chi", "pon", "daiminkan", "ankan", "kakan"}:
                self.handle_call(event)
            elif event_type == "reach":
                self.handle_reach(event)
            elif event_type == "reach_accepted":
                self.handle_reach_accepted(event)
            elif event_type == "dora":
                self.handle_dora(event)
            elif event_type == "ryukyoku":
                self.handle_ryukyoku(event)
            elif event_type in {"start_game", "end_kyoku", "end_game"}:
                if event_type == "end_kyoku":
                    self.close_round()
                elif event_type == "end_game":
                    self.close_round()
            else:
                raise ValueError(f"unsupported MJAI event: {event_type}")
            index += 1

        self.close_round()
        if self.last_result_group is not None and self.last_result_scores is not None:
            owari = ",".join(f"{score // 100},0" for score in self.last_result_scores)
            # A final double ron yields several AGARI events; the analyzer reads
            # the first one, so every event in the last group carries owari.
            for attrs in self.last_result_group:
                attrs["owari"] = owari
        return self.serialize()

    def require_round(self) -> RoundState:
        if self.current is None:
            raise ValueError("game event outside a round")
        return self.current

    def handle_start_kyoku(self, event: dict) -> None:
        self.close_round()
        # Tile ids 0..135 are reused by every deal: reset the pool per round.
        self.pool = TilePool(self.aka)
        wind = event["bakaze"]
        if wind not in WINDS:
            raise ValueError(f"unknown round wind: {wind}")
        round_number = WINDS.index(wind) * 4 + int(event["kyoku"]) - 1
        honba = int(event["honba"])
        kyotaku = int(event["kyotaku"])
        oya = int(event["oya"])
        scores = [int(score) for score in event["scores"]]
        tehais = event["tehais"]
        if len(tehais) != 4 or any(len(hand) != 13 for hand in tehais):
            raise ValueError("expected four 13-tile starting hands")
        hands = [[self.pool.new(text) for text in hand] for hand in tehais]
        dora_id = self.pool.new(event["dora_marker"])

        seed = zlib.crc32(f"{self.game_id}:{round_number}".encode("utf-8"))
        dice1, dice2 = seed % 6 + 1, (seed >> 8) % 6 + 1
        self.current = RoundState(scores, honba, kyotaku, oya, hands, dora_id)
        self.current.emit(
            "INIT",
            {
                "seed": f"{round_number},{honba},{kyotaku},{dice1},{dice2},{dora_id}",
                "ten": ",".join(str(score // 100) for score in scores),
                "oya": str(oya),
                "hai0": ",".join(map(str, sorted(hands[0]))),
                "hai1": ",".join(map(str, sorted(hands[1]))),
                "hai2": ",".join(map(str, sorted(hands[2]))),
                "hai3": ",".join(map(str, sorted(hands[3]))),
            },
        )
        if self.first_oya is None:
            self.first_oya = oya

    def close_round(self) -> None:
        if self.current is not None:
            self.rounds.append(self.current)
            self.current = None

    def handle_tsumo(self, event: dict) -> None:
        round_state = self.require_round()
        actor = int(event["actor"])
        tile_id = self.pool.new(event["pai"])
        round_state.hands[actor].append(tile_id)
        round_state.last_draw[actor] = tile_id
        round_state.last_discard = None
        round_state.last_kan_tile = None
        round_state.last_kan_actor = None
        round_state.emit(f"{DRAW_LETTERS[actor]}{tile_id}")

    def handle_dahai(self, event: dict) -> None:
        round_state = self.require_round()
        actor = int(event["actor"])
        text = event["pai"]
        drawn = round_state.last_draw[actor]
        tsumogiri = event.get("tsumogiri")
        if tsumogiri is None:
            tsumogiri = drawn is not None and self.pool.text.get(drawn) == text
        if tsumogiri and drawn is not None and self.pool.text.get(drawn) == text:
            tile_id = drawn
            round_state.hands[actor].remove(tile_id)
        else:
            tile_id = take_tile(round_state.hands[actor], text, self.pool, avoid=drawn)
        round_state.last_draw[actor] = None
        round_state.last_discard = (actor, tile_id)
        round_state.last_kan_tile = None
        round_state.last_kan_actor = None
        round_state.emit(f"{DISCARD_LETTERS[actor]}{tile_id}")

    def handle_call(self, event: dict) -> None:
        round_state = self.require_round()
        event_type = event["type"]
        caller = int(event["actor"])

        if event_type == "kakan":
            added = take_tile(round_state.hands[caller], event["pai"], self.pool, avoid=None)
            old_ids = self._meld_tiles(caller, added >> 2)
            meld_value = encode_kakan(old_ids, added)
            round_state.melds[caller].append(("KaKan", old_ids + [added]))
            round_state.last_discard = None
            round_state.last_kan_tile = added
            round_state.last_kan_actor = caller
            round_state.emit("N", {"who": str(caller), "m": str(meld_value)})
            return

        if event_type == "ankan":
            consumed = [take_tile(round_state.hands[caller], text, self.pool, avoid=None) for text in event["consumed"]]
            if len({tile_id >> 2 for tile_id in consumed}) != 1:
                raise ValueError("ankan tiles differ in type")
            meld_value = encode_ankan(consumed)
            round_state.melds[caller].append(("AnKan", consumed))
            round_state.last_discard = None
            round_state.last_kan_tile = consumed[0]
            round_state.last_kan_actor = caller
            round_state.emit("N", {"who": str(caller), "m": str(meld_value)})
            return

        if round_state.last_discard is None:
            raise ValueError(f"{event_type} without a preceding discard")
        discarder, called = round_state.last_discard
        if "target" in event and int(event["target"]) != discarder:
            raise ValueError("call target does not match the last discard")
        called_text = self.pool.text[called]
        if called_text != event["pai"]:
            raise ValueError(f"call tile {event['pai']} does not match discard {called_text}")

        consumed = [take_tile(round_state.hands[caller], text, self.pool, avoid=None) for text in event["consumed"]]
        ids = [called] + consumed

        if event_type == "chi":
            meld_value = encode_chi(ids, called, caller, discarder)
            round_state.melds[caller].append(("Chi", ids))
        elif event_type == "pon":
            meld_value = encode_pon(ids, called, caller, discarder)
            round_state.melds[caller].append(("Pon", ids))
        elif event_type == "daiminkan":
            meld_value = encode_minkan(called, caller, discarder)
            round_state.melds[caller].append(("MinKan", ids))
            round_state.last_kan_tile = called
            round_state.last_kan_actor = caller
        else:
            raise ValueError(f"unknown call: {event_type}")

        round_state.last_discard = None
        round_state.emit("N", {"who": str(caller), "m": str(meld_value)})

    def _meld_tiles(self, player: int, tile_type: int) -> list[int]:
        round_state = self.require_round()
        for kind, tiles in reversed(round_state.melds[player]):
            if kind == "Pon" and tiles[0] >> 2 == tile_type:
                return list(tiles)
        raise ValueError("kakan without a matching pon")

    def handle_reach(self, event: dict) -> None:
        round_state = self.require_round()
        actor = int(event["actor"])
        round_state.emit("REACH", {"who": str(actor), "step": "1"})

    def handle_reach_accepted(self, event: dict) -> None:
        round_state = self.require_round()
        actor = int(event["actor"])
        # A riichi ronned on its discard never gets step 2 and does not place a stick.
        round_state.reach_count[actor] += 1
        round_state.emit("REACH", {"who": str(actor), "step": "2"})

    def handle_dora(self, event: dict) -> None:
        round_state = self.require_round()
        tile_id = self.pool.new(event["dora_marker"])
        round_state.dora_ids.append(tile_id)
        round_state.emit("DORA", {"hai": str(tile_id)})

    def _ura_ids(self, group: list[dict]) -> list[int]:
        round_state = self.require_round()
        if round_state.ura_ids:
            return round_state.ura_ids
        for event in group:
            markers = event.get("ura_markers") or []
            if markers:
                round_state.ura_ids = [self.pool.new(marker) for marker in markers]
                return round_state.ura_ids
        return []

    def handle_hora(self, group: list[dict]) -> None:
        round_state = self.require_round()
        ura_ids = self._ura_ids(group)
        before = round_state.scores_before_result()
        kyotaku = round_state.kyotaku_now()
        total_delta = [0, 0, 0, 0]
        group_attrs: list[dict[str, object]] = []

        for event in group:
            actor = int(event["actor"])
            target = int(event.get("target", actor))
            deltas = [int(value) for value in event.get("deltas") or [0, 0, 0, 0]]
            if len(deltas) != 4:
                raise ValueError("hora deltas must have four values")

            if target == actor:
                tile_id = round_state.last_draw[actor]
                if tile_id is None:
                    raise ValueError("tsumo win without a drawn tile")
                hand = list(round_state.hands[actor])
            else:
                if round_state.last_discard and round_state.last_discard[0] == target:
                    tile_id = round_state.last_discard[1]
                elif round_state.last_kan_tile is not None and round_state.last_kan_actor == target:
                    tile_id = round_state.last_kan_tile
                else:
                    raise ValueError("ron win without a matching discard or kakan")
                hand = list(round_state.hands[actor]) + [tile_id]

            attrs: dict[str, object] = {
                "who": str(actor),
                "fromWho": str(target),
                "sc": ",".join(
                    f"{before[player] // 100},{deltas[player] // 100}"
                    for player in range(4)
                ),
                "hai": ",".join(map(str, sorted(hand))),
                "machi": str(tile_id),
                "ten": f"30,{max(deltas[actor], 0)},0",
                "doraHai": ",".join(map(str, round_state.dora_ids)),
                "ba": f"{round_state.honba},{kyotaku}",
            }
            if ura_ids:
                attrs["doraHaiUra"] = ",".join(map(str, ura_ids))
            round_state.emit("AGARI", attrs)
            round_state.result_attrs = attrs
            group_attrs.append(attrs)
            for player in range(4):
                total_delta[player] += deltas[player]

        final = [before[player] + total_delta[player] for player in range(4)]
        round_state.final_scores = final
        self.last_result_group = group_attrs
        self.last_result_scores = final

    def handle_ryukyoku(self, event: dict) -> None:
        round_state = self.require_round()
        deltas = [int(value) for value in event.get("deltas") or [0, 0, 0, 0]]
        if len(deltas) != 4:
            raise ValueError("ryukyoku deltas must have four values")
        before = round_state.scores_before_result()
        attrs: dict[str, object] = {
            "ba": f"{round_state.honba},{round_state.kyotaku_now()}",
            "sc": ",".join(
                f"{before[player] // 100},{deltas[player] // 100}"
                for player in range(4)
            ),
            "hai0": ",".join(map(str, sorted(round_state.hands[0]))),
            "hai1": ",".join(map(str, sorted(round_state.hands[1]))),
            "hai2": ",".join(map(str, sorted(round_state.hands[2]))),
            "hai3": ",".join(map(str, sorted(round_state.hands[3]))),
        }
        round_state.emit("RYUUKYOKU", attrs)
        round_state.result_attrs = attrs
        final = [before[player] + deltas[player] for player in range(4)]
        round_state.final_scores = final
        self.last_result_group = [attrs]
        self.last_result_scores = final

    def serialize(self) -> str:
        go_type = 0xA9 if self.aka else 0xAB
        if self.kyoku_first == 4:
            go_type &= ~0x08
        names = (self.names + ["P0", "P1", "P2", "P3"])[:4]
        dan = "-1,-1,-1,-1"
        rate = "1500.0,1500.0,1500.0,1500.0"
        sex = "M,M,M,M"
        if self.rank:
            dan_values, rate_values, sex_values = self.rank
            dan = ",".join(str(value) for value in dan_values)
            rate = ",".join(str(value) for value in rate_values)
            sex = ",".join(sex_values)
        meta = [
            ("GO", {"type": str(go_type), "lobby": "0"}),
            (
                "UN",
                {
                    "n0": urllib.parse.quote(names[0], safe=""),
                    "n1": urllib.parse.quote(names[1], safe=""),
                    "n2": urllib.parse.quote(names[2], safe=""),
                    "n3": urllib.parse.quote(names[3], safe=""),
                    "dan": dan,
                    "rate": rate,
                    "sx": sex,
                },
            ),
            ("TAIKYOKU", {"oya": str(self.first_oya if self.first_oya is not None else 0)}),
        ]
        parts = ['<mjloggm ver="2.3">']
        parts.extend(render_event(tag, attrs) for tag, attrs in meta)
        for round_state in self.rounds:
            parts.extend(render_event(tag, attrs) for tag, attrs in round_state.events)
        parts.append("</mjloggm>")
        return "".join(parts)


def build_xml(events: list[dict], game_id: str,
              rank: tuple[list[int], list[float], list[str]] | None = None) -> str:
    return GameBuilder(events, game_id, rank=rank).build()


def convert_one(task: tuple[str, str, int, bool, bool]) -> tuple[str, str, str, str | None]:
    src_text, dest_text, compresslevel, plain, overwrite = task
    src = Path(src_text)
    dest = Path(dest_text)
    if not overwrite and dest.is_file():
        return src_text, dest_text, "skipped", None

    temp = dest.with_name(dest.name + ".tmp")
    try:
        game_id = src.name[: -len(INPUT_SUFFIX)]
        raw = decompress(src.read_bytes()).decode("utf-8")
        events = [loads(line) for line in raw.split("\n") if line.strip()]
        xml = build_xml(events, game_id, rank=lookup_rank(game_id)).encode("utf-8")
        if not plain:
            xml = gzip.compress(xml, compresslevel=compresslevel, mtime=0)
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(xml)
        os.replace(temp, dest)
        return src_text, dest_text, "ok", None
    except Exception as exc:  # noqa: BLE001 - report per-file failures and continue
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        return src_text, dest_text, "failed", f"{type(exc).__name__}: {exc}"


def iter_tasks(
    sources: list[Path],
    dest_root: Path,
    limit: int | None,
    compresslevel: int,
    plain: bool,
    overwrite: bool,
):
    produced = 0
    for source in sources:
        if source.is_file():
            if not source.name.endswith(INPUT_SUFFIX):
                continue
            name = source.name[: -len(INPUT_SUFFIX)] + ".mjlog"
            yield str(source), str(dest_root / name), compresslevel, plain, overwrite
            produced += 1
            if limit is not None and produced >= limit:
                return
            continue
        if not source.is_dir():
            raise SystemExit(f"source not found: {source}")
        for root, dirs, files in os.walk(source):
            dirs.sort()
            for name in sorted(files):
                if not name.endswith(INPUT_SUFFIX):
                    continue
                src = Path(root) / name
                relative = src.relative_to(source)
                output = dest_root / relative.with_name(
                    relative.name[: -len(INPUT_SUFFIX)] + ".mjlog"
                )
                yield str(src), str(output), compresslevel, plain, overwrite
                produced += 1
                if limit is not None and produced >= limit:
                    return


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Convert Tenhou MJAI (.mjai.json.zst) to Tenhou .mjlog XML."
    )
    parser.add_argument("sources", nargs="*", type=Path, help="files or directories (default: HF dataset)")
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--jobs", type=int, default=max(1, min(os.cpu_count() or 1, 16)))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--plain", action="store_true", help="write raw XML instead of gzip")
    parser.add_argument("--compresslevel", type=int, default=1)
    parser.add_argument(
        "--rank-db",
        type=Path,
        default=None,
        help="SQLite from tools/extract_tenhou_ranks.py; injects UN dan/rate/sx by game_id",
    )
    args = parser.parse_args()

    if args.rank_db is not None and not args.rank_db.is_file():
        raise SystemExit(f"rank db not found: {args.rank_db}")

    sources = args.sources or [DEFAULT_SRC]
    args.dest.mkdir(parents=True, exist_ok=True)
    base_tasks = iter_tasks(
        sources,
        args.dest,
        args.limit,
        args.compresslevel,
        args.plain,
        args.overwrite,
    )

    done = ok = skipped = failed = 0
    failures: list[tuple[str, str]] = []
    started = time.monotonic()
    batch_size = max(args.jobs * 8, 64)

    def handle(result: tuple[str, str, str, str | None]) -> None:
        nonlocal done, ok, skipped, failed
        src, dest, status, error = result
        done += 1
        if status == "ok":
            ok += 1
        elif status == "skipped":
            skipped += 1
        else:
            failed += 1
            failures.append((src, error or "unknown error"))
        if done % 100 == 0:
            elapsed = max(time.monotonic() - started, 1e-9)
            print(
                f"  done={done} ok={ok} skipped={skipped} failed={failed} "
                f"({done / elapsed:.1f} files/s)",
                flush=True,
            )

    if args.jobs <= 1:
        init_rank_db(args.rank_db)
        for task in base_tasks:
            handle(convert_one(task))
    else:
        pool_kwargs = {}
        if args.rank_db is not None:
            pool_kwargs = {
                "initializer": init_rank_db,
                "initargs": (str(args.rank_db),),
            }
        with ProcessPoolExecutor(max_workers=args.jobs, **pool_kwargs) as executor:
            batch: list[tuple[str, str, int, bool]] = []
            for task in base_tasks:
                batch.append(task)
                if len(batch) >= batch_size:
                    for result in executor.map(convert_one, batch):
                        handle(result)
                    batch.clear()
            if batch:
                for result in executor.map(convert_one, batch):
                    handle(result)

    elapsed = time.monotonic() - started
    print(
        f"Done in {elapsed:.1f}s: ok={ok}, skipped={skipped}, failed={failed}, "
        f"total={done} ({done / max(elapsed, 1e-9):.1f} files/s)",
        flush=True,
    )
    if failures:
        report = args.dest / "_conversion_failures.txt"
        report.write_text(
            "".join(f"{source}\t{error}\n" for source, error in failures),
            encoding="utf-8",
        )
        print(f"Failures are listed in {report}")
        for source, error in failures[:10]:
            print(f"  {Path(source).name}: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()