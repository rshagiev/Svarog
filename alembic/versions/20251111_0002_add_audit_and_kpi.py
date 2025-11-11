"""add audit log indexes and KPI view"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20251111_0002"
down_revision = "20251111_0001"
branch_labels = None
depends_on = None

KPI_VIEW_SQL = """
CREATE OR REPLACE VIEW kpi_realtime AS
WITH spans AS (
  SELECT
    obj_id AS trace_id,
    MIN(created_at) FILTER (WHERE action='ingest_received') AS t0,
    MAX(created_at) FILTER (WHERE action='decision_made')  AS t1
  FROM audit_log
  GROUP BY obj_id
)
SELECT
  now() AS generated_at,
  (SELECT COUNT(*) FROM documents WHERE created_at > now() - interval '1 hour') AS ingest_1h,
  (SELECT COUNT(*) FROM documents WHERE status='quarantine' AND created_at > now() - interval '1 hour') AS quarantine_1h,
  COALESCE(
    (SELECT percentile_disc(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (t1 - t0))*1000)
     FROM spans WHERE t0 IS NOT NULL AND t1 IS NOT NULL),
    0
  ) AS p95_ms,
  (SELECT COUNT(*) FROM audit_log WHERE action='decision_made' AND created_at > now() - interval '1 hour') AS decided_1h,
  (SELECT COUNT(*) FROM audit_log WHERE action LIKE 'error_%' AND created_at > now() - interval '1 hour') AS errors_1h;
"""


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_audit_log_created_at")
    op.execute("DROP INDEX IF EXISTS ix_audit_log_tenant_id")
    op.create_index("idx_audit_created_at", "audit_log", ["created_at"])
    op.create_index("idx_audit_action", "audit_log", ["action"])
    op.execute(sa.text(KPI_VIEW_SQL))


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS kpi_realtime")
    op.drop_index("idx_audit_action", table_name="audit_log")
    op.drop_index("idx_audit_created_at", table_name="audit_log")
    op.execute("CREATE INDEX IF NOT EXISTS ix_audit_log_created_at ON audit_log (created_at)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_audit_log_tenant_id ON audit_log (tenant_id)")
