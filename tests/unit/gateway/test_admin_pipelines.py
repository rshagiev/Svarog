from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest

from services.gateway import api as gateway_api
from tests.conftest import InMemoryDB

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


def _seed_pipeline(store: InMemoryDB, *, name: str, steps: int = 2) -> uuid.UUID:
    pipeline_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    store.pipelines[pipeline_id] = {
        "id": pipeline_id,
        "name": name,
        "description": "ops pipeline",
        "enabled": True,
        "created_at": now,
    }
    for idx in range(steps):
        store.pipeline_steps.append(
            {
                "id": uuid.uuid4(),
                "pipeline_id": pipeline_id,
                "step_order": idx + 1,
                "step_name": f"step-{idx+1}",
                "tool_name": "test_echo",
                "input_mode": "initial_payload" if idx == 0 else "previous_step_output",
                "created_at": now,
            }
        )
    return pipeline_id


@pytest.mark.asyncio
async def test_admin_list_pipelines_and_steps(gateway_client, in_memory_db: InMemoryDB):
    pipeline_id = _seed_pipeline(in_memory_db, name="ops_chain")

    list_response = await gateway_client.get("/admin/pipelines", headers=ADMIN_HEADERS)
    assert list_response.status_code == 200
    payload = list_response.json()
    assert payload["ok"] is True
    pipeline_rows = payload["pipelines"]
    assert pipeline_rows
    names = [row["name"] for row in pipeline_rows]
    assert "ops_chain" in names
    ops_row = next(row for row in pipeline_rows if row["name"] == "ops_chain")
    assert ops_row["step_count"] == 2

    steps_response = await gateway_client.get(f"/admin/pipelines/{pipeline_id}/steps", headers=ADMIN_HEADERS)
    assert steps_response.status_code == 200
    steps_payload = steps_response.json()
    assert steps_payload["ok"] is True
    assert steps_payload["pipeline"]["name"] == "ops_chain"
    assert [step["step_order"] for step in steps_payload["steps"]] == [1, 2]


@pytest.mark.asyncio
async def test_admin_pipeline_steps_not_found(gateway_client):
    missing_id = uuid.uuid4()
    response = await gateway_client.get(f"/admin/pipelines/{missing_id}/steps", headers=ADMIN_HEADERS)
    assert response.status_code == 404
    assert response.json()["reason"] == "pipeline_not_found"
