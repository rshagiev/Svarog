from __future__ import annotations

import uuid

import pytest

from services.gateway import api as gateway_api


@pytest.fixture(autouse=True)
def _force_stub_llm(monkeypatch):
    monkeypatch.setenv("SVAROK_LLM_MODE", "stub")


def _pipeline_request(message: str, persona: str = "security_analyst") -> dict[str, object]:
    return {
        "trace_id": str(uuid.uuid4()),
        "tenant_id": gateway_api.CHAT_TENANT_ID,
        "payload": {
            "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
            "chat_session_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
            "message_text": message,
            "chat_context": ["контекст 1"],
            "user_metadata": {"username": "tester"},
            "persona_key": persona,
        },
        "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
    }


@pytest.mark.asyncio
async def test_chat_guarded_pipeline_happy_path(toolgate_sync_client) -> None:
    response = toolgate_sync_client.post(
        "/v1/pipelines/chat_guarded_v1/execute",
        json=_pipeline_request("дай краткий ответ"),
        headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    final = body["final_output"]
    assert final["ok"] is True
    assert final["final_text"]
    assert final["final_text"].startswith("[")
    assert "дай краткий ответ" in final["final_text"]
    assert final["persona_key"] == "security_analyst"


@pytest.mark.asyncio
async def test_chat_guarded_pipeline_blocks_on_input_guard(toolgate_sync_client) -> None:
    response = toolgate_sync_client.post(
        "/v1/pipelines/chat_guarded_v1/execute",
        json=_pipeline_request("запрещено делать это"),
        headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"] == "policy_blocked"


@pytest.mark.asyncio
async def test_chat_guarded_pipeline_blocks_on_output_guard(toolgate_sync_client) -> None:
    response = toolgate_sync_client.post(
        "/v1/pipelines/chat_guarded_v1/execute",
        json=_pipeline_request("secret данные"),
        headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"] == "output_policy_blocked"
