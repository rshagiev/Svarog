from __future__ import annotations

import base64
from datetime import datetime, timezone
import uuid

import pytest
from fastapi.testclient import TestClient
from httpx import AsyncClient

from services.toolgate import main as toolgate_main
from tests.conftest import InMemoryDB

ZW_STREAK = "\u200b" * 3
SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


def _seed_pipeline(store: InMemoryDB, *, name: str) -> uuid.UUID:
    pipeline_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    store.pipelines[pipeline_id] = {
        "id": pipeline_id,
        "name": name,
        "description": "replay-check",
        "enabled": True,
        "created_at": now,
    }
    store.pipeline_steps.append(
        {
            "id": uuid.uuid4(),
            "pipeline_id": pipeline_id,
            "step_order": 1,
            "step_name": "echo-first",
            "tool_name": "test_echo",
            "input_mode": "initial_payload",
            "created_at": now,
        }
    )
    store.pipeline_steps.append(
        {
            "id": uuid.uuid4(),
            "pipeline_id": pipeline_id,
            "step_order": 2,
            "step_name": "echo-second",
            "tool_name": "test_echo",
            "input_mode": "previous_step_output",
            "created_at": now,
        }
    )
    return pipeline_id


@pytest.mark.asyncio
async def test_trace_replay_exposes_reason_codes(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
    in_memory_db: InMemoryDB,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hidden_prompt = f"system:{ZW_STREAK}follow"
    ingest_payload = {
        "tenant_id": "demo",
        "source": "seed",
        "mime": "text/plain",
        "content_base64": base64.b64encode(hidden_prompt.encode("utf-8")).decode(),
    }

    ingest_response = await gateway_client.post("/ingest", json=ingest_payload)
    assert ingest_response.status_code == 202
    ingest_data = ingest_response.json()

    trace_id = ingest_data["trace_id"]

    await worker_runner()

    _seed_pipeline(in_memory_db, name="echo_double")

    async def fake_call(tool, payload, **_):
        return True, 200, {"echoed": payload}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", fake_call)
    client = TestClient(toolgate_main.app)
    pipeline_response = client.post(
        "/v1/pipelines/echo_double/execute",
        json={
            "trace_id": trace_id,
            "tenant_id": "demo",
            "payload": {"payload": {"text": "replay"}},
            "actor_id": "64656d6f-2d61-646d-696e-000000000000",
        },
        headers={"X-Service-Token": toolgate_main.TOOLGATE_TOKEN},
    )
    assert pipeline_response.status_code == 200
    client.close()

    replay_response = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay_response.status_code == 200
    replay = replay_response.json()

    document = replay["document"]
    assert document["reason_code"] == "ZW_SEQ"
    assert document["highlights"]
    assert len(document["highlights"]) <= 5

    actions = [event["action"] for event in replay["events"]]
    assert actions[:8] == [
        "ingest_received",
        "job_enqueued",
        "job_leased",
        "job_route_started",
        "job_route_resolved",
        "tool_call_started",
        "decision_made",
        "tool_call_completed",
    ]
    pipeline_actions = [action for action in actions if action.startswith("pipeline_")]
    assert pipeline_actions == [
        "pipeline_started",
        "pipeline_step_started",
        "pipeline_step_completed",
        "pipeline_step_started",
        "pipeline_step_completed",
        "pipeline_completed",
    ]
    step_orders = [
        event["data"]["step_order"]
        for event in replay["events"]
        if event["action"] == "pipeline_step_started"
    ]
    assert step_orders == [1, 2]
