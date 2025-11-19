"""create persona access bindings"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql
from sqlalchemy import inspect


revision = "20251127_0001"
down_revision = "20251126_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    table_exists = inspector.has_table("persona_access")

    if not table_exists:
        op.create_table(
            "persona_access",
            sa.Column(
                "id",
                postgresql.UUID(as_uuid=True),
                primary_key=True,
                nullable=False,
                server_default=sa.text("gen_random_uuid()"),
            ),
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

    existing_indexes = {idx["name"] for idx in inspector.get_indexes("persona_access")} if table_exists else set()

    if "ix_persona_access_actor_id" not in existing_indexes:
        op.create_index("ix_persona_access_actor_id", "persona_access", ["actor_id"])
    if "ix_persona_access_persona_key" not in existing_indexes:
        op.create_index("ix_persona_access_persona_key", "persona_access", ["persona_key"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if not inspector.has_table("persona_access"):
        return
    existing_indexes = {idx["name"] for idx in inspector.get_indexes("persona_access")}
    if "ix_persona_access_persona_key" in existing_indexes:
        op.drop_index("ix_persona_access_persona_key", table_name="persona_access")
    if "ix_persona_access_actor_id" in existing_indexes:
        op.drop_index("ix_persona_access_actor_id", table_name="persona_access")
    op.drop_table("persona_access")
