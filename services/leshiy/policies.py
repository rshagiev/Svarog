from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from services.lib import get_logger
from . import models

_ROOT = Path(__file__).resolve().parents[2]
_POLICY_DIR = _ROOT / "configs" / "policies"

logger = get_logger("leshiy")


@dataclass(frozen=True, slots=True)
class LoadedPolicy:
    policy_id: str
    version: str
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


def normalize_policy_id(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        raise ValueError("DOCX_POLICY_PRESET is empty")
    if value.startswith("preset-"):
        return value
    return f"preset-{value}"


def set_active_policy(policy: LoadedPolicy) -> None:
    policy_store.set(policy)


def get_active_policy() -> LoadedPolicy:
    return policy_store.get()


def load_policy(
    preset_id: str,
    session: Session | None = None,
    *,
    policy_dir: Path | None = None,
) -> LoadedPolicy:
    policy_id = normalize_policy_id(preset_id)
    directory = policy_dir or _POLICY_DIR
    if session is not None:
        row = (
            session.execute(
                sa.select(
                    models.policy_versions.c.policy_id,
                    models.policy_versions.c.version,
                    models.policy_versions.c.body,
                )
                .where(models.policy_versions.c.policy_id == policy_id)
                .order_by(models.policy_versions.c.created_at.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        if row:
            body = row["body"] or {}
            return LoadedPolicy(
                policy_id=row["policy_id"],
                version=str(row["version"]),
                body=body,
                source="db",
            )
    file_path = directory / f"pol-{policy_id}.json"
    try:
        raw_bytes = file_path.read_bytes()
    except FileNotFoundError:
        logger.warning("policy_file_missing", policy_id=policy_id, path=str(file_path))
        raw_bytes = b"{}"
        body: dict[str, Any] = {}
    else:
        try:
            body = json.loads(raw_bytes.decode("utf-8"))
        except json.JSONDecodeError as exc:
            logger.warning("policy_file_invalid", policy_id=policy_id, path=str(file_path), error=str(exc))
            body = {}
    version = f"file:{hashlib.sha256(raw_bytes).hexdigest()}"
    normalized_body = dict(body)
    normalized_body.setdefault("policy_id", policy_id)
    normalized_body.setdefault("version", version)
    return LoadedPolicy(policy_id=policy_id, version=version, body=normalized_body, source="file")
