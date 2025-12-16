from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest

from services.gateway import api as gateway_api
from services.gateway import ingest as ingest_module

OPS_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN}


@pytest.fixture
def stub_ingest(monkeypatch: pytest.MonkeyPatch):
    async def _fake_ingest(*args, **kwargs):  # noqa: D401
        doc_id = str(uuid.uuid4())
        return {"trace_id": doc_id, "doc_id": doc_id, "status": "received"}

    monkeypatch.setattr(ingest_module, "ingest_document", _fake_ingest)


@pytest.mark.asyncio
async def test_dashboard_route_renders(gateway_client):
    response = await gateway_client.get("/")
    assert response.status_code == 200
    assert "Загрузить файл" in response.text


@pytest.mark.asyncio
async def test_ingest_form_renders(gateway_client):
    response = await gateway_client.get("/ingest")
    assert response.status_code == 200
    assert "name=\"document\"" in response.text


@pytest.mark.asyncio
async def test_upload_route_redirects(gateway_client, stub_ingest):
    response = await gateway_client.post(
        "/ingest/upload",
        data={"tenant_id": "demo", "source": "ui"},
        files={"document": ("demo.txt", b"hello", "text/plain")},
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/replay/")


@pytest.mark.asyncio
async def test_upload_rejects_unknown_mime(gateway_client, monkeypatch):
    called = False

    async def _fake_ingest(*args, **kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(ingest_module, "ingest_document", _fake_ingest)

    response = await gateway_client.post(
        "/ingest/upload",
        data={"tenant_id": "demo", "source": "ui"},
        files={"document": ("demo.bin", b"hello", "application/octet-stream")},
    )
    assert response.status_code == 415
    assert called is False


@pytest.mark.asyncio
async def test_replay_route_renders_page(gateway_client, in_memory_db):
    doc_id = uuid.uuid4()
    in_memory_db.documents[doc_id] = {
        "id": doc_id,
        "status": "quarantine",
        "risk_score": 80,
        "reason_code": "ZW_SEQ",
        "explanation": "demo",
        "highlights": [],
        "created_at": datetime.now(timezone.utc),
    }
    in_memory_db.audit_log.append(
        {
            "tenant_id": "demo",
            "actor": "gateway",
            "action": "decision_made",
            "obj_type": "document",
            "obj_id": str(doc_id),
            "data": {"reason_code": "ZW_SEQ", "counts": {"zero_width": 1}},
            "created_at": datetime.now(timezone.utc),
        }
    )

    response = await gateway_client.get(f"/replay/{doc_id}", headers=OPS_HEADERS)
    assert response.status_code == 200
    assert "Реплей" in response.text


def test_recent_documents_follow_latest_audit_activity(in_memory_db):
    now = datetime.now(timezone.utc)
    old_doc = uuid.uuid4()
    recent_doc = uuid.uuid4()

    in_memory_db.documents[old_doc] = {
        "id": old_doc,
        "status": "quarantine",
        "risk_score": 80,
        "reason_code": "DOCX_LOW_CONTRAST",
        "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "created_at": now - timedelta(days=2),
    }
    in_memory_db.documents[recent_doc] = {
        "id": recent_doc,
        "status": "trusted",
        "risk_score": 10,
        "reason_code": "CLEAN",
        "mime": "text/plain",
        "created_at": now - timedelta(minutes=5),
    }

    in_memory_db.audit_log.append(
        {
            "tenant_id": "demo",
            "actor": "gateway",
            "action": "ingest_received",
            "obj_type": "document",
            "obj_id": str(recent_doc),
            "data": {},
            "created_at": now - timedelta(minutes=5),
        }
    )
    in_memory_db.audit_log.append(
        {
            "tenant_id": "demo",
            "actor": "gateway",
            "action": "duplicate_reingest",
            "obj_type": "document",
            "obj_id": str(old_doc),
            "data": {},
            "created_at": now - timedelta(minutes=1),
        }
    )
    in_memory_db.audit_log.append(
        {
            "tenant_id": "demo",
            "actor": "leshiy",
            "action": "decision_made",
            "obj_type": "document",
            "obj_id": str(old_doc),
            "data": {"reason_code": "DOCX_LOW_CONTRAST"},
            "created_at": now,
        }
    )

    session = gateway_api.SessionLocal()
    recent_ids = gateway_api._recent_document_ids(session, 2)
    session.close()
    assert [str(doc_id) for doc_id in recent_ids] == [str(old_doc), str(recent_doc)]

    documents = gateway_api._fetch_recent_documents(limit=2)
    assert [doc["id"] for doc in documents] == [str(old_doc), str(recent_doc)]
