"""add persona field to chat sessions"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20251125_0001"
down_revision = "20251124_0001"
branch_labels = None
depends_on = None


DEFAULT_PERSONA = "default"


def upgrade() -> None:
    op.add_column(
        "chat_sessions",
        sa.Column(
            "persona_key",
            sa.Text(),
            nullable=True,
            server_default=sa.text(f"'{DEFAULT_PERSONA}'::text"),
        ),
    )
    op.execute(
        sa.text("UPDATE chat_sessions SET persona_key = :default WHERE persona_key IS NULL").bindparams(
            default=DEFAULT_PERSONA
        )
    )


def downgrade() -> None:
    op.drop_column("chat_sessions", "persona_key")
