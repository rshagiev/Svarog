"""tool permissions rbac"""

from __future__ import annotations

import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20251114_0001"
down_revision = "20251112_0011"
branch_labels = None
depends_on = None


DEMO_ADMIN_ACTOR_ID = uuid.UUID("64656d6f-2d61-646d-696e-000000000000")

TEST_ECHO_SCHEMA = {
    "type": "object",
    "required": ["payload"],
    "properties": {
        "payload": {"type": "object"},
    },
}


def upgrade() -> None:
    op.create_table(
        "actors",
        sa.Column("actor_id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("actor_type", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("actor_type IN ('human','service','integration')", name="ck_actors_actor_type"),
    )

    op.create_table(
        "tool_permissions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("actors.actor_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "tool_name",
            sa.Text(),
            sa.ForeignKey("tools.name", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("effect", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("actor_id", "tool_name", name="uq_tool_permissions_actor_tool"),
        sa.CheckConstraint("effect IN ('allow','deny')", name="ck_tool_permissions_effect"),
    )

    actors_table = sa.table(
        "actors",
        sa.column("actor_id", postgresql.UUID(as_uuid=True)),
        sa.column("actor_type", sa.Text()),
        sa.column("display_name", sa.Text()),
    )
    op.bulk_insert(
        actors_table,
        [
            {
                "actor_id": DEMO_ADMIN_ACTOR_ID,
                "actor_type": "service",
                "display_name": "Demo Admin",
            }
        ],
    )

    tools_table = sa.table(
        "tools",
        sa.column("name", sa.Text()),
        sa.column("description", sa.Text()),
        sa.column("endpoint_url", sa.Text()),
        sa.column("http_method", sa.Text()),
        sa.column("request_schema", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("timeout_ms", sa.Integer()),
        sa.column("max_retries", sa.Integer()),
        sa.column("retry_backoff_ms", sa.Integer()),
        sa.column("max_concurrency", sa.Integer()),
        sa.column("qps_limit", sa.Integer()),
        sa.column("enabled", sa.Boolean()),
    )
    op.bulk_insert(
        tools_table,
        [
            {
                "name": "test_echo",
                "description": "Echo tool for testing RBAC and multi-tool pipeline",
                "endpoint_url": "http://test-echo:8080/echo",
                "http_method": "POST",
                "request_schema": TEST_ECHO_SCHEMA,
                "timeout_ms": 2000,
                "max_retries": 0,
                "retry_backoff_ms": 0,
                "max_concurrency": 0,
                "qps_limit": 0,
                "enabled": True,
            }
        ],
    )

    tool_permissions_table = sa.table(
        "tool_permissions",
        sa.column("actor_id", postgresql.UUID(as_uuid=True)),
        sa.column("tool_name", sa.Text()),
        sa.column("effect", sa.Text()),
    )
    op.bulk_insert(
        tool_permissions_table,
        [
            {"actor_id": DEMO_ADMIN_ACTOR_ID, "tool_name": "leshiy_vet", "effect": "allow"},
            {"actor_id": DEMO_ADMIN_ACTOR_ID, "tool_name": "test_echo", "effect": "allow"},
        ],
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM tools WHERE name = 'test_echo'"))
    op.drop_table("tool_permissions")
    op.drop_table("actors")
