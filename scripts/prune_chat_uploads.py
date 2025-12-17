#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path


DEFAULT_UPLOAD_DIR = Path(os.getenv("CHAT_UPLOAD_DIR", "./data/chat_uploads"))


@dataclass
class StaleFile:
    domain: str
    path: Path
    age_days: int
    size_bytes: int


def _iter_quarantine_files(root: Path) -> list[tuple[str, Path]]:
    records: list[tuple[str, Path]] = []
    for domain_dir in sorted(root.iterdir()):
        if not domain_dir.is_dir() or domain_dir.name.startswith("_"):
            continue
        quarantine_dir = domain_dir / "quarantine"
        if not quarantine_dir.is_dir():
            continue
        for candidate in sorted(quarantine_dir.iterdir()):
            if candidate.is_file():
                records.append((domain_dir.name, candidate))
    return records


def _find_stale_files(root: Path, older_than_days: int) -> list[StaleFile]:
    threshold = datetime.now(timezone.utc) - timedelta(days=older_than_days)
    stale: list[StaleFile] = []
    for domain, path in _iter_quarantine_files(root):
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
        if modified >= threshold:
            continue
        age_days = max(0, (datetime.now(timezone.utc) - modified).days)
        stale.append(StaleFile(domain=domain, path=path, age_days=age_days, size_bytes=stat.st_size))
    return stale


def _move_to_stale(root: Path, record: StaleFile) -> Path:
    stale_root = root / "_stale" / record.domain
    stale_root.mkdir(parents=True, exist_ok=True)
    destination = stale_root / record.path.name
    shutil.move(str(record.path), destination)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect or relocate stale chat uploads.")
    parser.add_argument("--upload-dir", default=str(DEFAULT_UPLOAD_DIR), help="chat uploads root (default: %(default)s)")
    parser.add_argument(
        "--older-than-days",
        type=int,
        default=30,
        help="mark files older than this many days as stale (default: %(default)s)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="move stale files into _stale/<domain>/ instead of reporting (dry-run by default)",
    )
    args = parser.parse_args()
    root = Path(args.upload_dir).resolve()
    if not root.exists():
        raise SystemExit(f"upload dir {root} does not exist")
    scanned = _iter_quarantine_files(root)
    stale = _find_stale_files(root, args.older_than_days)
    total_bytes = sum(item.size_bytes for item in stale)
    print(f"[prune] scanned {len(scanned)} quarantine entries in {root}")
    print(
        f"[prune] {len(stale)} file(s) older than {args.older_than_days} day(s); total size {total_bytes} bytes",
    )
    if not stale:
        return
    if not args.apply:
        print("[prune] dry-run complete; rerun with --apply to move files into _stale/")
        for item in stale:
            print(f"  - {item.path} ({item.age_days}d old, {item.size_bytes} bytes)")
        return
    for item in stale:
        destination = _move_to_stale(root, item)
        print(
            f"[prune] moved {item.path} ({item.age_days}d old) -> {destination}",
        )


if __name__ == "__main__":
    main()
