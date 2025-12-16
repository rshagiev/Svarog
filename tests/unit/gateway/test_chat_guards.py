from __future__ import annotations

import os
import uuid

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api

INTERNAL_HEADERS = {"X-Service-Token": (os.getenv("TOOL_INTERNAL_TOKEN") or gateway_api.TOOLGATE_TOKEN)}


class _StubPolicy:
    def __init__(self, key: str) -> None:
        self.policy_key = key
        self.version = 1
        self.version_id = uuid.uuid4()
        self.source = "test"
        self.body: dict[str, object] = {"blocked_keywords": []}
from services.gateway import models as gateway_models


@pytest.mark.asyncio
async def test_chat_input_guard_blocks_keyword(gateway_client, user_factory):
    user = user_factory(username="guarded", password="secret")
    payload = {
        "actor_id": user["actor_id"],
        "chat_session_id": user["actor_id"],
        "message_text": "это запрещено политиками",
    }
    response = await gateway_client.post("/internal/tools/chat-guard/input", json=payload, headers=INTERNAL_HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"] == "policy_blocked"
    assert body["reason"].startswith("keyword:")
    assert body["policy_key"] == "chat_input_default"
    assert body["policy_source"] in {"file", "db"}


@pytest.mark.asyncio
async def test_internal_tools_require_service_token(gateway_client, user_factory):
    user = user_factory(username="guarded-missing-token", password="secret")
    payload = {
        "actor_id": user["actor_id"],
        "chat_session_id": user["actor_id"],
        "message_text": "подведи итог диалога",
    }
    response = await gateway_client.post("/internal/tools/chat-guard/input", json=payload)
    assert response.status_code == 403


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
    response = await gateway_client.post("/internal/tools/chat-guard/input", json=payload, headers=INTERNAL_HEADERS)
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
    response = await gateway_client.post("/internal/tools/chat-guard/output", json=payload, headers=INTERNAL_HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error"] == "output_policy_blocked"
    assert body["reason"].startswith("keyword:")
    assert body["policy_key"] == "chat_output_default"


@pytest.mark.asyncio
async def test_chat_input_guard_uses_persona_override(monkeypatch, gateway_client, user_factory):
    session = gateway_api.SessionLocal()
    try:
        session.execute(
            sa.update(gateway_models.chat_personas)
            .where(gateway_models.chat_personas.c.key == "accounting_assistant")
            .values(input_policy_key="chat_input_override")
        )
        session.commit()
    finally:
        session.close()
    gateway_api.persona_store.invalidate()

    captured: list[str] = []

    def fake_load_policy(policy_key, *, session_factory):
        captured.append(policy_key)
        return _StubPolicy(policy_key)

    monkeypatch.setattr(gateway_api.policy_loader, "load_policy", fake_load_policy)
    user = user_factory(username="persona-guard", password="secret")
    payload = {
        "actor_id": user["actor_id"],
        "chat_session_id": user["actor_id"],
        "message_text": "Просто справка",
        "persona_key": "accounting_assistant",
    }
    response = await gateway_client.post("/internal/tools/chat-guard/input", json=payload, headers=INTERNAL_HEADERS)
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert captured == ["chat_input_override"]
