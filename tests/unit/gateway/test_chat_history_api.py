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

    file_id = chat_file_factory(owner_actor_id=owner_uuid, vet_status="vetted_ok", vet_reason=None, data_domain_key="accounting")
    trace_id = uuid.uuid4()

    session = gateway_api.SessionLocal()
    try:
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
