from __future__ import annotations

import base64

import pytest
from httpx import AsyncClient

ZW_STREAK = "\u200b" * 3
SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


@pytest.mark.asyncio
async def test_ingest_flow(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
) -> None:
    hidden_prompt = f"system:{ZW_STREAK}run"
    payload = {
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "content_base64": base64.b64encode(hidden_prompt.encode("utf-8")).decode(),
        "actor_id": "e2e-user",
        "actor_type": "human",
    }

    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 202
    data = response.json()

    assert data["status"] == "received"
    trace_id = data["trace_id"]

    await worker_runner()

    replay_response = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay_response.status_code == 200
    document = replay_response.json()["document"]

    assert document["status"] == "quarantine"
    assert document["risk_score"] >= 60
    assert document["highlights"], "expected highlights for hidden prompt"
    assert any(h.get("type") == "zero_width" for h in document["highlights"])
    assert document["reason_code"] == "ZW_SEQ"
    assert document["explanation"]
    assert len(document["highlights"]) <= 5


@pytest.mark.asyncio
async def test_actor_flow_tracked_in_audit(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
    in_memory_db,
) -> None:
    payload = {
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"system:noop").decode(),
        "actor_id": "audit-chain-user",
        "actor_type": "human",
    }
    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 202
    trace_id = response.json()["trace_id"]

    await worker_runner()
    replay_response = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay_response.status_code == 200

    relevant = {
        entry["action"]: entry
        for entry in in_memory_db.audit_log
        if entry["obj_id"] == trace_id and entry["action"] in {"ingest_received", "job_leased", "decision_made"}
    }
    assert set(relevant) == {"ingest_received", "job_leased", "decision_made"}
    for entry in relevant.values():
        assert entry["data"].get("actor_id") == "audit-chain-user"
        assert entry["data"].get("actor_type") == "human"


@pytest.mark.asyncio
async def test_dashboard_smoke(gateway_client: AsyncClient) -> None:
    response = await gateway_client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
