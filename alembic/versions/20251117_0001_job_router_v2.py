"""job router v2: tool or pipeline routes"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20251117_0001"
down_revision = "20251116_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "job_tool_router",
        sa.Column("route_kind", sa.Text(), nullable=False, server_default="tool"),
    )
    op.add_column(
        "job_tool_router",
        sa.Column("pipeline_name", sa.Text(), nullable=True),
    )
    op.alter_column(
        "job_tool_router",
        "tool_name",
        existing_type=sa.Text(),
        nullable=True,
    )
    op.create_check_constraint(
        "ck_job_tool_router_route_kind",
        "job_tool_router",
        "route_kind IN ('tool','pipeline')",
    )
    op.create_check_constraint(
        "ck_job_tool_router_target",
        "job_tool_router",
        "("
        "route_kind = 'tool' AND tool_name IS NOT NULL AND pipeline_name IS NULL"
        ") OR ("
        "route_kind = 'pipeline' AND pipeline_name IS NOT NULL AND tool_name IS NULL"
        ")",
    )
    op.create_index(
        "idx_job_tool_router_route_kind_pipeline",
        "job_tool_router",
        ["route_kind", "pipeline_name"],
    )


def downgrade() -> None:
    op.drop_index("idx_job_tool_router_route_kind_pipeline", table_name="job_tool_router")
    op.drop_constraint("ck_job_tool_router_target", "job_tool_router", type_="check")
    op.drop_constraint("ck_job_tool_router_route_kind", "job_tool_router", type_="check")
    op.execute("DELETE FROM job_tool_router WHERE route_kind = 'pipeline'")
    op.alter_column(
        "job_tool_router",
        "tool_name",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.drop_column("job_tool_router", "pipeline_name")
    op.drop_column("job_tool_router", "route_kind")
