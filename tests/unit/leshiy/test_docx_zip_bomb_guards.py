from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
import uuid

import pytest

from services.leshiy import api as leshiy_api
from tests.conftest import InMemoryDB, ensure_docx_policy

DOCX_MIME = leshiy_api.DOCX_MIME


@pytest.fixture
def leshiy_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    monkeypatch.setattr(leshiy_api, "SessionLocal", store.session_factory)
    ensure_docx_policy(store, reason="docx_zip_bomb_fixture")
    return store


def _seed(store: InMemoryDB, content: bytes) -> uuid.UUID:
    doc_id = uuid.uuid4()
    store.documents[doc_id] = {
        "id": doc_id,
        "tenant_id": "demo",
        "source": "unit",
        "mime": DOCX_MIME,
        "status": "received",
        "risk_score": 0,
        "created_at": datetime.now(timezone.utc),
        "reason_code": None,
    }
    store.document_blobs[doc_id] = content
    return doc_id


def _build_guard_trigger() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for idx in range(leshiy_api.DOCX_MAX_ITEMS + 5):
            archive.writestr(f"word/{idx}.xml", "<w:p>system:</w:p>")
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_docx_guard_blocks_execution(leshiy_store: InMemoryDB) -> None:
    doc_id = _seed(leshiy_store, _build_guard_trigger())

    response = await leshiy_api.vet_document(str(doc_id), leshiy_api.VetRequest(tenant_id="demo"))

    assert response.status == "quarantine"
    assert response.reason_code == "DOCX_PARSE_BLOCKED"
    assert response.explanation
    assert len(response.highlights) <= leshiy_api.MAX_HIGHLIGHTS
    audit_reason = leshiy_store.audit_log[-1]["data"]["reason_code"]
    assert audit_reason == "DOCX_PARSE_BLOCKED"
