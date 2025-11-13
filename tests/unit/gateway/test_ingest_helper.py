from __future__ import annotations

import base64
import types
import uuid
from datetime import datetime, timezone

import pytest

from fastapi import HTTPException

from services.gateway import api as gateway_api
from services.gateway import ingest as ingest_module
from services.lib.queue_metrics import BackpressureSnapshot
from tests.conftest import InMemoryDB


@pytest.fixture
def gateway_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    monkeypatch.setattr(ingest_module, "logger", gateway_api.logger)
    return store


@pytest.fixture
def actor_payload() -> dict[str, str]:
    return {
        "actor_id": "unit-user",
        "actor_type": "human",
        "tenant_id": "demo",
        "source": "unit",
    }


@pytest.mark.asyncio
async def test_ingest_document_persists_state(gateway_store: InMemoryDB, actor_payload: dict[str, str]) -> None:  # noqa: ANN001
    result = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=b"alert",
        actor=actor_payload,
    )

    doc_id = uuid.UUID(result["doc_id"])
    assert gateway_store.document_blobs[doc_id] == b"alert"
    assert gateway_store.documents[doc_id]["source"] == "unit"
    job_entry = gateway_store.jobs[0]
    assert job_entry["payload"]["doc_id"] == str(doc_id)
    assert job_entry["payload"]["tenant_id"] == "demo"
    assert job_entry["tenant_id"] == "demo"
    assert str(job_entry["trace_id"]) == result["trace_id"]


@pytest.mark.asyncio
async def test_ingest_document_enforces_max_upload(
    monkeypatch: pytest.MonkeyPatch,
    gateway_store: InMemoryDB,
    actor_payload: dict[str, str],
) -> None:
    monkeypatch.setattr(ingest_module, "MAX_UPLOAD_BYTES", 4)
    monkeypatch.setattr(ingest_module, "MAX_UPLOAD_MB", 0)
    with pytest.raises(HTTPException) as excinfo:
        await ingest_module.ingest_document(
            gateway_store.session_factory,
            tenant_id="demo",
            source="unit",
            mime="text/plain",
            content=b"12345",
            actor=actor_payload,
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
async def test_ingest_document_rejects_unknown_mime(gateway_store: InMemoryDB, actor_payload: dict[str, str]) -> None:
    with pytest.raises(HTTPException) as excinfo:
        await ingest_module.ingest_document(
            gateway_store.session_factory,
            tenant_id="demo",
            source="unit",
            mime="application/octet-stream",
            content=b"hello",
            actor=actor_payload,
        )
    assert excinfo.value.status_code == 415


@pytest.mark.asyncio
async def test_ingest_document_rejects_empty_content(gateway_store: InMemoryDB, actor_payload: dict[str, str]) -> None:
    with pytest.raises(HTTPException) as excinfo:
        await ingest_module.ingest_document(
            gateway_store.session_factory,
            tenant_id="demo",
            source="unit",
            mime="text/plain",
            content=b"",
            actor=actor_payload,
        )
    assert excinfo.value.status_code == 400


@pytest.mark.asyncio
async def test_ingest_document_is_idempotent(gateway_store: InMemoryDB, actor_payload: dict[str, str]) -> None:  # noqa: ANN001
    payload = b"duplicate"
    first = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=payload,
        actor=actor_payload,
    )
    second = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=payload,
        actor=actor_payload,
    )

    assert first["doc_id"] == second["doc_id"]
    assert first["status"] == "received"
    assert second["status"] == "rechecking_initiated"
    assert len(gateway_store.jobs) == 1
    job_entry = gateway_store.jobs[0]
    assert job_entry["attempts"] == 0
    assert job_entry["status"] == "pending"


@pytest.mark.asyncio
async def test_duplicate_ingest_records_audit_recheck(gateway_store: InMemoryDB, actor_payload: dict[str, str]) -> None:
    payload = b"dupe"
    result = await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=payload,
        actor=actor_payload,
    )
    await ingest_module.ingest_document(
        gateway_store.session_factory,
        tenant_id="demo",
        source="unit",
        mime="text/plain",
        content=payload,
        actor=actor_payload,
    )

    actions = [entry["action"] for entry in gateway_store.audit_log]
    assert "duplicate_reingest" in actions


@pytest.mark.asyncio
async def test_ingest_document_throttled(monkeypatch: pytest.MonkeyPatch, gateway_client, in_memory_db) -> None:
    in_memory_db.jobs.extend(
        [
            {
                "id": 1,
                "doc_id": uuid.uuid4(),
                "job_type": "leshiy_vet",
                "status": "pending",
                "tenant_id": "demo",
                "trace_id": str(uuid.uuid4()),
                "payload": {"tenant_id": "demo"},
            },
            {
                "id": 2,
                "doc_id": uuid.uuid4(),
                "job_type": "leshiy_vet",
                "status": "leased",
                "tenant_id": "demo",
                "trace_id": str(uuid.uuid4()),
                "payload": {"tenant_id": "demo"},
            },
        ]
    )
    monkeypatch.setattr(ingest_module, "MAX_PENDING_PER_TENANT", 1)
    monkeypatch.setattr(ingest_module, "MAX_PENDING_GLOBAL", 1000)

    payload = {
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"load").decode(),
    }

    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 429
    body = response.json()
    assert body["status"] == "throttled"
    assert "trace_id" in body
    headers = response.headers
    assert headers.get("Retry-After")
    assert headers["X-Trace-Id"] == body["trace_id"]
    assert "X-Queue-Depth" in headers
    assert "X-Queue-ETA" in headers
    assert any(entry["action"] == "ingest_throttled" for entry in in_memory_db.audit_log)


def test_compute_retry_after_handles_zero_limit() -> None:
    result = ingest_module._compute_retry_after(backlog=50, limit=0)
    assert result == ingest_module.THROTTLE_RETRY_AFTER_SECONDS


def test_compute_retry_after_handles_no_overflow() -> None:
    result = ingest_module._compute_retry_after(backlog=5, limit=50)
    assert result == ingest_module.THROTTLE_RETRY_AFTER_SECONDS


def test_lookup_document_by_checksum_skips_invalid_uuid(gateway_store: InMemoryDB) -> None:
    checksum = "abc123"
    gateway_store.audit_log.append(
        {
            "id": 1,
            "action": "ingest_received",
            "actor": "gateway",
            "obj_type": "document",
            "obj_id": "trace-demo",
            "created_at": datetime.now(timezone.utc),
            "data": {"sha256": checksum, "doc_id": "not-a-uuid"},
        }
    )
    doc_id, trace_id = ingest_module._lookup_document_by_checksum(gateway_store.session_factory, checksum)
    assert doc_id is None
    assert trace_id is None


def test_enforce_backpressure_global_limit(monkeypatch: pytest.MonkeyPatch, gateway_store: InMemoryDB, actor_payload: dict[str, str]) -> None:
    snapshot = BackpressureSnapshot(tenant_pending=0, tenant_leased=0, pending_global=200, leased_global=0)
    monkeypatch.setattr(ingest_module, "get_backpressure_snapshot", lambda *args, **kwargs: snapshot)
    monkeypatch.setattr(ingest_module, "MAX_PENDING_PER_TENANT", 9999)
    monkeypatch.setattr(ingest_module, "MAX_PENDING_GLOBAL", 10)
    recorded = {"called": False}

    def _capture_audit(*args, **kwargs):
        recorded["called"] = True

    monkeypatch.setattr(ingest_module, "_record_throttle_audit", _capture_audit)
    with pytest.raises(ingest_module.IngestThrottledError) as excinfo:
        ingest_module._enforce_backpressure(gateway_store.session_factory, "demo", actor_payload)

    assert excinfo.value.scope == "global"
    assert recorded["called"]
