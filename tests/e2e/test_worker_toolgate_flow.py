from __future__ import annotations

import base64

import pytest
from httpx import AsyncClient

SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


@pytest.mark.asyncio
async def test_worker_uses_toolgate_pipeline(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
) -> None:
    payload = {
        "tenant_id": "demo",
        "source": "toolgate-e2e",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"hello world").decode(),
    }
    ingest_response = await gateway_client.post("/ingest", json=payload)
    assert ingest_response.status_code == 202
    trace_id = ingest_response.json()["trace_id"]

    await worker_runner()

    replay = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay.status_code == 200
    actions = [event["action"] for event in replay.json()["events"]]
    assert actions == [
        "ingest_received",
        "job_enqueued",
        "job_leased",
        "job_route_started",
        "job_route_resolved",
        "tool_call_started",
        "decision_made",
        "tool_call_completed",
    ]
