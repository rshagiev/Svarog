from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy.sql import dml, selectable

from services.gateway import api as gateway_api
from services.gateway import ingest as gateway_ingest
from services.leshiy import api as leshiy_api
from services.svarok import api as svarok_api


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


def _where_value(clause: Any) -> tuple[str, Any] | None:
    if clause is None:
        return None
    if hasattr(clause, "left") and hasattr(clause, "right"):
        column = getattr(clause.left, "key", getattr(clause.left, "name", None))
        value = getattr(clause.right, "value", None)
        return column, value
    return None


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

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
            self._store.jobs.append(values.copy())
        elif table == "audit_log":
            self._store.audit_seq += 1
            entry = values.copy()
            entry.setdefault("id", self._store.audit_seq)
            entry.setdefault("created_at", datetime.now(timezone.utc))
            self._store.audit_log.append(entry)
        return FakeResult([])

    def _handle_update(self, statement: dml.Update) -> FakeResult:
        table = statement.table.name
        if table != "documents":
            return FakeResult([])
        target = _where_value(statement.whereclause)
        if not target:
            return FakeResult([])
        column, value = target
        record = self._store.documents.get(value)
        if not record:
            return FakeResult([])
        for key, bind in statement._values.items():
            record[key] = bind.value
        return FakeResult([])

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
        else:
            rows = []
        target = _where_value(statement.whereclause)
        if target:
            key, value = target
            rows = [row for row in rows if row.get(key) == value]
        if table == "audit_log":
            rows.sort(key=lambda row: row.get("created_at"))
        for row in rows:
            data.append({col: row.get(col) for col in columns})
        return FakeResult(data)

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
def gateway_http_stub(monkeypatch: pytest.MonkeyPatch, leshiy_sync_client: TestClient) -> None:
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

    monkeypatch.setattr(gateway_ingest.httpx, "AsyncClient", _StubAsyncClient)


@pytest.fixture
async def gateway_client(
    in_memory_db: InMemoryDB,  # noqa: ARG001
    gateway_http_stub: None,  # noqa: ARG001
) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=gateway_api.app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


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
