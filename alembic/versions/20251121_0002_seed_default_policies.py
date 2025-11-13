"""seed default policy rows"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20251121_0002"
down_revision = "20251121_0001"
branch_labels = None
depends_on = None

ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = ROOT / "configs" / "policies"

POLICY_SEEDS = [
    {
        "key": "docx_default",
        "description": "Baseline DOCX policy",
        "file": "pol-preset-docx_default.json",
        "version": 1,
    },
    {
        "key": "chat_input_default",
        "description": "Default chat input guard policy",
        "file": "pol-preset-chat_input_default.json",
        "version": 1,
    },
    {
        "key": "chat_output_default",
        "description": "Default chat output guard policy",
        "file": "pol-preset-chat_output_default.json",
        "version": 1,
    },
    {
        "key": "file_vet_default",
        "description": "Default chat file vet policy",
        "file": "pol-preset-file_vet_default.json",
        "version": 1,
    },
]


policies_table = sa.table(
    "policies",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("key", sa.Text()),
    sa.column("description", sa.Text()),
    sa.column("created_at", sa.DateTime(timezone=True)),
)

policy_versions_table = sa.table(
    "policy_versions",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("policy_id", postgresql.UUID(as_uuid=True)),
    sa.column("version", sa.Integer()),
    sa.column("is_active", sa.Boolean()),
    sa.column("body", postgresql.JSONB(astext_type=sa.Text())),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("created_by", sa.Text()),
)


def _load_body(filename: str, key: str) -> dict[str, object]:
    path = POLICY_DIR / filename
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload = dict(payload)
    payload.setdefault("policy_key", key)
    return payload


def upgrade() -> None:
    conn = op.get_bind()
    now = datetime.now(timezone.utc)
    for seed in POLICY_SEEDS:
        body = _load_body(seed["file"], seed["key"])
        policy_id = uuid.uuid4()
        conn.execute(
            sa.insert(policies_table).values(
                id=policy_id,
                key=seed["key"],
                description=seed["description"],
                created_at=now,
            )
        )
        conn.execute(
            sa.insert(policy_versions_table).values(
                id=uuid.uuid4(),
                policy_id=policy_id,
                version=seed["version"],
                is_active=True,
                body=body,
                created_at=now,
                created_by="seed:20251121",
            )
        )


def downgrade() -> None:
    conn = op.get_bind()
    for seed in POLICY_SEEDS:
        policy_row = conn.execute(
            sa.select(policies_table.c.id).where(policies_table.c.key == seed["key"])
        ).scalar_one_or_none()
        if not policy_row:
            continue
        conn.execute(sa.delete(policy_versions_table).where(policy_versions_table.c.policy_id == policy_row))
        conn.execute(sa.delete(policies_table).where(policies_table.c.id == policy_row))
