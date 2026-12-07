#!/usr/bin/env python3
"""Download Tenhou Houou archives from the Hugging Face dataset.

Repository: nikketryhard/tenhou-houou-mjai
Selected by default: all tenhou-houou-YYYY.tar shards (4-player hanchan, MJAI)
and tenhou-original-xml.tar.zst (source SQLite databases for XML export).
Mahjong Soul shards are opt-in via --include-mjs.

The downloader uses only the Python standard library, resumes partial files
with HTTP Range requests and verifies SHA-256 against Hugging Face LFS metadata.

Examples:
  python tools/download_hf_tenhou.py --dry-run
  python tools/download_hf_tenhou.py --years 2019-2026
  python tools/download_hf_tenhou.py --years 2024 --no-xml-db
  python tools/download_hf_tenhou.py --include-mjs
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO_ID = "nikketryhard/tenhou-houou-mjai"
TREE_URL = f"https://huggingface.co/api/datasets/{REPO_ID}/tree/main?recursive=true"
RESOLVE_URL = f"https://huggingface.co/datasets/{REPO_ID}/resolve/main/"
USER_AGENT = "riichi-branch-lab-dataset-downloader/1.0"

TENHOU_RE = re.compile(r"^tenhou-houou-(\d{4})\.tar$")
MJS_RE = re.compile(r"^majsoul-(jade|throne)-(\d{4})\.tar$")
XML_DB_NAME = "tenhou-original-xml.tar.zst"

CHUNK = 1 << 20
MAX_RETRIES = 6
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = PROJECT_ROOT / "datasets" / "tenhou-houou-mjai"


def fmt_size(num: int) -> str:
    value = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"


def parse_years(spec: str | None) -> set[int] | None:
    if not spec:
        return None
    years: set[int] = set()
    for token in spec.replace(" ", "").split(","):
        if not token:
            continue
        if "-" in token:
            start, end = token.split("-", 1)
            first, last = int(start), int(end)
            if first > last:
                raise argparse.ArgumentTypeError(f"bad range: {token}")
            years.update(range(first, last + 1))
        else:
            years.add(int(token))
    return years


def load_manifest() -> list[dict]:
    request = urllib.request.Request(TREE_URL, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.load(response)
    except (urllib.error.URLError, TimeoutError) as exc:
        sys.exit(f"Cannot read Hugging Face file list: {exc}")
    return [entry for entry in data if entry.get("type") == "file" and entry.get("path")]


def select_files(
    manifest: list[dict], years: set[int] | None, include_xml_db: bool, include_mjs: bool
) -> list[dict]:
    tenhou: list[tuple[int, dict]] = []
    mjs: list[tuple[int, int, dict]] = []
    xml_db: dict | None = None

    available_years: set[int] = set()
    for entry in manifest:
        name = Path(entry["path"]).name

        match = TENHOU_RE.match(name)
        if match:
            year = int(match.group(1))
            available_years.add(year)
            if years is None or year in years:
                tenhou.append((year, entry))
            continue

        match = MJS_RE.match(name)
        if match and include_mjs:
            year = int(match.group(2))
            kind_order = 0 if match.group(1) == "jade" else 1
            if years is None or year in years:
                mjs.append((year, kind_order, entry))
            continue

        if include_xml_db and name == XML_DB_NAME:
            xml_db = entry

    if years is not None:
        missing = sorted(years - available_years)
        if missing:
            print("No Tenhou shards for year(s): " + ", ".join(map(str, missing)))

    tenhou.sort(key=lambda item: item[0])
    mjs.sort(key=lambda item: (item[0], item[1]))
    selected = [entry for _, entry in tenhou]
    selected.extend(entry for _, _, entry in mjs)
    if xml_db is not None:
        selected.append(xml_db)
    return selected


def nearest_existing(path: Path) -> Path:
    current = path
    while not current.exists() and current != current.parent:
        current = current.parent
    return current


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def retry_delay(error: Exception, attempt: int) -> int:
    headers = getattr(error, "headers", None)
    if headers is not None:
        value = headers.get("Retry-After")
        if value and value.isdigit():
            return min(int(value), 300)
    return min(60, 2**attempt)


def download_file(url: str, dest: Path, size: int, expected_sha256: str | None, verify: bool) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")

    if dest.exists() and dest.stat().st_size == size:
        if not verify:
            print("  already downloaded")
            return
        if sha256_file(dest) == expected_sha256:
            print("  already downloaded, sha256 ok")
            return
        print("  existing file failed sha256, downloading again")

    if part.exists() and part.stat().st_size > size:
        part.unlink()

    attempt = 0
    while True:
        offset = part.stat().st_size if part.exists() else 0
        if offset >= size:
            break

        request = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Range": f"bytes={offset}-"}
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                # If the server ignored Range and sent the whole body, restart from zero.
                if offset and getattr(response, "status", 200) == 200:
                    offset = 0
                mode = "ab" if offset else "wb"
                done = offset
                last_report = 0.0
                with part.open(mode) as handle:
                    while True:
                        chunk = response.read(CHUNK)
                        if not chunk:
                            break
                        handle.write(chunk)
                        done += len(chunk)
                        now = time.monotonic()
                        if now - last_report >= 1.0:
                            last_report = now
                            percent = 100.0 * done / size if size else 0.0
                            print(
                                f"\r  {percent:5.1f}%  {fmt_size(done)} / {fmt_size(size)}",
                                end="",
                                flush=True,
                            )
            print()
            if part.stat().st_size < size:
                raise OSError(f"incomplete file: {part.stat().st_size} of {size} bytes")
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 416 and part.exists() and part.stat().st_size == size:
                break
            if exc.code in (401, 403, 404):
                raise
            attempt += 1
            if attempt > MAX_RETRIES:
                raise
            wait = retry_delay(exc, attempt)
        except (
            urllib.error.URLError,
            TimeoutError,
            ConnectionError,
            OSError,
            http.client.HTTPException,
        ) as exc:
            attempt += 1
            if attempt > MAX_RETRIES:
                raise
            wait = retry_delay(exc, attempt)
        print(f"\n  retrying in {wait}s ({exc})")
        time.sleep(wait)

    downloaded_size = part.stat().st_size
    if downloaded_size != size:
        raise OSError(f"size mismatch: {downloaded_size} of {size} bytes")

    if expected_sha256:
        print("  verifying sha256...")
        actual = sha256_file(part)
        if actual != expected_sha256:
            part.unlink(missing_ok=True)
            raise OSError("sha256 mismatch, partial file removed; run again to redownload")

    part.replace(dest)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download Tenhou Houou archives from Hugging Face (resumable)."
    )
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument(
        "--years",
        help="Tenhou years to fetch, e.g. '2022-2026' or '2022,2024' (default: all)",
    )
    parser.add_argument(
        "--include-mjs",
        action="store_true",
        help="also download Mahjong Soul Jade/Throne shards (not compatible with the Tenhou-only loader)",
    )
    parser.add_argument(
        "--xml-db",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="include tenhou-original-xml.tar.zst with the source SQLite databases",
    )
    parser.add_argument("--verify", action="store_true", help="re-hash already downloaded files")
    parser.add_argument("--dry-run", action="store_true", help="show what would be downloaded")
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    args = parser.parse_args()

    try:
        years = parse_years(args.years)
    except (ValueError, argparse.ArgumentTypeError) as exc:
        sys.exit(f"Bad --years value: {exc}")

    manifest = load_manifest()
    selected = select_files(manifest, years, args.xml_db, args.include_mjs)
    if not selected:
        sys.exit("Nothing matched the selection.")

    total = sum(int(entry["size"]) for entry in selected)
    free = shutil.disk_usage(nearest_existing(args.dest)).free

    print(f"Destination: {args.dest}")
    print(f"Selected {len(selected)} file(s), {fmt_size(total)} total; free space {fmt_size(free)}:")
    width = max(len(entry["path"]) for entry in selected)
    for entry in selected:
        print(f"  {entry['path']:<{width}}  {fmt_size(int(entry['size']))}")
    if free < total:
        print("WARNING: not enough free disk space.")

    if args.dry_run:
        return

    if not args.yes:
        if not sys.stdin.isatty():
            sys.exit("Refusing to start without --yes in non-interactive mode.")
        answer = input("Proceed? [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            sys.exit("Aborted.")

    for index, entry in enumerate(selected, 1):
        name = entry["path"]
        size = int(entry["size"])
        sha = (entry.get("lfs") or {}).get("oid")
        print(f"[{index}/{len(selected)}] {name} ({fmt_size(size)})")
        if not sha:
            print("  WARNING: no LFS sha256 in metadata, verification skipped")
        url = RESOLVE_URL + urllib.parse.quote(name, safe="/") + "?download=true"
        try:
            download_file(url, args.dest / name, size, sha, args.verify)
        except KeyboardInterrupt:
            sys.exit("\nInterrupted; partial files are kept for resume.")
        except (urllib.error.URLError, OSError) as exc:
            sys.exit(f"\nFailed on {name}: {exc}")

    print(f"\nDone. Files are in {args.dest}")
    print("Next steps:")
    print(f"  tar xf {args.dest / 'tenhou-houou-2024.tar'}")
    print(f"  tar --zstd -xf {args.dest / XML_DB_NAME}   # or use 7-Zip")
    print("  Export XML from the SQLite databases with tenhou-scraper:")
    print("  https://github.com/NikkeTryHard/tenhou-to-mjai")
    print("Tenhou logs must not be published; datasets/ is excluded from Git.")


if __name__ == "__main__":
    main()