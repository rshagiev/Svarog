from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest

from services.worker import main as worker_main


class RecordingRepo(worker_main.BaseJobRepository):
    def __init__(self, job: worker_main.JobRecord) -> None:
        self.job = job
        self.status = "pending"
        self.failures: list[str] = []

    def lease_job(self, now: datetime, worker_id: str, lease_seconds: int) -> worker_main.JobRecord | None:  # noqa: ARG002
        if self.status != "pending":
            return None
        self.status = "leased"
        return self.job

    def mark_completed(self, job_id: int) -> None:  # noqa: ARG002
        self.status = "completed"

    def reschedule(self, job_id: int, attempts: int, next_run: datetime, fail_reason: str) -> None:  # noqa: ARG002
        self.status = "pending"
        self.job.attempts = attempts
        self.failures.append(fail_reason)

    def mark_failed(self, job_id: int, attempts: int, fail_reason: str) -> None:  # noqa: ARG002
        self.status = "failed"
        self.job.attempts = attempts
        self.failures.append(fail_reason)

    def touch_lease(self, job_id: int, worker_id: str, leased_until: datetime, now: datetime) -> bool:  # noqa: ARG002
        return True

    def mark_poisoned(self, job: worker_main.JobRecord, worker_id: str, fail_reason: str) -> None:  # pragma: no cover - unused
        self.status = "failed_poison"
        self.failures.append(fail_reason)


def _job_record(actor: worker_main.ActorEnvelope | None = None) -> worker_main.JobRecord:
    doc_id = uuid.uuid4()
    return worker_main.JobRecord(
        id=1,
        doc_id=doc_id,
        job_type="leshiy_vet",
        payload={"tenant_id": "demo"},
        attempts=0,
        tenant_id="demo",
        trace_id=str(doc_id),
        actor=actor,
    )


@pytest.mark.asyncio
async def test_worker_handles_permission_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    actor: worker_main.ActorEnvelope = {
        "actor_id": "11111111-1111-1111-1111-111111111111",
        "actor_type": "app",
        "source": "api",
        "tenant_id": "demo",
    }
    job = _job_record(actor)
    repo = RecordingRepo(job)
    worker = worker_main.JobWorker(session_factory=None, repository=repo, heartbeat_seconds=0, max_attempts=1)

    async def deny_call(**kwargs: Any) -> dict[str, Any]:  # noqa: ARG001
        assert kwargs["actor_id"] == actor["actor_id"]
        raise RuntimeError("toolgate_error:permission_denied")

    monkeypatch.setattr(worker, "_call_toolgate", deny_call)
    processed = await worker.process_once()
    assert processed is True
    assert repo.status == "failed"
    assert repo.failures[-1].startswith("toolgate_error:permission_denied")


@pytest.mark.asyncio
async def test_worker_uses_service_actor_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    job = _job_record(None)
    repo = RecordingRepo(job)
    service_actor = "22222222-2222-2222-2222-222222222222"
    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        heartbeat_seconds=0,
        worker_actor_id=service_actor,
    )

    async def ok_call(**kwargs: Any) -> dict[str, Any]:
        assert kwargs["actor_id"] == service_actor
        return {"status_code": 200, "data": {"status": "ok"}}

    monkeypatch.setattr(worker, "_call_toolgate", ok_call)
    processed = await worker.process_once()
    assert processed is True
    assert repo.status == "completed"
