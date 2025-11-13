"""add chat messages table and vet metadata"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20251123_0001"
down_revision = "20251122_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_files", sa.Column("vet_policy_key", sa.Text(), nullable=True))
    op.add_column("chat_files", sa.Column("vet_policy_version", sa.Integer(), nullable=True))
    op.add_column(
        "chat_files",
        sa.Column("vet_policy_version_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column("chat_files", sa.Column("vet_policy_source", sa.Text(), nullable=True))
    op.add_column("chat_files", sa.Column("vet_trace_id", postgresql.UUID(as_uuid=True), nullable=True))

    op.create_table(
        "chat_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_actor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("message_text", sa.Text(), nullable=False),
        sa.Column(
            "attachments",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["owner_actor_id"], ["actors.actor_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_chat_messages_owner_created_at",
        "chat_messages",
        ["owner_actor_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_chat_messages_owner_created_at", table_name="chat_messages")
    op.drop_table("chat_messages")

    op.drop_column("chat_files", "vet_trace_id")
    op.drop_column("chat_files", "vet_policy_source")
    op.drop_column("chat_files", "vet_policy_version_id")
    op.drop_column("chat_files", "vet_policy_version")
    op.drop_column("chat_files", "vet_policy_key")
