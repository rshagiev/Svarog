from __future__ import annotations

import pytest

from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_chat_input_guard_blocks_keyword(gateway_client, user_factory):
    user = user_factory(username="guarded", password="secret")
    payload = {
        "actor_id": user["actor_id"],
        "chat_session_id": user["actor_id"],
        "message_text": "это запрещено политиками",
    }
    response = await gateway_client.post("/internal/tools/chat-guard/input", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"] == "policy_blocked"
    assert body["reason"].startswith("keyword:")
    assert body["policy_key"] == "chat_input_default"
    assert body["policy_source"] in {"file", "db"}


@pytest.mark.asyncio
async def test_chat_input_guard_passes_clean_prompt(gateway_client, user_factory):
    user = user_factory(username="guarded-ok", password="secret")
    payload = {
        "actor_id": user["actor_id"],
        "chat_session_id": user["actor_id"],
        "message_text": "подведи итог диалога",
        "chat_context": ["контекст"],
        "user_metadata": {"source": "test"},
    }
    response = await gateway_client.post("/internal/tools/chat-guard/input", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["message_text"].startswith("подведи итог")
    assert body["chat_context"] == ["контекст"]
    assert body["policy_key"] == "chat_input_default"


@pytest.mark.asyncio
async def test_chat_output_guard_blocks_secret(gateway_client):
    payload = {
        "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
        "chat_session_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
        "response_text": "secret data here",
    }
    response = await gateway_client.post("/internal/tools/chat-guard/output", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"] == "output_policy_blocked"
    assert body["reason"].startswith("keyword:")
    assert body["policy_key"] == "chat_output_default"
