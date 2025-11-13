from __future__ import annotations

import asyncio
import random
import types
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest

from services.worker import main as worker_main


class FakeClock:
    def __init__(self) -> None:
        self._value = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._value

    def advance(self, seconds: float) -> None:
        self._value += timedelta(seconds=seconds)

    def move_to(self, target: datetime | None) -> None:
        if target:
            self._value = target


@dataclass
class InMemoryJob:
    id: int
    doc_id: uuid.UUID
    job_type: str
    payload: dict[str, Any]
    status: str = "pending"
    attempts: int = 0
    priority: int = 0
    run_at: datetime | None = None
    leased_until: datetime | None = None
    worker_id: str | None = None
    fail_reason: str | None = None
    tenant_id: str = "unknown"
    trace_id: str | None = None


class InMemoryJobRepository(worker_main.BaseJobRepository):
    def __init__(self, clock: Callable[[], datetime]) -> None:
        self._clock = clock
        self._jobs: dict[int, InMemoryJob] = {}
        self._next_id = 1

    @property
    def jobs(self) -> dict[int, InMemoryJob]:
        return self._jobs

    def add_job(self, *, doc_id: uuid.UUID | None = None, payload: dict[str, Any] | None = None, priority: int = 0) -> int:
        job_id = self._next_id
        self._next_id += 1
        actual_doc_id = doc_id or uuid.uuid4()
        actual_payload = dict(payload or {})
        actual_payload.setdefault("doc_id", str(actual_doc_id))
        tenant_id = actual_payload.get("tenant_id", "unknown")
        trace_id = actual_payload.get("trace_id") or actual_payload.get("doc_id")
        self._jobs[job_id] = InMemoryJob(
            id=job_id,
            doc_id=actual_doc_id,
            job_type="leshiy_vet",
            payload=actual_payload,
            priority=priority,
            run_at=self._clock(),
            tenant_id=tenant_id,
            trace_id=str(trace_id) if trace_id else None,
        )
        return job_id

    def lease_job(self, now: datetime, worker_id: str, lease_seconds: int) -> worker_main.JobRecord | None:
        eligible = [
            job
            for job in self._jobs.values()
            if job.status in {"pending", "leased"}
            and (job.run_at is None or job.run_at <= now)
            and (job.leased_until is None or job.leased_until <= now)
        ]
        if not eligible:
            return None
        job = sorted(eligible, key=lambda item: (-item.priority, item.id))[0]
        job.status = "leased"
        job.worker_id = worker_id
        job.leased_until = now + timedelta(seconds=lease_seconds)
        return worker_main.JobRecord(
            id=job.id,
            doc_id=job.doc_id,
            job_type=job.job_type,
            payload=job.payload,
            attempts=job.attempts,
            tenant_id=job.tenant_id,
            trace_id=str(job.trace_id or job.payload.get("trace_id") or job.doc_id),
        )

    def mark_completed(self, job_id: int) -> None:
        job = self._jobs[job_id]
        job.status = "completed"
        job.worker_id = None
        job.leased_until = None
        job.fail_reason = None

    def reschedule(self, job_id: int, attempts: int, next_run: datetime, fail_reason: str) -> None:
        job = self._jobs[job_id]
        job.status = "pending"
        job.attempts = attempts
        job.run_at = next_run
        job.worker_id = None
        job.leased_until = None
        job.fail_reason = fail_reason

    def mark_failed(self, job_id: int, attempts: int, fail_reason: str) -> None:
        job = self._jobs[job_id]
        job.status = "failed"
        job.attempts = attempts
        job.worker_id = None
        job.leased_until = None
        job.fail_reason = fail_reason

    def touch_lease(self, job_id: int, worker_id: str, leased_until: datetime, now: datetime) -> bool:
        job = self._jobs.get(job_id)
        if not job or job.worker_id != worker_id or job.status != "leased":
            return False
        if job.leased_until is None or job.leased_until < now:
            return False
        job.leased_until = leased_until
        return True

    def mark_poisoned(self, job: worker_main.JobRecord, worker_id: str, fail_reason: str) -> None:  # noqa: ARG002
        target = self._jobs[job.id]
        target.status = "failed_poison"
        target.attempts = job.attempts + 1
        target.worker_id = None
        target.leased_until = None
        target.fail_reason = fail_reason


async def _noop(self, job: worker_main.JobRecord) -> None:  # noqa: ANN001
    return None


@pytest.mark.asyncio
async def test_lease_locking_two_workers() -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    doc_id = uuid.uuid4()
    repo.add_job(payload={"doc_id": str(doc_id), "tenant_id": "demo"})

    worker_a = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-a",
        clock=clock.now,
        lease_seconds=30,
    )
    worker_b = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-b",
        clock=clock.now,
        lease_seconds=30,
    )

    gate = asyncio.Event()
    release = asyncio.Event()

    async def slow_process(self, job: worker_main.JobRecord) -> None:  # noqa: ANN001
        gate.set()
        await release.wait()

    worker_a._process_leshiy_job = types.MethodType(slow_process, worker_a)
    worker_b._process_leshiy_job = types.MethodType(_noop, worker_b)

    task = asyncio.create_task(worker_a.process_once())
    await gate.wait()
    assert not await worker_b.process_once()

    release.set()
    await task

    job_state = next(iter(repo.jobs.values()))
    assert job_state.status == "completed"


@pytest.mark.asyncio
async def test_lease_timeout_reacquire() -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    doc_id = uuid.uuid4()
    job_id = repo.add_job(payload={"doc_id": str(doc_id), "tenant_id": "demo"})

    leased = repo.lease_job(clock.now(), "worker-a", lease_seconds=5)
    assert leased is not None

    clock.advance(10)

    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-b",
        clock=clock.now,
        lease_seconds=5,
    )
    worker._process_leshiy_job = types.MethodType(_noop, worker)

    assert await worker.process_once()
    assert repo.jobs[job_id].status == "completed"


@pytest.mark.asyncio
async def test_worker_pipeline_job_failure_marks_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    job_id = repo.add_job(payload={"doc_id": str(uuid.uuid4()), "tenant_id": "demo", "actor": {"actor_id": "a"}})
    repo.jobs[job_id].job_type = "chat_file_analysis"

    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        max_attempts=1,
        heartbeat_seconds=0,
        clock=clock.now,
    )

    async def raise_failure(**kwargs):
        raise RuntimeError("router_error")

    monkeypatch.setattr(worker, "_call_toolgate", raise_failure)

    assert await worker.process_once()
    job_state = repo.jobs[job_id]
    assert job_state.status == "failed"
    assert job_state.fail_reason and "router_error" in job_state.fail_reason


@pytest.mark.asyncio
async def test_worker_missing_payload_fields_marks_failed() -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    job_id = repo.add_job(payload={"doc_id": str(uuid.uuid4())})
    repo.jobs[job_id].tenant_id = ""
    repo.jobs[job_id].payload.pop("tenant_id", None)

    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        max_attempts=1,
        heartbeat_seconds=0,
        clock=clock.now,
    )

    assert await worker.process_once()
    job_state = repo.jobs[job_id]
    assert job_state.status == "failed"
    assert job_state.fail_reason
    assert "missing" in job_state.fail_reason.lower()


@pytest.mark.asyncio
async def test_lease_extend_guard_missing_row(caplog: pytest.LogCaptureFixture) -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    job_id = repo.add_job(payload={"doc_id": str(uuid.uuid4()), "tenant_id": "demo"})
    job = repo.jobs[job_id]
    job.status = "leased"
    job.worker_id = "worker-a"
    job.leased_until = clock.now() - timedelta(seconds=1)

    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-a",
        clock=clock.now,
        lease_seconds=10,
        heartbeat_seconds=0,
    )
    record = worker_main.JobRecord(
        id=job.id,
        doc_id=job.doc_id,
        job_type=job.job_type,
        payload=job.payload,
        attempts=job.attempts,
        tenant_id=job.tenant_id,
        trace_id=str(job.trace_id or job.payload.get("trace_id") or job.doc_id),
    )
    caplog.set_level("INFO")
    with pytest.raises(worker_main.LeaseLostError):
        await worker._heartbeat_loop(record)
    assert any("lease_extend_miss" in entry.message for entry in caplog.records)


def test_lease_extend_happy_path() -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    job_id = repo.add_job(payload={"doc_id": str(uuid.uuid4()), "tenant_id": "demo"})
    job = repo.jobs[job_id]
    job.status = "leased"
    job.worker_id = "worker-a"
    job.leased_until = clock.now() + timedelta(seconds=5)

    now = clock.now()
    new_deadline = now + timedelta(seconds=30)
    assert repo.touch_lease(job_id, "worker-a", new_deadline, now)
    assert repo.jobs[job_id].leased_until == new_deadline


@pytest.mark.asyncio
async def test_backoff_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    doc_id = uuid.uuid4()
    job_id = repo.add_job(payload={"doc_id": str(doc_id), "tenant_id": "demo"})

    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-demo",
        clock=clock.now,
        rand=random.Random(0),
        retry_delay_seconds=10,
        max_backoff_seconds=60,
    )

    async def boom(self, job: worker_main.JobRecord) -> None:  # noqa: ANN001
        raise RuntimeError("boom")

    worker._process_leshiy_job = types.MethodType(boom, worker)

    await worker.process_once()
    state = repo.jobs[job_id]
    assert state.status == "pending"
    delay = (state.run_at - clock.now()).total_seconds()
    assert 10 <= delay <= 10 + 10 * worker._jitter_factor


@pytest.mark.asyncio
async def test_dlq_after_max_attempts() -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    doc_id = uuid.uuid4()
    job_id = repo.add_job(payload={"doc_id": str(doc_id), "tenant_id": "demo"})

    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-dlq",
        clock=clock.now,
        rand=random.Random(0),
        max_attempts=2,
        retry_delay_seconds=1,
    )

    async def boom(self, job: worker_main.JobRecord) -> None:  # noqa: ANN001
        raise RuntimeError("boom")

    worker._process_leshiy_job = types.MethodType(boom, worker)

    await worker.process_once()
    pending_state = repo.jobs[job_id]
    assert pending_state.status == "pending"

    clock.move_to(pending_state.run_at)
    await worker.process_once()

    failed_state = repo.jobs[job_id]
    assert failed_state.status == "failed"
    assert failed_state.fail_reason.startswith("boom")


@pytest.mark.asyncio
async def test_heartbeat_extends_lease() -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    doc_id = uuid.uuid4()
    job_id = repo.add_job(payload={"doc_id": str(doc_id), "tenant_id": "demo"})

    worker_a = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-a",
        clock=clock.now,
        lease_seconds=5,
        heartbeat_seconds=0.05,
    )
    worker_b = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-b",
        clock=clock.now,
        lease_seconds=5,
        heartbeat_seconds=0,
    )

    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_process(self, job: worker_main.JobRecord) -> None:  # noqa: ANN001
        started.set()
        await release.wait()

    worker_a._process_leshiy_job = types.MethodType(slow_process, worker_a)
    worker_b._process_leshiy_job = types.MethodType(_noop, worker_b)

    task = asyncio.create_task(worker_a.process_once())
    await asyncio.wait_for(started.wait(), timeout=1)
    for _ in range(6):
        clock.advance(1)
        await asyncio.sleep(0.06)

    assert not await asyncio.wait_for(worker_b.process_once(), timeout=1)
    release.set()
    await asyncio.wait_for(task, timeout=1)

    assert repo.jobs[job_id].status == "completed"


@pytest.mark.asyncio
async def test_lease_loss_reschedules() -> None:
    class RejectingRepo(InMemoryJobRepository):
        def touch_lease(self, job_id: int, worker_id: str, leased_until: datetime) -> bool:  # noqa: ARG002
            return False

    clock = FakeClock()
    repo = RejectingRepo(clock.now)
    doc_id = uuid.uuid4()
    job_id = repo.add_job(payload={"doc_id": str(doc_id), "tenant_id": "demo"})

    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-timeout",
        clock=clock.now,
        lease_seconds=5,
        heartbeat_seconds=0.01,
    )

    async def slow(self, job: worker_main.JobRecord) -> None:  # noqa: ANN001
        await asyncio.sleep(0.05)

    worker._process_leshiy_job = types.MethodType(slow, worker)

    await worker.process_once()
    job_state = repo.jobs[job_id]
    assert job_state.status == "pending"
    assert job_state.attempts == 1


@pytest.mark.asyncio
async def test_poison_jobs_marked_failed_poison() -> None:
    clock = FakeClock()
    repo = InMemoryJobRepository(clock.now)
    doc_id = uuid.uuid4()
    job_id = repo.add_job(payload={"doc_id": str(doc_id), "tenant_id": "demo"})

    worker = worker_main.JobWorker(
        session_factory=None,
        repository=repo,
        worker_id="worker-poison",
        clock=clock.now,
        heartbeat_seconds=0,
    )

    async def raise_poison(self, job: worker_main.JobRecord) -> None:  # noqa: ANN001
        raise worker_main.PoisonJobError("DOCX_PARSE_BLOCKED")

    worker._process_leshiy_job = types.MethodType(raise_poison, worker)
    await worker.process_once()

    job_state = repo.jobs[job_id]
    assert job_state.status == "failed_poison"
    assert job_state.attempts == 1
    assert job_state.fail_reason == "DOCX_PARSE_BLOCKED"
