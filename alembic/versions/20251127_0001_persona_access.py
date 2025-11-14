"""create persona access bindings"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20251127_0001"
down_revision = "20251126_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "persona_access",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False, server_default=sa.text("gen_random_uuid()")),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("actors.actor_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "persona_key",
            sa.Text(),
            sa.ForeignKey("chat_personas.key", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("effect", sa.Text(), nullable=False, server_default=sa.text("'allow'::text")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("actor_id", "persona_key", name="uq_persona_access_actor_persona"),
        sa.CheckConstraint("effect = 'allow'", name="ck_persona_access_effect"),
    )
    op.create_index("ix_persona_access_actor_id", "persona_access", ["actor_id"])
    op.create_index("ix_persona_access_persona_key", "persona_access", ["persona_key"])


def downgrade() -> None:
    op.drop_index("ix_persona_access_persona_key", table_name="persona_access")
    op.drop_index("ix_persona_access_actor_id", table_name="persona_access")
    op.drop_table("persona_access")
