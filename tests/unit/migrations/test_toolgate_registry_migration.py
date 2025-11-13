from __future__ import annotations

import importlib.util
import os
import tempfile
from pathlib import Path
from typing import Any, Callable

import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy.dialects.sqlite.base import SQLiteTypeCompiler

ROOT_DIR = Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT_DIR / "alembic" / "versions" / "20251112_0011_toolgate_registry.py"
spec = importlib.util.spec_from_file_location("toolgate_registry", MODULE_PATH)
assert spec and spec.loader
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)

if not hasattr(SQLiteTypeCompiler, "visit_JSONB"):
    def _visit_jsonb(self: SQLiteTypeCompiler, type_: Any, **kw: Any) -> str:  # pragma: no cover - sqlite fallback
        return "JSON"

    SQLiteTypeCompiler.visit_JSONB = _visit_jsonb  # type: ignore[attr-defined]


def _run_migration(engine: sa.Engine, fn: Callable[[], None], interceptor: Callable[[Any], bool] | None = None) -> None:
    with engine.begin() as connection:
        ctx = MigrationContext.configure(connection)
        op_obj = Operations(ctx)
        original_op = migration.op
        migration.op = op_obj
        original_execute = op_obj.execute

        def wrapped(statement: Any, *args: Any, **kwargs: Any) -> Any:
            if interceptor and interceptor(statement):
                return None
            return original_execute(statement, *args, **kwargs)

        op_obj.execute = wrapped
        try:
            fn()
        finally:
            migration.op = original_op
            op_obj.execute = original_execute


def test_toolgate_registry_migration_upgrade_and_downgrade() -> None:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    engine = sa.create_engine(f"sqlite:///{tmp.name}")
    metadata = sa.MetaData()
    metadata.create_all(engine)

    captured_sql: list[str] = []

    def interceptor(statement: Any) -> bool:
        if isinstance(statement, str) and (
            "update_tools_updated_at" in statement or "tools_set_updated_at" in statement
        ):
            captured_sql.append(statement.strip())
            return True
        return False

    try:
        _run_migration(engine, migration.upgrade, interceptor=interceptor)

        with engine.connect() as conn:
            inspector = sa.inspect(conn)
            tables = inspector.get_table_names()
            assert "tools" in tables
            columns = {column["name"] for column in inspector.get_columns("tools")}
            assert {"name", "endpoint_url", "http_method", "request_schema", "updated_at"} <= columns
            indexes = {index["name"] for index in inspector.get_indexes("tools")}
            assert "idx_tools_enabled" in indexes
            assert "idx_tools_updated_at" in indexes

            row = conn.execute(sa.text("SELECT name, endpoint_url, http_method FROM tools WHERE name='leshiy_vet'")).mappings().first()
            assert row is not None
            assert row["endpoint_url"] == "http://leshiy:80/vet/{doc_id}"
            assert row["http_method"] == "POST"

            tools = sa.Table("tools", metadata, autoload_with=engine)
            conn.execute(
                tools.insert(),
                [
                    {
                        "name": "demo_tool",
                        "description": "demo",
                        "endpoint_url": "http://demo/tool",
                        "http_method": "POST",
                        "timeout_ms": 5000,
                        "max_retries": 1,
                        "retry_backoff_ms": 200,
                        "max_concurrency": 1,
                        "qps_limit": 2,
                        "enabled": True,
                    }
                ],
            )
            inserted = conn.execute(sa.text("SELECT COUNT(*) as total FROM tools WHERE name='demo_tool'")).mappings().first()
            assert inserted and inserted["total"] == 1

        assert any("CREATE TRIGGER tools_set_updated_at" in statement for statement in captured_sql)
        assert any("CREATE OR REPLACE FUNCTION update_tools_updated_at" in statement for statement in captured_sql)

        _run_migration(engine, migration.downgrade, interceptor=interceptor)

        with engine.connect() as conn:
            inspector = sa.inspect(conn)
            assert "tools" not in inspector.get_table_names()
    finally:
        engine.dispose()
        os.unlink(tmp.name)
