"""add chat sessions and link messages"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20251124_0001"
down_revision = "20251123_0001"
branch_labels = None
depends_on = None


DEFAULT_SESSION_TITLE = "Default session"


def upgrade() -> None:
    op.create_table(
        "chat_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.Text(), nullable=False, server_default="New chat"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
            server_onupdate=sa.func.now(),
        ),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_chat_sessions_user_created_at",
        "chat_sessions",
        ["user_id", "created_at"],
    )

    op.add_column(
        "chat_messages",
        sa.Column("chat_session_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "chat_messages_chat_session_id_fkey",
        "chat_messages",
        "chat_sessions",
        ["chat_session_id"],
        ["id"],
        ondelete="CASCADE",
    )

    _backfill_default_sessions()

    op.alter_column("chat_messages", "chat_session_id", nullable=False)
    op.create_index(
        "ix_chat_messages_session_created_at",
        "chat_messages",
        ["chat_session_id", "created_at"],
    )


def _backfill_default_sessions() -> None:
    bind = op.get_bind()
    chat_sessions = sa.table(
        "chat_sessions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("user_id", postgresql.UUID(as_uuid=True)),
        sa.column("title", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
        sa.column("last_message_at", sa.DateTime(timezone=True)),
    )
    chat_messages = sa.table(
        "chat_messages",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("owner_actor_id", postgresql.UUID(as_uuid=True)),
        sa.column("chat_session_id", postgresql.UUID(as_uuid=True)),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    users = sa.table(
        "users",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("actor_id", postgresql.UUID(as_uuid=True)),
    )

    join_stmt = (
        sa.select(
            users.c.id.label("user_id"),
            users.c.actor_id.label("actor_id"),
            sa.func.min(chat_messages.c.created_at).label("first_message_at"),
            sa.func.max(chat_messages.c.created_at).label("last_message_at"),
        )
        .select_from(users.join(chat_messages, chat_messages.c.owner_actor_id == users.c.actor_id))
        .group_by(users.c.id, users.c.actor_id)
    )

    rows = bind.execute(join_stmt).fetchall()
    now = datetime.now(timezone.utc)
    for row in rows:
        session_id = uuid.uuid4()
        created_at = row.first_message_at or now
        last_message_at = row.last_message_at or created_at
        bind.execute(
            chat_sessions.insert().values(
                id=session_id,
                user_id=row.user_id,
                title=DEFAULT_SESSION_TITLE,
                created_at=created_at,
                updated_at=last_message_at,
                last_message_at=last_message_at,
            )
        )
        bind.execute(
            chat_messages.update()
            .where(chat_messages.c.owner_actor_id == row.actor_id)
            .values(chat_session_id=session_id)
        )


def downgrade() -> None:
    op.drop_index("ix_chat_messages_session_created_at", table_name="chat_messages")
    op.drop_constraint("chat_messages_chat_session_id_fkey", "chat_messages", type_="foreignkey")
    op.drop_column("chat_messages", "chat_session_id")

    op.drop_index("ix_chat_sessions_user_created_at", table_name="chat_sessions")
    op.drop_table("chat_sessions")
