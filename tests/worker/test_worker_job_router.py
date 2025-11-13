from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest

from services.worker import main as worker_main


class _StubRepo(worker_main.BaseJobRepository):
    def __init__(self, job: worker_main.JobRecord) -> None:
        self.job = job
        self.poisoned: list[str] = []

    def lease_job(self, now: datetime, worker_id: str, lease_seconds: int) -> worker_main.JobRecord | None:  # pragma: no cover - unused
        return None

    def mark_completed(self, job_id: int) -> None:  # pragma: no cover - unused
        return None

    def reschedule(self, job_id: int, attempts: int, next_run: datetime, fail_reason: str) -> None:  # pragma: no cover - unused
        return None

    def mark_failed(self, job_id: int, attempts: int, fail_reason: str) -> None:  # pragma: no cover - unused
        return None

    def touch_lease(self, job_id: int, worker_id: str, leased_until: datetime, now: datetime) -> bool:
        return True

    def mark_poisoned(self, job: worker_main.JobRecord, worker_id: str, fail_reason: str) -> None:
        self.poisoned.append(fail_reason)


def _job(job_type: str = "leshiy_vet") -> worker_main.JobRecord:
    doc_id = uuid.uuid4()
    return worker_main.JobRecord(
        id=1,
        doc_id=doc_id,
        job_type=job_type,
        payload={"tenant_id": "demo"},
        attempts=0,
        tenant_id="demo",
        trace_id=str(doc_id),
    )


@pytest.mark.asyncio
async def test_worker_invokes_job_router_with_job_type(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _StubRepo(_job())
    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        heartbeat_seconds=0,
    )
    captured: dict[str, Any] = {}

    async def fake_call(**kwargs: Any) -> dict[str, Any]:
        captured.update(kwargs)
        return {
            "ok": True,
            "status_code": 200,
            "tool_name": "leshiy_vet",
            "data": {"result": "ok"},
        }

    monkeypatch.setattr(worker, "_call_toolgate", fake_call)
    await worker._process_leshiy_job(repo.job)
    assert captured["job_type"] == "leshiy_vet"


@pytest.mark.asyncio
async def test_worker_marks_job_poison_when_router_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job()
    repo = _StubRepo(job)
    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        heartbeat_seconds=0,
    )

    async def raise_poison(**kwargs: Any) -> dict[str, Any]:  # noqa: ARG001
        raise worker_main.PoisonJobError("job_type_not_routable")

    monkeypatch.setattr(worker, "_call_toolgate", raise_poison)
    await worker._process_job(job)
    assert repo.poisoned[-1] == "job_type_not_routable"


@pytest.mark.asyncio
async def test_worker_handles_pipeline_route_response(monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job()
    repo = _StubRepo(job)
    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        heartbeat_seconds=0,
    )

    async def fake_pipeline_call(**kwargs: Any) -> dict[str, Any]:
        return {
            "ok": True,
            "route_kind": "pipeline",
            "pipeline_name": "echo_chain",
            "tool_name": None,
            "status_code": 200,
            "data": {"echoed": kwargs["payload"]},
        }

    monkeypatch.setattr(worker, "_call_toolgate", fake_pipeline_call)
    await worker._process_leshiy_job(job)
    assert repo.poisoned == []
