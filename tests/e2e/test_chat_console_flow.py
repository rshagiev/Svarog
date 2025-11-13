from __future__ import annotations

import uuid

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
async def test_chat_console_flow(  # noqa: PLR0913
    gateway_client,
    user_factory,
    grant_domain_access,
    worker_runner,
    svarok_client,
    toolgate_sync_client,
    monkeypatch,
):
    async def _call_real_toolgate(body):
        response = toolgate_sync_client.post(
            "/v1/jobs/execute",
            json=body,
            headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
        )
        return _ToolgateProxyResponse(response)

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", _call_real_toolgate)

    accountant = user_factory(username="accountant-demo", password="secret")
    grant_domain_access(actor_id=accountant["actor_id"], domain_key="accounting")
    accountant_token = await _login(gateway_client, accountant["username"], accountant["password"])

    upload_response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {accountant_token}"},
        data={"data_domain_key": "accounting"},
        files={"file": ("report.txt", b"numbers", "text/plain")},
    )
    assert upload_response.status_code == 200
    first_file_id = upload_response.json()["file_id"]

    await worker_runner()

    send_response = await gateway_client.post(
        "/chat/send",
        json={"message": "Подготовь отчёт", "attachment_ids": [first_file_id]},
        headers={"Authorization": f"Bearer {accountant_token}"},
    )
    assert send_response.status_code == 200
    send_payload = send_response.json()
    assert send_payload["ok"] is True
    assert send_payload["blocked"] is False
    trace_id = send_payload["trace_id"]
    replay_response = await svarok_client.get(f"/replay/{trace_id}")
    assert replay_response.status_code == 200

    admin = user_factory(username="ops-demo", password="secret", actor_type="ops")
    admin_token = await _login(gateway_client, admin["username"], admin["password"])

    admin_upload = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {admin_token}"},
        data={"data_domain_key": "accounting"},
        files={"file": ("restricted.txt", b"secret", "text/plain")},
    )
    assert admin_upload.status_code == 200
    admin_file_id = admin_upload.json()["file_id"]

    await worker_runner()

    denied_response = await gateway_client.post(
        "/chat/send",
        json={"message": "Покажи бухгалтерию", "attachment_ids": [admin_file_id]},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert denied_response.status_code == 200
    denied_payload = denied_response.json()
    assert denied_payload["blocked"] is True
    assert denied_payload["reason"] == gateway_api.DATA_DOMAIN_DENIED_REASON
    denied_trace = denied_payload["trace_id"]
    denied_replay = await svarok_client.get(f"/replay/{denied_trace}")
    assert denied_replay.status_code == 200
