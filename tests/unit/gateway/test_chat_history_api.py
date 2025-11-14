from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_history_returns_serialized_messages(gateway_client, user_factory, chat_file_factory):
    user = user_factory(username="history-user", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    owner_uuid = uuid.UUID(user["actor_id"])
    user_uuid = uuid.UUID(user["user_id"])

    file_id = chat_file_factory(owner_actor_id=owner_uuid, vet_status="vetted_ok", vet_reason=None, data_domain_key="accounting")
    trace_id = uuid.uuid4()

    session = gateway_api.SessionLocal()
    try:
        default_session_id = uuid.uuid4()
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=default_session_id,
                user_id=user_uuid,
                title=gateway_api.DEFAULT_CHAT_SESSION_TITLE,
            )
        )
        now = datetime.now(timezone.utc)
        session.execute(
            sa.insert(gateway_models.chat_messages).values(
                id=uuid.uuid4(),
                owner_actor_id=owner_uuid,
                role="user",
                message_text="Нужен отчёт",
                attachments=[str(file_id)],
                metadata={"domains": ["accounting"], "mode": "file_analysis"},
                trace_id=trace_id,
                chat_session_id=default_session_id,
                created_at=now,
            )
        )
        session.execute(
            sa.insert(gateway_models.chat_messages).values(
                id=uuid.uuid4(),
                owner_actor_id=owner_uuid,
                role="assistant",
                message_text="Ответ готов",
                attachments=[str(file_id)],
                metadata={
                    "blocked": False,
                    "reason": None,
                    "banner": "guard_passed",
                    "policy_key": "chat_output_default",
                    "policy_version": 1,
                    "mode": "file_analysis",
                },
                trace_id=trace_id,
                chat_session_id=default_session_id,
                created_at=now,
            )
        )
        session.commit()
    finally:
        session.close()

    response = await gateway_client.get(
        "/chat/history",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["files"]
    assert len(payload["messages"]) == 2
    assistant = next(message for message in payload["messages"] if message["from"] == "assistant")
    assert assistant.get("banner") == "guard_passed"
    assert assistant["files"][0]["vet_status"] == "vetted_ok"
    assert assistant["trace_id"] == str(trace_id)
    assert assistant["chat_session_id"] == str(default_session_id)


@pytest.mark.asyncio
async def test_chat_history_filters_by_session(gateway_client, user_factory):
    user = user_factory(username="sessioned", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    owner_uuid = uuid.UUID(user["actor_id"])
    user_uuid = uuid.UUID(user["user_id"])
    session_a = uuid.uuid4()
    session_b = uuid.uuid4()
    session = gateway_api.SessionLocal()
    try:
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=session_a,
                user_id=user_uuid,
                title="Session A",
            )
        )
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=session_b,
                user_id=user_uuid,
                title="Session B",
            )
        )
        session.execute(
            sa.insert(gateway_models.chat_messages).values(
                id=uuid.uuid4(),
                owner_actor_id=owner_uuid,
                role="user",
                message_text="from A",
                attachments=[],
                metadata={},
                chat_session_id=session_a,
                created_at=datetime.now(timezone.utc),
            )
        )
        session.execute(
            sa.insert(gateway_models.chat_messages).values(
                id=uuid.uuid4(),
                owner_actor_id=owner_uuid,
                role="user",
                message_text="from B",
                attachments=[],
                metadata={},
                chat_session_id=session_b,
                created_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()

    resp_a = await gateway_client.get(
        f"/chat/history?session_id={session_a}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp_a.status_code == 200
    assert [msg["text"] for msg in resp_a.json()["messages"]] == ["from A"]

    resp_b = await gateway_client.get(
        f"/chat/history?session_id={session_b}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp_b.status_code == 200
    assert [msg["text"] for msg in resp_b.json()["messages"]] == ["from B"]


@pytest.mark.asyncio
async def test_chat_history_without_session_creates_default_session(gateway_client, user_factory):
    user = user_factory(username="empty-history", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    response = await gateway_client.get(
        "/chat/history",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["messages"] == []
    assert payload["files"] == []

    session = gateway_api.SessionLocal()
    try:
        rows = (
            session.execute(
                sa.select(gateway_models.chat_sessions.c.id).where(
                    gateway_models.chat_sessions.c.user_id == uuid.UUID(user["user_id"])
                )
            )
            .scalars()
            .all()
        )
    finally:
        session.close()
    assert rows, "default chat session was not created"


@pytest.mark.asyncio
async def test_chat_history_marks_disallowed_persona(
    gateway_client,
    user_factory,
    persona_access_factory,
):
    user = user_factory(username="history-persona", password="secret")
    persona_access_factory(actor_id=user["actor_id"], persona_key="generic")
    token = await _login(gateway_client, user["username"], user["password"])
    user_uuid = uuid.UUID(user["user_id"])
    session_id = uuid.uuid4()
    session = gateway_api.SessionLocal()
    try:
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=session_id,
                user_id=user_uuid,
                title="Persona locked",
                persona_key="security_analyst",
            )
        )
        session.commit()
    finally:
        session.close()

    response = await gateway_client.get(
        f"/chat/history?session_id={session_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["session_persona_key"] == "security_analyst"
    assert payload["session_persona_allowed"] is False
