"""pipelines tables"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20251116_0001"
down_revision = "20251115_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pipelines",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("name", name="uq_pipelines_name"),
    )
    op.create_index("idx_pipelines_name", "pipelines", ["name"])

    op.create_table(
        "pipeline_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("pipeline_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("pipelines.id", ondelete="CASCADE"), nullable=False),
        sa.Column("step_order", sa.Integer(), nullable=False),
        sa.Column("step_name", sa.Text(), nullable=False),
        sa.Column("tool_name", sa.Text(), sa.ForeignKey("tools.name", ondelete="RESTRICT"), nullable=False),
        sa.Column("input_mode", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("pipeline_id", "step_order", name="uq_pipeline_steps_pipeline_order"),
        sa.CheckConstraint(
            "input_mode IN ('initial_payload','previous_step_output')",
            name="ck_pipeline_steps_input_mode",
        ),
    )
    op.create_index("idx_pipeline_steps_pipeline_id", "pipeline_steps", ["pipeline_id"])


def downgrade() -> None:
    op.drop_index("idx_pipeline_steps_pipeline_id", table_name="pipeline_steps")
    op.drop_table("pipeline_steps")
    op.drop_index("idx_pipelines_name", table_name="pipelines")
    op.drop_table("pipelines")

