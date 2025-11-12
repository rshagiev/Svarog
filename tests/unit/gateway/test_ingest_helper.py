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


@pytest.mark.asyncio
async def test_ingest_document_persists_state(gateway_store: InMemoryDB) -> None:  # noqa: ANN001
    result = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=b"alert",
    )

    doc_id = uuid.UUID(result["doc_id"])
    assert gateway_store.document_blobs[doc_id] == b"alert"
    assert gateway_store.documents[doc_id]["source"] == "unit"
    assert gateway_store.jobs[0]["payload"]["doc_id"] == str(doc_id)
    assert gateway_store.jobs[0]["payload"]["tenant_id"] == "demo"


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
async def test_ingest_document_is_idempotent(gateway_store: InMemoryDB) -> None:  # noqa: ANN001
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

    assert first["doc_id"] == second["doc_id"]
    assert first["status"] == "received"
    assert second["status"] == "rechecking_initiated"
    assert len(gateway_store.jobs) == 1
    job_entry = gateway_store.jobs[0]
    assert job_entry["attempts"] == 0
    assert job_entry["status"] == "pending"


@pytest.mark.asyncio
async def test_duplicate_ingest_records_audit_recheck(gateway_store: InMemoryDB) -> None:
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

    actions = [entry["action"] for entry in gateway_store.audit_log]
    assert "duplicate_reingest" in actions
