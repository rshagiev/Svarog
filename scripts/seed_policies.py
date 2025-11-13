#!/usr/bin/env python3.11
from __future__ import annotations

import argparse
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[1]
POLICY_DIR = ROOT / "configs" / "policies"

import sys

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.svarok import models as svarok_models  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed policies/policy_versions with local presets.")
    parser.add_argument(
        "--db-url",
        required=True,
        help="SQLAlchemy/Postgres connection string (e.g. postgresql+psycopg://user:pass@host/db)",
    )
    parser.add_argument(
        "--created-by",
        default="seed",
        help="Value for policy_versions.created_by (default: seed)",
    )
    return parser.parse_args()


def _policy_key_from_path(path: Path, payload: dict[str, Any]) -> str:
    if payload.get("policy_key"):
        return str(payload["policy_key"])
    if payload.get("policy_id"):
        return str(payload["policy_id"])
    stem = path.stem
    return stem[4:] if stem.startswith("pol-") else stem


def _policy_payload(path: Path) -> tuple[str, int, dict[str, Any]]:
    raw_bytes = path.read_bytes()
    payload = json.loads(raw_bytes.decode("utf-8"))
    policy_key = _policy_key_from_path(path, payload)
    version_value = payload.get("version")
    try:
        version = int(version_value)
    except (TypeError, ValueError):
        version = 1
    payload = dict(payload)
    payload.setdefault("policy_key", policy_key)
    return policy_key, version, payload


def _ensure_policy(conn, policy_key: str, description: str | None) -> uuid.UUID:
    row = (
        conn.execute(
            sa.select(svarok_models.policies.c.id).where(svarok_models.policies.c.key == policy_key).limit(1)
        )
        .mappings()
        .first()
    )
    if row:
        return row["id"]
    policy_id = uuid.uuid4()
    conn.execute(
        sa.insert(svarok_models.policies).values(
            id=policy_id,
            key=policy_key,
            description=description,
            created_at=datetime.now(timezone.utc),
        )
    )
    return policy_id


def seed_policies(args: argparse.Namespace) -> int:
    engine = sa.create_engine(args.db_url)
    inserted = 0
    skipped = 0
    try:
        with engine.begin() as conn:
            for path in sorted(POLICY_DIR.glob("pol-*.json")):
                policy_key, version, payload = _policy_payload(path)
                policy_id = _ensure_policy(conn, policy_key, payload.get("description"))
                exists = (
                    conn.execute(
                        sa.select(sa.literal(True))
                        .select_from(svarok_models.policy_versions)
                        .where(
                            svarok_models.policy_versions.c.policy_id == policy_id,
                            svarok_models.policy_versions.c.version == version,
                        )
                        .limit(1)
                    )
                    .first()
                    is not None
                )
                if exists:
                    skipped += 1
                    print(f"[skip] {policy_key}@v{version} already present")
                    continue
                conn.execute(
                    sa.insert(svarok_models.policy_versions).values(
                        id=uuid.uuid4(),
                        policy_id=policy_id,
                        version=version,
                        is_active=(version == 1),
                        body=payload,
                        created_at=datetime.now(timezone.utc),
                        created_by=args.created_by,
                    )
                )
                inserted += 1
                print(f"[seed] {policy_key}@v{version} inserted from {path.name}")
    finally:
        engine.dispose()
    print(f"Done. inserted={inserted}, skipped={skipped}")
    return 0


def main() -> None:
    args = parse_args()
    raise SystemExit(seed_policies(args))


if __name__ == "__main__":
    main()
