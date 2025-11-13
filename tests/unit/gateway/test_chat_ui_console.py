from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_chat_page_shows_login_shell(gateway_client):
    response = await gateway_client.get("/chat")

    assert response.status_code == 200
    assert 'id="chat-login"' in response.text
    assert 'id="chat-banners"' in response.text
    assert 'id="chat-files-list"' in response.text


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
    assert 'id="chat-actor-domains"' in html
    assert 'class="chat-domain-badges"' in html
    assert 'id="chat-messages"' in html
    assert 'id="chat-upload-form"' in html
    assert "chat-console-shell" in html
    assert "chat-console-sidebar" in html
    assert 'id="chat-sessions"' in html
    assert 'id="chat-new-session-btn"' in html
    assert 'message-banner--guard_passed' in html or 'chat-banner-stack' in html
    assert 'Trace' in html
