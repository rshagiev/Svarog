#!/usr/bin/env python3.11
from __future__ import annotations

import argparse
import hashlib
import json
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
    parser = argparse.ArgumentParser(description="Seed policy_versions with local policy presets.")
    parser.add_argument(
        "--db-url",
        required=True,
        help="SQLAlchemy/Postgres connection string (e.g. postgresql+psycopg://user:pass@host/db)",
    )
    parser.add_argument(
        "--signer",
        default="local-dev",
        help="Signer to record alongside the policy version (default: local-dev)",
    )
    parser.add_argument(
        "--signature",
        default="<dummy>",
        help="Signature placeholder stored with the policy version (default: <dummy>)",
    )
    return parser.parse_args()


def _policy_id_from_path(path: Path, payload: dict[str, Any]) -> str:
    if payload.get("policy_id"):
        return str(payload["policy_id"])
    stem = path.stem
    return stem[4:] if stem.startswith("pol-") else stem


def _compute_version(raw_bytes: bytes) -> str:
    return f"sha256:{hashlib.sha256(raw_bytes).hexdigest()}"


def _policy_payload(path: Path) -> tuple[str, str, dict[str, Any]]:
    raw_bytes = path.read_bytes()
    payload = json.loads(raw_bytes.decode("utf-8"))
    policy_id = _policy_id_from_path(path, payload)
    version = _compute_version(raw_bytes)
    payload = dict(payload)
    payload.setdefault("policy_id", policy_id)
    payload["version"] = payload.get("version") or version
    return policy_id, version, payload


def seed_policies(args: argparse.Namespace) -> int:
    engine = sa.create_engine(args.db_url)
    inserted = 0
    skipped = 0
    try:
        with engine.begin() as conn:
            for path in sorted(POLICY_DIR.glob("pol-*.json")):
                policy_id, version, payload = _policy_payload(path)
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
                    print(f"[skip] {policy_id}@{version} already present")
                    continue
                conn.execute(
                    sa.insert(svarok_models.policy_versions).values(
                        policy_id=policy_id,
                        version=version,
                        body=payload,
                        signer=args.signer,
                        signature=args.signature,
                        created_at=datetime.now(timezone.utc),
                    )
                )
                inserted += 1
                print(f"[seed] {policy_id}@{version} inserted from {path.name}")
    finally:
        engine.dispose()
    print(f"Done. inserted={inserted}, skipped={skipped}")
    return 0


def main() -> None:
    args = parse_args()
    raise SystemExit(seed_policies(args))


if __name__ == "__main__":
    main()
