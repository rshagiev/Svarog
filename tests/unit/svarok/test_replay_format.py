from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest

from services.svarok import api as svarok_api
from tests.conftest import InMemoryDB


@pytest.fixture
def svarok_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    monkeypatch.setattr(svarok_api, "SessionLocal", store.session_factory)
    return store


def test_event_data_payload_limits_examples() -> None:
    payload = {
        "reason_code": "ZW_SEQ",
        "counts": {"zero_width": 3},
        "examples": [str(i) for i in range(8)],
    }
    result = svarok_api._event_data_payload(payload)
    assert result["examples"] == ["0", "1", "2", "3", "4"]


def test_limit_highlights_applies_defaults() -> None:
    highlights = [
        {"text": "a", "offset": 1},
        {"text": "b"},
        {"text": "c"},
        {"text": "d"},
        {"text": "e"},
        {"text": "f"},
    ]
    result = svarok_api._limit_highlights(highlights, limit=4)
    assert len(result) == 4
    assert result[-1]["offset"] == 0
    assert result[-1]["length"] == len(result[-1]["text"])


@pytest.mark.asyncio
async def test_replay_returns_document_and_events(svarok_store: InMemoryDB) -> None:
    doc_id = uuid.uuid4()
    svarok_store.documents[doc_id] = {
        "id": doc_id,
        "status": "quarantine",
        "risk_score": 88,
        "reason_code": "ZW_SEQ",
        "explanation": "demo",
        "highlights": [{"text": str(i)} for i in range(6)],
        "created_at": datetime.now(timezone.utc),
    }
    svarok_store.audit_log.append(
        {
            "tenant_id": "demo",
            "actor": "gateway",
            "action": "ingest_received",
            "obj_type": "document",
            "obj_id": str(doc_id),
            "data": {"reason_code": "ZW_SEQ", "examples": [str(i) for i in range(10)]},
            "created_at": datetime.now(timezone.utc),
        }
    )

    response = await svarok_api.replay(str(doc_id))

    assert response.document["doc_id"] == str(doc_id)
    assert len(response.document["highlights"]) == 5
    assert response.events[0].data["examples"] == ["0", "1", "2", "3", "4"]


@pytest.mark.asyncio
async def test_replay_handles_missing_trace(svarok_store: InMemoryDB) -> None:
    unknown = str(uuid.uuid4())
    with pytest.raises(svarok_api.HTTPException) as excinfo:
        await svarok_api.replay(unknown)
    assert excinfo.value.status_code == 404


@pytest.mark.asyncio
async def test_policies_endpoint_lists_versions(svarok_store: InMemoryDB) -> None:
    svarok_store.policy_versions.append({"policy_id": "baseline", "version": "1"})
    payload = await svarok_api.list_policies()
    assert payload == [{"policy_id": "baseline", "version": "1"}]


@pytest.mark.asyncio
async def test_replay_rejects_invalid_trace_format() -> None:
    with pytest.raises(svarok_api.HTTPException) as excinfo:
        await svarok_api.replay("not-a-uuid")
    assert excinfo.value.status_code == 404
