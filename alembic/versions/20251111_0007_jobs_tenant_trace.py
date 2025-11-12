"""Materialize tenant_id column and promote trace_id on jobs."""

from __future__ import annotations

import json
from typing import Any, Iterable

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20251111_0007_jobs_tenant_trace"
down_revision = "20251111_0006_queue_indexes"
branch_labels = None
depends_on = None


jobs_table = sa.table(
    "jobs",
    sa.column("id", sa.BigInteger()),
    sa.column("doc_id", sa.String()),
    sa.column("payload", sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")),
    sa.column("trace_id", sa.String()),
    sa.column("tenant_id", sa.Text()),
    sa.column("job_type", sa.Text()),
)


def _bind():
    return op.get_bind()


def _dialect() -> str:
    return _bind().dialect.name


def _is_postgres() -> bool:
    return _dialect() == "postgresql"


def _execute_index_sql(sql: str, *, concurrently: bool = False) -> None:
    statement = sql
    if concurrently and not _is_postgres():
        statement = sql.replace(" CONCURRENTLY", "")
    if concurrently and _is_postgres():
        context = op.get_context()
        with context.autocommit_block():
            op.execute(sa.text(statement))
    else:
        op.execute(sa.text(statement))


def _deserialize_payload(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if raw is None:
        return {}
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    return dict(raw or {})


def _populate_tenant_ids(connection: sa.Connection) -> None:
    rows = connection.execute(sa.select(jobs_table.c.id, jobs_table.c.payload)).mappings()
    updates: list[dict[str, Any]] = []
    for row in rows:
        payload = _deserialize_payload(row["payload"])
        tenant_id = payload.get("tenant_id") or "unknown"
        updates.append({"job_id": row["id"], "tenant_id": tenant_id})
    if updates:
        connection.execute(sa.text("UPDATE jobs SET tenant_id = :tenant_id WHERE id = :job_id"), updates)


def _populate_trace_ids(connection: sa.Connection) -> None:
    rows = connection.execute(sa.select(jobs_table.c.id, jobs_table.c.doc_id, jobs_table.c.payload)).mappings()
    updates: list[dict[str, Any]] = []
    for row in rows:
        payload = _deserialize_payload(row["payload"])
        trace_value = payload.get("trace_id") or row["doc_id"]
        if trace_value is None:
            continue
        updates.append({"job_id": row["id"], "trace_id": str(trace_value)})
    if updates:
        connection.execute(sa.text("UPDATE jobs SET trace_id = :trace_id WHERE id = :job_id"), updates)


def _ensure_tenant_column() -> None:
    inspector = sa.inspect(_bind())
    existing_columns = {column["name"] for column in inspector.get_columns("jobs")}
    if "tenant_id" in existing_columns:
        return
    if _is_postgres():
        op.execute(
            """
            ALTER TABLE jobs
            ADD COLUMN tenant_id TEXT GENERATED ALWAYS AS ((payload->>'tenant_id')) STORED
            """
        )
    else:
        op.add_column("jobs", sa.Column("tenant_id", sa.Text(), nullable=True))
        _populate_tenant_ids(_bind())
        with op.batch_alter_table("jobs") as batch:
            batch.alter_column("tenant_id", existing_type=sa.Text(), nullable=False)


def _ensure_trace_column() -> None:
    inspector = sa.inspect(_bind())
    existing_columns = {column["name"] for column in inspector.get_columns("jobs")}
    if "trace_id" not in existing_columns:
        column_type = postgresql.UUID(as_uuid=True) if _is_postgres() else sa.Text()
        column = sa.Column("trace_id", column_type, nullable=True)
        if _is_postgres():
            op.add_column("jobs", column)
        else:
            with op.batch_alter_table("jobs") as batch:
                batch.add_column(column)
    _populate_trace_ids(_bind())
    if _dialect() != "sqlite":
        op.alter_column("jobs", "trace_id", existing_type=postgresql.UUID(as_uuid=True), nullable=False)


def _drop_indexes(names: Iterable[str]) -> None:
    for name in names:
        _execute_index_sql(f"DROP INDEX CONCURRENTLY IF EXISTS {name}", concurrently=True)


def upgrade() -> None:
    _ensure_tenant_column()
    _ensure_trace_column()

    _drop_indexes(["idx_jobs_tenant_status_runat"])
    _execute_index_sql(
        """
        CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_tenant_status_runat
        ON jobs(tenant_id, status, run_at)
        """,
        concurrently=True,
    )
    _execute_index_sql(
        """
        CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS uq_jobs_trace_type
        ON jobs(trace_id, job_type)
        """,
        concurrently=True,
    )


def downgrade() -> None:
    _drop_indexes(["uq_jobs_trace_type", "idx_jobs_tenant_status_runat"])
    if _is_postgres():
        _execute_index_sql(
            """
            CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_jobs_tenant_status_runat
            ON jobs ((payload->>'tenant_id'), status, run_at)
            """,
            concurrently=True,
        )

    if _is_postgres():
        op.drop_column("jobs", "trace_id")
    else:
        with op.batch_alter_table("jobs") as batch:
            batch.drop_column("trace_id")

    if _is_postgres():
        op.execute("ALTER TABLE jobs DROP COLUMN IF EXISTS tenant_id")
    else:
        with op.batch_alter_table("jobs") as batch:
            batch.drop_column("tenant_id")
