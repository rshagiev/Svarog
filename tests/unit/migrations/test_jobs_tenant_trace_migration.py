from __future__ import annotations

import importlib.util
import os
import tempfile
import uuid
from pathlib import Path

import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext


ROOT_DIR = Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT_DIR / "alembic" / "versions" / "20251111_0007_jobs_tenant_trace.py"
spec = importlib.util.spec_from_file_location("jobs_tenant_trace_migration", MODULE_PATH)
assert spec and spec.loader
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


def _run_migration(engine: sa.Engine, fn) -> None:
    with engine.begin() as connection:
        ctx = MigrationContext.configure(connection)
        op_obj = Operations(ctx)
        original_op = migration.op
        migration.op = op_obj
        try:
            fn()
        finally:
            migration.op = original_op


def test_jobs_tenant_trace_migration_upgrade_and_downgrade() -> None:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    engine = sa.create_engine(f"sqlite:///{tmp.name}")
    metadata = sa.MetaData()
    jobs = sa.Table(
        "jobs",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("doc_id", sa.String, nullable=False),
        sa.Column("job_type", sa.Text, nullable=False),
        sa.Column("payload", sa.JSON, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("run_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    metadata.create_all(engine)

    try:
        doc_id = str(uuid.uuid4())
        with engine.begin() as conn:
            conn.execute(
                jobs.insert(),
                [
                    {
                        "id": 1,
                        "doc_id": doc_id,
                        "job_type": "leshiy_vet",
                        "payload": {"tenant_id": "demo", "trace_id": doc_id},
                        "status": "pending",
                    }
                ],
            )

        _run_migration(engine, migration.upgrade)

        with engine.connect() as conn:
            inspector = sa.inspect(conn)
            column_names = {column["name"] for column in inspector.get_columns("jobs")}
            assert "tenant_id" in column_names
            assert "trace_id" in column_names

            row = conn.execute(sa.text("SELECT tenant_id, trace_id FROM jobs WHERE id = 1")).mappings().first()
            assert row is not None
            assert row["tenant_id"] == "demo"
            assert row["trace_id"] == doc_id

        _run_migration(engine, migration.downgrade)

        with engine.connect() as conn:
            inspector = sa.inspect(conn)
            column_names = {column["name"] for column in inspector.get_columns("jobs")}
            assert "tenant_id" not in column_names
            assert "trace_id" not in column_names
    finally:
        engine.dispose()
        os.unlink(tmp.name)
