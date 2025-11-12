"""refresh kpi view to count audit events"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20251112_0008"
down_revision = "20251111_0007_jobs_tenant_trace"
branch_labels = None
depends_on = None

NEW_KPI_VIEW_SQL = """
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
  (
    SELECT COUNT(*)
    FROM audit_log
    WHERE action='ingest_received'
      AND created_at > now() - interval '1 hour'
  ) AS ingest_1h,
  (
    SELECT COUNT(*)
    FROM audit_log
    WHERE action='decision_made'
      AND created_at > now() - interval '1 hour'
      AND COALESCE(data->>'reason_code', 'CLEAN') <> 'CLEAN'
  ) AS quarantine_1h,
  COALESCE(
    (SELECT percentile_disc(0.95) WITHIN GROUP (ORDER BY EXTRACT(EPOCH FROM (t1 - t0))*1000)
     FROM spans WHERE t0 IS NOT NULL AND t1 IS NOT NULL),
    0
  ) AS p95_ms,
  (
    SELECT COUNT(*)
    FROM audit_log
    WHERE action='decision_made'
      AND created_at > now() - interval '1 hour'
  ) AS decided_1h,
  (
    SELECT COUNT(*)
    FROM audit_log
    WHERE action LIKE 'error_%'
      AND created_at > now() - interval '1 hour'
  ) AS errors_1h;
"""

OLD_KPI_VIEW_SQL = """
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
    op.execute(sa.text("DROP VIEW IF EXISTS kpi_realtime"))
    op.execute(sa.text(NEW_KPI_VIEW_SQL))


def downgrade() -> None:
    op.execute(sa.text("DROP VIEW IF EXISTS kpi_realtime"))
    op.execute(sa.text(OLD_KPI_VIEW_SQL))
