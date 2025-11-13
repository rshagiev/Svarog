"""route chat_message jobs through chat_guarded_v1 pipeline"""

from __future__ import annotations

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


revision = "20251120_0002"
down_revision = "20251120_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    now = datetime.now(timezone.utc)
    op.execute(
        sa.text(
            """
            INSERT INTO job_tool_router (job_type, tool_name, route_kind, pipeline_name, enabled, created_at, updated_at)
            VALUES (:job_type, NULL, 'pipeline', 'chat_guarded_v1', TRUE, :now, :now)
            ON CONFLICT (job_type) DO UPDATE
            SET tool_name = EXCLUDED.tool_name,
                route_kind = EXCLUDED.route_kind,
                pipeline_name = EXCLUDED.pipeline_name,
                enabled = EXCLUDED.enabled,
                updated_at = EXCLUDED.updated_at
            """
        ),
        {"job_type": "chat_message", "now": now},
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM job_tool_router WHERE job_type = :job_type AND pipeline_name = 'chat_guarded_v1'",
        ),
        {"job_type": "chat_message"},
    )
