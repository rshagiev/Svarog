from __future__ import annotations

import pytest

from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_chat_profile_includes_personas(gateway_client, user_factory):
    user = user_factory(username="profile-user", password="secret")
    login = await gateway_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    assert login.status_code == 200
    token = login.json()["access_token"]

    response = await gateway_client.get("/chat/profile", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    payload = response.json()
    personas = payload.get("personas") or []
    assert personas, "profile should include personas from chat_personas"
    first = personas[0]
    assert "system_prompt_preview" in first
    assert "input_policy_key" in first


@pytest.mark.asyncio
async def test_chat_profile_filters_personas_by_access(gateway_client, user_factory, persona_access_factory):
    user = user_factory(username="profile-filtered", password="secret")
    persona_access_factory(actor_id=user["actor_id"], persona_key="generic")
    persona_access_factory(actor_id=user["actor_id"], persona_key="accounting_assistant")
    token_response = await gateway_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    token = token_response.json()["access_token"]

    response = await gateway_client.get("/chat/profile", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    payload = response.json()
    persona_keys = {persona["key"] for persona in payload.get("personas", [])}
    assert persona_keys == {"generic", "accounting_assistant"}
    assert payload["default_persona"] in persona_keys


@pytest.mark.asyncio
async def test_chat_profile_retains_all_personas_without_bindings(gateway_client, user_factory, persona_access_factory):
    user = user_factory(username="profile-unrestricted", password="secret")
    token_response = await gateway_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    token = token_response.json()["access_token"]

    response = await gateway_client.get("/chat/profile", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    payload = response.json()
    personas = payload.get("personas") or []
    # ensure the seeded personas are visible when нет привязок
    assert any(entry["key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY for entry in personas)
