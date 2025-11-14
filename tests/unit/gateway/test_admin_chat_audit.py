from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


def _insert_audit_entry(
    *,
    action: str,
    actor_id: str,
    data: dict[str, object],
    tenant_id: str | None = None,
    obj_type: str = "chat_message",
    obj_id: str | None = None,
    created_at: datetime | None = None,
) -> None:
    session = gateway_api.SessionLocal()
    try:
        session.execute(
            sa.insert(gateway_models.audit_log).values(
                tenant_id=tenant_id or gateway_api.CHAT_TENANT_ID,
                actor=actor_id,
                action=action,
                obj_type=obj_type,
                obj_id=obj_id or str(uuid.uuid4()),
                data=data,
                created_at=created_at or datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()


@pytest.mark.asyncio
async def test_admin_chat_audit_lists_recent_entries(gateway_client, user_factory):
    user = user_factory(username="chat-auditor", password="secret")
    actor_id = user["actor_id"]
    session_id = uuid.uuid4()
    trace_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    _insert_audit_entry(
        action="chat_message_started",
        actor_id=actor_id,
        data={
            "chat_session_id": str(session_id),
            "persona_key": "generic",
            "message_text": "не показывать",
            "domains": ["generic"],
        },
        obj_id=trace_id,
        created_at=now - timedelta(seconds=3),
    )
    _insert_audit_entry(
        action="chat_message_finished",
        actor_id=actor_id,
        data={
            "chat_session_id": str(session_id),
            "persona_key": "generic",
            "banner": "guard_blocked",
            "reason": "keyword:blocked",
            "domains": ["generic"],
            "policy_key": "chat_input_generic",
        },
        obj_id=trace_id,
        created_at=now - timedelta(seconds=2),
    )
    _insert_audit_entry(
        action="data_domain_access_denied",
        actor_id=actor_id,
        data={"domains": ["finance"], "file_ids": ["a1"]},
        tenant_id=gateway_api.CHAT_FILE_TENANT_ID,
        obj_type="chat_file",
        created_at=now - timedelta(seconds=1),
    )

    response = await gateway_client.get("/admin/chat-audit", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    items = body["items"]
    assert len(items) == 3
    assert items[0]["event_type"] == "data_domain_access_denied"
    assert items[0]["data_domains"] == ["finance"]
    assert items[1]["event_type"] == "guard_blocked"
    assert "message_text" not in (items[1]["details"] or {})
    assert items[1]["details"]["reason"] == "keyword:blocked"
    assert items[1]["policy_key"] == "chat_input_generic"
    assert items[1]["actor_label"] == user["username"]
    assert items[2]["event_type"] == "chat_message_started"
    assert items[2]["chat_session_id"] == str(session_id)


@pytest.mark.asyncio
async def test_admin_chat_audit_filters_by_actor_and_session(gateway_client, user_factory):
    first = user_factory(username="actor-one", password="secret")
    second = user_factory(username="actor-two", password="secret")
    session_id = uuid.uuid4()
    _insert_audit_entry(
        action="chat_message_finished",
        actor_id=first["actor_id"],
        data={"chat_session_id": str(session_id), "persona_key": "generic"},
    )
    _insert_audit_entry(
        action="chat_message_finished",
        actor_id=second["actor_id"],
        data={"chat_session_id": str(uuid.uuid4()), "persona_key": "generic"},
    )

    response = await gateway_client.get(
        "/admin/chat-audit",
        headers=ADMIN_HEADERS,
        params={"actor_id": first["actor_id"], "chat_session_id": str(session_id)},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert len(payload["items"]) == 1
    assert payload["items"][0]["actor_id"] == first["actor_id"]
    assert payload["items"][0]["chat_session_id"] == str(session_id)


@pytest.mark.asyncio
async def test_admin_chat_audit_filters_by_persona_and_event_type(gateway_client, user_factory):
    user = user_factory(username="persona-test", password="secret")
    actor_id_str = user["actor_id"]
    _insert_audit_entry(
        action="chat_message_finished",
        actor_id=actor_id_str,
        data={"persona_key": "accounting", "banner": "guard_blocked"},
    )
    _insert_audit_entry(
        action="chat_message_finished",
        actor_id=actor_id_str,
        data={"persona_key": "generic", "banner": "guard_blocked"},
    )

    response = await gateway_client.get(
        "/admin/chat-audit",
        headers=ADMIN_HEADERS,
        params={"persona_key": "accounting", "event_type": "guard_blocked"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert len(data["items"]) == 1
    assert data["items"][0]["persona_key"] == "accounting"
    assert data["items"][0]["event_type"] == "guard_blocked"


@pytest.mark.asyncio
async def test_admin_chat_audit_rejects_invalid_identifiers(gateway_client):
    response = await gateway_client.get(
        "/admin/chat-audit",
        headers=ADMIN_HEADERS,
        params={"actor_id": "not-a-uuid"},
    )
    assert response.status_code == 400
    assert response.json()["reason"] == "invalid_actor_id"

    response = await gateway_client.get(
        "/admin/chat-audit",
        headers=ADMIN_HEADERS,
        params={"chat_session_id": "bad-value"},
    )
    assert response.status_code == 400
    assert response.json()["reason"] == "invalid_chat_session_id"
