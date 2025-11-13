from __future__ import annotations

from datetime import datetime, timezone
import uuid
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from services.toolgate import main as toolgate_main

DEMO_ACTOR_ID = "64656d6f-2d61-646d-696e-000000000000"


def _make_tool(**overrides: Any) -> toolgate_main.ToolRecord:
    now = datetime.now(timezone.utc)
    base = {
        "name": overrides.get("name", "leshiy_vet"),
        "description": "router tool",
        "endpoint_url": "http://leshiy/vet/{doc_id}",
        "http_method": "POST",
        "request_schema": overrides.get("request_schema"),
        "timeout_ms": 1000,
        "max_retries": 0,
        "retry_backoff_ms": 0,
        "max_concurrency": 0,
        "qps_limit": 0,
        "updated_at": overrides.get("updated_at", now),
    }
    return toolgate_main.ToolRecord(**base)


class RouterStub:
    def __init__(self, tool: toolgate_main.ToolRecord) -> None:
        self.routes: dict[str, toolgate_main.JobRouteRecord] = {}
        self.set_tool_route("leshiy_vet", tool.name)

    def set_tool_route(self, job_type: str, tool_name: str, *, enabled: bool = True) -> None:
        self.routes[job_type] = toolgate_main.JobRouteRecord(
            job_type=job_type,
            route_kind="tool",
            tool_name=tool_name,
            pipeline_name=None,
            enabled=enabled,
            updated_at=datetime.now(timezone.utc),
        )

    def set_pipeline_route(self, job_type: str, pipeline_name: str, *, enabled: bool = True) -> None:
        self.routes[job_type] = toolgate_main.JobRouteRecord(
            job_type=job_type,
            route_kind="pipeline",
            tool_name=None,
            pipeline_name=pipeline_name,
            enabled=enabled,
            updated_at=datetime.now(timezone.utc),
        )

    def set_route(self, job_type: str, route: toolgate_main.JobRouteRecord) -> None:
        self.routes[job_type] = route

    async def resolve_job_route(self, job_type: str) -> toolgate_main.JobRouteRecord | None:
        route = self.routes.get(job_type)
        if not route or not route.enabled:
            return None
        return route

    async def list_routes(self) -> list[toolgate_main.JobRouteRecord]:  # pragma: no cover - unused in unit tests
        return list(self.routes.values())


@pytest.fixture(autouse=True)
def job_router_state(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    tool = _make_tool()
    router_stub = RouterStub(tool)
    monkeypatch.setattr(toolgate_main, "job_router", router_stub)
    async def _fake_registry_get(name: str) -> toolgate_main.ToolRecord | None:
        if name == tool.name:
            return tool
        return None
    monkeypatch.setattr(toolgate_main.registry, "get", _fake_registry_get)
    monkeypatch.setattr(toolgate_main, "_has_tool_permission", lambda *_, **__: True)
    monkeypatch.setattr(toolgate_main, "limiter", toolgate_main.TokenBucketLimiter())
    monkeypatch.setattr(toolgate_main, "concurrency_guard", toolgate_main.ConcurrencyGuard())
    monkeypatch.setattr(toolgate_main, "stats_store", toolgate_main.ToolStatsStore())
    monkeypatch.setattr(toolgate_main, "schema_validator", toolgate_main.SchemaValidator())

    audit_events: list[dict[str, Any]] = []

    def fake_log(*, tenant_id: str, trace_id: str, action: str, data: dict[str, Any]) -> None:
        audit_events.append({"tenant_id": tenant_id, "trace_id": trace_id, "action": action, "data": data})

    monkeypatch.setattr(toolgate_main.audit_logger, "log", fake_log)
    return {"router": router_stub, "audit_events": audit_events, "tool": tool}


async def _jobs_request(payload: dict[str, Any], headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    body = dict(payload)
    body.setdefault("actor_id", DEMO_ACTOR_ID)
    transport = ASGITransport(app=toolgate_main.app)
    async with AsyncClient(transport=transport, base_url="http://toolgate") as client:
        response = await client.post("/v1/jobs/execute", json=body, headers=headers or {})
        content: dict[str, Any] = {}
        if response.content:
            content = response.json()
        return response.status_code, content


@pytest.mark.asyncio
async def test_jobs_execute_missing_route_returns_404(job_router_state: dict[str, Any]) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    job_router_state["router"].routes.pop("leshiy_vet", None)
    status, content = await _jobs_request(
        {"job_type": "leshiy_vet", "trace_id": "missing-route", "tenant_id": "demo", "payload": {}},
        headers=headers,
    )
    assert status == 404
    assert content["error"] == "job_type_not_routable"
    assert content["job_type"] == "leshiy_vet"
    assert content.get("tool_name") is None
    actions = [event["action"] for event in job_router_state["audit_events"]]
    assert actions == ["job_route_started", "job_route_failed"]


@pytest.mark.asyncio
async def test_jobs_execute_disabled_route_returns_404(job_router_state: dict[str, Any]) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    route = job_router_state["router"].routes["leshiy_vet"]
    route.enabled = False
    job_router_state["router"].set_route(route.job_type, route)
    status, content = await _jobs_request(
        {"job_type": "leshiy_vet", "trace_id": "disabled", "tenant_id": "demo", "payload": {}},
        headers=headers,
    )
    assert status == 404
    assert content["error"] == "job_type_not_routable"
    actions = [event["action"] for event in job_router_state["audit_events"]]
    assert actions == ["job_route_started", "job_route_failed"]


@pytest.mark.asyncio
async def test_jobs_execute_resolves_route_and_invokes_tool(job_router_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}

    async def fake_call(*_, **__) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:
        return True, 200, {"status": "ok"}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", fake_call)
    status, content = await _jobs_request(
        {
            "job_type": "leshiy_vet",
            "trace_id": "happy",
            "tenant_id": "demo",
            "payload": {"doc_id": "abc", "tenant_id": "demo"},
        },
        headers=headers,
    )
    assert status == 200
    assert content["ok"] is True
    assert content["job_type"] == "leshiy_vet"
    assert content["tool_name"] == job_router_state["tool"].name
    assert content["route_kind"] == "tool"
    actions = [event["action"] for event in job_router_state["audit_events"]]
    assert actions == [
        "job_route_started",
        "job_route_resolved",
        "tool_call_started",
        "tool_call_completed",
    ]


@pytest.mark.asyncio
async def test_jobs_execute_respects_rbac(job_router_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    monkeypatch.setattr(toolgate_main, "_has_tool_permission", lambda *_, **__: False)

    async def fail_if_called(*_, **__) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:  # pragma: no cover - sanity guard
        raise AssertionError("tool should not be invoked when permission denied")

    monkeypatch.setattr(toolgate_main, "_call_tool", fail_if_called)

    status, content = await _jobs_request(
        {
            "job_type": "leshiy_vet",
            "trace_id": "rbac-deny",
            "tenant_id": "demo",
            "payload": {"doc_id": "abc", "tenant_id": "demo"},
        },
        headers=headers,
    )
    assert status == 403
    assert content["error"] == "permission_denied"
    assert content["job_type"] == "leshiy_vet"
    actions = [event["action"] for event in job_router_state["audit_events"]]
    assert "job_route_resolved" in actions


@pytest.mark.asyncio
async def test_jobs_execute_pipeline_route_invokes_executor(job_router_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    job_router_state["router"].set_pipeline_route("echo_pipeline", "echo_double")
    pipeline = toolgate_main.PipelineRecord(
        id=uuid.uuid4(),
        name="echo_double",
        description="double echo",
        enabled=True,
        created_at=datetime.now(timezone.utc),
        steps=[],
    )
    called: dict[str, Any] = {}

    async def fake_lookup(name: str) -> toolgate_main.PipelineRecord:
        assert name == "echo_double"
        return pipeline

    async def fake_execute_pipeline(pipeline_obj: toolgate_main.PipelineRecord, request: toolgate_main.PipelineExecuteRequest):
        called["pipeline"] = pipeline_obj
        called["request"] = request
        return (
            {
                "ok": True,
                "pipeline_name": pipeline_obj.name,
                "steps": [],
                "final_output": {"echo": request.payload},
            },
            200,
        )

    monkeypatch.setattr(toolgate_main, "lookup_pipeline", fake_lookup)
    monkeypatch.setattr(toolgate_main, "execute_pipeline", fake_execute_pipeline)

    status, content = await _jobs_request(
        {
            "job_type": "echo_pipeline",
            "trace_id": "pipeline-success",
            "tenant_id": "demo",
            "payload": {"payload": {"hello": "world"}},
        },
        headers=headers,
    )
    assert status == 200
    assert content["ok"] is True
    assert content["route_kind"] == "pipeline"
    assert content["pipeline_name"] == "echo_double"
    assert content.get("tool_name") is None
    assert content["data"]["echo"]["payload"]["hello"] == "world"
    assert "pipeline_result" in content
    assert called["pipeline"].name == "echo_double"
    assert called["request"].tenant_id == "demo"
    actions = [event["action"] for event in job_router_state["audit_events"]]
    assert "job_route_resolved" in actions


@pytest.mark.asyncio
async def test_jobs_execute_pipeline_route_missing_pipeline(job_router_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    headers = {"X-Service-Token": toolgate_main.TOOLGATE_TOKEN}
    job_router_state["router"].set_pipeline_route("missing_pipeline_job", "ghost_pipeline")

    async def raise_missing(name: str) -> toolgate_main.PipelineRecord:  # pragma: no cover - helper
        raise toolgate_main.PipelineNotFoundError(name)

    monkeypatch.setattr(toolgate_main, "lookup_pipeline", raise_missing)

    status, content = await _jobs_request(
        {
            "job_type": "missing_pipeline_job",
            "trace_id": "pipeline-missing",
            "tenant_id": "demo",
            "payload": {"payload": {"hello": "world"}},
        },
        headers=headers,
    )
    assert status == 404
    assert content["error"] == "pipeline_not_found"
    assert content["route_kind"] == "pipeline"
    assert content["pipeline_name"] == "ghost_pipeline"
    actions = [event["action"] for event in job_router_state["audit_events"]]
    assert actions[-1] == "job_route_failed"
    failure_event = job_router_state["audit_events"][-1]
    assert failure_event["data"]["pipeline_name"] == "ghost_pipeline"
