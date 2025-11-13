from __future__ import annotations

import pytest


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_ui_requires_auth(gateway_client):
    response = await gateway_client.get("/chat")

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_chat_ui_renders_with_token(gateway_client, user_factory):
    user = user_factory(username="uiuser", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.get("/chat", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert "<textarea" in response.text
    assert "chat_guarded_v1" in response.text
    assert "Ответ заблокирован политикой" in response.text
