"""Add concurrent indexes for queue throughput."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20251111_0006_queue_indexes"
down_revision = "20251111_0006"
branch_labels = None
depends_on = None


def _execute_concurrently(sql: str) -> None:
    context = op.get_context()
    # Index creation with CONCURRENTLY must run outside of an explicit txn.
    with context.autocommit_block():
        op.execute(sa.text(sql))


def upgrade() -> None:
    _execute_concurrently(
        """
        CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_tenant_status_runat
        ON jobs ((payload->>'tenant_id'), status, run_at)
        """
    )
    _execute_concurrently(
        """
        CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_status_leased_until
        ON jobs (status, leased_until)
        """
    )


def downgrade() -> None:
    _execute_concurrently("DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_status_leased_until")
    _execute_concurrently("DROP INDEX CONCURRENTLY IF EXISTS idx_jobs_tenant_status_runat")
