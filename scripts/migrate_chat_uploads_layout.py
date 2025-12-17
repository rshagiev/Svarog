#!/usr/bin/env python3
"""Reorganize chat_uploads into domain/quarantine|vetted layout and update stored_path."""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models
from services.lib import get_logger, get_sessionmaker

logger = get_logger("migrate_chat_uploads")


@dataclass
class RootEntry:
    file_id: str
    old_path: str
    expected_target: str
    exists_on_disk: bool
    local_source: Path


@dataclass
class OrphanInfo:
    path: Path
    size_bytes: int
    mtime: datetime


class PathMapper:
    """Bi-directional mapping between stored paths (DB) and local filesystem paths."""

    def __init__(self, entries: Sequence[str] | None = None) -> None:
        self._maps: list[tuple[Path, Path]] = []
        if not entries:
            return
        for raw in entries:
            if "=" not in raw:
                raise ValueError(f"Invalid --path-map value '{raw}', expected SRC=DST")
            src, dst = raw.split("=", 1)
            self._maps.append((_ensure_absolute(Path(src)), _ensure_absolute(Path(dst))))

    def to_local(self, path_like: str | Path) -> Path:
        candidate = _ensure_absolute(Path(path_like))
        for src, dst in self._maps:
            try:
                relative = candidate.relative_to(src)
            except ValueError:
                continue
            return _ensure_absolute(dst / relative)
        return candidate

    def to_remote(self, local_path: Path) -> str:
        candidate = _ensure_absolute(local_path)
        for src, dst in self._maps:
            try:
                relative = candidate.relative_to(dst)
            except ValueError:
                continue
            return str(_ensure_absolute(src / relative))
        return str(candidate)


def _ensure_absolute(path_obj: Path | str) -> Path:
    path = Path(path_obj).expanduser()
    return path.resolve(strict=False)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="perform the moves and DB updates (default: dry-run)",
    )
    parser.add_argument(
        "--upload-dir",
        default=os.getenv("CHAT_UPLOAD_DIR", "./data/chat_uploads"),
        help="root directory of chat uploads (defaults to CHAT_UPLOAD_DIR env or ./data/chat_uploads)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="optional limit of rows to process",
    )
    parser.add_argument(
        "--path-map",
        action="append",
        default=[],
        metavar="SRC=DST",
        help="map stored_path prefixes to local filesystem prefixes (can be repeated)",
    )
    parser.add_argument(
        "--report-orphans",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="scan and report orphan files in chat_uploads root (defaults to true in dry-run)",
    )
    parser.add_argument(
        "--quarantine-orphans",
        action="store_true",
        help="move orphaned files into _orphaned/<timestamp>/ (requires --apply)",
    )
    parser.add_argument(
        "--older-than-days",
        type=int,
        default=None,
        help="only consider orphan candidates older than the given number of days",
    )
    return parser.parse_args()


def _build_paths(upload_dir: Path, domain_key: str, stored_name: str) -> tuple[Path, Path]:
    normalized = gateway_api._normalize_data_domain_key(domain_key)
    base = upload_dir / normalized
    return base / "quarantine" / stored_name, base / "vetted" / stored_name


def _update_db_stored_path(SessionLocal, file_id, new_path: str) -> bool:
    session = SessionLocal()
    try:
        session.execute(
            sa.update(models.chat_files)
            .where(models.chat_files.c.id == file_id)
            .values(stored_path=new_path)
        )
        session.commit()
        return True
    except Exception:
        session.rollback()
        logger.error("db_update_failed", file_id=str(file_id), target=new_path)
        return False
    finally:
        session.close()


def _select_rows(session: sa.orm.Session, limit: int | None) -> Iterable[Mapping[str, object]]:
    stmt = (
        sa.select(
            models.chat_files.c.id,
            models.chat_files.c.stored_path,
            models.chat_files.c.vet_status,
            models.chat_files.c.size_bytes,
            models.chat_files.c.data_domain_id,
            models.chat_files.c.original_name,
            models.data_domains.c.key.label("data_domain_key"),
        )
        .select_from(
            models.chat_files.outerjoin(models.data_domains, models.chat_files.c.data_domain_id == models.data_domains.c.id)
        )
        .order_by(models.chat_files.c.created_at.asc())
    )
    if limit:
        stmt = stmt.limit(limit)
    return session.execute(stmt).mappings().all()


def _collision_suffix(path: Path, counter: int) -> Path:
    stem = path.stem
    suffix = path.suffix
    return path.with_name(f"{stem}_dup{counter}{suffix}")


def _is_in_root(candidate: Path, root: Path) -> bool:
    candidate_abs = _ensure_absolute(candidate)
    root_abs = _ensure_absolute(root)
    try:
        relative = candidate_abs.relative_to(root_abs)
    except ValueError:
        return False
    return len(relative.parts) == 1


def _detect_orphans(upload_dir: Path, known_basenames: set[str], older_than_days: int | None) -> list[OrphanInfo]:
    candidates: list[OrphanInfo] = []
    threshold: datetime | None = None
    if older_than_days is not None and older_than_days >= 0:
        threshold = datetime.now(timezone.utc) - timedelta(days=older_than_days)
    for entry in sorted(upload_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file():
            continue
        if entry.name in known_basenames:
            continue
        stat = entry.stat()
        mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
        if threshold and mtime > threshold:
            continue
        candidates.append(OrphanInfo(path=entry, size_bytes=stat.st_size, mtime=mtime))
    return candidates


def _print_db_root_report(entries: Sequence[RootEntry]) -> None:
    print("--- db_tracked_in_root ---")
    if not entries:
        print("none")
        return
    for entry in entries:
        print(
            f"{entry.file_id} | old={entry.old_path} | target={entry.expected_target} | exists={entry.exists_on_disk}"
        )


def _print_orphan_report(orphans: Sequence[OrphanInfo], older_than_days: int | None) -> None:
    print("--- orphan_report ---")
    print(f"candidates: {len(orphans)} (older_than_days={older_than_days})")
    preview = list(orphans[:20])
    for info in preview:
        print(
            f"- {info.path.name} size={info.size_bytes}B mtime={info.mtime.isoformat()} source={info.path}"
        )
    remaining = len(orphans) - len(preview)
    if remaining > 0:
        print(f"... {remaining} more files omitted")


def _quarantine_orphans(upload_dir: Path, orphans: Sequence[OrphanInfo]) -> Path | None:
    if not orphans:
        return None
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    base = upload_dir / "_orphaned" / timestamp
    suffix = 1
    while base.exists():
        suffix += 1
        base = upload_dir / "_orphaned" / f"{timestamp}_{suffix}"
    base.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, object]] = []
    for info in orphans:
        destination = base / info.path.name
        gateway_api._move_chat_file(info.path, destination)
        manifest.append(
            {
                "name": info.path.name,
                "size_bytes": info.size_bytes,
                "mtime": info.mtime.isoformat(),
                "source_path": str(info.path),
                "quarantined_to": str(destination),
            }
        )
    manifest_path = base / "orphan_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"quarantined_orphans: {len(orphans)} -> {base}")
    return base


def migrate(
    upload_dir: Path,
    apply: bool,
    limit: int | None,
    path_mapper: PathMapper,
    report_orphans: bool,
    quarantine_orphans: bool,
    older_than_days: int | None,
) -> None:
    upload_dir = _ensure_absolute(upload_dir)
    if quarantine_orphans and not apply:
        raise SystemExit("--quarantine-orphans requires --apply")
    SessionLocal = get_sessionmaker(os.getenv("DATABASE_URL"))
    stats = {
        "total": 0,
        "missing": 0,
        "exists": 0,
        "already_in_place": 0,
        "would_move": 0,
        "moved": 0,
        "collisions": 0,
        "skipped_equal": 0,
        "renamed": 0,
    }
    upload_dir.mkdir(parents=True, exist_ok=True)
    db_tracked_root: list[RootEntry] = []
    known_basenames: set[str] = set()

    session = SessionLocal()
    try:
        rows = _select_rows(session, limit)
    finally:
        session.close()

    for row in rows:
        stats["total"] += 1
        file_id = row["id"]
        vet_status = (row["vet_status"] or "").strip().lower()
        domain_key = row.get("data_domain_key") or gateway_api.DEFAULT_DATA_DOMAIN_KEY
        stored_path_raw = row["stored_path"]
        stored_name = Path(stored_path_raw).name
        known_basenames.add(stored_name)
        stored_path_local = path_mapper.to_local(stored_path_raw)
        quarantine_path, vetted_path = _build_paths(upload_dir, domain_key, stored_name)
        target_path = vetted_path if vet_status == "vetted_ok" else quarantine_path

        exists = stored_path_local.exists()
        stats["exists"] += int(exists)
        if _is_in_root(stored_path_local, upload_dir):
            db_tracked_root.append(
                RootEntry(
                    file_id=str(file_id),
                    old_path=str(stored_path_raw),
                    expected_target=path_mapper.to_remote(target_path),
                    exists_on_disk=exists,
                    local_source=stored_path_local,
                )
            )
        if not exists:
            stats["missing"] += 1
            logger.warning("missing_source", file_id=str(file_id), path=str(stored_path_raw))
            continue

        if stored_path_local.resolve() == target_path.resolve():
            stats["already_in_place"] += 1
            if apply:
                _update_db_stored_path(SessionLocal, file_id, path_mapper.to_remote(target_path))
            continue

        final_target = target_path
        collision = target_path.exists()
        if collision:
            stats["collisions"] += 1
            source_size = stored_path_local.stat().st_size
            target_size = target_path.stat().st_size
            if source_size == target_size:
                stats["skipped_equal"] += 1
                if apply:
                    _update_db_stored_path(SessionLocal, file_id, path_mapper.to_remote(target_path))
                continue
            counter = 1
            while final_target.exists():
                counter += 1
                final_target = _collision_suffix(target_path, counter)
            stats["renamed"] += 1

        stats["would_move"] += 1
        logger.info(
            "plan_move" if not apply else "apply_move",
            file_id=str(file_id),
            vet_status=vet_status,
            domain_key=domain_key,
            source=str(stored_path_raw),
            target=path_mapper.to_remote(final_target),
        )
        if not apply:
            continue

        final_target.parent.mkdir(parents=True, exist_ok=True)
        gateway_api._move_chat_file(stored_path_local, final_target)

        if _update_db_stored_path(SessionLocal, file_id, path_mapper.to_remote(final_target)):
            stats["moved"] += 1

    orphan_infos: list[OrphanInfo] = []
    if report_orphans or (apply and quarantine_orphans):
        orphan_infos = _detect_orphans(upload_dir, known_basenames, older_than_days)
        stats["orphan_candidates"] = len(orphan_infos)
    if report_orphans:
        _print_orphan_report(orphan_infos, older_than_days)
    if apply and quarantine_orphans and orphan_infos:
        quarantine_dir = _quarantine_orphans(upload_dir, orphan_infos)
        if quarantine_dir:
            stats["orphans_quarantined"] = len(orphan_infos)
    stats["db_tracked_in_root"] = len(db_tracked_root)

    print("--- migration summary ---")
    for key, value in stats.items():
        print(f"{key}: {value}")
    mode = "APPLY" if apply else "DRY-RUN"
    print(f"mode: {mode}, upload_dir: {upload_dir}")
    _print_db_root_report(db_tracked_root)


def main() -> None:
    args = parse_args()
    upload_dir = _ensure_absolute(Path(args.upload_dir))
    path_mapper = PathMapper(args.path_map)
    report_orphans = args.report_orphans
    if report_orphans is None:
        report_orphans = not args.apply
    migrate(
        upload_dir,
        apply=args.apply,
        limit=args.limit,
        path_mapper=path_mapper,
        report_orphans=report_orphans,
        quarantine_orphans=args.quarantine_orphans,
        older_than_days=args.older_than_days,
    )


if __name__ == "__main__":
    main()
