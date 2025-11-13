"""job router table"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20251115_0001"
down_revision = "20251114_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_tool_router",
        sa.Column("job_type", sa.Text(), primary_key=True),
        sa.Column("tool_name", sa.Text(), sa.ForeignKey("tools.name", ondelete="RESTRICT"), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("idx_job_tool_router_enabled", "job_tool_router", ["enabled"])

    op.execute(
        """
        CREATE OR REPLACE FUNCTION update_job_tool_router_updated_at()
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
        CREATE TRIGGER job_tool_router_set_updated_at
        BEFORE UPDATE ON job_tool_router
        FOR EACH ROW
        EXECUTE FUNCTION update_job_tool_router_updated_at();
        """
    )

    router_table = sa.table(
        "job_tool_router",
        sa.column("job_type", sa.Text()),
        sa.column("tool_name", sa.Text()),
        sa.column("enabled", sa.Boolean()),
    )
    op.bulk_insert(
        router_table,
        [
            {"job_type": "leshiy_vet", "tool_name": "leshiy_vet", "enabled": True},
            {"job_type": "echo_test", "tool_name": "test_echo", "enabled": True},
        ],
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS job_tool_router_set_updated_at ON job_tool_router")
    op.execute("DROP FUNCTION IF EXISTS update_job_tool_router_updated_at")
    op.drop_index("idx_job_tool_router_enabled", table_name="job_tool_router")
    op.drop_table("job_tool_router")
