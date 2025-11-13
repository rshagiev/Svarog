from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import hashlib
import hmac
import json
import uuid

import pytest

from services.gateway import api as gateway_api


class StubResponse:
    def __init__(self, status_code: int = 200, payload: dict | None = None) -> None:
        self.status_code = status_code
        self._payload = payload or {}
        self.text = json.dumps(self._payload)

    def json(self) -> dict:
        return self._payload


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_send_happy_path(gateway_client, user_factory, chat_file_factory, monkeypatch):
    user = user_factory(username="chatter", password="secret")
    attachment_id = chat_file_factory(owner_actor_id=uuid.UUID(user["actor_id"]))
    token = await _login(gateway_client, user["username"], user["password"])

    calls = {}

    async def fake_toolgate_call(body):
        calls["body"] = body
        return StubResponse(
            payload={
                "ok": True,
                "route_kind": "pipeline",
                "data": {
                    "ok": True,
                    "blocked": False,
                    "reply": "Привет, это ответ",
                    "reason": None,
                },
                "trace_id": body["trace_id"],
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "Привет", "attachment_ids": [str(attachment_id)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["blocked"] is False
    assert body["message"] == "Привет, это ответ"
    assert calls["body"]["job_type"] == gateway_api.CHAT_JOB_TYPE
    assert calls["body"]["actor_id"] == user["actor_id"]
    assert calls["body"]["payload"]["attachment_ids"] == [str(attachment_id)]


@pytest.mark.asyncio
async def test_chat_send_access_denied_response(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="blocked", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    async def fake_toolgate_call(body):
        return StubResponse(
            payload={
                "ok": False,
                "route_kind": "pipeline",
                "data": {
                    "ok": False,
                    "blocked": True,
                    "reply": "У вас нет доступа к данным бухгалтерии",
                    "reason": "access_denied",
                },
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "дай отчет"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["blocked"] is True
    assert body["reason"] == "access_denied"
    assert "бухгалтерии" in body["message"]


@pytest.mark.asyncio
async def test_chat_send_upstream_error(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="upstream", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    async def fake_toolgate_call(body):
        return StubResponse(status_code=500, payload={"error": "boom"})

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "ping"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 502
    body = response.json()
    assert body["ok"] is False
    assert body["reason"] == "upstream_error"


@pytest.mark.asyncio
async def test_chat_send_validation(gateway_client, user_factory):
    user = user_factory(username="validator", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "   "},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_chat_send_attachment_forbidden(gateway_client, user_factory, chat_file_factory):
    owner = user_factory(username="owner", password="secret")
    stranger = user_factory(username="stranger", password="secret-2")
    token = await _login(gateway_client, stranger["username"], stranger["password"])
    attachment_id = chat_file_factory(owner_actor_id=uuid.UUID(owner["actor_id"]))

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "use file", "attachment_ids": [str(attachment_id)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "attachment_forbidden"


@pytest.mark.asyncio
async def test_chat_send_requires_auth_header(gateway_client):
    response = await gateway_client.post("/chat/send", json={"message": "hi"})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_chat_send_invalid_token_rejected(gateway_client):
    response = await gateway_client.post(
        "/chat/send",
        json={"message": "hi"},
        headers={"Authorization": "Bearer invalid"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "invalid_token"


@pytest.mark.asyncio
async def test_chat_send_invalid_user_id_token(gateway_client):
    token = _signed_token(
        {
            "user_id": "not-a-uuid",
            "actor_id": str(uuid.uuid4()),
            "username": "ghost",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int(datetime.now(timezone.utc).timestamp()) + 3600,
        }
    )
    response = await gateway_client.post(
        "/chat/send",
        json={"message": "hi"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "invalid_token"


@pytest.mark.asyncio
async def test_chat_send_user_not_found(gateway_client):
    token = _signed_token(
        {
            "user_id": str(uuid.uuid4()),
            "actor_id": str(uuid.uuid4()),
            "username": "ghost2",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int(datetime.now(timezone.utc).timestamp()) + 3600,
        }
    )
    response = await gateway_client.post(
        "/chat/send",
        json={"message": "hi"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "user_not_found"


def _signed_token(payload: dict[str, object]) -> str:
    body = gateway_api._base64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = gateway_api._base64url_encode(
        hmac.new(gateway_api.AUTH_SECRET, body.encode("utf-8"), hashlib.sha256).digest()
    )
    return f"{body}.{signature}"


def test_toolgate_headers_handles_missing_token(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gateway_api, "TOOLGATE_TOKEN", "secret-token")
    assert gateway_api._toolgate_headers()["X-Service-Token"] == "secret-token"
    monkeypatch.setattr(gateway_api, "TOOLGATE_TOKEN", "")
    assert gateway_api._toolgate_headers() == {}


@pytest.mark.asyncio
async def test_toolgate_jobs_execute_uses_httpx(monkeypatch: pytest.MonkeyPatch):
    captured: dict[str, Any] = {}

    class DummyResponse:
        status_code = 200

    class DummyClient:
        def __init__(self, *args, **kwargs) -> None:
            captured["base_url"] = kwargs.get("base_url")
            captured["timeout"] = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        async def post(self, path, json=None, headers=None):
            captured["path"] = path
            captured["json"] = json
            captured["headers"] = headers
            return DummyResponse()

    monkeypatch.setattr(gateway_api.httpx, "AsyncClient", DummyClient)
    await gateway_api._toolgate_jobs_execute({"job_type": "demo"})
    assert captured["path"] == "/v1/jobs/execute"
    assert "X-Service-Token" in captured["headers"]
