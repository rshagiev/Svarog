"""tool registry for toolgate"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20251112_0011"
down_revision = "20251112_0009"
branch_labels = None
depends_on = None


REQUEST_SCHEMA = {
    "type": "object",
    "required": ["doc_id", "tenant_id"],
    "properties": {
        "doc_id": {"type": "string", "format": "uuid"},
        "tenant_id": {"type": "string", "minLength": 1},
    },
    "additionalProperties": True,
}


def upgrade() -> None:
    op.create_table(
        "tools",
        sa.Column("name", sa.Text(), primary_key=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("endpoint_url", sa.Text(), nullable=False),
        sa.Column("http_method", sa.Text(), nullable=False, server_default="POST"),
        sa.Column("request_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("timeout_ms", sa.Integer(), nullable=False, server_default="10000"),
        sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("retry_backoff_ms", sa.Integer(), nullable=False, server_default="1000"),
        sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("qps_limit", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("idx_tools_enabled", "tools", ["enabled"])
    op.create_index("idx_tools_updated_at", "tools", ["updated_at"])

    op.execute(
        """
        CREATE OR REPLACE FUNCTION update_tools_updated_at()
        RETURNS TRIGGER AS $$
        BEGIN
            NEW.updated_at = now();
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER tools_set_updated_at
        BEFORE UPDATE ON tools
        FOR EACH ROW
        EXECUTE FUNCTION update_tools_updated_at();
        """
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
                "name": "leshiy_vet",
                "description": "Legacy Leshiy vetting flow",
                "endpoint_url": "http://leshiy:80/vet/{doc_id}",
                "http_method": "POST",
                "request_schema": REQUEST_SCHEMA,
                "timeout_ms": 10000,
                "max_retries": 2,
                "retry_backoff_ms": 1000,
                "max_concurrency": 0,
                "qps_limit": 0,
                "enabled": True,
            }
        ],
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS tools_set_updated_at ON tools")
    op.execute("DROP FUNCTION IF EXISTS update_tools_updated_at")
    op.drop_index("idx_tools_updated_at", table_name="tools")
    op.drop_index("idx_tools_enabled", table_name="tools")
    op.drop_table("tools")
