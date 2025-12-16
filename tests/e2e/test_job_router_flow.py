from __future__ import annotations

import base64

import pytest
from httpx import AsyncClient

SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


@pytest.mark.asyncio
async def test_replay_includes_job_router_events(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
) -> None:
    payload = {
        "tenant_id": "demo",
        "source": "job-router",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"router flow").decode(),
    }
    ingest_response = await gateway_client.post("/ingest", json=payload)
    assert ingest_response.status_code == 202
    trace_id = ingest_response.json()["trace_id"]

    await worker_runner()

    replay = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay.status_code == 200
    events = replay.json()["events"]
    actions = [event["action"] for event in events]
    assert "job_route_started" in actions
    assert "job_route_resolved" in actions
    assert actions.index("job_leased") < actions.index("job_route_started") < actions.index("job_route_resolved") < actions.index("tool_call_started")
    resolved_event = next(event for event in events if event["action"] == "job_route_resolved")
    data = resolved_event["data"]
    assert data["job_type"] == "leshiy_vet"
    assert data["tool_name"] == "leshiy_vet"
