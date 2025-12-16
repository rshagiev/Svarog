from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy import exc as sa_exc
from fastapi import HTTPException
from pydantic import ValidationError

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models
from services.gateway.personas import PersonaRecord


def _admin_headers() -> dict[str, str]:
    return {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


@pytest.mark.asyncio
async def test_chat_policy_test_allows_clean_prompt(gateway_client):
    response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={"persona_key": "generic", "text": "расскажи про бюджет"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["blocked"] is False
    assert payload["policy_key"]
    assert payload["reasons"] == []
    assert payload["persona_key"] == "generic"


@pytest.mark.asyncio
async def test_chat_policy_test_blocks_keyword(gateway_client):
    response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={"persona_key": "generic", "text": "это blocked секрет"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is False
    assert payload["blocked"] is True
    assert payload["reasons"]
    assert payload["reason"].startswith("keyword:")


@pytest.mark.asyncio
async def test_chat_policy_test_validates_persona(gateway_client):
    response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={"persona_key": "missing_persona", "text": "проверка"},
    )

    assert response.status_code == 400
    assert response.json()["reason"] == "invalid_persona_key"


@pytest.mark.asyncio
async def test_chat_policy_test_validates_domain(gateway_client):
    response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={"persona_key": "generic", "text": "проверка", "data_domain_key": "unknown-domain"},
    )

    assert response.status_code == 400
    assert response.json()["reason"] == "invalid_data_domain_key"


@pytest.mark.asyncio
async def test_chat_policy_test_requires_token(gateway_client):
    response = await gateway_client.post(
        "/admin/chat-policy-test",
        json={"persona_key": "generic", "text": "проверка"},
    )

    assert response.status_code == 403
    assert response.json()["reason"] == "invalid_admin_token"


@pytest.mark.asyncio
async def test_chat_policy_test_rejects_unknown_override(gateway_client):
    response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={
            "persona_key": "generic",
            "text": "проверка",
            "policy_key_override": "missing_policy_key_for_test",
        },
    )

    assert response.status_code == 400
    assert response.json()["reason"] == "unknown_policy_override"


@pytest.mark.asyncio
async def test_chat_policy_test_accepts_known_override(gateway_client):
    response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={
            "persona_key": "generic",
            "text": "расскажи про безопасный override",
            "policy_key_override": "chat_input_default",
            "data_domain_key": "generic",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["policy_key_override"] == "chat_input_default"
    assert payload["policy_key"] == "chat_input_default"


@pytest.mark.asyncio
async def test_chat_policy_test_handles_guard_error(monkeypatch: pytest.MonkeyPatch, gateway_client):
    async def _failing_guard(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(gateway_api, "tool_chat_input_guard", _failing_guard)

    response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={"persona_key": "generic", "text": "этот вызов упадёт"},
    )

    assert response.status_code == 500
    assert response.json()["error"] == "internal_error"


def test_policy_override_helper_uses_policy_loader(monkeypatch: pytest.MonkeyPatch, in_memory_db):  # noqa: ARG001
    session = gateway_api.SessionLocal()
    policy_key = "fake_policy_override"
    load_calls: list[str] = []

    class _Snapshot:
        def __init__(self, key: str) -> None:
            self.policy_key = key
            self.version = 1
            self.version_id = "snapshot"
            self.source = "file"
            self.body = {"policy_key": key, "blocked_keywords": ["demo"]}

    def _fake_load(key: str, *, session_factory) -> _Snapshot:
        load_calls.append(key)
        return _Snapshot(key)

    monkeypatch.setattr(gateway_api.policy_loader, "load_policy", _fake_load)
    try:
        assert gateway_api._policy_override_available(session, policy_key) is True
        assert load_calls == [policy_key]
    finally:
        session.close()


def test_record_chat_policy_test_event_persists_audit(in_memory_db):  # noqa: ARG001
    context = gateway_api.ChatPolicyTestContext(
        persona_key="generic",
        data_domain_key="generic",
        actor_id="ops",
        trace_id=str(uuid.uuid4()),
    )
    result = {
        "policy_key": "chat_input_default",
        "policy_version": 1,
        "policy_source": "db",
        "reasons": ["keyword:test"],
        "blocked": True,
        "raw_flags": {"reason": "keyword:test"},
        "trace_id": context.trace_id,
        "text_preview": "demo",
        "policy_key_override": None,
    }
    gateway_api._record_chat_policy_test_event(context, result)

    session = gateway_api.SessionLocal()
    try:
        row = (
            session.execute(
                sa.select(gateway_models.audit_log.c.data, gateway_models.audit_log.c.action)
                .where(gateway_models.audit_log.c.action == "chat_policy_test_run")
                .order_by(gateway_models.audit_log.c.created_at.desc())
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert row is not None
    assert row["action"] == "chat_policy_test_run"
    assert row["data"]["persona_key"] == "generic"
    assert row["data"]["policy_key"] == "chat_input_default"


def test_chat_policy_request_normalizes_fields():
    request = gateway_api.ChatPolicyTestRequest(
        persona_key="  GENERIC ",
        text="  расскажи  ",
        data_domain_key="  accounting ",
        policy_key_override="  CHAT_INPUT_DEFAULT ",
    )

    assert request.persona_key == "generic"
    assert request.text == "расскажи"
    assert request.data_domain_key == "accounting"
    assert request.policy_key_override == "CHAT_INPUT_DEFAULT"


def test_chat_policy_request_requires_persona():
    with pytest.raises(ValidationError):
        gateway_api.ChatPolicyTestRequest(persona_key="   ", text="тест")


def test_chat_policy_request_rejects_empty_text():
    with pytest.raises(ValidationError):
        gateway_api.ChatPolicyTestRequest(persona_key="generic", text="   ")


def test_chat_policy_request_enforces_length():
    oversized = "x" * (gateway_api.CHAT_POLICY_TEST_MAX_TEXT_CHARS + 5)
    with pytest.raises(ValidationError):
        gateway_api.ChatPolicyTestRequest(persona_key="generic", text=oversized)


def test_ingest_request_rejects_unknown_actor_type():
    with pytest.raises(ValidationError):
        gateway_api.IngestRequest(
            tenant_id="demo",
            source="web",
            mime="text/plain",
            content_base64="aGVsbG8=",
            actor_type="robot",
        )


def test_normalize_persona_identifier_requires_value():
    with pytest.raises(HTTPException):
        gateway_api._normalize_persona_identifier("   ")


def test_resolve_persona_falls_back(monkeypatch: pytest.MonkeyPatch):
    stub = PersonaRecord(
        key="generic",
        label="Generic",
        description=None,
        system_prompt="demo",
        input_policy_key=None,
        output_policy_key=None,
        file_policy_key=None,
    )
    monkeypatch.setattr(gateway_api.persona_store, "get", lambda key, session=None: None)
    monkeypatch.setattr(gateway_api.persona_store, "default", lambda session=None: stub)

    persona_key, persona = gateway_api._resolve_persona("missing")

    assert persona_key == "generic"
    assert persona is stub


def test_get_allowed_persona_keys_handles_errors(monkeypatch: pytest.MonkeyPatch):
    class _BrokenSession:
        def execute(self, *_args, **_kwargs):
            raise sa_exc.SQLAlchemyError("boom")

    broken = _BrokenSession()
    assert gateway_api._get_allowed_persona_keys_for_actor(broken, uuid.uuid4()) is None


def test_first_allowed_persona_key_handles_empty():
    assert gateway_api._first_allowed_persona_key(None) is None


def test_first_allowed_persona_key_returns_none_when_absent(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gateway_api.persona_store, "list_personas", lambda session=None: [])
    assert gateway_api._first_allowed_persona_key({"generic"}) is None


def test_validate_persona_key_falls_back(monkeypatch: pytest.MonkeyPatch):
    stub = PersonaRecord(
        key="generic",
        label="Generic",
        description=None,
        system_prompt="demo",
        input_policy_key=None,
        output_policy_key=None,
        file_policy_key=None,
    )
    monkeypatch.setattr(gateway_api.persona_store, "get", lambda value, session=None: None)
    monkeypatch.setattr(gateway_api, "_resolve_persona", lambda key, session=None: (stub.key, stub))

    assert gateway_api._validate_persona_key(None) == "generic"
