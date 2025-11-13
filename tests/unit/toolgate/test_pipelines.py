from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest

from services.toolgate import main as toolgate_main
from tests.conftest import InMemoryDB


def _seed_pipeline(store: InMemoryDB, *, name: str, enabled: bool = True, steps: int = 1) -> uuid.UUID:
    pipeline_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    store.pipelines[pipeline_id] = {
        "id": pipeline_id,
        "name": name,
        "description": "demo",
        "enabled": enabled,
        "created_at": now,
    }
    for idx in range(steps):
        store.pipeline_steps.append(
            {
                "id": uuid.uuid4(),
                "pipeline_id": pipeline_id,
                "step_order": idx + 1,
                "step_name": f"step-{idx+1}",
                "tool_name": "test_echo",
                "input_mode": "initial_payload",
                "created_at": now,
            }
        )
    return pipeline_id


@pytest.mark.asyncio
async def test_lookup_pipeline_returns_ordered_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryDB()
    pipeline_id = _seed_pipeline(store, name="echo_chain", steps=2)
    # shuffle steps to ensure ordering happens in loader
    store.pipeline_steps[0]["step_order"] = 2
    store.pipeline_steps[1]["step_order"] = 1
    monkeypatch.setattr(toolgate_main, "pipeline_store", toolgate_main.PipelineStore(store.session_factory))

    pipeline = await toolgate_main.lookup_pipeline("echo_chain")

    assert pipeline.id == pipeline_id
    assert [step.step_order for step in pipeline.steps] == [1, 2]


@pytest.mark.asyncio
async def test_lookup_pipeline_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryDB()
    monkeypatch.setattr(toolgate_main, "pipeline_store", toolgate_main.PipelineStore(store.session_factory))
    with pytest.raises(toolgate_main.PipelineNotFoundError):
        await toolgate_main.lookup_pipeline("absent")


@pytest.mark.asyncio
async def test_lookup_pipeline_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryDB()
    _seed_pipeline(store, name="disabled_chain", enabled=False)
    monkeypatch.setattr(toolgate_main, "pipeline_store", toolgate_main.PipelineStore(store.session_factory))

    with pytest.raises(toolgate_main.PipelineDisabledError):
        await toolgate_main.lookup_pipeline("disabled_chain")


@pytest.mark.asyncio
async def test_lookup_pipeline_without_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    store = InMemoryDB()
    pipeline_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    store.pipelines[pipeline_id] = {
        "id": pipeline_id,
        "name": "empty_chain",
        "description": None,
        "enabled": True,
        "created_at": now,
    }
    monkeypatch.setattr(toolgate_main, "pipeline_store", toolgate_main.PipelineStore(store.session_factory))

    with pytest.raises(toolgate_main.PipelineStepsEmptyError):
        await toolgate_main.lookup_pipeline("empty_chain")
