from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import sqlalchemy as sa
from sqlalchemy.orm import Session

from services.lib import get_logger
from . import models

_ROOT = Path(__file__).resolve().parents[2]
_POLICY_DIR = _ROOT / "configs" / "policies"
logger = get_logger("leshiy")

_CACHE_TTL_SECONDS = max(0.0, float(os.getenv("POLICY_LOADER_CACHE_TTL", "5")))
_POLICY_CACHE: dict[str, tuple[float, "LoadedPolicy"]] = {}
_POLICY_CACHE_LOCK = threading.Lock()

_POLICY_ALIASES = {
    "balanced": "docx_default",
    "preset-balanced": "docx_default",
    "strict": "docx_default",
    "preset-strict": "docx_default",
    "permissive": "docx_default",
    "preset-permissive": "docx_default",
}


@dataclass(frozen=True, slots=True)
class LoadedPolicy:
    policy_key: str
    version: int | None
    version_id: str | None
    body: dict[str, Any]
    source: str


class PolicyStore:
    def __init__(self) -> None:
        self._current: LoadedPolicy | None = None

    def set(self, policy: LoadedPolicy) -> None:
        self._current = policy

    def get(self) -> LoadedPolicy:
        if not self._current:
            raise RuntimeError("policy_not_initialized")
        return self._current

    def clear(self) -> None:
        self._current = None


policy_store = PolicyStore()


def normalize_policy_key(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        raise ValueError("policy_preset_empty")
    lowered = value.lower()
    return _POLICY_ALIASES.get(lowered, lowered)


def set_active_policy(policy: LoadedPolicy) -> None:
    policy_store.set(policy)


def get_active_policy() -> LoadedPolicy:
    return policy_store.get()


def invalidate_policy_cache(policy_key: str | None = None) -> None:
    with _POLICY_CACHE_LOCK:
        if policy_key is None:
            _POLICY_CACHE.clear()
        else:
            _POLICY_CACHE.pop(policy_key, None)


def _cache_get(policy_key: str) -> LoadedPolicy | None:
    if _CACHE_TTL_SECONDS <= 0:
        return None
    with _POLICY_CACHE_LOCK:
        entry = _POLICY_CACHE.get(policy_key)
        if not entry:
            return None
        fetched_at, snapshot = entry
        if time.monotonic() - fetched_at > _CACHE_TTL_SECONDS:
            _POLICY_CACHE.pop(policy_key, None)
            return None
        return snapshot


def _cache_set(policy_key: str, snapshot: LoadedPolicy) -> None:
    if _CACHE_TTL_SECONDS <= 0:
        return
    with _POLICY_CACHE_LOCK:
        _POLICY_CACHE[policy_key] = (time.monotonic(), snapshot)


def _load_db_policy(session: Session, policy_key: str) -> dict[str, Any] | None:
    stmt = (
        sa.select(
            models.policy_versions.c.id.label("version_id"),
            models.policy_versions.c.version,
            models.policy_versions.c.body,
            models.policies.c.key,
        )
        .select_from(
            models.policy_versions.join(models.policies, models.policy_versions.c.policy_id == models.policies.c.id)
        )
        .where(models.policies.c.key == policy_key)
        .where(models.policy_versions.c.is_active.is_(True))
        .order_by(models.policy_versions.c.version.desc())
        .limit(1)
    )
    return session.execute(stmt).mappings().first()


def _candidate_policy_files(policy_key: str) -> list[Path]:
    candidates: list[str] = []
    if policy_key.startswith("preset-"):
        candidates.append(f"pol-{policy_key}.json")
    candidates.append(f"pol-preset-{policy_key}.json")
    return candidates


def _load_policy_from_file(policy_key: str, directory: Path | None = None) -> LoadedPolicy:
    folder = directory or _POLICY_DIR
    last_error: str | None = None
    for candidate in _candidate_policy_files(policy_key):
        file_path = folder / candidate
        try:
            content = file_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            last_error = f"missing:{file_path}"
            continue
        try:
            body = json.loads(content)
        except json.JSONDecodeError as exc:
            last_error = f"invalid:{file_path}:{exc}"
            continue
        normalized_body = dict(body)
        normalized_body.setdefault("policy_key", policy_key)
        version = normalized_body.get("version")
        try:
            parsed_version = int(version)
        except (TypeError, ValueError):
            parsed_version = None
        return LoadedPolicy(
            policy_key=policy_key,
            version=parsed_version,
            version_id=None,
            body=normalized_body,
            source="file",
        )
    logger.warning("policy_file_missing", policy_key=policy_key, error=last_error)
    return LoadedPolicy(policy_key=policy_key, version=None, version_id=None, body={"policy_key": policy_key}, source="file")


def load_policy(
    preset_key: str,
    session: Session | None = None,
    *,
    session_factory: Callable[[], Session] | None = None,
    policy_dir: Path | None = None,
    use_cache: bool = True,
) -> LoadedPolicy:
    policy_key = normalize_policy_key(preset_key)
    if use_cache:
        cached = _cache_get(policy_key)
        if cached:
            return cached

    snapshot: LoadedPolicy
    managed_session = False
    db_row: dict[str, Any] | None = None
    active_session = session
    if active_session is None and session_factory is not None:
        active_session = session_factory()
        managed_session = True
    try:
        if active_session is not None:
            db_row = _load_db_policy(active_session, policy_key)
    finally:
        if managed_session and active_session is not None:
            active_session.close()

    if db_row:
        body = dict(db_row.get("body") or {})
        body.setdefault("policy_key", policy_key)
        version_id = db_row.get("version_id")
        snapshot = LoadedPolicy(
            policy_key=policy_key,
            version=int(db_row.get("version")) if db_row.get("version") is not None else None,
            version_id=str(version_id) if version_id is not None else None,
            body=body,
            source="db",
        )
    else:
        if session is not None or session_factory is not None:
            logger.warning("policy_db_fallback_to_file", policy_key=policy_key)
        snapshot = _load_policy_from_file(policy_key, directory=policy_dir)

    if use_cache:
        _cache_set(policy_key, snapshot)
    return snapshot
