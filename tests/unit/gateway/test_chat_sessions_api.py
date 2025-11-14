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
    assert session_body["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY
    assert session_body["persona_label"].lower().startswith("обычный")


@pytest.mark.asyncio
async def test_chat_sessions_create_accepts_persona(gateway_client, user_factory):
    user = user_factory(username="session-persona", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Accountant", "persona_key": "accounting_assistant"},
    )

    assert response.status_code == 201
    body = response.json()["session"]
    assert body["persona_key"] == "accounting_assistant"
    assert "бухгалтер" in body["persona_label"].lower()


@pytest.mark.asyncio
async def test_chat_sessions_create_rejects_invalid_persona(gateway_client, user_factory):
    user = user_factory(username="session-invalid", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Broken", "persona_key": "unknown"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "invalid_persona_key"


@pytest.mark.asyncio
async def test_chat_sessions_create_denies_persona_without_access(
    gateway_client,
    user_factory,
    persona_access_factory,
):
    user = user_factory(username="persona-locked", password="secret")
    persona_access_factory(actor_id=user["actor_id"], persona_key="generic")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "No security", "persona_key": "security_analyst"},
    )

    assert response.status_code == 403
    body = response.json()
    assert body["error"] == gateway_api.PERSONA_ACCESS_DENIED_REASON
    assert body["persona_key"] == "security_analyst"


@pytest.mark.asyncio
async def test_chat_sessions_create_requires_allowed_default_persona(
    gateway_client,
    user_factory,
    persona_access_factory,
):
    user = user_factory(username="persona-default", password="secret")
    persona_access_factory(actor_id=user["actor_id"], persona_key="security_analyst")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Default persona"},
    )

    assert response.status_code == 403
    payload = response.json()
    assert payload["error"] == gateway_api.PERSONA_ACCESS_DENIED_REASON
    assert payload["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY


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
    assert all(entry["persona_key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY for entry in sessions)


@pytest.mark.asyncio
async def test_chat_sessions_create_requires_auth(gateway_client):
    response = await gateway_client.post(
        "/chat/sessions",
        json={"title": "Nope"},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_chat_sessions_patch_updates_persona(gateway_client, user_factory):
    user = user_factory(username="session-patch", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

    created = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "To patch"},
    )
    session_id = created.json()["session"]["id"]

    response = await gateway_client.patch(
        f"/chat/sessions/{session_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"persona_key": "security_analyst"},
    )

    assert response.status_code == 200
    body = response.json()["session"]
    assert body["persona_key"] == "security_analyst"
    assert "безопас" in body["persona_label"].lower()

    fetch = await gateway_client.get(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
    )
    persisted = next(entry for entry in fetch.json()["sessions"] if entry["id"] == session_id)
    assert persisted["persona_key"] == "security_analyst"


@pytest.mark.asyncio
async def test_chat_sessions_patch_validates_persona(gateway_client, user_factory):
    user = user_factory(username="session-patch-invalid", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    created = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "No persona"},
    )
    session_id = created.json()["session"]["id"]

    response = await gateway_client.patch(
        f"/chat/sessions/{session_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"persona_key": "???"},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "invalid_persona_key"


@pytest.mark.asyncio
async def test_chat_sessions_patch_denies_unallowed_persona(
    gateway_client,
    user_factory,
    persona_access_factory,
):
    user = user_factory(username="session-patch-access", password="secret")
    persona_access_factory(actor_id=user["actor_id"], persona_key="generic")
    token = await _login(gateway_client, user["username"], user["password"])
    created = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Limited"},
    )
    session_id = created.json()["session"]["id"]

    response = await gateway_client.patch(
        f"/chat/sessions/{session_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"persona_key": "security_analyst"},
    )

    assert response.status_code == 403
    body = response.json()
    assert body["error"] == gateway_api.PERSONA_ACCESS_DENIED_REASON


@pytest.mark.asyncio
async def test_chat_sessions_delete_removes_session(gateway_client, user_factory):
    user = user_factory(username="session-delete", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])
    created = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "To delete"},
    )
    session_id = created.json()["session"]["id"]

    delete_resp = await gateway_client.delete(
        f"/chat/sessions/{session_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert delete_resp.status_code == 200
    assert delete_resp.json()["deleted"] is True

    list_resp = await gateway_client.get(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert all(entry["id"] != session_id for entry in list_resp.json()["sessions"])


@pytest.mark.asyncio
async def test_chat_sessions_delete_requires_owner(gateway_client, user_factory):
    owner = user_factory(username="session-owner", password="secret")
    stranger = user_factory(username="session-stranger", password="secret")
    owner_token = await _login(gateway_client, owner["username"], owner["password"])
    stranger_token = await _login(gateway_client, stranger["username"], stranger["password"])

    created = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {owner_token}"},
        json={"title": "Private"},
    )
    session_id = created.json()["session"]["id"]

    forbidden_resp = await gateway_client.delete(
        f"/chat/sessions/{session_id}",
        headers={"Authorization": f"Bearer {stranger_token}"},
    )
    assert forbidden_resp.status_code == 404

    unauth_resp = await gateway_client.delete(f"/chat/sessions/{session_id}")
    assert unauth_resp.status_code == 401
