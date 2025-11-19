from __future__ import annotations

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models


def _admin_headers() -> dict[str, str]:
    return {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


def _chat_counters() -> tuple[int, int]:
    session = gateway_api.SessionLocal()
    try:
        session_count = session.execute(sa.select(sa.func.count()).select_from(gateway_models.chat_sessions)).scalar() or 0
        message_count = session.execute(sa.select(sa.func.count()).select_from(gateway_models.chat_messages)).scalar() or 0
    finally:
        session.close()
    return int(session_count), int(message_count)


@pytest.mark.asyncio
async def test_chat_policy_workbench_flow(gateway_client):
    before_sessions, before_messages = _chat_counters()

    ok_response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={"persona_key": "generic", "text": "пожалуйста, расскажи о командировках"},
    )
    assert ok_response.status_code == 200
    ok_payload = ok_response.json()
    assert ok_payload["ok"] is True
    assert ok_payload["blocked"] is False
    assert ok_payload["policy_key"]
    assert ok_payload["trace_id"]

    blocked_response = await gateway_client.post(
        "/admin/chat-policy-test",
        headers=_admin_headers(),
        json={"persona_key": "generic", "text": "секретно blocked"},
    )
    assert blocked_response.status_code == 200
    blocked_payload = blocked_response.json()
    assert blocked_payload["ok"] is False
    assert blocked_payload["blocked"] is True
    assert blocked_payload["reasons"]
    assert blocked_payload["policy_key"]

    audit_response = await gateway_client.get(
        "/admin/chat-audit?event_type=chat_policy_test_run&limit=5",
        headers=_admin_headers(),
    )
    assert audit_response.status_code == 200
    audit_payload = audit_response.json()
    assert audit_payload["ok"] is True
    audit_items = audit_payload["items"]
    assert any(item["event_type"] == "chat_policy_test_run" for item in audit_items)
    assert any(item["policy_key"] == ok_payload["policy_key"] for item in audit_items)

    after_sessions, after_messages = _chat_counters()
    assert after_sessions == before_sessions
    assert after_messages == before_messages
