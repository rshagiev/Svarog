"""Add realtime jobs KPI view."""

from __future__ import annotations

from alembic import op

revision = "20251111_0006"
down_revision = "20251111_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE VIEW kpi_jobs_realtime AS
        SELECT
            count(*) FILTER (WHERE status = 'pending') AS queued,
            count(*) FILTER (WHERE status = 'leased') AS leased,
            count(*) FILTER (WHERE status = 'failed') AS failed,
            CASE
                WHEN MIN(CASE WHEN status = 'pending' THEN run_at END) IS NULL THEN NULL
                ELSE CAST(
                    EXTRACT(
                        EPOCH FROM (
                            now() - MIN(CASE WHEN status = 'pending' THEN run_at END)
                        )
                    ) AS INTEGER
                )
            END AS pending_oldest_age_sec
        FROM jobs;
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS kpi_jobs_realtime")
