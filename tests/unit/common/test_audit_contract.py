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
        "actor_id": "audit-user",
        "actor_type": "human",
    }

    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 202

    await worker_runner()

    actions = [entry["action"] for entry in in_memory_db.audit_log]
    assert "ingest_received" in actions
    assert "job_enqueued" in actions
    assert "job_leased" in actions
    assert "decision_made" in actions
    ingest_event = next(entry for entry in in_memory_db.audit_log if entry["action"] == "ingest_received")
    assert ingest_event["data"].get("actor_id") == "audit-user"
    assert ingest_event["data"].get("actor_type") == "human"
    decision = next(entry for entry in in_memory_db.audit_log if entry["action"] == "decision_made")
    assert decision["data"].get("reason_code")
    assert decision["actor"]
    assert decision["data"].get("actor_id") == "audit-user"
    job_entry = in_memory_db.jobs[0]
    actor_payload = job_entry["payload"].get("actor")
    assert actor_payload["actor_id"] == "audit-user"
    assert actor_payload["actor_type"] == "human"
