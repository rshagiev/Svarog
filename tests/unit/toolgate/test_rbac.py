from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from services.toolgate import main as toolgate_main

DEMO_ACTOR_ID = "64656d6f-2d61-646d-696e-000000000000"


class StubRegistry:
    def __init__(self) -> None:
        self.tool: toolgate_main.ToolRecord | None = None

    async def get(self, tool_name: str) -> toolgate_main.ToolRecord | None:
        return self.tool if self.tool and self.tool.name == tool_name else None

    async def list_all(self) -> list[toolgate_main.ToolRecord]:  # pragma: no cover - unused in tests
        return [self.tool] if self.tool else []

    def cache_size(self) -> int:  # pragma: no cover - unused in tests
        return 0


def _make_tool() -> toolgate_main.ToolRecord:
    return toolgate_main.ToolRecord(
        name="leshiy_vet",
        description="stub",
        endpoint_url="http://leshiy/vet/{doc_id}",
        http_method="POST",
        request_schema=None,
        timeout_ms=1000,
        max_retries=0,
        retry_backoff_ms=0,
        max_concurrency=0,
        qps_limit=0,
        updated_at=datetime.now(timezone.utc),
    )


class _StubResult:
    def __init__(self, effects: list[str]) -> None:
        self._effects = effects

    def scalars(self) -> "_StubResult":
        return self

    def all(self) -> list[str]:
        return list(self._effects)


class _StubSession:
    def __init__(self, state: dict[str, Any]) -> None:
        self._state = state

    def execute(self, stmt: Any) -> _StubResult:  # noqa: ARG002 - statement unused in stub
        return _StubResult(self._state["effects"])

    def close(self) -> None:  # pragma: no cover - nothing to close in stub
        return None


@pytest.fixture
def rbac_state(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    registry = StubRegistry()
    registry.tool = _make_tool()
    monkeypatch.setattr(toolgate_main, "registry", registry)
    monkeypatch.setattr(toolgate_main, "limiter", toolgate_main.TokenBucketLimiter())
    monkeypatch.setattr(toolgate_main, "concurrency_guard", toolgate_main.ConcurrencyGuard())
    monkeypatch.setattr(toolgate_main, "stats_store", toolgate_main.ToolStatsStore())
    monkeypatch.setattr(toolgate_main, "schema_validator", toolgate_main.SchemaValidator())

    state: dict[str, Any] = {"effects": []}

    def session_factory() -> _StubSession:
        return _StubSession(state)

    monkeypatch.setattr(toolgate_main, "SessionLocal", session_factory)

    audit_events: list[dict[str, Any]] = []

    def fake_log(*, tenant_id: str, trace_id: str, action: str, data: dict[str, Any]) -> None:
        audit_events.append({"tenant_id": tenant_id, "trace_id": trace_id, "action": action, "data": data})

    monkeypatch.setattr(toolgate_main.audit_logger, "log", fake_log)

    return {"state": state, "audit_events": audit_events}


async def _call_toolgate(payload: dict[str, Any], headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
    transport = ASGITransport(app=toolgate_main.app)
    async with AsyncClient(transport=transport, base_url="http://toolgate") as client:
        response = await client.post("/v1/execute", json=payload, headers=headers)
        return response.status_code, response.json()


@pytest.mark.asyncio
async def test_denies_when_no_permissions(rbac_state: dict[str, Any]) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    payload = {
        "tool_name": "leshiy_vet",
        "trace_id": "trace-no-access",
        "tenant_id": "demo",
        "payload": {"doc_id": "abc", "tenant_id": "demo"},
        "actor_id": DEMO_ACTOR_ID,
    }
    rbac_state["state"]["effects"] = []
    status, body = await _call_toolgate(payload, headers)
    assert status == 403
    assert body["error"] == "permission_denied"


@pytest.mark.asyncio
async def test_denies_when_effect_is_deny(rbac_state: dict[str, Any]) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    payload = {
        "tool_name": "leshiy_vet",
        "trace_id": "trace-deny",
        "tenant_id": "demo",
        "payload": {"doc_id": "abc", "tenant_id": "demo"},
        "actor_id": DEMO_ACTOR_ID,
    }
    rbac_state["state"]["effects"] = ["deny"]
    status, body = await _call_toolgate(payload, headers)
    assert status == 403
    assert body["error"] == "permission_denied"


@pytest.mark.asyncio
async def test_allows_when_effect_is_allow(rbac_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_call(*_, **__) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:
        return True, 200, {"ok": True}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", fake_call)
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    payload = {
        "tool_name": "leshiy_vet",
        "trace_id": "trace-allow",
        "tenant_id": "demo",
        "payload": {"doc_id": "abc", "tenant_id": "demo"},
        "actor_id": DEMO_ACTOR_ID,
    }
    rbac_state["state"]["effects"] = ["allow"]
    status, body = await _call_toolgate(payload, headers)
    assert status == 200
    assert body["ok"] is True


@pytest.mark.asyncio
async def test_audit_logs_tool_call_denied(rbac_state: dict[str, Any]) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    payload = {
        "tool_name": "leshiy_vet",
        "trace_id": "trace-audit",
        "tenant_id": "demo",
        "payload": {"doc_id": "abc", "tenant_id": "demo"},
        "actor_id": DEMO_ACTOR_ID,
    }
    rbac_state["state"]["effects"] = []
    status, _ = await _call_toolgate(payload, headers)
    assert status == 403
    actions = [event["action"] for event in rbac_state["audit_events"]]
    assert "tool_call_denied" in actions
