from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from riichi_lab.backtest import compute_backtest
from riichi_lab.compliance import cache_path as compliance_cache_path
from riichi_lab.compliance import compute_compliance, thresholds_hash
from riichi_lab.mjlog import (
    GAME_ID_RE,
    GameLog,
    list_game_paths,
    tile_from_id,
    tile_key,
)
from riichi_lab.mortal_review import load_mortal_review_for_game
from riichi_lab.profile import compute_style_profile
from riichi_lab.replay import ReplayAnalyzer
from riichi_lab.schools import (
    DEFAULT_THRESHOLDS,
    META_SCHOOL_DEFS,
    SCHOOL_DEFS,
    STATE_DEFS,
    THRESHOLD_SCHEMA,
    resolve_thresholds,
)
from riichi_lab.stats import exact_enumeration, monte_carlo, school_guided_enumeration, summarize

ROOT = Path(__file__).resolve().parent
GAMES_DIR = ROOT / "games"
WEB_DIR = ROOT / "web"
CACHE_DIR = ROOT / ".cache"
ANALYZER = ReplayAnalyzer(cache_size=3, cache_dir=CACHE_DIR / "timelines")
GAME_CACHE: OrderedDict[str, tuple[int, GameLog]] = OrderedDict()
CACHE_LOCK = threading.RLock()
COMPLIANCE_DIR = CACHE_DIR / "compliance"
COMPLIANCE_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
COMPLIANCE_LOCKS: dict[str, threading.Lock] = {}
COMPLIANCE_LOCK = threading.RLock()
COMPLIANCE_VERSION = "top5-kans2"
BACKTEST_DIR = CACHE_DIR / "backtest"
BACKTEST_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
BACKTEST_LOCKS: dict[str, threading.Lock] = {}
BACKTEST_LOCK = threading.RLock()
BACKTEST_VERSION = "phase1-v1"
PROFILE_DIR = CACHE_DIR / "profile"
PROFILE_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()
PROFILE_LOCKS: dict[str, threading.Lock] = {}
PROFILE_LOCK = threading.RLock()
PROFILE_VERSION = "style-v1"
MORTAL_REVIEW_DIR = Path(os.environ.get("RIICHI_MORTAL_REVIEWS", ROOT / "mortal-reviews"))
MORTAL_LIVE_PYTHON = Path(os.environ.get(
    "RIICHI_MORTAL_PYTHON",
    ROOT.parent / "datasets" / "mortal-s42-src" / ".venv" / "Scripts" / "python.exe",
))
MORTAL_LIVE_WORKER = Path(os.environ.get(
    "RIICHI_MORTAL_WORKER",
    ROOT.parent / "tools" / "mortal_branch_worker.py",
))
MORTAL_LIVE_DEVICE = os.environ.get("RIICHI_MORTAL_DEVICE", "cuda")
MORTAL_LIVE_CACHE: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
MORTAL_LIVE_LOCK = threading.RLock()
IMPORT_BODY_LIMIT = 8 * 1024 * 1024


def _load_import_token() -> str:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / "import_token"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if not token:
        token = secrets.token_urlsafe(24)
        path.write_text(token, encoding="utf-8")
    return token


IMPORT_TOKEN = _load_import_token()

# Explicit MIME map: mimetypes reads the Windows registry, where .js is often
# registered as text/plain and .css can be missing entirely. With a wrong type
# the browser refuses to execute the script, which looks like "the page does
# not load".
MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".gif": "image/gif",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}

def content_type_for(path: Path) -> str:
    return (
        MIME_TYPES.get(path.suffix.lower())
        or mimetypes.guess_type(path.name)[0]
        or "application/octet-stream"
    )


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _game_path(filename: str) -> Path:
    path = (GAMES_DIR / filename).resolve()
    if (
        path.parent != GAMES_DIR.resolve()
        or path.suffix.lower() not in {".mjlog", ".json"}
        or not path.is_file()
    ):
        raise ApiError("Game file not found", 404)
    return path


def get_game(filename: str) -> GameLog:
    path = _game_path(filename)
    mtime = path.stat().st_mtime_ns
    key = str(path)
    with CACHE_LOCK:
        cached = GAME_CACHE.get(key)
        if cached is not None and cached[0] == mtime:
            GAME_CACHE.move_to_end(key)
            return cached[1]
    game = GameLog.load(path)
    with CACHE_LOCK:
        GAME_CACHE[key] = (mtime, game)
        while len(GAME_CACHE) > 8:
            GAME_CACHE.popitem(last=False)
        GAME_CACHE.move_to_end(key)
    return game


def _require_supported(game: GameLog) -> None:
    reason = game.unsupported_reason
    if reason:
        raise ApiError(reason, 400)


def get_mortal_review(game: GameLog):
    """Load the optional offline sidecar for a game; invalid files fall back."""
    try:
        return load_mortal_review_for_game(game.game_id, MORTAL_REVIEW_DIR)
    except (OSError, ValueError):
        return None


class MortalLiveClient:
    """One persistent S42 worker; the web server itself stays on Python 3.15."""

    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None

    def _start(self) -> subprocess.Popen[str]:
        if self.process is not None and self.process.poll() is None:
            return self.process
        if not MORTAL_LIVE_PYTHON.is_file() or not MORTAL_LIVE_WORKER.is_file():
            raise ApiError("Mortal live runtime is not installed", 503)
        self.process = subprocess.Popen(
            [
                str(MORTAL_LIVE_PYTHON),
                str(MORTAL_LIVE_WORKER),
                "--serve",
                "--runtime", str(ROOT.parent / "datasets" / "mortal-s42-src"),
                "--device", MORTAL_LIVE_DEVICE,
                "--workers", "14",
                "--batch-size", "64",
            ],
            cwd=str(ROOT.parent),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        return self.process

    def evaluate(self, game: GameLog, round_index: int, frame_index: int) -> dict[str, Any]:
        with MORTAL_LIVE_LOCK:
            key = (str(game.path.resolve()), game.path.stat().st_mtime_ns, round_index, frame_index)
            cached = MORTAL_LIVE_CACHE.get(key)
            if cached is not None:
                MORTAL_LIVE_CACHE.move_to_end(key)
                return cached
            process = self._start()
            if process.stdin is None or process.stdout is None:
                raise ApiError("Mortal live worker has no pipes", 503)
            request = {
                "game": str(game.path.resolve()),
                "round": round_index,
                "frame": frame_index,
                "workers": 14,
                "batch_size": 64,
            }
            try:
                process.stdin.write(json.dumps(request) + "\n")
                process.stdin.flush()
                line = process.stdout.readline()
            except (BrokenPipeError, OSError) as exc:
                raise ApiError("Mortal live worker stopped", 503) from exc
            if not line:
                raise ApiError("Mortal live worker returned no response", 503)
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ApiError("Mortal live worker returned invalid JSON", 503) from exc
            if payload.get("error"):
                raise ApiError(str(payload["error"]), 503)
            MORTAL_LIVE_CACHE[key] = payload
            while len(MORTAL_LIVE_CACHE) > 64:
                MORTAL_LIVE_CACHE.popitem(last=False)
            return payload

    def close(self) -> None:
        with MORTAL_LIVE_LOCK:
            process = self.process
            self.process = None
            if process is None:
                return
            try:
                process.terminate()
                process.wait(timeout=3)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass


MORTAL_LIVE = MortalLiveClient()


def get_live_branches(game: GameLog, round_index: int, frame_index: int) -> dict[str, Any]:
    if not 0 <= round_index < len(game.rounds):
        raise ApiError("Round not found", 404)
    payload = MORTAL_LIVE.evaluate(game, round_index, frame_index)
    payload["requested"] = True
    return payload


def _parse_path(value: str | None) -> list[str]:
    if not value:
        return []
    return [part for part in value.split(",") if part]


def _parse_thresholds_param(value: str | None) -> dict[str, float] | None:
    if not value:
        return None
    try:
        payload = json.loads(value)
    except Exception as exc:
        raise ApiError("Invalid thresholds JSON") from exc
    if not isinstance(payload, dict):
        raise ApiError("Thresholds must be an object")
    return resolve_thresholds(payload)


def download_tenhou(url: str) -> GameLog:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"tenhou.net", "www.tenhou.net"}:
        raise ApiError("Supported download source: tenhou.net")
    query = urllib.parse.parse_qs(parsed.query)
    log_id = query.get("log", [""])[0]
    if not log_id and parsed.path.rstrip("/") == "/0/log":
        log_id = parsed.query.strip()
    if not GAME_ID_RE.fullmatch(log_id):
        raise ApiError("The Tenhou link does not contain a valid game id")
    download_url = f"https://tenhou.net/0/log/?{log_id}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/143.0.0.0 Safari/537.36"
        ),
        "Accept": "text/plain,*/*",
        "Referer": f"https://tenhou.net/0/?log={log_id}",
        "Connection": "close",
    }
    data: bytes | None = None
    last_error: Exception | None = None
    for attempt in range(1, 4):
        request = urllib.request.Request(download_url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                data = response.read(5 * 1024 * 1024 + 1)
            break
        except urllib.error.HTTPError as exc:
            raise ApiError(f"Tenhou download failed: HTTP {exc.code}", 502) from exc
        except Exception as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(0.5 * attempt)
    if data is None:
        raise ApiError(f"Tenhou download failed after 3 attempts: {last_error}", 502)
    if len(data) > 5 * 1024 * 1024:
        raise ApiError("Downloaded log is too large", 502)

    destination = GAMES_DIR / f"{log_id}.mjlog"
    with tempfile.NamedTemporaryFile(dir=GAMES_DIR, suffix=".mjlog", delete=False) as temp:
        temp.write(data)
        temp_path = Path(temp.name)
    try:
        game = GameLog.load(temp_path)
        if not game.rounds:
            raise ValueError("Downloaded log has no rounds")
        unsupported = game.unsupported_reason
    except Exception as exc:
        temp_path.unlink(missing_ok=True)
        raise ApiError(f"Tenhou returned an invalid game log: {exc}", 502) from exc
    if unsupported:
        temp_path.unlink(missing_ok=True)
        raise ApiError(f"{unsupported}. Скачивание отклонено.", 400)
    try:
        temp_path.replace(destination)
    except Exception as exc:
        temp_path.unlink(missing_ok=True)
        raise ApiError(f"Could not save the game log: {exc}", 500) from exc
    with CACHE_LOCK:
        GAME_CACHE.clear()
    return GameLog.load(destination)


def get_compliance(game: GameLog, thresholds: dict[str, Any] | None, refresh: bool = False) -> dict[str, Any]:
    th = resolve_thresholds(thresholds)
    thash = f"{thresholds_hash(th)}-{COMPLIANCE_VERSION}"
    path = game.path.resolve()
    key = f"{path}:{game.path.stat().st_mtime_ns}:{thash}"
    with COMPLIANCE_LOCK:
        cached = COMPLIANCE_CACHE.get(key)
        if cached is not None and not refresh:
            COMPLIANCE_CACHE.move_to_end(key)
            return cached
        lock = COMPLIANCE_LOCKS.setdefault(key, threading.Lock())
    disk = compliance_cache_path(COMPLIANCE_DIR, game, thash)
    if not refresh and disk.is_file():
        try:
            payload = json.loads(disk.read_text(encoding="utf-8"))
            payload["cached"] = True
            with COMPLIANCE_LOCK:
                COMPLIANCE_CACHE[key] = payload
                while len(COMPLIANCE_CACHE) > 8:
                    COMPLIANCE_CACHE.popitem(last=False)
            return payload
        except Exception:
            disk.unlink(missing_ok=True)
    with lock:
        with COMPLIANCE_LOCK:
            cached = COMPLIANCE_CACHE.get(key)
            if cached is not None and not refresh:
                return cached
        payload = compute_compliance(game.path, th, workers=min(8, os.cpu_count() or 4))
        try:
            COMPLIANCE_DIR.mkdir(parents=True, exist_ok=True)
            temp = disk.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            temp.replace(disk)
        except Exception:
            pass
        with COMPLIANCE_LOCK:
            COMPLIANCE_CACHE[key] = payload
            while len(COMPLIANCE_CACHE) > 8:
                COMPLIANCE_CACHE.popitem(last=False)
        return payload


def get_profile(game: GameLog, thresholds: dict[str, Any] | None, refresh: bool = False,
                mortal: bool = False) -> dict[str, Any]:
    th = resolve_thresholds(thresholds)
    reference_source = "auto" if mortal else "proxy"
    thash = f"{thresholds_hash(th)}-{PROFILE_VERSION}-{reference_source}"
    path = game.path.resolve()
    key = f"{path}:{game.path.stat().st_mtime_ns}:{thash}"
    with PROFILE_LOCK:
        cached = PROFILE_CACHE.get(key)
        if cached is not None and not refresh:
            PROFILE_CACHE.move_to_end(key)
            cached = dict(cached)
            cached["cached"] = True
            return cached
    disk = compliance_cache_path(PROFILE_DIR, game, thash)
    if not refresh and disk.is_file():
        try:
            payload = json.loads(disk.read_text(encoding="utf-8"))
            payload["cached"] = True
            with PROFILE_LOCK:
                PROFILE_CACHE[key] = payload
                while len(PROFILE_CACHE) > 8:
                    PROFILE_CACHE.popitem(last=False)
            return payload
        except Exception:
            disk.unlink(missing_ok=True)
    lock = PROFILE_LOCKS.setdefault(key, threading.Lock())
    with lock:
        with PROFILE_LOCK:
            cached = PROFILE_CACHE.get(key)
            if cached is not None and not refresh:
                cached = dict(cached)
                cached["cached"] = True
                return cached
        payload = compute_style_profile(
            [game.path], th, workers=min(8, os.cpu_count() or 4),
            mortal_dir=MORTAL_REVIEW_DIR if mortal else None,
            reference_source=reference_source,
        )
        payload["reference_source"] = reference_source
        payload["cached"] = False
        try:
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            temp = disk.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            temp.replace(disk)
        except Exception:
            pass
        with PROFILE_LOCK:
            PROFILE_CACHE[key] = payload
            while len(PROFILE_CACHE) > 8:
                PROFILE_CACHE.popitem(last=False)
        return payload


def _backtest_paths() -> list[Path]:
    """Local games, one file per game id (tw= variants are duplicates)."""
    seen: dict[str, Path] = {}
    for path in list_game_paths(GAMES_DIR):
        try:
            game = get_game(path.name)
        except Exception:
            continue
        if game.unsupported_reason:
            continue
        current = seen.get(game.game_id)
        if current is None or len(path.name) < len(current.name):
            seen[game.game_id] = path
    return sorted(seen.values(), key=lambda item: item.name)


def get_backtest(thresholds: dict[str, Any] | None, refresh: bool = False,
                 compare: bool = False, limit: int = 0) -> dict[str, Any]:
    paths = _backtest_paths()
    if limit > 0:
        paths = paths[:limit]
    th = resolve_thresholds(thresholds)
    signature = "|".join(
        f"{path.name}:{path.stat().st_mtime_ns}:{path.stat().st_size}" for path in paths
    )
    key = hashlib.sha1(
        f"{signature}|{thresholds_hash(th)}|{int(compare)}|{BACKTEST_VERSION}".encode("utf-8")
    ).hexdigest()[:16]
    with BACKTEST_LOCK:
        cached = BACKTEST_CACHE.get(key)
        if cached is not None and not refresh:
            BACKTEST_CACHE.move_to_end(key)
            cached = dict(cached)
            cached["cached"] = True
            return cached
    disk = BACKTEST_DIR / f"{key}.json"
    if not refresh and disk.is_file():
        try:
            payload = json.loads(disk.read_text(encoding="utf-8"))
            payload["cached"] = True
            with BACKTEST_LOCK:
                BACKTEST_CACHE[key] = payload
                while len(BACKTEST_CACHE) > 4:
                    BACKTEST_CACHE.popitem(last=False)
            return payload
        except Exception:
            disk.unlink(missing_ok=True)
    lock = BACKTEST_LOCKS.setdefault(key, threading.Lock())
    with lock:
        with BACKTEST_LOCK:
            cached = BACKTEST_CACHE.get(key)
            if cached is not None and not refresh:
                return cached
        payload = compute_backtest(
            paths, th, compare=compare,
            workers=min(8, os.cpu_count() or 4),
        )
        payload["cached"] = False
        payload["thresholds_hash"] = thresholds_hash(th)
        try:
            BACKTEST_DIR.mkdir(parents=True, exist_ok=True)
            temp = disk.with_suffix(".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            temp.replace(disk)
        except Exception:
            pass
        with BACKTEST_LOCK:
            BACKTEST_CACHE[key] = payload
            while len(BACKTEST_CACHE) > 4:
                BACKTEST_CACHE.popitem(last=False)
        return payload


class Handler(BaseHTTPRequestHandler):
    server_version = "RiichiBranchLab/1.0"
    protocol_version = "HTTP/1.1"

    def _send_json(self, payload: Any, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        # Closing a "Connection: close" socket truncates large JSON bodies on Windows;
        # keep it open and let the client close after reading Content-Length.
        self.close_connection = False
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()

    def _read_json_limit(self, limit: int) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ApiError("Invalid Content-Length") from exc
        if length <= 0:
            raise ApiError("Invalid request body")
        if length > limit:
            raise ApiError("Request body too large", 413)
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as exc:
            raise ApiError("Invalid JSON body") from exc
        if not isinstance(payload, dict):
            raise ApiError("JSON body must be an object")
        return payload

    def _read_json(self) -> dict[str, Any]:
        return self._read_json_limit(128 * 1024)

    def _is_local_client(self) -> bool:
        return self.client_address[0] in {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

    def _import_majsoul(self) -> None:
        if not self._is_local_client():
            raise ApiError("Mahjong Soul import is available only on localhost", 403)
        token = self.headers.get("X-Import-Token", "")
        if not hmac.compare_digest(token, IMPORT_TOKEN):
            raise ApiError("Invalid import token", 403)
        payload = self._read_json_limit(IMPORT_BODY_LIMIT)
        if payload.get("format") != "branchlab/majsoul-actions":
            raise ApiError("Unsupported Mahjong Soul payload")
        head = payload.get("head") if isinstance(payload.get("head"), dict) else {}
        raw_id = str(head.get("uuid") or "")
        safe = re.sub(r"[^A-Za-z0-9_-]", "", raw_id)[:80]
        if not safe:
            digest = hashlib.sha1(
                json.dumps(payload, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            safe = f"mjs-{digest}"
        final = GAMES_DIR / f"{safe}.json"
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with tempfile.NamedTemporaryFile(dir=GAMES_DIR, suffix=".json", delete=False) as temp:
            temp.write(data)
            temp_path = Path(temp.name)
        try:
            game = GameLog.load(temp_path)
            if not game.rounds:
                raise ValueError("downloaded game has no rounds")
            if game.unsupported_reason:
                raise ApiError(f"{game.unsupported_reason}. Импорт отклонён.", 400)
        except ApiError:
            temp_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            temp_path.unlink(missing_ok=True)
            raise ApiError(f"Invalid Mahjong Soul log: {exc}", 400) from exc
        os.replace(temp_path, final)
        game = GameLog.load(final)
        self._send_json({"game": game.summary(), "file": final.name})

    def do_GET(self) -> None:
        try:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/games":
                games = []
                for path in list_game_paths(GAMES_DIR):
                    try:
                        games.append(get_game(path.name).summary())
                    except Exception:
                        continue
                games.sort(key=lambda item: (not item["supported"], item["file"]))
                self._send_json({"games": games})
                return
            if parsed.path == "/api/import-token":
                if not self._is_local_client():
                    raise ApiError("Import is available only on localhost", 403)
                self._send_json({"token": IMPORT_TOKEN})
                return
            if parsed.path == "/api/thresholds":
                self._send_json(
                    {
                        "schema": THRESHOLD_SCHEMA,
                        "defaults": DEFAULT_THRESHOLDS,
                        "schools": SCHOOL_DEFS,
                        "meta_schools": META_SCHOOL_DEFS,
                        "states": STATE_DEFS,
                    }
                )
                return
            if parsed.path == "/api/game":
                query = urllib.parse.parse_qs(parsed.query)
                game = get_game(query.get("file", [""])[0])
                self._send_json(game.summary())
                return
            if parsed.path == "/api/compliance":
                query = urllib.parse.parse_qs(parsed.query)
                game = get_game(query.get("file", [""])[0])
                _require_supported(game)
                thresholds = _parse_thresholds_param(query.get("thresholds", [""])[0])
                refresh = query.get("refresh", ["0"])[0] in {"1", "true", "yes"}
                self._send_json(get_compliance(game, thresholds, refresh=refresh))
                return
            if parsed.path == "/api/profile":
                query = urllib.parse.parse_qs(parsed.query)
                game = get_game(query.get("file", [""])[0])
                _require_supported(game)
                thresholds = _parse_thresholds_param(query.get("thresholds", [""])[0])
                refresh = query.get("refresh", ["0"])[0] in {"1", "true", "yes"}
                mortal = query.get("mortal", ["0"])[0] in {"1", "true", "yes"}
                self._send_json(get_profile(game, thresholds, refresh=refresh, mortal=mortal))
                return
            if parsed.path == "/api/timeline":
                query = urllib.parse.parse_qs(parsed.query)
                game = get_game(query.get("file", [""])[0])
                _require_supported(game)
                round_index = int(query.get("round", ["0"])[0])
                if not 0 <= round_index < len(game.rounds):
                    raise ApiError("Round not found", 404)
                self._send_json({"frames": ANALYZER.summaries(game, round_index)})
                return
            if parsed.path == "/api/state":
                query = urllib.parse.parse_qs(parsed.query)
                game = get_game(query.get("file", [""])[0])
                _require_supported(game)
                round_index = int(query.get("round", ["0"])[0])
                frame_index = int(query.get("frame", ["0"])[0])
                if not 0 <= round_index < len(game.rounds):
                    raise ApiError("Round not found", 404)
                mortal = query.get("mortal", ["0"])[0] in {"1", "true", "yes"}
                mortal_review = get_mortal_review(game) if mortal else None
                payload = ANALYZER.branch_state(
                    game,
                    round_index,
                    frame_index,
                    _parse_path(query.get("path", [""])[0]),
                    _parse_thresholds_param(query.get("thresholds", [""])[0]),
                    mortal_review=mortal_review,
                    reference_source="auto" if mortal else "proxy",
                )
                active = any(
                    str(
                        (option.get("payload", {}).get("evaluation", {}).get("reference") or {}).get(
                            "model", ""
                        )
                    ).startswith("mortal")
                    for option in payload.get("options", [])
                )
                payload["mortal"] = {
                    "requested": mortal,
                    "available": mortal_review is not None,
                    "active": active,
                }
                self._send_json(payload)
                return
            if parsed.path == "/api/mortal/branches":
                query = urllib.parse.parse_qs(parsed.query)
                game = get_game(query.get("file", [""])[0])
                _require_supported(game)
                round_index = int(query.get("round", ["0"])[0])
                frame_index = int(query.get("frame", ["0"])[0])
                self._send_json(get_live_branches(game, round_index, frame_index))
                return
            if parsed.path == "/api/events":
                query = urllib.parse.parse_qs(parsed.query)
                game = get_game(query.get("file", [""])[0])
                _require_supported(game)
                round_index = int(query.get("round", ["0"])[0])
                if not 0 <= round_index < len(game.rounds):
                    raise ApiError("Round not found", 404)
                events = []
                for index, event in enumerate(game.rounds[round_index]):
                    tag, data = event["tag"], event["data"]
                    text = tag
                    if tag in {"DRAW", "DISCARD"}:
                        text = f"P{data['player'] + 1} {tile_key(tile_from_id(data['tile'], game.red_fives))}"
                    elif tag == "CALL":
                        tiles = " ".join(tile_key(tile_from_id(tile, game.red_fives)) for tile in data["mentsu"])
                        text = f"P{data['caller'] + 1} {data['call_type']} {tiles}"
                    elif tag == "REACH":
                        text = f"P{data['player'] + 1} step {data['step']}"
                    elif tag == "AGARI":
                        text = f"P{data['winner'] + 1} win, {data['ten']['point']} pts"
                    elif tag == "RYUUKYOKU":
                        text = "ryuukyoku"
                    elif tag == "INIT":
                        text = f"dealer P{int(data['oya']) + 1}"
                    events.append({"index": index, "tag": tag, "text": text})
                self._send_json({"events": events})
                return
            if parsed.path == "/api/backtest":
                query = urllib.parse.parse_qs(parsed.query)
                thresholds = _parse_thresholds_param(query.get("thresholds", [""])[0])
                refresh = query.get("refresh", ["0"])[0] in {"1", "true", "yes"}
                compare = query.get("compare", ["0"])[0] in {"1", "true", "yes"}
                try:
                    limit = int(query.get("limit", ["0"])[0])
                except ValueError:
                    limit = 0
                self._send_json(get_backtest(thresholds, refresh=refresh, compare=compare, limit=max(0, limit)))
                return
            self._serve_static(parsed.path)
        except ApiError as exc:
            self._send_json({"error": str(exc)}, exc.status)
        except (ValueError, IndexError, KeyError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"Internal error: {exc}"}, 500)

    def do_POST(self) -> None:
        try:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/import-mjs":
                self._import_majsoul()
                return
            payload = self._read_json()
            if parsed.path == "/api/download":
                game = download_tenhou(str(payload.get("url", "")))
                self._send_json({"game": game.summary()})
                return
            if parsed.path == "/api/stats":
                game = get_game(str(payload.get("file", "")))
                _require_supported(game)
                round_index = int(payload.get("round", 0))
                frame_index = int(payload.get("frame", 0))
                if not 0 <= round_index < len(game.rounds):
                    raise ApiError("Round not found", 404)
                base = ANALYZER.branch_engine(
                    game,
                    round_index,
                    frame_index,
                    [str(value) for value in payload.get("path", [])],
                )
                method = str(payload.get("method", "schools"))
                seed = int(payload.get("seed", 42))
                raw_thresholds = payload.get("thresholds")
                thresholds = resolve_thresholds(raw_thresholds if isinstance(raw_thresholds, dict) else None)
                if method == "exact":
                    node_limit = max(100, min(int(payload.get("node_limit", 500)), 100000))
                    outcomes, info = exact_enumeration(base, node_limit=node_limit)
                    result = summarize(outcomes, game.names, "exact", seed, info)
                elif method == "schools":
                    node_limit = max(50, min(int(payload.get("node_limit", 400)), 20000))
                    samples = max(1, min(int(payload.get("samples", 1)), 50))
                    outcomes, info = school_guided_enumeration(
                        base,
                        thresholds=thresholds,
                        node_limit=node_limit,
                        samples=samples,
                        seed=seed,
                    )
                    result = summarize(outcomes, game.names, "schools", seed, info)
                else:
                    samples = max(10, min(int(payload.get("samples", 100)), 5000))
                    outcomes, info = monte_carlo(base, samples=samples, seed=seed)
                    result = summarize(outcomes, game.names, "monte-carlo", seed, info)
                self._send_json(result)
                return
            raise ApiError("Unknown API endpoint", 404)
        except ApiError as exc:
            self._send_json({"error": str(exc)}, exc.status)
        except (ValueError, IndexError, KeyError) as exc:
            self._send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self._send_json({"error": f"Internal error: {exc}"}, 500)

    def _serve_static(self, url_path: str) -> None:
        if url_path in {"/", ""}:
            path = WEB_DIR / "index.html"
        else:
            relative = urllib.parse.unquote(url_path).lstrip("/")
            path = (WEB_DIR / relative).resolve()
            if WEB_DIR.resolve() not in path.parents or not path.is_file():
                raise ApiError("Not found", 404)
        stat = path.stat()
        etag = f'W/"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type_for(path))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        return


class Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second process bind the same port without
    # any error; requests are then split randomly between both servers
    # (connection resets, half-initialised state). Exclusive binding makes a
    # duplicate instance fail loudly instead.
    allow_reuse_address = False
    daemon_threads = True
    # Default backlog is 5. A browser opens many parallel connections on load
    # and the timeline build holds the GIL for seconds, so the queue overflows
    # and Windows answers with connection resets.
    request_queue_size = 128

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        super().server_bind()

    def handle_error(self, request: Any, client_address: Any) -> None:
        # Browsers pre-open keep-alive sockets and drop them without a request
        # (WinError 10054/10053). Default socketserver printing would flood the
        # console with tracebacks that do not indicate an application error.
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


def main() -> None:
    parser = argparse.ArgumentParser(description="Riichi mahjong branch explorer")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8877)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    GAMES_DIR.mkdir(exist_ok=True)
    url = f"http://{args.host}:{args.port}"
    try:
        server = Server((args.host, args.port), Handler)
    except OSError:
        print(f"Riichi Branch Lab уже запущен: {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return
    print(f"Riichi Branch Lab: {url}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        MORTAL_LIVE.close()
        server.server_close()


if __name__ == "__main__":
    main()
