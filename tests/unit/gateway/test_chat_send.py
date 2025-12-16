from __future__ import annotations

import hashlib
import hmac
import json
import uuid

import pytest
import sqlalchemy as sa
from datetime import datetime, timezone
from typing import Any

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models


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


def _user_session_ids(user_id: str) -> list[uuid.UUID]:
    session = gateway_api.SessionLocal()
    try:
        rows = (
            session.execute(
                sa.select(gateway_models.chat_sessions.c.id).where(
                    gateway_models.chat_sessions.c.user_id == uuid.UUID(user_id)
                )
            )
            .scalars()
            .all()
        )
    finally:
        session.close()
    result: list[uuid.UUID] = []
    for row in rows:
        if isinstance(row, uuid.UUID):
            result.append(row)
        else:
            result.append(uuid.UUID(str(row)))
    return result


@pytest.mark.asyncio
async def test_chat_send_without_attachments_calls_chat_pipeline(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="chatter", password="secret")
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
                    "final_text": "Привет, это ответ",
                    "reason": None,
                },
                "trace_id": body["trace_id"],
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "Привет", "attachment_ids": []},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["blocked"] is False
    assert body["message"] == "Привет, это ответ"
    assert calls["body"]["job_type"] == gateway_api.CHAT_JOB_TYPE
    assert calls["body"]["actor_id"] == gateway_api.CHAT_PIPELINE_ACTOR_ID
    assert calls["body"]["payload"]["message_text"] == "Привет"
    assert calls["body"]["payload"]["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY
    assert calls["body"]["payload"]["user_metadata"]["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY
    session_ids = _user_session_ids(user["user_id"])
    assert session_ids, "expected default session to be created"
    assert calls["body"]["payload"]["chat_session_id"] == str(session_ids[0])
    assert body["chat_session_id"] == str(session_ids[0])
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY


@pytest.mark.asyncio
async def test_chat_send_denies_unallowed_session_persona(
    gateway_client,
    user_factory,
    persona_access_factory,
    monkeypatch,
):
    user = user_factory(username="persona-blocked", password="secret")
    persona_access_factory(actor_id=user["actor_id"], persona_key="generic")
    token = await _login(gateway_client, user["username"], user["password"])
    session_response = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Blocked"},
    )
    session_id = session_response.json()["session"]["id"]

    session = gateway_api.SessionLocal()
    try:
        session.execute(
            sa.update(gateway_models.chat_sessions)
            .where(gateway_models.chat_sessions.c.id == uuid.UUID(session_id))
            .values(persona_key="security_analyst")
        )
        session.commit()
    finally:
        session.close()

    called = {"value": False}

    async def forbidden_call(body):
        called["value"] = True
        return StubResponse()

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", forbidden_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "hello", "session_id": session_id},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 403
    payload = response.json()
    assert payload["error"] == gateway_api.PERSONA_ACCESS_DENIED_REASON
    assert payload["persona_key"] == "security_analyst"
    assert called["value"] is False


@pytest.mark.asyncio
async def test_chat_send_uses_session_persona(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="persona-chat", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    session_response = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Persona", "persona_key": "accounting_assistant"},
    )
    session_id = session_response.json()["session"]["id"]

    captured: dict[str, Any] = {}

    async def fake_toolgate_call(body):
        captured["body"] = body
        return StubResponse(
            payload={
                "ok": True,
                "route_kind": "pipeline",
                "data": {
                    "ok": True,
                    "blocked": False,
                    "final_text": "готово",
                },
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "какая роль?", "session_id": session_id},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["persona_key"] == "accounting_assistant"
    assert captured["body"]["payload"]["persona_key"] == "accounting_assistant"
    assert captured["body"]["payload"]["chat_session_id"] == session_id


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
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY


@pytest.mark.asyncio
async def test_chat_send_without_attachments_propagates_guard_error(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="guard-block", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    calls: dict[str, Any] = {}

    async def fake_toolgate_call(body):
        calls["body"] = body
        return StubResponse(
            payload={
                "ok": False,
                "route_kind": "pipeline",
                "pipeline_name": "chat_guarded_v1",
                "data": None,
                "trace_id": body["trace_id"],
                "pipeline_result": {
                    "ok": False,
                    "error": "policy_blocked",
                    "final_output": None,
                    "steps": [
                        {
                            "status": "failed",
                            "output": {
                                "ok": False,
                                "blocked": True,
                                "error": "policy_blocked",
                                "reason": "keyword:blocked",
                                "message": "Сообщение заблокировано политикой",
                            },
                        }
                    ],
                },
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "blocked content"},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["blocked"] is True
    assert body["reason"] == "policy_blocked"
    assert "политикой" in body["message"]
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY
    assert calls["body"]["payload"]["message_text"] == "blocked content"


@pytest.mark.asyncio
async def test_chat_send_blocks_when_file_blocked(gateway_client, user_factory, chat_file_factory):
    user = user_factory(username="blocked_file", password="secret")
    file_id = chat_file_factory(owner_actor_id=uuid.UUID(user["actor_id"]), vet_status="blocked", vet_reason="policy")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "что внутри?", "attachment_ids": [str(file_id)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["blocked"] is True
    assert body["reason"] == "file_blocked"
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY


@pytest.mark.asyncio
async def test_chat_send_waits_for_pending_vet(gateway_client, user_factory, chat_file_factory):
    user = user_factory(username="pending_file", password="secret")
    file_id = chat_file_factory(owner_actor_id=uuid.UUID(user["actor_id"]), vet_status="uploaded")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "готово?", "attachment_ids": [str(file_id)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["blocked"] is True
    assert body["reason"] == "vet_pending"
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY


@pytest.mark.asyncio
async def test_chat_send_with_vetted_files_calls_analysis(gateway_client, user_factory, chat_file_factory, monkeypatch):
    user = user_factory(username="filechat", password="secret")
    file_id = chat_file_factory(owner_actor_id=uuid.UUID(user["actor_id"]), vet_status="vetted_ok")
    token = await _login(gateway_client, user["username"], user["password"])

    captured: dict[str, Any] = {}

    async def fake_toolgate_call(body):
        captured["body"] = body
        return StubResponse(
            payload={
                "ok": True,
                "route_kind": "pipeline",
                "pipeline_name": "file_analysis_guarded_v1",
                "data": {
                    "ok": True,
                    "blocked": False,
                    "reply": "analysis result",
                    "reason": None,
                },
                "trace_id": body["trace_id"],
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "проанализируй", "attachment_ids": [str(file_id)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert captured["body"]["job_type"] == gateway_api.CHAT_FILE_ANALYSIS_JOB_TYPE
    assert captured["body"]["actor_id"] == gateway_api.CHAT_PIPELINE_ACTOR_ID
    assert captured["body"]["payload"]["file_ids"] == [str(file_id)]
    assert captured["body"]["payload"]["message_text"] == "проанализируй"
    assert captured["body"]["payload"]["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY
    session_ids = _user_session_ids(user["user_id"])
    assert captured["body"]["payload"]["chat_session_id"] == str(session_ids[0])
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY


@pytest.mark.asyncio
async def test_chat_send_allows_file_without_text(gateway_client, user_factory, chat_file_factory, monkeypatch):
    user = user_factory(username="file-only", password="secret")
    file_id = chat_file_factory(owner_actor_id=uuid.UUID(user["actor_id"]), vet_status="vetted_ok")
    token = await _login(gateway_client, user["username"], user["password"])

    captured: dict[str, Any] = {}

    async def fake_toolgate_call(body):
        captured["body"] = body
        return StubResponse(
            payload={
                "ok": True,
                "route_kind": "pipeline",
                "pipeline_name": "file_analysis_guarded_v1",
                "data": {
                    "ok": True,
                    "blocked": False,
                    "reply": "analysis result",
                    "reason": None,
                },
                "trace_id": body["trace_id"],
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "", "attachment_ids": [str(file_id)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert captured["body"]["job_type"] == gateway_api.CHAT_FILE_ANALYSIS_JOB_TYPE
    assert captured["body"]["payload"]["file_ids"] == [str(file_id)]
    assert captured["body"]["payload"]["message_text"] == ""
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY


@pytest.mark.asyncio
async def test_chat_send_honors_explicit_session_id(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="multi-session", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    session = gateway_api.SessionLocal()
    try:
        first = uuid.uuid4()
        second = uuid.uuid4()
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=first,
                user_id=uuid.UUID(user["user_id"]),
                title="First",
            )
        )
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=second,
                user_id=uuid.UUID(user["user_id"]),
                title="Second",
            )
        )
        session.commit()
    finally:
        session.close()

    calls: dict[str, Any] = {}

    async def fake_toolgate_call(body):
        calls["body"] = body
        return StubResponse(
            payload={
                "ok": True,
                "route_kind": "pipeline",
                "data": {"ok": True, "blocked": False, "final_text": "ok", "reason": None},
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "ping", "session_id": str(second)},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert calls["body"]["payload"]["chat_session_id"] == str(second)
    body = response.json()
    assert body["chat_session_id"] == str(second)


@pytest.mark.asyncio
async def test_chat_send_creates_default_session_when_missing(gateway_client, user_factory, monkeypatch):
    user = user_factory(username="new-session", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    async def fake_toolgate_call(body):
        return StubResponse(
            payload={
                "ok": True,
                "route_kind": "pipeline",
                "data": {"ok": True, "blocked": False, "final_text": "ok", "reason": None},
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "hello"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    session_ids = _user_session_ids(user["user_id"])
    assert session_ids, "default session was not created"


@pytest.mark.asyncio
async def test_chat_send_denies_missing_domain_access(
    gateway_client,
    user_factory,
    chat_file_factory,
):
    user = user_factory(username="no-domain", password="secret")
    file_id = chat_file_factory(
        owner_actor_id=uuid.UUID(user["actor_id"]),
        vet_status="vetted_ok",
        data_domain_key="accounting",
    )
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "дай баланс", "attachment_ids": [str(file_id)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY
    body = response.json()
    assert body["ok"] is False
    assert body["reason"] == "data_access_denied"
    assert body["trace_id"]
    assert body["domains"] == ["accounting"]

    session = gateway_api.SessionLocal()
    try:
        audit_row = (
            session.execute(
                sa.select(gateway_models.audit_log.c.action, gateway_models.audit_log.c.obj_id)
                .where(gateway_models.audit_log.c.action == "data_domain_access_denied")
                .order_by(gateway_models.audit_log.c.id.desc())
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert audit_row is not None
    assert audit_row["obj_id"] == body["trace_id"]


@pytest.mark.asyncio
async def test_chat_send_records_domain_audit_on_success(
    gateway_client,
    user_factory,
    chat_file_factory,
    grant_domain_access,
    monkeypatch,
):
    user = user_factory(username="domain-ok", password="secret")
    grant_domain_access(actor_id=uuid.UUID(user["actor_id"]), domain_key="accounting")
    file_id = chat_file_factory(
        owner_actor_id=uuid.UUID(user["actor_id"]),
        vet_status="vetted_ok",
        data_domain_key="accounting",
    )
    token = await _login(gateway_client, user["username"], user["password"])

    captured: dict[str, Any] = {}

    async def fake_toolgate_call(body):
        captured["body"] = body
        return StubResponse(
            payload={
                "ok": True,
                "route_kind": "pipeline",
                "pipeline_name": "file_analysis_guarded_v1",
                "data": {
                    "ok": True,
                    "blocked": False,
                    "reply": "финальный ответ",
                    "reason": None,
                },
                "trace_id": body["trace_id"],
            }
        )

    monkeypatch.setattr(gateway_api, "_toolgate_jobs_execute", fake_toolgate_call)

    response = await gateway_client.post(
        "/chat/send",
        json={"message": "анализируй отчет", "attachment_ids": [str(file_id)]},
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert captured["body"]["payload"]["file_domains"] == ["accounting"]
    assert captured["body"]["payload"]["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY

    session = gateway_api.SessionLocal()
    try:
        audit_row = (
            session.execute(
                sa.select(gateway_models.audit_log.c.action, gateway_models.audit_log.c.obj_id)
                .where(gateway_models.audit_log.c.action == "data_domain_access_granted")
                .order_by(gateway_models.audit_log.c.id.desc())
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert audit_row is not None
    assert audit_row["obj_id"] == captured["body"]["trace_id"]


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
    assert body["error"] == "upstream_error"
    assert body["message"] == "Chat backend unavailable"
    assert body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY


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
