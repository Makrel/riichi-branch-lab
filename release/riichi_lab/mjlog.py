from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyriichi.tiles import Suit, Tile

from vendor.mjlog2mjai import load_mjlog, parse_mjlog

GAME_ID_RE = re.compile(r"\d{10}gm-[0-9a-f]{4}-\d{4,6}-[0-9a-f]{8}", re.IGNORECASE)
RED_TYPES = {4, 13, 22}
WINDS = "ESWN"
HONORS = "ESWNPFC"


def tile_from_id(tile_id: int, red_fives: bool = True) -> Tile:
    tile_type = tile_id >> 2
    if tile_type < 9:
        suit, rank = Suit.MANZU, tile_type + 1
    elif tile_type < 18:
        suit, rank = Suit.PINZU, tile_type - 8
    elif tile_type < 27:
        suit, rank = Suit.SOUZU, tile_type - 17
    else:
        suit, rank = Suit.HONORS, tile_type - 26
    is_red = red_fives and tile_type in RED_TYPES and tile_id % 4 == 0
    return Tile(suit, rank, is_red_dora=is_red)


def tile_key(tile: Tile) -> str:
    if tile.suit == Suit.HONORS:
        return HONORS[tile.rank - 1]
    label = f"{tile.rank}{_suit_letter(tile.suit)}"
    return label + "r" if tile.is_red_dora else label


def _suit_letter(suit: Suit) -> str:
    return {Suit.MANZU: "m", Suit.PINZU: "p", Suit.SOUZU: "s"}[suit]


def tile_glyph(tile: Tile) -> str:
    if tile.suit == Suit.HONORS:
        codepoint = 0x1F000 + tile.rank - 1
    else:
        base = {Suit.MANZU: 0x1F007, Suit.PINZU: 0x1F010, Suit.SOUZU: 0x1F019}[tile.suit]
        codepoint = base + tile.rank - 1
    return chr(codepoint)


def tile_sort_key(tile: Tile) -> tuple[int, int, int]:
    return (list(Suit).index(tile.suit), tile.rank, 1 if tile.is_red_dora else 0)


def unique_tiles(tiles: list[Tile]) -> list[Tile]:
    result: list[Tile] = []
    seen: set[tuple[int, int, bool]] = set()
    for tile in tiles:
        key = (list(Suit).index(tile.suit), tile.rank, tile.is_red_dora)
        if key not in seen:
            seen.add(key)
            result.append(tile)
    return sorted(result, key=tile_sort_key)


@dataclass
class GameLog:
    path: Path
    game_id: str
    source_url: str
    meta: dict[str, Any]
    rounds: list[list[dict[str, Any]]]

    @classmethod
    def load(cls, path: str | Path) -> "GameLog":
        path = Path(path)
        if path.suffix.lower() == ".json":
            from .majsoul import load_majsoul_payload

            game_id, source_url, meta, rounds = load_majsoul_payload(path)
            return cls(
                path=path,
                game_id=game_id,
                source_url=source_url,
                meta=meta,
                rounds=rounds,
            )
        parsed = parse_mjlog(load_mjlog(str(path)))
        match = GAME_ID_RE.search(path.name)
        game_id = match.group(0) if match else path.stem
        return cls(
            path=path,
            game_id=game_id,
            source_url=f"https://tenhou.net/0/?log={game_id}",
            meta=parsed["meta"],
            rounds=parsed["rounds"],
        )

    @property
    def players(self) -> list[dict[str, Any]]:
        return self.meta.get("UN", [])

    @property
    def config(self) -> dict[str, Any]:
        return self.meta.get("GO", {}).get("config", {})

    @property
    def names(self) -> list[str]:
        return [player["name"] for player in self.players]

    @property
    def red_fives(self) -> bool:
        # Red fives are a lobby option. Tile ids 16/52/88 only carry the red
        # copy when the log was recorded in a red-five game; in red-off games
        # the same ids are ordinary fives.
        return bool(self.config.get("red", False))

    @property
    def unsupported_reason(self) -> str | None:
        if self.config.get("sanma"):
            return "Санма (3 игрока) не поддерживается"
        if len(self.names) != 4:
            return f"Ожидался лог на 4 игроков, найдено: {len(self.names)}"
        return None

    @property
    def supported(self) -> bool:
        return self.unsupported_reason is None

    @property
    def final_scores(self) -> list[int]:
        for round_events in reversed(self.rounds):
            for event in reversed(round_events):
                if event["tag"] in {"AGARI", "RYUUKYOKU"}:
                    data = event["data"]
                    return data.get("result", {}).get("scores", data.get("scores", []))
        return []

    def round_info(self, round_index: int) -> dict[str, Any]:
        init = self.rounds[round_index][0]["data"]
        round_number = init["round"]
        return {
            "index": round_index,
            "label": f"{WINDS[round_number // 4 % 4]}{round_number % 4 + 1}",
            "honba": init["combo"],
            "kyotaku": init["reach"],
            "oya": int(init["oya"]),
            "scores": init["scores"],
            "dora_marker": tile_key(tile_from_id(init["dora"], self.red_fives)),
        }

    def summary(self) -> dict[str, Any]:
        return {
            "file": self.path.name,
            "game_id": self.game_id,
            "source_url": self.source_url,
            "names": self.names,
            "players": self.players,
            "config": self.config,
            "rounds": [self.round_info(i) for i in range(len(self.rounds))],
            "final_scores": self.final_scores,
            "event_count": sum(len(round_events) for round_events in self.rounds),
            "supported": self.supported,
            "unsupported_reason": self.unsupported_reason,
        }


def list_game_paths(games_dir: str | Path) -> list[Path]:
    root = Path(games_dir)
    paths: list[Path] = []
    for pattern in ("*.mjlog", "*.json"):
        paths.extend(root.glob(pattern))
    return sorted(path for path in paths if path.is_file())
