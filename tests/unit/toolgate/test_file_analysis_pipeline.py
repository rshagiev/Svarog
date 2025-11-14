from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_file_analysis_pipeline_returns_reply(
    toolgate_sync_client,
    chat_file_factory,
    user_factory,
    tmp_path,
) -> None:
    user = user_factory(username="analysis", password="secret")
    file_path = tmp_path / "analysis.txt"
    file_path.write_text("Интересные факты о безопасности")
    file_id = chat_file_factory(
        owner_actor_id=uuid.UUID(user["actor_id"]),
        stored_path=str(file_path),
        original_name="analysis.txt",
        vet_status="vetted_ok",
    )

    response = toolgate_sync_client.post(
        "/v1/pipelines/file_analysis_guarded_v1/execute",
        json={
            "trace_id": str(uuid.uuid4()),
            "tenant_id": gateway_api.CHAT_FILE_TENANT_ID,
            "payload": {
                "file_ids": [str(file_id)],
                "message_text": "Сделай сводку",
                "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
                "persona_key": "accounting_assistant",
            },
            "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
        },
        headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    final = payload["final_output"]
    assert "analysis.txt" in final["reply"]
    assert final["files_analyzed"] == 1
    assert final["persona_key"] == "accounting_assistant"


@pytest.mark.asyncio
async def test_file_analysis_pipeline_blocks_when_status_not_ready(
    toolgate_sync_client,
    chat_file_factory,
    user_factory,
    tmp_path,
) -> None:
    user = user_factory(username="analysis-block", password="secret")
    file_path = tmp_path / "blocked.txt"
    file_path.write_text("данные malware")
    file_id = chat_file_factory(
        owner_actor_id=uuid.UUID(user["actor_id"]),
        stored_path=str(file_path),
        original_name="blocked.txt",
        vet_status="blocked",
        vet_reason="policy",
    )

    response = toolgate_sync_client.post(
        "/v1/pipelines/file_analysis_guarded_v1/execute",
        json={
            "trace_id": str(uuid.uuid4()),
            "tenant_id": gateway_api.CHAT_FILE_TENANT_ID,
            "payload": {
                "file_ids": [str(file_id)],
                "message_text": "Сделай выводы",
                "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
                "persona_key": "accounting_assistant",
            },
            "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
        },
        headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is False
    assert payload["error"] == "file_blocked"
    first_step = payload["steps"][0]
    assert first_step["output"]["persona_key"] == "accounting_assistant"
