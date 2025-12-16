from __future__ import annotations

import pytest

from datetime import datetime, timezone
import uuid

import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models
from services.leshiy import policies as policy_loader

SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


class _ToolgateProxyResponse:
    def __init__(self, response) -> None:
        self.status_code = response.status_code
        self.text = response.text
        self._payload = response.json()

    def json(self) -> dict:
        return self._payload


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_text_guarded_flow(
    gateway_client,
    user_factory,
    toolgate_sync_client,
    svarok_client,
    monkeypatch,
):
    user = user_factory(username="text-guard", password="secret")
    token = await _login(gateway_client, user["username"], user["password"])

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
        json={"message": "поддержи диалог"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert chat_response.status_code == 200
    chat_body = chat_response.json()
    assert chat_body["ok"] is True
    assert chat_body["policy_key"] == "chat_output_default"
    assert chat_body["policy_source"] in {"db", "file"}
    trace_id = chat_body["trace_id"]

    replay = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay.status_code == 200
    events = replay.json()["events"]
    actions = [entry["action"] for entry in events]
    assert "pipeline_started" in actions
    pipeline_event = next(event for event in events if event["action"] == "pipeline_started")
    assert pipeline_event["data"]["pipeline_name"] == "chat_guarded_v1"
    step_events = [event for event in events if event["action"] == "pipeline_step_started"]
    tool_sequence = [event["data"]["tool_name"] for event in step_events]
    assert tool_sequence == ["chat_input_guard", "chat_llm", "chat_output_guard"]

    blocked_response = await gateway_client.post(
        "/chat/send",
        json={"message": "blocked secret"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert blocked_response.status_code == 200
    blocked_body = blocked_response.json()
    assert blocked_body["ok"] is False
    assert blocked_body["reason"] in {"policy_blocked", "output_policy_blocked"}
    assert blocked_body["policy_key"] in {"chat_input_default", "chat_output_default"}
    blocked_trace = blocked_body["trace_id"]
    blocked_replay = await svarok_client.get(f"/replay/{blocked_trace}", headers=SVAROK_ADMIN_HEADERS)
    assert blocked_replay.status_code == 200
    blocked_actions = [entry["action"] for entry in blocked_replay.json()["events"]]
    assert "pipeline_failed" in blocked_actions

    # добавляем новую версию output политики и активируем через admin API
    admin_response = await gateway_client.get(
        "/admin/policies",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
    )
    assert admin_response.status_code == 200
    policies = admin_response.json()["items"]
    policy_entry = next(policy for policy in policies if policy["key"] == "chat_output_default")
    policy_uuid = uuid.UUID(policy_entry["id"])

    session = gateway_api.SessionLocal()
    try:
        with session.begin():
            session.execute(
                sa.insert(gateway_models.policy_versions).values(
                    id=uuid.uuid4(),
                    policy_id=policy_uuid,
                    version=2,
                    is_active=False,
                    body={"blocked_keywords": ["secret", "classified", "blocked"]},
                    created_at=datetime.now(timezone.utc),
                    created_by="test",
                )
            )
    finally:
        session.close()
    policy_loader.invalidate_policy_cache("chat_output_default")
    activate_response = await gateway_client.post(
        f"/admin/policies/{policy_uuid}/activate",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
        json={"version": 2},
    )
    assert activate_response.status_code == 200
    policy_loader.invalidate_policy_cache("chat_output_default")

    switched_chat = await gateway_client.post(
        "/chat/send",
        json={"message": "поддержи диалог после апдейта"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert switched_chat.status_code == 200
    switched_body = switched_chat.json()
    assert switched_body["ok"] is True
    assert switched_body["policy_version"] == 2
    assert switched_body["policy_source"] == "db"
