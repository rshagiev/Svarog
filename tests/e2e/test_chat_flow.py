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
async def test_chat_flow_calls_toolgate_with_actor(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="chatflow", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    captured: dict[str, dict] = {}

    async def fake_toolgate_call(body):
        captured["body"] = body
        return StubResponse(
            {
                "ok": True,
                "route_kind": "pipeline",
                "data": {
                    "ok": True,
                    "blocked": False,
                    "final_text": "pong",
                    "reason": None,
                },
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "ping", "attachment_ids": []},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert captured["body"]["job_type"] == gateway_api.CHAT_JOB_TYPE
    assert captured["body"]["actor_id"] == gateway_api.CHAT_PIPELINE_ACTOR_ID
    assert captured["body"]["payload"]["message_text"] == "ping"
    assert captured["body"]["payload"]["chat_session_id"] == user["actor_id"]
