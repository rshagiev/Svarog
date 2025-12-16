from __future__ import annotations

import base64
import uuid

import pytest
from httpx import AsyncClient
from fastapi.testclient import TestClient

from services.toolgate import main as toolgate_main

DEMO_ACTOR_ID = "64656d6f-2d61-646d-696e-000000000000"
SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


@pytest.mark.asyncio
async def test_full_pipeline_triggers_leshiy(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
) -> None:
    payload = {
        "tenant_id": "demo",
        "source": "multi-tool",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"hello multi-tool").decode(),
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


def test_toolgate_allows_test_echo(toolgate_sync_client: TestClient) -> None:
    body = {
        "tool_name": "test_echo",
        "trace_id": "trace-test-echo",
        "tenant_id": "demo",
        "payload": {"payload": {"hello": "world"}},
        "actor_id": DEMO_ACTOR_ID,
    }
    response = toolgate_sync_client.post(
        "/v1/execute",
        json=body,
        headers={"X-Service-Token": toolgate_main.TOOLGATE_TOKEN},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["data"]["echoed"]["hello"] == "world"


def test_toolgate_blocks_unknown_actor(toolgate_sync_client: TestClient) -> None:
    body = {
        "tool_name": "test_echo",
        "trace_id": "trace-blocked",
        "tenant_id": "demo",
        "payload": {"payload": {"hello": "world"}},
        "actor_id": str(uuid.uuid4()),
    }
    response = toolgate_sync_client.post(
        "/v1/execute",
        json=body,
        headers={"X-Service-Token": toolgate_main.TOOLGATE_TOKEN},
    )
    assert response.status_code == 403
    payload = response.json()
    assert payload["ok"] is False
    assert payload["error"] == "permission_denied"
