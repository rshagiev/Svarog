"""add index for audit actor id"""

from __future__ import annotations

from alembic import op


revision = "20251112_0009"
down_revision = "20251112_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_audit_data_actor_id_text "
        "ON audit_log ((data->>'actor_id'))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_audit_data_actor_id_text")
