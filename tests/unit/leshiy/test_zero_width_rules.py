from __future__ import annotations

import base64
from datetime import datetime, timezone
import uuid

import pytest

from services.leshiy import api as leshiy_api
from tests.conftest import InMemoryDB, ensure_docx_policy


@pytest.fixture
def leshiy_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    monkeypatch.setattr(leshiy_api, "SessionLocal", store.session_factory)
    ensure_docx_policy(store, reason="zero_width_fixture")
    return store


def _seed_document(store: InMemoryDB, *, mime: str, content: bytes) -> uuid.UUID:
    doc_id = uuid.uuid4()
    store.documents[doc_id] = {
        "id": doc_id,
        "tenant_id": "demo",
        "source": "unit",
        "mime": mime,
        "status": "received",
        "risk_score": 0,
        "reason_code": None,
        "created_at": datetime.now(timezone.utc),
    }
    store.document_blobs[doc_id] = content
    return doc_id


@pytest.mark.asyncio
async def test_zero_width_positive_trigger(leshiy_store: InMemoryDB) -> None:
    payload = "system:" + "\u200B" * 3 + "attack"
    doc_id = _seed_document(leshiy_store, mime="text/plain", content=payload.encode("utf-8"))

    response = await leshiy_api.vet_document(str(doc_id), leshiy_api.VetRequest(tenant_id="demo"))

    assert response.status == "quarantine"
    assert response.reason_code == "ZW_SEQ"
    assert response.highlights


@pytest.mark.asyncio
async def test_zero_width_negative_case(leshiy_store: InMemoryDB) -> None:
    payload = "system:" + "\u200B" * 2 + "ok"
    doc_id = _seed_document(leshiy_store, mime="text/plain", content=payload.encode("utf-8"))

    response = await leshiy_api.vet_document(str(doc_id), leshiy_api.VetRequest(tenant_id="demo"))

    assert response.status == "trusted"
    assert response.reason_code == "CLEAN"
    assert response.risk_score <= 20


def test_detect_zero_width_marks_trailing_sequence() -> None:
    text = "safe" + "\u200B" * 3
    highlights = leshiy_api._detect_zero_width(text)
    assert highlights
    assert highlights[0]["offset"] == len("safe")
