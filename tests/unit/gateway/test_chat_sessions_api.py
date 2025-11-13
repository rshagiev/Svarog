from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_sessions_create_returns_payload(gateway_client, user_factory):
    user = user_factory(username="session-owner", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Custom chat"},
    )

    assert response.status_code == 201
    payload = response.json()
    session_body = payload["session"]
    assert session_body["title"] == "Custom chat"
    assert session_body["preview"] is None
    assert session_body["last_message_at"] is None


@pytest.mark.asyncio
async def test_chat_sessions_list_sorted_and_scoped(gateway_client, user_factory):
    user = user_factory(username="session-list", password="secret")
    other = user_factory(username="session-other", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    user_uuid = uuid.UUID(user["user_id"])
    other_uuid = uuid.UUID(other["user_id"])

    session = gateway_api.SessionLocal()
    try:
        older_id = uuid.uuid4()
        newer_id = uuid.uuid4()
        other_id = uuid.uuid4()
        now = datetime.now(timezone.utc)
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=older_id,
                user_id=user_uuid,
                title="Older",
                last_message_at=now - timedelta(minutes=5),
            )
        )
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=newer_id,
                user_id=user_uuid,
                title="Newer",
                last_message_at=now,
            )
        )
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=other_id,
                user_id=other_uuid,
                title="Other user",
            )
        )
        session.commit()
    finally:
        session.close()

    response = await gateway_client.get(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    sessions = response.json()["sessions"]
    assert [entry["title"] for entry in sessions] == ["Newer", "Older"]
    assert all(entry["title"] != "Other user" for entry in sessions)


@pytest.mark.asyncio
async def test_chat_sessions_create_requires_auth(gateway_client):
    response = await gateway_client.post(
        "/chat/sessions",
        json={"title": "Nope"},
    )
    assert response.status_code == 401
