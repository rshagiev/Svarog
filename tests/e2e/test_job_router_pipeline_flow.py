from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from services.toolgate import main as toolgate_main
from tests.conftest import InMemoryDB
from tests.e2e.test_pipeline_flow import _seed_pipeline

DEMO_ACTOR_ID = "64656d6f-2d61-646d-696e-000000000000"
SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


@pytest.mark.asyncio
async def test_job_router_pipeline_flow(
    in_memory_db: InMemoryDB,
    svarok_client: AsyncClient,
    toolgate_sync_client,  # noqa: ARG001
) -> None:
    pipeline_name = "echo_double"
    _seed_pipeline(in_memory_db, name=pipeline_name)
    now = datetime.now(timezone.utc)
    in_memory_db.job_tool_router["echo_pipeline_job"] = {
        "job_type": "echo_pipeline_job",
        "tool_name": None,
        "route_kind": "pipeline",
        "pipeline_name": pipeline_name,
        "enabled": True,
        "created_at": now,
        "updated_at": now,
    }
    transport = ASGITransport(app=toolgate_main.app)
    trace_id = str(uuid.uuid4())
    async with AsyncClient(transport=transport, base_url="http://toolgate") as client:
        response = await client.post(
            "/v1/jobs/execute",
            json={
                "job_type": "echo_pipeline_job",
                "trace_id": trace_id,
                "tenant_id": "demo",
                "payload": {"payload": {"hello": "world"}},
                "actor_id": DEMO_ACTOR_ID,
            },
            headers={"X-Service-Token": toolgate_main.TOOLGATE_TOKEN},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["route_kind"] == "pipeline"
    assert payload["pipeline_name"] == pipeline_name
    first_step = payload["pipeline_result"]["steps"][0]
    assert first_step["output"]["echoed"]["hello"] == "world"
    assert payload["pipeline_result"]["steps"]

    replay = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay.status_code == 200
    events = replay.json()["events"]
    actions = [event["action"] for event in events]
    assert "job_route_resolved" in actions
    assert "pipeline_started" in actions
    assert "pipeline_completed" in actions
    assert actions.count("tool_call_started") == 2
    resolved_event = next(event for event in events if event["action"] == "job_route_resolved")
    assert resolved_event["data"]["pipeline_name"] == pipeline_name
