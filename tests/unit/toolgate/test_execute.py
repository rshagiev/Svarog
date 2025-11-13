from __future__ import annotations

import types
from datetime import datetime, timezone
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from services.toolgate import main as toolgate_main

DEMO_ACTOR_ID = "64656d6f-2d61-646d-696e-000000000000"


class StubRegistry:
    def __init__(self) -> None:
        self.tool: toolgate_main.ToolRecord | None = None

    async def get(self, tool_name: str) -> toolgate_main.ToolRecord | None:  # noqa: D401
        return self.tool

    async def list_all(self) -> list[toolgate_main.ToolRecord]:
        return [self.tool] if self.tool else []

    def cache_size(self) -> int:
        return 1 if self.tool else 0


def _make_tool(**overrides: Any) -> toolgate_main.ToolRecord:
    base = {
        "name": overrides.get("name", "leshiy_vet"),
        "description": "test",
        "endpoint_url": overrides.get("endpoint_url", "http://leshiy/vet/{doc_id}"),
        "http_method": overrides.get("http_method", "POST"),
        "request_schema": overrides.get("request_schema"),
        "timeout_ms": overrides.get("timeout_ms", 1000),
        "max_retries": overrides.get("max_retries", 0),
        "retry_backoff_ms": overrides.get("retry_backoff_ms", 0),
        "max_concurrency": overrides.get("max_concurrency", 0),
        "qps_limit": overrides.get("qps_limit", 0),
        "updated_at": overrides.get("updated_at", datetime.now(timezone.utc)),
    }
    return toolgate_main.ToolRecord(**base)


@pytest.fixture(autouse=True)
def reset_toolgate_state(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    registry = StubRegistry()
    monkeypatch.setattr(toolgate_main, "registry", registry)
    monkeypatch.setattr(toolgate_main, "limiter", toolgate_main.TokenBucketLimiter())
    monkeypatch.setattr(toolgate_main, "concurrency_guard", toolgate_main.ConcurrencyGuard())
    monkeypatch.setattr(toolgate_main, "stats_store", toolgate_main.ToolStatsStore())
    monkeypatch.setattr(toolgate_main, "schema_validator", toolgate_main.SchemaValidator())
    monkeypatch.setattr(toolgate_main, "_has_tool_permission", lambda *_, **__: True)

    audit_events: list[dict[str, Any]] = []

    def fake_log(*, tenant_id: str, trace_id: str, action: str, data: dict[str, Any]) -> None:
        audit_events.append({"tenant_id": tenant_id, "trace_id": trace_id, "action": action, "data": data})

    monkeypatch.setattr(toolgate_main.audit_logger, "log", fake_log)
    return {"registry": registry, "audit_events": audit_events}


async def _request(payload: dict[str, Any], headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    body = dict(payload)
    body.setdefault("actor_id", DEMO_ACTOR_ID)
    transport = ASGITransport(app=toolgate_main.app)
    async with AsyncClient(transport=transport, base_url="http://toolgate") as client:
        response = await client.post("/v1/execute", json=body, headers=headers or {})
        content: dict[str, Any] = {}
        if response.content:
            content = response.json()
        return response.status_code, content


@pytest.mark.asyncio
async def test_execute_requires_token(reset_toolgate_state: dict[str, Any]) -> None:
    reset_toolgate_state["registry"].tool = _make_tool()
    status, content = await _request(
        {"tool_name": "leshiy_vet", "trace_id": "t", "tenant_id": "demo", "payload": {"doc_id": "d", "tenant_id": "demo"}},
    )
    assert status == 403
    assert content["detail"] == "forbidden"


@pytest.mark.asyncio
async def test_execute_missing_tool(reset_toolgate_state: dict[str, Any]) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    payload = {"tool_name": "missing", "trace_id": "abc", "tenant_id": "demo", "payload": {"doc_id": "foo"}}
    status, content = await _request(payload, headers=headers)
    assert status == 404
    assert content["detail"] == "tool_not_found"


@pytest.mark.asyncio
async def test_execute_schema_validation_error(reset_toolgate_state: dict[str, Any]) -> None:
    schema = {"type": "object", "required": ["doc_id"], "properties": {"doc_id": {"type": "string"}}}
    reset_toolgate_state["registry"].tool = _make_tool(request_schema=schema)
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    payload = {"tool_name": "leshiy_vet", "trace_id": "abc", "tenant_id": "demo", "payload": {}}
    status, content = await _request(payload, headers=headers)
    assert status == 422
    assert content["detail"] == "invalid_payload"


@pytest.mark.asyncio
async def test_execute_concurrency_limited(reset_toolgate_state: dict[str, Any]) -> None:
    reset_toolgate_state["registry"].tool = _make_tool(max_concurrency=1)
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    await toolgate_main.concurrency_guard.acquire("leshiy_vet", 1)
    status, content = await _request(
        {"tool_name": "leshiy_vet", "trace_id": "abc", "tenant_id": "demo", "payload": {"doc_id": "x", "tenant_id": "demo"}},
        headers=headers,
    )
    assert status == 429
    assert content["error"] == "rate_limited"
    assert content["reason"] == "concurrency"


@pytest.mark.asyncio
async def test_execute_qps_limited(reset_toolgate_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    registry = reset_toolgate_state["registry"]
    registry.tool = _make_tool(qps_limit=1)
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}

    async def fake_call(*_, **__) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:
        return True, 200, {"ok": True}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", fake_call)
    status, _ = await _request(
        {"tool_name": "leshiy_vet", "trace_id": "first", "tenant_id": "demo", "payload": {"doc_id": "a", "tenant_id": "demo"}},
        headers=headers,
    )
    assert status == 200
    status2, content2 = await _request(
        {"tool_name": "leshiy_vet", "trace_id": "second", "tenant_id": "demo", "payload": {"doc_id": "b", "tenant_id": "demo"}},
        headers=headers,
    )
    assert status2 == 429
    assert content2["reason"] == "qps"


@pytest.mark.asyncio
async def test_execute_happy_path_logs_audit(reset_toolgate_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    registry = reset_toolgate_state["registry"]
    registry.tool = _make_tool()
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}

    async def success_call(*_, **__) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:
        return True, 200, {"status": "ok"}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", success_call)
    payload = {"tool_name": "leshiy_vet", "trace_id": "trace-1", "tenant_id": "demo", "payload": {"doc_id": "abc", "tenant_id": "demo"}}
    status, content = await _request(payload, headers=headers)
    assert status == 200
    assert content["ok"] is True
    assert content["data"] == {"status": "ok"}
    audit_actions = [entry["action"] for entry in reset_toolgate_state["audit_events"]]
    assert audit_actions == ["tool_call_started", "tool_call_completed"]


@pytest.mark.asyncio
async def test_execute_failure_path_logs_audit(reset_toolgate_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    registry = reset_toolgate_state["registry"]
    registry.tool = _make_tool()
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}

    async def failed_call(*_, **__) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:
        return False, 504, None, "timeout", 3

    monkeypatch.setattr(toolgate_main, "_call_tool", failed_call)
    payload = {"tool_name": "leshiy_vet", "trace_id": "trace-2", "tenant_id": "demo", "payload": {"doc_id": "abc", "tenant_id": "demo"}}
    status, content = await _request(payload, headers=headers)
    assert status == 502
    assert content["ok"] is False
    assert content["error"] == "timeout"
    audit_actions = [entry["action"] for entry in reset_toolgate_state["audit_events"]]
    assert audit_actions == ["tool_call_started", "tool_call_failed"]
