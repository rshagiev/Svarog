from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest

from services.worker import main as worker_main


class NoopRepo(worker_main.BaseJobRepository):
    def lease_job(self, now: datetime, worker_id: str, lease_seconds: int) -> worker_main.JobRecord | None:  # noqa: D401
        return None

    def mark_completed(self, job_id: int) -> None:  # pragma: no cover - unused
        return None

    def reschedule(self, job_id: int, attempts: int, next_run: datetime, fail_reason: str) -> None:  # pragma: no cover - unused
        return None

    def mark_failed(self, job_id: int, attempts: int, fail_reason: str) -> None:  # pragma: no cover - unused
        return None

    def touch_lease(self, job_id: int, worker_id: str, leased_until: datetime, now: datetime) -> bool:  # pragma: no cover - unused
        return True

    def mark_poisoned(self, job: worker_main.JobRecord, worker_id: str, fail_reason: str) -> None:  # pragma: no cover - unused
        return None


class SingleJobRepo(worker_main.BaseJobRepository):
    def __init__(self, job: worker_main.JobRecord) -> None:
        self.job = job
        self.status = "pending"
        self.failures: list[str] = []
        self.reschedules: list[str] = []

    def lease_job(self, now: datetime, worker_id: str, lease_seconds: int) -> worker_main.JobRecord | None:
        if self.status != "pending":
            return None
        self.status = "leased"
        return self.job

    def mark_completed(self, job_id: int) -> None:
        self.status = "completed"

    def reschedule(self, job_id: int, attempts: int, next_run: datetime, fail_reason: str) -> None:
        self.status = "pending"
        self.job.attempts = attempts
        self.reschedules.append(fail_reason)

    def mark_failed(self, job_id: int, attempts: int, fail_reason: str) -> None:
        self.status = "failed"
        self.job.attempts = attempts
        self.failures.append(fail_reason)

    def touch_lease(self, job_id: int, worker_id: str, leased_until: datetime, now: datetime) -> bool:
        return True

    def mark_poisoned(self, job: worker_main.JobRecord, worker_id: str, fail_reason: str) -> None:
        self.status = "failed_poison"
        self.failures.append(fail_reason)


def _job_record() -> worker_main.JobRecord:
    doc_id = uuid.uuid4()
    return worker_main.JobRecord(
        id=1,
        doc_id=doc_id,
        job_type="leshiy_vet",
        payload={"tenant_id": "demo"},
        attempts=0,
        tenant_id="demo",
        trace_id=str(doc_id),
    )


@pytest.mark.asyncio
async def test_worker_invokes_toolgate(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = NoopRepo()
    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        heartbeat_seconds=0,
    )
    job = _job_record()
    called: dict[str, Any] = {}

    async def fake_call(**kwargs: Any) -> dict[str, Any]:
        called.update(kwargs)
        return {"status_code": 200, "data": {"status": "ok"}, "tool_name": "leshiy_vet"}

    monkeypatch.setattr(worker, "_call_toolgate", fake_call)
    await worker._process_leshiy_job(job)
    assert called["job_type"] == "leshiy_vet"
    assert called["payload"]["doc_id"] == str(job.doc_id)
    assert called["tenant_id"] == "demo"
    assert called["actor_id"] == worker_main.WORKER_ACTOR_ID


@pytest.mark.asyncio
async def test_worker_retries_and_marks_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job_record()
    repo = SingleJobRepo(job)
    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        heartbeat_seconds=0,
        max_attempts=2,
    )

    async def failing_call(**kwargs: Any) -> dict[str, Any]:  # noqa: ARG001
        raise RuntimeError("toolgate_down")

    monkeypatch.setattr(worker, "_call_toolgate", failing_call)

    # First attempt should reschedule the job.
    assert await worker.process_once() is True
    assert repo.status == "pending"
    assert repo.reschedules

    # Second attempt should mark the job as failed (DLQ).
    assert await worker.process_once() is True
    assert repo.status == "failed"
    assert repo.failures[-1].startswith("toolgate_down")
