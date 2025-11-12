"""Enhance jobs table for leasing and DLQ."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20251111_0005"
down_revision = "20251111_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("jobs", "type", new_column_name="job_type")
    op.add_column("jobs", sa.Column("doc_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("jobs", sa.Column("leased_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("jobs", sa.Column("worker_id", sa.Text(), nullable=True))
    op.add_column("jobs", sa.Column("fail_reason", sa.Text(), nullable=True))

    op.drop_index("ix_jobs_status", table_name="jobs")
    op.drop_index("ix_jobs_run_at", table_name="jobs")
    op.create_index("ix_jobs_status_run_at", "jobs", ["status", "run_at"])
    op.create_index("ix_jobs_status_leased_until", "jobs", ["status", "leased_until"])

    op.execute(
        """
        UPDATE jobs
        SET doc_id = (payload->>'doc_id')::uuid
        WHERE doc_id IS NULL
          AND payload ? 'doc_id'
        """
    )
    op.execute(
        """
        UPDATE jobs
        SET doc_id = lpad(to_hex(id), 32, '0')::uuid
        WHERE doc_id IS NULL
        """
    )

    op.alter_column("jobs", "doc_id", nullable=False)
    op.create_unique_constraint("uq_jobs_doc_job_type", "jobs", ["doc_id", "job_type"])


def downgrade() -> None:
    op.drop_constraint("uq_jobs_doc_job_type", "jobs", type_="unique")
    op.alter_column("jobs", "doc_id", nullable=True)

    op.drop_index("ix_jobs_status_leased_until", table_name="jobs")
    op.drop_index("ix_jobs_status_run_at", table_name="jobs")
    op.create_index("ix_jobs_status", "jobs", ["status"])
    op.create_index("ix_jobs_run_at", "jobs", ["run_at"])

    op.drop_column("jobs", "fail_reason")
    op.drop_column("jobs", "worker_id")
    op.drop_column("jobs", "leased_until")
    op.drop_column("jobs", "doc_id")
    op.alter_column("jobs", "job_type", new_column_name="type")
