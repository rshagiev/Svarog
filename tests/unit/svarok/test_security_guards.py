from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest


@pytest.mark.asyncio
async def test_jobs_clear_requires_admin_token(svarok_client):
    response = await svarok_client.post("/jobs/clear")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_replay_requires_admin_token(svarok_client):
    trace_id = str(uuid.uuid4())
    response = await svarok_client.get(f"/replay/{trace_id}")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_replay_dev_bypass_allows_without_token(svarok_client, in_memory_db, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SVAROK_UNSAFE_PUBLIC_OPS", "1")
    trace_uuid = uuid.uuid4()
    now = datetime.now(timezone.utc)

    in_memory_db.documents[trace_uuid] = {
        "id": trace_uuid,
        "status": "trusted",
        "risk_score": 0,
        "reason_code": "CLEAN",
        "explanation": "ok",
        "highlights": [],
    }
    in_memory_db.audit_log.append(
        {
            "tenant_id": "demo",
            "actor": "test",
            "action": "ingest_received",
            "obj_type": "document",
            "obj_id": str(trace_uuid),
            "data": {},
            "created_at": now,
        }
    )

    response = await svarok_client.get(f"/replay/{trace_uuid}")
    assert response.status_code == 200
