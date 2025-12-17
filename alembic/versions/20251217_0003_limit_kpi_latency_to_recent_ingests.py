"""limit kpi latency to recent ingests

Revision ID: 20251217_0003
Revises: 20251217_0002
Create Date: 2025-12-17
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "20251217_0003"
down_revision = "20251217_0002"
branch_labels = None
depends_on = None

NEW_KPI_VIEW_SQL = """
CREATE OR REPLACE VIEW kpi_realtime AS
WITH decisions AS (
  SELECT DISTINCT ON (obj_id)
    obj_id AS trace_id,
    created_at AS t1,
    COALESCE(data->>'reason_code', 'CLEAN') AS reason_code
  FROM audit_log
  WHERE action='decision_made'
  ORDER BY obj_id, created_at DESC
),
latencies AS (
  SELECT
    d.trace_id,
    ing.t0,
    d.t1,
    d.reason_code,
    EXTRACT(EPOCH FROM (d.t1 - ing.t0))*1000 AS latency_ms
  FROM decisions d
  JOIN LATERAL (
    SELECT MAX(a.created_at) AS t0
    FROM audit_log a
    WHERE a.obj_id = d.trace_id
      AND a.action='ingest_received'
      AND a.created_at <= d.t1
  ) AS ing ON TRUE
  WHERE ing.t0 IS NOT NULL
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
    (
      SELECT percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms)
      FROM latencies
      WHERE t1 > now() - interval '1 hour'
        AND t0 > now() - interval '1 hour'
        AND reason_code='CLEAN'
    ),
    0
  ) AS p95_ms,
  COALESCE(
    (
      SELECT percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms)
      FROM latencies
      WHERE t1 > now() - interval '1 hour'
        AND t0 > now() - interval '1 hour'
    ),
    0
  ) AS p95_overall_ms,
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
WITH decisions AS (
  SELECT DISTINCT ON (obj_id)
    obj_id AS trace_id,
    created_at AS t1,
    COALESCE(data->>'reason_code', 'CLEAN') AS reason_code
  FROM audit_log
  WHERE action='decision_made'
  ORDER BY obj_id, created_at DESC
),
latencies AS (
  SELECT
    d.trace_id,
    (
      SELECT MAX(a.created_at)
      FROM audit_log a
      WHERE a.obj_id = d.trace_id
        AND a.action='ingest_received'
        AND a.created_at <= d.t1
    ) AS t0,
    d.t1,
    d.reason_code,
    EXTRACT(EPOCH FROM (d.t1 - (
      SELECT MAX(a.created_at)
      FROM audit_log a
      WHERE a.obj_id = d.trace_id
        AND a.action='ingest_received'
        AND a.created_at <= d.t1
    )))*1000 AS latency_ms
  FROM decisions d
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
    (
      SELECT percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms)
      FROM latencies
      WHERE t1 > now() - interval '1 hour'
        AND reason_code='CLEAN'
    ),
    0
  ) AS p95_ms,
  COALESCE(
    (
      SELECT percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms)
      FROM latencies
      WHERE t1 > now() - interval '1 hour'
    ),
    0
  ) AS p95_overall_ms,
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


def upgrade() -> None:
    op.execute(sa.text("DROP VIEW IF EXISTS kpi_realtime"))
    op.execute(sa.text(NEW_KPI_VIEW_SQL))


def downgrade() -> None:
    op.execute(sa.text("DROP VIEW IF EXISTS kpi_realtime"))
    op.execute(sa.text(OLD_KPI_VIEW_SQL))

