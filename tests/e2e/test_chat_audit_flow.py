from __future__ import annotations

import pytest

from services.gateway import api as gateway_api


class _ToolgateProxyResponse:
    def __init__(self, response) -> None:
        self.status_code = response.status_code
        self.text = response.text
        self._payload = response.json()

    def json(self) -> dict:
        return self._payload


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_audit_endpoint_returns_chat_events(
    gateway_client,
    user_factory,
    toolgate_sync_client,
    monkeypatch: pytest.MonkeyPatch,
):
    async def _call_real_toolgate(body):
        response = toolgate_sync_client.post(
            "/v1/jobs/execute",
            json=body,
            headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
        )
        return _ToolgateProxyResponse(response)

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", _call_real_toolgate)

    chatter = user_factory(username="chat-audit-user", password="secret")
    access_token = await _login(gateway_client, chatter["username"], chatter["password"])

    session_resp = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"title": "Audit demo"},
    )
    assert session_resp.status_code == 201
    session_id = session_resp.json()["session"]["id"]

    send_resp = await gateway_client.post(
        "/chat/send",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"message": "расскажи об аудите", "session_id": session_id},
    )
    assert send_resp.status_code == 200
    send_payload = send_resp.json()
    assert send_payload["ok"] is True
    assert send_payload["persona_key"]

    admin_headers = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}
    audit_resp = await gateway_client.get(
        f"/admin/chat-audit?actor_id={chatter['actor_id']}&limit=10",
        headers=admin_headers,
    )
    assert audit_resp.status_code == 200
    audit_payload = audit_resp.json()
    assert audit_payload["ok"] is True
    items = audit_payload["items"]
    assert items, "chat audit endpoint returned no events"
    assert any(
        entry["chat_session_id"] == session_id and entry["event_type"] == "chat_message_started" for entry in items
    )
    assert any(
        entry["chat_session_id"] == session_id and entry["event_type"] in {"chat_message_finished", "guard_blocked"}
        for entry in items
    )
