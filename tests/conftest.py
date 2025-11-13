from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy.sql import dml, selectable, operators as sqla_operators
from sqlalchemy.sql.elements import BooleanClauseList, BinaryExpression

import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from services.gateway import api as gateway_api
from services.leshiy import api as leshiy_api
from services.svarok import api as svarok_api
from services.worker import main as worker_main


@dataclass
class InMemoryDB:
    documents: dict[Any, dict[str, Any]] = field(default_factory=dict)
    document_blobs: dict[Any, bytes] = field(default_factory=dict)
    jobs: list[dict[str, Any]] = field(default_factory=list)
    audit_log: list[dict[str, Any]] = field(default_factory=list)
    audit_seq: int = 0
    kpi_row: dict[str, Any] | None = None
    policy_versions: list[dict[str, Any]] = field(default_factory=list)

    def session_factory(self) -> "FakeSession":
        return FakeSession(self)


def _hydrate_job_entry(entry: dict[str, Any]) -> None:
    payload = entry.get("payload") or {}
    tenant_id = entry.get("tenant_id") or payload.get("tenant_id")
    if tenant_id:
        entry["tenant_id"] = tenant_id
    trace_id = entry.get("trace_id") or payload.get("trace_id") or payload.get("doc_id") or entry.get("doc_id")
    if trace_id:
        entry["trace_id"] = str(trace_id)


def _where_value(clause: Any) -> tuple[str, Any] | None:
    if clause is None:
        return None
    if hasattr(clause, "left") and hasattr(clause, "right"):
        column = getattr(clause.left, "key", getattr(clause.left, "name", None))
        value = getattr(clause.right, "value", None)
        return column, value
    return None


def _matches_clause(clause: Any, row: dict[str, Any]) -> bool:
    if isinstance(clause, BooleanClauseList):
        if clause.operator == sqla_operators.and_:
            return all(_matches_clause(child, row) for child in clause.clauses)
        if clause.operator == sqla_operators.or_:
            return any(_matches_clause(child, row) for child in clause.clauses)
        return True
    if isinstance(clause, BinaryExpression):
        key = getattr(clause.left, "key", getattr(clause.left, "name", None))
        value = getattr(clause.right, "value", clause.right)
        op = clause.operator
        left_value = row.get(key)
        if op == sqla_operators.eq:
            return left_value == value
        if op == sqla_operators.ne:
            return left_value != value
        if op == sqla_operators.le:
            return False if left_value is None else left_value <= value
        if op == sqla_operators.ge:
            return False if left_value is None else left_value >= value
        if op == sqla_operators.lt:
            return False if left_value is None else left_value < value
        if op == sqla_operators.gt:
            return False if left_value is None else left_value > value
        if op == sqla_operators.is_:
            return left_value is value
        if op == sqla_operators.isnot:
            return left_value is not value
        if op == sqla_operators.in_op:
            return left_value in (value or [])
    return True


def _order_rows(rows: list[dict[str, Any]], clauses: list[Any]) -> list[dict[str, Any]]:
    if not clauses:
        return rows
    ordered = list(rows)
    for clause in reversed(clauses):
        column = getattr(clause, "element", clause)
        key = getattr(column, "key", getattr(column, "name", None))
        if not key:
            continue
        modifier = getattr(clause, "modifier", None)
        reverse = getattr(modifier, "__name__", "") == "desc_op"
        ordered.sort(key=lambda row: row.get(key), reverse=reverse)
    return ordered


def _resolve_clause_value(clause: Any) -> int | None:
    if clause is None:
        return None
    if hasattr(clause, "value"):
        return clause.value
    return clause


def _jobs_kpi_snapshot(store: InMemoryDB) -> dict[str, Any]:
    queued = 0
    leased = 0
    failed = 0
    pending_times: list[datetime] = []
    for job in store.jobs:
        status = job.get("status")
        if status == "pending":
            queued += 1
            run_at = job.get("run_at")
            if isinstance(run_at, datetime):
                pending_times.append(run_at)
        elif status == "leased":
            leased += 1
        elif status == "failed":
            failed += 1
    pending_oldest_age_sec = None
    if pending_times:
        oldest = min(pending_times)
        pending_oldest_age_sec = max(
            0,
            int((datetime.now(timezone.utc) - oldest).total_seconds()),
        )
    return {
        "queued": queued,
        "leased": leased,
        "failed": failed,
        "pending_oldest_age_sec": pending_oldest_age_sec,
    }


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]], rowcount: int | None = None) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self._rows)


class FakeSession:
    def __init__(self, store: InMemoryDB) -> None:
        self._store = store

    def begin(self) -> "FakeSession":  # pragma: no cover - trivial
        return self

    def __enter__(self) -> "FakeSession":  # pragma: no cover - trivial
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - trivial
        return None

    def execute(self, statement: Any) -> FakeResult:
        if isinstance(statement, dml.Insert):
            return self._handle_insert(statement)
        if isinstance(statement, dml.Update):
            return self._handle_update(statement)
        if isinstance(statement, selectable.Select):
            return self._handle_select(statement)
        if isinstance(statement, sa.sql.elements.TextClause):
            text = statement.text.lower()
            if "kpi_realtime" in text and self._store.kpi_row:
                return FakeResult([self._store.kpi_row])
            if "kpi_jobs_realtime" in text:
                return FakeResult([_jobs_kpi_snapshot(self._store)])
            return FakeResult([])
        raise NotImplementedError(f"Unsupported statement: {statement}")

    def _handle_insert(self, statement: dml.Insert) -> FakeResult:
        table = statement.table.name
        values = statement.compile().params
        if table == "document_blobs":
            self._store.document_blobs[values["doc_id"]] = values["content"]
        elif table == "documents":
            self._store.documents[values["id"]] = values.copy()
        elif table == "jobs":
            entry = values.copy()
            entry.setdefault("id", len(self._store.jobs) + 1)
            entry.setdefault("status", "pending")
            entry.setdefault("attempts", 0)
            entry.setdefault("priority", 0)
            entry.setdefault("run_at", datetime.now(timezone.utc))
            entry.setdefault("doc_id", entry.get("doc_id"))
            entry.setdefault("job_type", entry.get("job_type", "leshiy_vet"))
            entry.setdefault("leased_until", None)
            entry.setdefault("worker_id", None)
            entry.setdefault("fail_reason", None)
            _hydrate_job_entry(entry)
            self._store.jobs.append(entry)
        elif table == "audit_log":
            self._store.audit_seq += 1
            entry = values.copy()
            entry.setdefault("id", self._store.audit_seq)
            entry.setdefault("created_at", datetime.now(timezone.utc))
            self._store.audit_log.append(entry)
        elif table == "policy_versions":
            entry = values.copy()
            entry.setdefault("created_at", datetime.now(timezone.utc))
            self._store.policy_versions.append(entry)
        return FakeResult([])

    def _handle_update(self, statement: dml.Update) -> FakeResult:
        table = statement.table.name
        if table == "documents":
            records = list(self._store.documents.values())
        elif table == "jobs":
            records = self._store.jobs
        else:
            return FakeResult([])
        target = _where_value(statement.whereclause)
        if not target:
            return FakeResult([])
        column, value = target
        record = None
        for candidate in records:
            if candidate.get(column) == value:
                record = candidate
                break
        if not record:
            return FakeResult([], rowcount=0)
        for key, bind in statement._values.items():
            column_name = getattr(key, "key", getattr(key, "name", key))
            record[column_name] = bind.value if hasattr(bind, "value") else bind
        if table == "jobs":
            _hydrate_job_entry(record)
        return FakeResult([], rowcount=1)

    def _handle_select(self, statement: selectable.Select) -> FakeResult:
        froms = statement.get_final_froms()
        table = froms[0].name if froms else None
        columns = [col.key for col in statement.selected_columns]
        data: list[dict[str, Any]] = []
        if table == "documents":
            rows = list(self._store.documents.values())
        elif table == "document_blobs":
            rows = [
                {"doc_id": doc_id, "content": content}
                for doc_id, content in self._store.document_blobs.items()
            ]
        elif table == "audit_log":
            rows = list(self._store.audit_log)
        elif table == "policy_versions":
            rows = list(self._store.policy_versions)
        elif table == "jobs":
            rows = list(self._store.jobs)
        else:
            rows = []
        criteria = getattr(statement, "_where_criteria", [])
        for clause in criteria:
            rows = [row for row in rows if _matches_clause(clause, row)]
        target = _where_value(statement.whereclause)
        if target:
            key, value = target
            rows = [row for row in rows if row.get(key) == value]
        order_by = list(getattr(statement, "_order_by_clauses", []))
        if order_by:
            rows = _order_rows(rows, order_by)
        offset_value = _resolve_clause_value(getattr(statement, "_offset_clause", None))
        limit_value = _resolve_clause_value(getattr(statement, "_limit_clause", None))
        if offset_value:
            rows = rows[offset_value:]
        if limit_value is not None:
            rows = rows[:limit_value]
        if table == "audit_log":
            rows.sort(key=lambda row: row.get("created_at"))
        for row in rows:
            data.append({col: row.get(col) for col in columns})
        return FakeResult(data, rowcount=len(data))

    def commit(self) -> None:  # pragma: no cover - no-op for fake
        return

    def rollback(self) -> None:  # pragma: no cover - no-op for fake
        return

    def close(self) -> None:  # pragma: no cover - no-op for fake
        return


@pytest.fixture
def in_memory_db(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    monkeypatch.setattr(gateway_api, "SessionLocal", store.session_factory)
    monkeypatch.setattr(leshiy_api, "SessionLocal", store.session_factory)
    monkeypatch.setattr(svarok_api, "SessionLocal", store.session_factory)
    return store


@pytest.fixture
def leshiy_sync_client(in_memory_db: InMemoryDB) -> Iterator[TestClient]:  # noqa: ARG001
    client = TestClient(leshiy_api.app)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
async def gateway_client(
    in_memory_db: InMemoryDB,  # noqa: ARG001
) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=gateway_api.app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture
def worker_runner(
    monkeypatch: pytest.MonkeyPatch,
    in_memory_db: InMemoryDB,  # noqa: ARG001
    leshiy_sync_client: TestClient,
) -> Callable[[int], Awaitable[None]]:
    class _StubAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: D401
            self._timeout = kwargs.get("timeout")

        async def __aenter__(self) -> "_StubAsyncClient":
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: D401
            return None

        async def post(self, url: str, json: dict[str, Any]) -> Any:
            doc_id = url.rstrip("/").split("/")[-1]
            response = leshiy_sync_client.post(f"/vet/{doc_id}", json=json)

            class _StubResponse:
                def __init__(self, resp: Any) -> None:
                    self._resp = resp
                    self.status_code = resp.status_code

                def raise_for_status(self) -> None:
                    if self._resp.status_code >= 400:
                        request = httpx.Request("POST", url)
                        raise httpx.HTTPStatusError(
                            "leshiy error",
                            request=request,
                            response=httpx.Response(status_code=self._resp.status_code, request=request),
                        )

            return _StubResponse(response)

    monkeypatch.setattr(worker_main.httpx, "AsyncClient", _StubAsyncClient)
    worker = worker_main.JobWorker(gateway_api.SessionLocal, heartbeat_seconds=0)

    async def _run(max_cycles: int = 5) -> None:
        for _ in range(max_cycles):
            processed = await worker.process_once()
            if not processed:
                break

    _run.worker = worker  # type: ignore[attr-defined]
    return _run


@pytest.fixture
async def leshiy_client(in_memory_db: InMemoryDB) -> AsyncIterator[AsyncClient]:  # noqa: ARG001
    transport = ASGITransport(app=leshiy_api.app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture
async def svarok_client(in_memory_db: InMemoryDB) -> AsyncIterator[AsyncClient]:  # noqa: ARG001
    transport = ASGITransport(app=svarok_api.app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
