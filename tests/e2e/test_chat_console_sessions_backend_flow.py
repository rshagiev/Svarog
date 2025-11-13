from __future__ import annotations

import json
import pytest

from services.gateway import api as gateway_api


class StubResponse:
    def __init__(self, payload: dict) -> None:
        self.status_code = 200
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> dict:
        return self._payload


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_sessions_backend_flow(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="session-flow", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    async def fake_toolgate_call(body):
        return StubResponse(
            {
                "ok": True,
                "route_kind": "pipeline",
                "data": {
                    "ok": True,
                    "blocked": False,
                    "final_text": f"echo:{body['payload'].get('message_text')}",
                    "reason": None,
                },
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    created_a = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Session A"},
    )
    created_b = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Session B"},
    )
    session_a = created_a.json()["session"]["id"]
    session_b = created_b.json()["session"]["id"]

    send_a = await gateway_client.post(
        "/chat/send",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": "first", "session_id": session_a},
    )
    send_b = await gateway_client.post(
        "/chat/send",
        headers={"Authorization": f"Bearer {token}"},
        json={"message": "second", "session_id": session_b},
    )
    assert send_a.status_code == 200
    assert send_b.status_code == 200

    history_a = await gateway_client.get(
        f"/chat/history?session_id={session_a}",
        headers={"Authorization": f"Bearer {token}"},
    )
    history_b = await gateway_client.get(
        f"/chat/history?session_id={session_b}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert history_a.status_code == 200
    assert history_b.status_code == 200

    messages_a = history_a.json()["messages"]
    messages_b = history_b.json()["messages"]
    assert messages_a and all(msg["chat_session_id"] == session_a for msg in messages_a)
    assert messages_b and all(msg["chat_session_id"] == session_b for msg in messages_b)
