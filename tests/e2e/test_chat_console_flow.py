from __future__ import annotations

import pytest

from services.gateway import api as gateway_api

SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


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
async def test_chat_console_flow(  # noqa: PLR0913
    gateway_client,
    user_factory,
    grant_domain_access,
    worker_runner,
    svarok_client,
    toolgate_sync_client,
    monkeypatch,
    persona_access_factory,
):
    async def _call_real_toolgate(body):
        response = toolgate_sync_client.post(
            "/v1/jobs/execute",
            json=body,
            headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
        )
        return _ToolgateProxyResponse(response)

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", _call_real_toolgate)

    login_page = await gateway_client.get("/chat")
    assert login_page.status_code == 200
    assert 'id="chat-login-form"' in login_page.text

    accountant = user_factory(username="accountant-demo", password="secret")
    grant_domain_access(actor_id=accountant["actor_id"], domain_key="accounting")
    persona_access_factory(actor_id=accountant["actor_id"], persona_key="generic")
    persona_access_factory(actor_id=accountant["actor_id"], persona_key="accounting_assistant")
    accountant_token = await _login(gateway_client, accountant["username"], accountant["password"])

    authed_page = await gateway_client.get("/chat", headers={"Authorization": f"Bearer {accountant_token}"})
    assert authed_page.status_code == 200
    assert 'id="chat-thread"' in authed_page.text
    assert 'class="chat-sidebar"' in authed_page.text
    assert 'id="chat-attach-btn"' in authed_page.text
    assert 'id="chat-messages"' in authed_page.text

    accountant_session = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {accountant_token}"},
        json={"title": "Console flow", "persona_key": "accounting_assistant"},
    )
    assert accountant_session.status_code == 201
    accountant_session_id = accountant_session.json()["session"]["id"]

    upload_response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {accountant_token}"},
        data={"data_domain_key": "accounting", "session_id": accountant_session_id},
        files={"file": ("report.txt", b"numbers", "text/plain")},
    )
    assert upload_response.status_code == 200
    first_file_id = upload_response.json()["file_id"]

    await worker_runner()

    send_response = await gateway_client.post(
        "/chat/send",
        json={"message": "Подготовь отчёт", "attachment_ids": [first_file_id], "session_id": accountant_session_id},
        headers={"Authorization": f"Bearer {accountant_token}"},
    )
    assert send_response.status_code == 200
    send_payload = send_response.json()
    assert send_payload["ok"] is True
    assert send_payload["blocked"] is False
    assert send_payload["persona_key"] == "accounting_assistant"
    trace_id = send_payload["trace_id"]
    replay_response = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay_response.status_code == 200
    history_response = await gateway_client.get(
        f"/chat/history?session_id={accountant_session_id}",
        headers={"Authorization": f"Bearer {accountant_token}"},
    )
    assert history_response.status_code == 200
    history_payload = history_response.json()
    history_messages = history_payload["messages"]
    assert history_messages
    assert any(msg["chat_session_id"] == accountant_session_id for msg in history_messages)
    assert history_messages[-1]["persona_key"] == "accounting_assistant"

    persona_update = await gateway_client.patch(
        f"/chat/sessions/{accountant_session_id}",
        headers={"Authorization": f"Bearer {accountant_token}"},
        json={"persona_key": "security_analyst"},
    )
    assert persona_update.status_code == 403
    persona_error = persona_update.json()
    assert persona_error["error"] == gateway_api.PERSONA_ACCESS_DENIED_REASON

    admin = user_factory(username="ops-demo", password="secret", actor_type="ops")
    persona_access_factory(actor_id=admin["actor_id"], persona_key="generic")
    persona_access_factory(actor_id=admin["actor_id"], persona_key="security_analyst")
    admin_token = await _login(gateway_client, admin["username"], admin["password"])

    forbidden_admin_session = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"title": "Ops guard", "persona_key": "accounting_assistant"},
    )
    assert forbidden_admin_session.status_code == 403
    assert forbidden_admin_session.json()["error"] == gateway_api.PERSONA_ACCESS_DENIED_REASON

    admin_session = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"title": "Ops guard", "persona_key": "security_analyst"},
    )
    assert admin_session.status_code == 201
    admin_session_id = admin_session.json()["session"]["id"]

    admin_upload = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {admin_token}"},
        data={"data_domain_key": "accounting", "session_id": admin_session_id},
        files={"file": ("restricted.txt", b"secret", "text/plain")},
    )
    assert admin_upload.status_code == 200
    admin_file_id = admin_upload.json()["file_id"]

    await worker_runner()

    denied_response = await gateway_client.post(
        "/chat/send",
        json={"message": "Покажи бухгалтерию", "attachment_ids": [admin_file_id], "session_id": admin_session_id},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert denied_response.status_code == 200
    denied_payload = denied_response.json()
    assert denied_payload["blocked"] is True
    assert denied_payload["reason"] == gateway_api.DATA_DOMAIN_DENIED_REASON
    denied_trace = denied_payload["trace_id"]
    denied_replay = await svarok_client.get(f"/replay/{denied_trace}", headers=SVAROK_ADMIN_HEADERS)
    assert denied_replay.status_code == 200
    denied_history = await gateway_client.get(
        f"/chat/history?session_id={admin_session_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert denied_history.status_code == 200
    denied_messages = denied_history.json()["messages"]
    assert denied_messages
    assert any(msg["chat_session_id"] == admin_session_id for msg in denied_messages)
