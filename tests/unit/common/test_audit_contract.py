from __future__ import annotations

import base64

import pytest


@pytest.mark.asyncio
async def test_audit_contract_after_ingest(gateway_client, in_memory_db, worker_runner):
    payload = {
        "tenant_id": "demo",
        "source": "unit",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"system:" + b"\xe2\x80\x8b" * 3 + b"ping").decode(),
    }

    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 202

    await worker_runner()

    actions = [entry["action"] for entry in in_memory_db.audit_log]
    assert "ingest_received" in actions
    assert "job_enqueued" in actions
    assert "job_leased" in actions
    assert "decision_made" in actions
    decision = next(entry for entry in in_memory_db.audit_log if entry["action"] == "decision_made")
    assert decision["data"].get("reason_code")
    assert decision["actor"]
