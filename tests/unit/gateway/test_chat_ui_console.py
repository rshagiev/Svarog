from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_chat_page_shows_login_shell(gateway_client):
    response = await gateway_client.get("/chat")

    assert response.status_code == 200
    assert 'class="chat-page"' in response.text
    assert 'id="chat-login-form"' in response.text
    assert 'id="chat-empty-state"' in response.text
    assert 'id="chat-thread"' in response.text
    assert 'class="chat-sidebar"' in response.text


async def _login(client, username: str, password: str) -> str:
    resp = await client.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    return resp.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_page_contains_console_placeholders(gateway_client, user_factory):
    user = user_factory(username="console-user", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.get("/chat", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    html = response.text
    assert 'id="chat-app"' in html
    assert 'id="chat-messages"' in html
    assert 'id="chat-thread"' in html
    assert 'id="chat-sessions-panel"' in html
    assert 'id="chat-new-session-btn"' in html
    assert 'id="chat-persona-select"' in html
    assert 'id="chat-attach-btn"' in html
    assert 'id="chat-banners"' in html
