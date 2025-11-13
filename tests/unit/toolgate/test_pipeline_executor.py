from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import uuid

import pytest

from services.toolgate import main as toolgate_main

DEMO_ACTOR_ID = uuid.UUID("64656d6f-2d61-646d-696e-000000000000")


class StubRegistry:
    def __init__(self) -> None:
        self.records: dict[str, toolgate_main.ToolRecord] = {}

    async def get(self, tool_name: str) -> toolgate_main.ToolRecord | None:
        return self.records.get(tool_name)


def _make_tool(name: str = "test_echo") -> toolgate_main.ToolRecord:
    now = datetime.now(timezone.utc)
    return toolgate_main.ToolRecord(
        name=name,
        description="stub",
        endpoint_url="http://stub",
        http_method="POST",
        request_schema=None,
        timeout_ms=1000,
        max_retries=0,
        retry_backoff_ms=0,
        max_concurrency=0,
        qps_limit=0,
        updated_at=now,
    )


def _make_step(
    *,
    pipeline_id: uuid.UUID,
    order: int,
    name: str,
    tool_name: str,
    input_mode: str,
) -> toolgate_main.PipelineStepRecord:
    return toolgate_main.PipelineStepRecord(
        id=uuid.uuid4(),
        pipeline_id=pipeline_id,
        step_order=order,
        step_name=name,
        tool_name=tool_name,
        input_mode=input_mode,
        created_at=datetime.now(timezone.utc),
    )


def _make_pipeline(
    name: str,
    steps: list[toolgate_main.PipelineStepRecord],
    pipeline_id: uuid.UUID | None = None,
) -> toolgate_main.PipelineRecord:
    pipeline_uuid = pipeline_id or uuid.uuid4()
    normalized_steps = [
        toolgate_main.PipelineStepRecord(
            id=step.id,
            pipeline_id=pipeline_uuid,
            step_order=step.step_order,
            step_name=step.step_name,
            tool_name=step.tool_name,
            input_mode=step.input_mode,
            created_at=step.created_at,
        )
        for step in steps
    ]
    return toolgate_main.PipelineRecord(
        id=pipeline_uuid,
        name=name,
        description="demo",
        enabled=True,
        created_at=datetime.now(timezone.utc),
        steps=normalized_steps,
    )


def _make_request(payload: dict[str, Any]) -> toolgate_main.PipelineExecuteRequest:
    return toolgate_main.PipelineExecuteRequest(
        trace_id="trace-pipeline",
        tenant_id="demo",
        payload=payload,
        actor_id=DEMO_ACTOR_ID,
    )


@pytest.fixture(autouse=True)
def reset_toolgate_state(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    registry = StubRegistry()
    monkeypatch.setattr(toolgate_main, "registry", registry)
    monkeypatch.setattr(toolgate_main, "limiter", toolgate_main.TokenBucketLimiter())
    monkeypatch.setattr(toolgate_main, "concurrency_guard", toolgate_main.ConcurrencyGuard())
    monkeypatch.setattr(toolgate_main, "stats_store", toolgate_main.ToolStatsStore())
    monkeypatch.setattr(toolgate_main, "schema_validator", toolgate_main.SchemaValidator())
    monkeypatch.setattr(toolgate_main, "_has_tool_permission", lambda *_: True)

    events: list[dict[str, Any]] = []

    def fake_log(*, tenant_id: str, trace_id: str, action: str, data: dict[str, Any]) -> None:  # noqa: ARG001
        events.append({"action": action, "data": data})

    monkeypatch.setattr(toolgate_main.audit_logger, "log", fake_log)
    return {"registry": registry, "audit_events": events}


@pytest.mark.asyncio
async def test_execute_pipeline_single_step(reset_toolgate_state: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    registry: StubRegistry = reset_toolgate_state["registry"]
    registry.records["test_echo"] = _make_tool("test_echo")

    async def success_call(tool, payload, **_):
        return True, 200, {"echoed": payload}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", success_call)
    pipeline = _make_pipeline(
        "single",
        [
            _make_step(
                pipeline_id=uuid.uuid4(),
                order=1,
                name="echo",
                tool_name="test_echo",
                input_mode="initial_payload",
            ),
        ],
    )
    body = _make_request({"payload": {"text": "hi"}})

    response, status = await toolgate_main.execute_pipeline(pipeline, body)

    assert status == 200
    assert response["ok"] is True
    assert response["final_output"]["echoed"]["payload"]["text"] == "hi"
    assert response["steps"][0]["status"] == "completed"


@pytest.mark.asyncio
async def test_execute_pipeline_previous_output_chains_payload(
    reset_toolgate_state: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry: StubRegistry = reset_toolgate_state["registry"]
    registry.records["first_tool"] = _make_tool("first_tool")
    registry.records["second_tool"] = _make_tool("second_tool")
    calls: list[dict[str, Any]] = []

    async def chained_call(tool, payload, **_):
        calls.append({"tool": tool.name, "payload": payload})
        if tool.name == "first_tool":
            return True, 200, {"value": {"message": "hello"}}, None, 1
        return True, 200, {"chained": payload}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", chained_call)
    pipeline_id = uuid.uuid4()
    pipeline = _make_pipeline(
        "double",
        [
            _make_step(pipeline_id=pipeline_id, order=1, name="first", tool_name="first_tool", input_mode="initial_payload"),
            _make_step(pipeline_id=pipeline_id, order=2, name="second", tool_name="second_tool", input_mode="previous_step_output"),
        ],
    )
    body = _make_request({"payload": {"text": "world"}})

    response, status = await toolgate_main.execute_pipeline(pipeline, body)

    assert status == 200
    assert response["ok"] is True
    assert calls[1]["payload"] == {"value": {"message": "hello"}}
    assert response["final_output"]["chained"] == {"value": {"message": "hello"}}


@pytest.mark.asyncio
async def test_execute_pipeline_step_failure_logs_audit(
    reset_toolgate_state: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry: StubRegistry = reset_toolgate_state["registry"]
    registry.records["first_tool"] = _make_tool("first_tool")
    registry.records["second_tool"] = _make_tool("second_tool")
    events = reset_toolgate_state["audit_events"]

    async def flaky_call(tool, payload, **_):
        if tool.name == "first_tool":
            return True, 200, {"status": "ok"}, None, 1
        return False, 500, None, "boom", 1

    monkeypatch.setattr(toolgate_main, "_call_tool", flaky_call)
    pipeline_id = uuid.uuid4()
    pipeline = _make_pipeline(
        "flaky",
        [
            _make_step(pipeline_id=pipeline_id, order=1, name="first", tool_name="first_tool", input_mode="initial_payload"),
            _make_step(pipeline_id=pipeline_id, order=2, name="second", tool_name="second_tool", input_mode="previous_step_output"),
        ],
    )
    body = _make_request({"payload": {"text": "world"}})

    response, status = await toolgate_main.execute_pipeline(pipeline, body)

    assert status == 502
    assert response["ok"] is False
    assert response["steps"][-1]["status"] == "failed"
    actions = [event["action"] for event in events]
    assert "pipeline_failed" in actions


@pytest.mark.asyncio
async def test_execute_pipeline_permission_denied(
    reset_toolgate_state: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry: StubRegistry = reset_toolgate_state["registry"]
    registry.records["secure_tool"] = _make_tool("secure_tool")
    events = reset_toolgate_state["audit_events"]

    async def noop_call(tool, payload, **_):
        return True, 200, {"ok": True}, None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", noop_call)
    monkeypatch.setattr(toolgate_main, "_has_tool_permission", lambda *_: False)
    pipeline = _make_pipeline(
        "secure",
        [
            _make_step(
                pipeline_id=uuid.uuid4(),
                order=1,
                name="first",
                tool_name="secure_tool",
                input_mode="initial_payload",
            )
        ],
    )
    body = _make_request({"payload": {"text": "hi"}})

    response, status = await toolgate_main.execute_pipeline(pipeline, body)

    assert status == 403
    assert response["ok"] is False
    assert response["error"] == "permission_denied"
    actions = [event["action"] for event in events]
    assert "tool_call_denied" in actions
    assert "pipeline_failed" in actions
