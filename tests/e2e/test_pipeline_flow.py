from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest
from fastapi.testclient import TestClient

from services.toolgate import main as toolgate_main
from tests.conftest import InMemoryDB

DEMO_ACTOR_ID = "64656d6f-2d61-646d-696e-000000000000"


def _seed_pipeline(store: InMemoryDB, *, name: str) -> uuid.UUID:
    pipeline_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    store.pipelines[pipeline_id] = {
        "id": pipeline_id,
        "name": name,
        "description": "double echo",
        "enabled": True,
        "created_at": now,
    }
    store.pipeline_steps.append(
        {
            "id": uuid.uuid4(),
            "pipeline_id": pipeline_id,
            "step_order": 1,
            "step_name": "first_echo",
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
            "step_name": "second_echo",
            "tool_name": "test_echo",
            "input_mode": "previous_step_output",
            "created_at": now,
        }
    )
    return pipeline_id


def test_pipeline_double_echo(
    in_memory_db: InMemoryDB,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_pipeline(in_memory_db, name="echo_double")

    async def fake_call(tool, payload, **_):
        return True, 200, {"echoed": payload}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", fake_call)
    client = TestClient(toolgate_main.app)
    trace_id = str(uuid.uuid4())
    response = client.post(
        "/v1/pipelines/echo_double/execute",
        json={
            "trace_id": trace_id,
            "tenant_id": "demo",
            "payload": {"payload": {"text": "hello"}},
            "actor_id": DEMO_ACTOR_ID,
        },
        headers={"X-Service-Token": toolgate_main.TOOLGATE_TOKEN},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["pipeline_name"] == "echo_double"
    assert payload["final_output"]["echoed"]["echoed"]["payload"]["text"] == "hello"
    assert [step["status"] for step in payload["steps"]] == ["completed", "completed"]

    pipeline_actions = [
        entry["action"]
        for entry in in_memory_db.audit_log
        if entry.get("action", "").startswith("pipeline_")
    ]
    assert pipeline_actions == [
        "pipeline_started",
        "pipeline_step_started",
        "pipeline_step_completed",
        "pipeline_step_started",
        "pipeline_step_completed",
        "pipeline_completed",
    ]
    client.close()
