from __future__ import annotations

import uuid

import pytest
from services.gateway import api as gateway_api

SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


class _ToolgateProxyResponse:
    def __init__(self, response) -> None:
        self.status_code = response.status_code
        self.text = response.text
        self._payload = response.json()

    def json(self) -> dict:
        return self._payload


@pytest.mark.asyncio
async def test_chat_file_analysis_flow(
    gateway_client,
    user_factory,
    worker_runner,
    toolgate_sync_client,
    svarok_client,
    tmp_path,
    monkeypatch,
):
    user = user_factory(username="analysis-e2e", password="secret")
    uploads_dir = tmp_path / "chat_analysis"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)

    token = await _login(gateway_client, user["username"], user["password"])
    file_bytes = b"Security report and numbers"

    upload_response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("security.txt", file_bytes, "text/plain")},
    )
    assert upload_response.status_code == 200
    file_uuid = uuid.UUID(upload_response.json()["file_id"])

    await worker_runner()

    async def _call_real_toolgate(body):
        response = toolgate_sync_client.post(
            "/v1/jobs/execute",
            json=body,
            headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
        )
        return _ToolgateProxyResponse(response)

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", _call_real_toolgate)

    chat_response = await gateway_client.post(
        "/chat/send",
        json={"message": "подведи итог", "attachment_ids": [str(file_uuid)]},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert chat_response.status_code == 200
    chat_body = chat_response.json()
    assert chat_body["ok"] is True
    assert "security.txt" in chat_body["message"]
    trace_id = chat_body["trace_id"]

    replay = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay.status_code == 200
    actions = [entry["action"] for entry in replay.json()["events"]]
    assert "pipeline_started" in actions
    pipeline_event = next(event for event in replay.json()["events"] if event["action"] == "pipeline_started")
    assert pipeline_event["data"]["pipeline_name"] == "file_analysis_guarded_v1"
