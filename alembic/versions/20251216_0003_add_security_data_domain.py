"""add security data domain"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20251216_0003"
down_revision = "20251216_0002"
branch_labels = None
depends_on = None


_DOMAIN_KEY = "security"
_DOMAIN_DESCRIPTION = "Security / incident response / secrets"

data_domains_table = sa.table(
    "data_domains",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("key", sa.Text()),
    sa.column("description", sa.Text()),
    sa.column("created_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    conn = op.get_bind()
    existing_id = conn.execute(
        sa.select(data_domains_table.c.id).where(data_domains_table.c.key == _DOMAIN_KEY)
    ).scalar_one_or_none()
    if existing_id:
        return
    domain_id = uuid.uuid4()
    conn.execute(
        sa.insert(data_domains_table).values(
            id=domain_id,
            key=_DOMAIN_KEY,
            description=_DOMAIN_DESCRIPTION,
            created_at=datetime.now(timezone.utc),
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    domain_id = conn.execute(
        sa.select(data_domains_table.c.id).where(data_domains_table.c.key == _DOMAIN_KEY)
    ).scalar_one_or_none()
    if not domain_id:
        return
    conn.execute(
        sa.text("DELETE FROM data_domain_access WHERE data_domain_id = :domain_id"),
        {"domain_id": domain_id},
    )
    conn.execute(
        sa.text("UPDATE chat_files SET data_domain_id = NULL WHERE data_domain_id = :domain_id"),
        {"domain_id": domain_id},
    )
    conn.execute(
        sa.text("DELETE FROM data_domains WHERE id = :domain_id"),
        {"domain_id": domain_id},
    )
