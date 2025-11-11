from __future__ import annotations

import types
import uuid

import pytest

from fastapi import HTTPException

from services.gateway import api as gateway_api
from services.gateway import ingest as ingest_module
from tests.conftest import InMemoryDB


@pytest.fixture
def gateway_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    monkeypatch.setattr(ingest_module, "logger", gateway_api.logger)
    return store


@pytest.fixture
def stub_httpx(monkeypatch: pytest.MonkeyPatch):
    calls: list[dict[str, str]] = []

    class _StubResponse:
        status_code = 200

        def raise_for_status(self) -> None:  # pragma: no cover - no-op
            return

    class _StubClient:
        def __init__(self, *args, **kwargs) -> None:  # noqa: D401
            pass

        async def __aenter__(self) -> "_StubClient":
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: D401
            return None

        async def post(self, url: str, json: dict[str, str]) -> _StubResponse:  # noqa: ARG002
            calls.append({"url": url, "doc_id": url.rsplit("/", 1)[-1], "payload": json})
            return _StubResponse()

    monkeypatch.setattr(ingest_module.httpx, "AsyncClient", _StubClient)
    return calls


@pytest.mark.asyncio
async def test_ingest_document_persists_state(gateway_store: InMemoryDB, stub_httpx) -> None:  # noqa: ANN001
    result = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=b"alert",
    )

    doc_id = uuid.UUID(result["document"]["id"])
    assert gateway_store.document_blobs[doc_id] == b"alert"
    assert gateway_store.documents[doc_id]["source"] == "unit"
    assert stub_httpx[0]["doc_id"] == str(doc_id)


@pytest.mark.asyncio
async def test_ingest_document_enforces_max_upload(monkeypatch: pytest.MonkeyPatch, gateway_store: InMemoryDB) -> None:
    monkeypatch.setattr(ingest_module, "MAX_UPLOAD_BYTES", 4)
    monkeypatch.setattr(ingest_module, "MAX_UPLOAD_MB", 0)
    with pytest.raises(HTTPException) as excinfo:
        await ingest_module.ingest_document(
            gateway_store.session_factory,
            tenant_id="demo",
            source="unit",
            mime="text/plain",
            content=b"12345",
        )
    assert excinfo.value.status_code == 413


def test_detect_mime_fallback_prefers_extension() -> None:
    upload = types.SimpleNamespace(filename="demo.pdf", content_type=None)
    assert gateway_api._detect_mime(upload) == "application/pdf"


def test_detect_mime_respects_header() -> None:
    upload = types.SimpleNamespace(filename="demo.pdf", content_type="text/x-demo")
    assert gateway_api._detect_mime(upload) == "text/x-demo"


def test_limit_highlights_caps_entries() -> None:
    highlights = [{"text": str(i)} for i in range(6)]
    result = ingest_module.limit_highlights(highlights, limit=3)
    assert len(result) == 3
    assert result[0]["text"] == "0"


@pytest.mark.asyncio
async def test_ingest_document_rejects_unknown_mime(gateway_store: InMemoryDB) -> None:
    with pytest.raises(HTTPException) as excinfo:
        await ingest_module.ingest_document(
            gateway_store.session_factory,
            tenant_id="demo",
            source="unit",
            mime="application/octet-stream",
            content=b"hello",
        )
    assert excinfo.value.status_code == 415


@pytest.mark.asyncio
async def test_ingest_document_is_idempotent(gateway_store: InMemoryDB, stub_httpx) -> None:  # noqa: ANN001
    payload = b"duplicate"
    first = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=payload,
    )
    second = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=payload,
    )

    assert first["document"]["id"] == second["document"]["id"]
    assert len(stub_httpx) == 2


@pytest.mark.asyncio
async def test_duplicate_ingest_records_audit_recheck(gateway_store: InMemoryDB, stub_httpx) -> None:
    payload = b"dupe"
    result = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=payload,
    )
    await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=payload,
    )

    assert len(stub_httpx) == 2
    actions = [entry["action"] for entry in gateway_store.audit_log]
    assert "duplicate_reingest" in actions
