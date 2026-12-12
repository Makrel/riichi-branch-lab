#!/usr/bin/env python3
"""Conservative Mahjong Soul Gold replay downloader.

This script does NOT create accounts, solve CAPTCHAs, rotate accounts/IPs,
or bypass rate limits. It wraps the documented `tenhou-scraper` download
stage with one authorized account and hard safety caps.

It expects:
  - a todo.txt with one Mahjong Soul UUID per line;
  - an accounts.txt with exactly one account email;
  - the tenhou-scraper binary (https://github.com/NikkeTryHard/tenhou-to-mjai).

It does not discover players. Selection of "experienced, below-average"
players is done by tools/mjs_gold_select.py from an authorized amae-koromo
export, or by the operator.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import date
from pathlib import Path

DEFAULT_DELAY_MS = 2500
DEFAULT_MAX_PER_RUN = 200
DEFAULT_MAX_PER_DAY = 5000
MIN_DELAY_MS = 1000
HARD_MAX_PER_DAY = 20000
UUID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{19,63}$")


class ConfigError(RuntimeError):
    pass


def log(message: str) -> None:
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)


def read_one_account(path: Path) -> str:
    if not path.is_file():
        raise ConfigError(f"accounts file not found: {path}")
    lines = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if len(lines) != 1:
        raise ConfigError(
            "accounts.txt must contain exactly one authorized account "
            f"(found {len(lines)}); multi-account rotation is intentionally unsupported"
        )
    account = lines[0]
    if "@" not in account:
        raise ConfigError("accounts.txt must contain an email login")
    return account


def load_todo(path: Path) -> list[str]:
    if not path.is_file():
        raise ConfigError(f"todo file not found: {path}")
    seen: set[str] = set()
    result: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        value = raw.strip()
        if not value or value.startswith("#"):
            continue
        if not UUID_RE.fullmatch(value):
            raise ConfigError(f"invalid UUID in todo: {value!r}")
        if value not in seen:
            seen.add(value)
            result.append(value)
    if not result:
        raise ConfigError("todo.txt has no UUIDs")
    return result


def load_state(path: Path) -> dict:
    if not path.is_file():
        return {"date": "", "downloaded_today": 0, "total_downloaded": 0}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read state {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("state file must contain a JSON object")
    return data


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def reset_daily(state: dict, today: str) -> None:
    if state.get("date") != today:
        state["date"] = today
        state["downloaded_today"] = 0


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class Lock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.acquired = False

    def __enter__(self) -> "Lock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                pid = int(self.path.read_text(encoding="utf-8").strip().split()[0])
            except (OSError, ValueError):
                pid = -1
            if pid_alive(pid):
                raise ConfigError(f"another downloader is running (pid {pid})")
            log(f"removing stale lock (pid {pid})")
            self.path.unlink(missing_ok=True)
        text = f"{os.getpid()} {time.time()}\n"
        self.path.write_text(text, encoding="utf-8")
        self.acquired = True
        return self

    def __exit__(self, *exc: object) -> None:
        if self.acquired:
            self.path.unlink(missing_ok=True)


def count_completed(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open(encoding="utf-8", errors="replace") as handle:
        return sum(1 for line in handle if line.strip())


def find_scraper(explicit: str | None) -> str:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("TENHOU_SCRAPER")
    if env:
        candidates.append(env)
    for name in ("tenhou-scraper.exe", "tenhou-scraper"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file():
            return str(path)
    raise ConfigError(
        "tenhou-scraper not found. Build https://github.com/NikkeTryHard/tenhou-to-mjai "
        "and pass --scraper PATH or set TENHOU_SCRAPER."
    )


def build_command(
    *,
    scraper: str,
    accounts: Path,
    todo: Path,
    completed: Path,
    output: Path,
    server: str,
    limit: int,
    delay_ms: int,
) -> list[str]:
    return [
        scraper,
        "majsoul",
        "raw-download",
        "--accounts",
        str(accounts),
        "--todo",
        str(todo),
        "--completed",
        str(completed),
        "--output",
        str(output),
        "--server",
        server,
        "--limit",
        str(limit),
        "--delay-ms",
        str(delay_ms),
    ]


CHALLENGE_MARKERS = (
    "captcha",
    "cap-token",
    "cap token",
    "rate limit",
    "too many requests",
    "http 429",
    "status 429",
    "banned",
)


def classify_failure(output: str, returncode: int) -> int:
    text = output.lower()
    if any(marker in text for marker in CHALLENGE_MARKERS):
        return 2
    if "login failed" in text or "authentication" in text or "invalid credentials" in text:
        return 3
    return 4 if returncode else 0


def cmd_run(args: argparse.Namespace) -> int:
    accounts = Path(args.accounts)
    todo = Path(args.todo)
    output = Path(args.output)
    completed = Path(args.completed)
    state_path = Path(args.state)
    lock_path = state_path.with_suffix(".lock")
    log_dir = state_path.parent / "logs"

    account = read_one_account(accounts)
    todo_items = load_todo(todo)
    scraper = find_scraper(args.scraper)

    if args.delay_ms < MIN_DELAY_MS:
        raise ConfigError(f"--delay-ms must be >= {MIN_DELAY_MS}")
    if args.max_per_day > HARD_MAX_PER_DAY:
        raise ConfigError(f"--max-per-day hard limit is {HARD_MAX_PER_DAY}")

    today = date.today().isoformat()
    with Lock(lock_path):
        state = load_state(state_path)
        reset_daily(state, today)
        remaining_today = max(0, args.max_per_day - int(state.get("downloaded_today", 0)))
        if remaining_today == 0:
            log(f"daily cap reached ({args.max_per_day}); stop until tomorrow")
            return 0

        already_done = count_completed(completed)
        limit = min(args.max_per_run, remaining_today)
        pending = max(0, len(todo_items) - already_done)
        if pending == 0:
            log("todo is already complete")
            return 0
        limit = min(limit, pending)

        cmd = build_command(
            scraper=scraper,
            accounts=accounts,
            todo=todo,
            completed=completed,
            output=output,
            server=args.server,
            limit=limit,
            delay_ms=args.delay_ms,
        )
        log(f"account: {account}")
        log(f"todo: {len(todo_items)} UUIDs, completed: {already_done}, pending: {pending}")
        log(f"this run: {limit} games, delay {args.delay_ms} ms, server {args.server}")
        if args.dry_run:
            log("dry run: " + " ".join(cmd))
            return 0

        output.mkdir(parents=True, exist_ok=True)
        completed.parent.mkdir(parents=True, exist_ok=True)
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"download-{today}.log"

        env = os.environ.copy()
        password = os.environ.get(args.password_env)
        if not password:
            raise ConfigError(
                f"password env {args.password_env} is empty; set it for the authorized account"
            )
        env["MAJSOUL_PASSWORD"] = password

        before = count_completed(completed)
        started = time.time()
        log(f"running scraper; log: {log_path}")
        with log_path.open("a", encoding="utf-8") as log_handle:
            log_handle.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
            log_handle.write(" ".join(cmd) + "\n")
            log_handle.flush()
            process = subprocess.run(
                cmd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            log_handle.write(process.stdout or "")
            log_handle.flush()

        after = count_completed(completed)
        downloaded = max(0, after - before)
        state["total_downloaded"] = int(state.get("total_downloaded", 0)) + downloaded
        state["downloaded_today"] = int(state.get("downloaded_today", 0)) + downloaded
        state["last_run_at"] = int(time.time())
        state["last_exit_code"] = process.returncode
        save_state(state_path, state)

        elapsed = max(0.0, time.time() - started)
        log(
            f"downloaded this run: {downloaded} (exit {process.returncode}, "
            f"{elapsed:.0f}s); today: {state['downloaded_today']}/{args.max_per_day}; "
            f"total: {state['total_downloaded']}"
        )

        rc = 0 if (process.returncode == 0 and downloaded > 0) else classify_failure(
            process.stdout or "", process.returncode
        )
        if rc:
            if rc == 2:
                log("CAPTCHA / rate limit detected. Stop and do not retry automatically.")
            elif rc == 3:
                log("authentication failure. Check the single authorized account.")
            else:
                log("scraper failed. See the log; not retrying automatically.")
            return rc

        if args.convert and downloaded:
            convert_cmd = [
                scraper,
                "majsoul",
                "convert-raw",
                "--input",
                str(output),
                "--output",
                str(Path(args.mjai_output)),
            ]
            log("converting raw protobuf to MJAI")
            with log_path.open("a", encoding="utf-8") as log_handle:
                log_handle.write("\n$ " + " ".join(convert_cmd) + "\n")
                log_handle.flush()
                converted = subprocess.run(
                    convert_cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                log_handle.write(converted.stdout or "")
                log_handle.flush()
            if converted.returncode:
                log("conversion failed")
                return 4
        return 0


def cmd_status(args: argparse.Namespace) -> int:
    state = load_state(Path(args.state))
    todo_path = Path(args.todo)
    completed = Path(args.completed)
    todo = load_todo(todo_path) if todo_path.is_file() else []
    done = count_completed(completed)
    print(json.dumps({
        "state": state,
        "todo": len(todo),
        "completed": done,
        "pending": max(0, len(todo) - done),
    }, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--accounts", default="datasets/mjs-gold/accounts.txt")
    common.add_argument("--todo", default="datasets/mjs-gold/todo.txt")
    common.add_argument("--completed", default="datasets/mjs-gold/completed.log")
    common.add_argument("--state", default="datasets/mjs-gold/state.json")

    run = sub.add_parser("run", parents=[common], help="download one bounded batch")
    run.add_argument("--scraper")
    run.add_argument("--output", default="datasets/mjs-gold/raw")
    run.add_argument("--mjai-output", default="datasets/mjs-gold/mjai")
    run.add_argument("--server", choices=("en", "jp", "cn"), default="en")
    run.add_argument("--delay-ms", type=int, default=DEFAULT_DELAY_MS)
    run.add_argument("--max-per-run", type=int, default=DEFAULT_MAX_PER_RUN)
    run.add_argument("--max-per-day", type=int, default=DEFAULT_MAX_PER_DAY)
    run.add_argument("--password-env", default="MJS_PASSWORD")
    run.add_argument("--convert", action="store_true")
    run.add_argument("--dry-run", action="store_true")
    run.set_defaults(func=cmd_run)

    status = sub.add_parser("status", parents=[common], help="show progress")
    status.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())