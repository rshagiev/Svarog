from __future__ import annotations

import uuid

import pytest

from services.gateway import api as gateway_api

SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_file_domain_access_flow(
    gateway_client,
    svarok_client,
    user_factory,
    worker_runner,
    tmp_path,
    monkeypatch,
    grant_domain_access,
):
    accountant = user_factory(username="accountant-user", password="secret")
    grant_domain_access(actor_id=uuid.UUID(accountant["actor_id"]), domain_key="accounting")
    admin = user_factory(username="ops-admin-user", password="secret")

    uploads_dir = tmp_path / "chat-domain"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)

    accountant_token = await _login(gateway_client, accountant["username"], accountant["password"])
    admin_token = await _login(gateway_client, admin["username"], admin["password"])

    resp_accountant = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {accountant_token}"},
        data={"data_domain_key": "accounting"},
        files={"file": ("ledger.txt", b"assets", "text/plain")},
    )
    assert resp_accountant.status_code == 200
    accountant_file_id = resp_accountant.json()["file_id"]

    await worker_runner()

    async def _stub_toolgate(body):
        class _Resp:
            status_code = 200

            def __init__(self, payload):
                self._payload = payload

            def json(self):
                return self._payload

        return _Resp({"ok": True, "data": {"ok": True, "reply": "done", "blocked": False}, "trace_id": body["trace_id"]})

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", _stub_toolgate)

    send_ok = await gateway_client.post(
        "/chat/send",
        json={"message": "подведи итоги", "attachment_ids": [accountant_file_id]},
        headers={"Authorization": f"Bearer {accountant_token}"},
    )
    assert send_ok.status_code == 200
    assert send_ok.json()["ok"] is True

    resp_admin_upload = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {admin_token}"},
        data={"data_domain_key": "accounting"},
        files={"file": ("ledger_copy.txt", b"copy", "text/plain")},
    )
    assert resp_admin_upload.status_code == 200
    admin_file_id = resp_admin_upload.json()["file_id"]

    await worker_runner()

    denial = await gateway_client.post(
        "/chat/send",
        json={"message": "покажи отчёт", "attachment_ids": [admin_file_id]},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert denial.status_code == 200
    denial_body = denial.json()
    assert denial_body["ok"] is False
    assert denial_body["reason"] == "data_access_denied"
    trace_id = denial_body["trace_id"]

    replay = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay.status_code == 200
    actions = [event["action"] for event in replay.json()["events"]]
    assert "data_domain_access_denied" in actions
