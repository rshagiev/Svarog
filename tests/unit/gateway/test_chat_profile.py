from __future__ import annotations

import pytest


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
