from __future__ import annotations

import asyncio
import os
import random
import signal
import socket
import uuid
from abc import ABC, abstractmethod
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx
import sqlalchemy as sa
from sqlalchemy.orm import Session, sessionmaker

from services.gateway import models
from services.lib import (
    ActorEnvelope,
    audit_data_with_actor,
    coerce_actor_envelope,
    get_logger,
    get_sessionmaker,
)

logger = get_logger("worker")

POLL_SECONDS = float(os.getenv("WORKER_POLL_SECONDS", os.getenv("WORKER_POLL_INTERVAL", "3")))
MAX_ATTEMPTS = int(os.getenv("WORKER_MAX_ATTEMPTS", "3"))
RETRY_DELAY_SECONDS = int(os.getenv("WORKER_RETRY_DELAY_SECONDS", "10"))
MAX_BACKOFF_SECONDS = int(os.getenv("WORKER_MAX_BACKOFF_SECONDS", "60"))
LEASE_SECONDS = int(os.getenv("LEASE_SECONDS", os.getenv("WORKER_LEASE_SECONDS", "30")))
HEARTBEAT_SECONDS = int(os.getenv("HEARTBEAT_SECONDS", os.getenv("WORKER_HEARTBEAT_SECONDS", "10")))
JITTER_FACTOR = float(os.getenv("WORKER_JITTER_FACTOR", "0.3"))
HTTP_TIMEOUT = float(os.getenv("WORKER_HTTP_TIMEOUT", "10"))
TOOLGATE_URL = os.getenv("TOOLGATE_URL", "http://toolgate:8080").rstrip("/")
TOOLGATE_TOKEN = os.getenv("TOOLGATE_TOKEN", "dev-toolgate")
WORKER_ACTOR_ID = os.getenv("WORKER_ACTOR_ID", "64656d6f-2d61-646d-696e-000000000000")
POISON_REASON_CODES = {"DOCX_PARSE_BLOCKED", "ZIP_BOMB"}


@dataclass(slots=True)
class JobRecord:
    id: int
    doc_id: uuid.UUID
    job_type: str
    payload: dict[str, Any]
    attempts: int
    tenant_id: str
    trace_id: str
    actor: ActorEnvelope | None = None


class LeaseLostError(Exception):
    """Raised when a worker can no longer maintain a lease."""


class PoisonJobError(Exception):
    """Raised when a job is marked as poison and should not be retried."""


class BaseJobRepository(ABC):
    @abstractmethod
    def lease_job(self, now: datetime, worker_id: str, lease_seconds: int) -> JobRecord | None:
        raise NotImplementedError

    @abstractmethod
    def mark_completed(self, job_id: int) -> None:
        raise NotImplementedError

    @abstractmethod
    def reschedule(self, job_id: int, attempts: int, next_run: datetime, fail_reason: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def mark_failed(self, job_id: int, attempts: int, fail_reason: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def touch_lease(self, job_id: int, worker_id: str, leased_until: datetime, now: datetime) -> bool:
        raise NotImplementedError

    @abstractmethod
    def mark_poisoned(self, job: JobRecord, worker_id: str, fail_reason: str) -> None:
        raise NotImplementedError


class PostgresJobRepository(BaseJobRepository):
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def lease_job(self, now: datetime, worker_id: str, lease_seconds: int) -> JobRecord | None:
        session = self._session_factory()
        job_row: JobRecord | None = None
        try:
            if hasattr(session, "_store"):
                job_row = self._lease_job_memory(session, now, worker_id, lease_seconds)
                return job_row
            with session.begin():
                stmt = (
                    sa.select(
                        models.jobs.c.id,
                        models.jobs.c.doc_id,
                        models.jobs.c.job_type,
                        models.jobs.c.payload,
                        models.jobs.c.tenant_id,
                        models.jobs.c.trace_id,
                        models.jobs.c.attempts,
                    )
                    .where(models.jobs.c.status.in_(("pending", "leased")))
                    .where(sa.or_(models.jobs.c.run_at.is_(None), models.jobs.c.run_at <= now))
                    .where(sa.or_(models.jobs.c.leased_until.is_(None), models.jobs.c.leased_until <= now))
                    .order_by(models.jobs.c.priority.desc(), models.jobs.c.id.asc())
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                row = session.execute(stmt).mappings().first()
                if not row:
                    return None

                lease_deadline = now + timedelta(seconds=lease_seconds)
                session.execute(
                    sa.update(models.jobs)
                    .where(models.jobs.c.id == row["id"])
                    .values(
                        status="leased",
                        leased_until=lease_deadline,
                        worker_id=worker_id,
                        fail_reason=None,
                    )
                )

                payload = dict(row["payload"] or {})
                tenant_id = row.get("tenant_id") or payload.get("tenant_id") or "unknown"
                trace_val = row.get("trace_id")
                trace_id = str(trace_val or payload.get("trace_id") or row["doc_id"])
                actor_context = coerce_actor_envelope(payload.get("actor"))
                self._insert_audit(
                    session=session,
                    tenant_id=tenant_id,
                    actor=f"worker:{worker_id}",
                    action="job_leased",
                    trace_id=trace_id,
                    doc_id=str(row["doc_id"]),
                    job_id=int(row["id"]),
                    job_type=row["job_type"],
                    actor_context=actor_context,
                )

                job_row = JobRecord(
                    id=int(row["id"]),
                    doc_id=row["doc_id"],
                    job_type=row["job_type"],
                    payload=payload,
                    attempts=int(row["attempts"] or 0),
                    tenant_id=tenant_id,
                    trace_id=trace_id,
                    actor=actor_context,
                )
        finally:
            session.close()

        if job_row:
            logger.info("job_leased", job_id=job_row.id, job_type=job_row.job_type)
        return job_row

    def _lease_job_memory(
        self,
        session: Any,
        now: datetime,
        worker_id: str,
        lease_seconds: int,
    ) -> JobRecord | None:
        jobs = session._store.jobs  # type: ignore[attr-defined]
        eligible = [
            job
            for job in jobs
            if job.get("status") in {"pending", "leased"}
            and (job.get("run_at") is None or job.get("run_at") <= now)
            and (job.get("leased_until") is None or job.get("leased_until") <= now)
        ]
        if not eligible:
            return None
        job = sorted(eligible, key=lambda item: (-int(item.get("priority", 0) or 0), item["id"]))[0]
        payload = dict(job.get("payload") or {})
        tenant_id = job.get("tenant_id") or payload.get("tenant_id") or "unknown"
        trace_id = str(job.get("trace_id") or payload.get("trace_id") or job["doc_id"])
        actor_context = coerce_actor_envelope(payload.get("actor"))
        job["status"] = "leased"
        job["leased_until"] = now + timedelta(seconds=lease_seconds)
        job["worker_id"] = worker_id
        job["fail_reason"] = None
        self._insert_audit(
            session=session,
            tenant_id=tenant_id,
            actor=f"worker:{worker_id}",
            action="job_leased",
            trace_id=trace_id,
            doc_id=str(job["doc_id"]),
            job_id=job["id"],
            job_type=job["job_type"],
            actor_context=actor_context,
        )
        return JobRecord(
            id=job["id"],
            doc_id=job["doc_id"],
            job_type=job["job_type"],
            payload=payload,
            attempts=int(job.get("attempts") or 0),
            tenant_id=tenant_id,
            trace_id=trace_id,
            actor=actor_context,
        )

    def mark_completed(self, job_id: int) -> None:
        session = self._session_factory()
        try:
            with session.begin():
                session.execute(
                    sa.update(models.jobs)
                    .where(models.jobs.c.id == job_id)
                    .values(
                        status="completed",
                        leased_until=None,
                        worker_id=None,
                        fail_reason=None,
                    )
                )
        finally:
            session.close()

    def reschedule(self, job_id: int, attempts: int, next_run: datetime, fail_reason: str) -> None:
        session = self._session_factory()
        try:
            with session.begin():
                session.execute(
                    sa.update(models.jobs)
                    .where(models.jobs.c.id == job_id)
                    .values(
                        status="pending",
                        attempts=attempts,
                        run_at=next_run,
                        leased_until=None,
                        worker_id=None,
                        fail_reason=fail_reason,
                    )
                )
        finally:
            session.close()

    def mark_failed(self, job_id: int, attempts: int, fail_reason: str) -> None:
        session = self._session_factory()
        try:
            with session.begin():
                session.execute(
                    sa.update(models.jobs)
                    .where(models.jobs.c.id == job_id)
                    .values(
                        status="failed",
                        attempts=attempts,
                        leased_until=None,
                        worker_id=None,
                        fail_reason=fail_reason,
                    )
                )
        finally:
            session.close()

    def touch_lease(self, job_id: int, worker_id: str, leased_until: datetime, now: datetime) -> bool:
        session = self._session_factory()
        affected = 0
        try:
            with session.begin():
                result = session.execute(
                    sa.update(models.jobs)
                    .where(models.jobs.c.id == job_id)
                    .where(models.jobs.c.worker_id == worker_id)
                    .where(models.jobs.c.status == "leased")
                    .where(models.jobs.c.leased_until >= now)
                    .values(leased_until=leased_until)
                )
                affected = getattr(result, "rowcount", 0)
        finally:
            session.close()
        return bool(affected)

    def mark_poisoned(self, job: JobRecord, worker_id: str, fail_reason: str) -> None:
        session = self._session_factory()
        try:
            with session.begin():
                session.execute(
                    sa.update(models.jobs)
                    .where(models.jobs.c.id == job.id)
                    .values(
                        status="failed_poison",
                        attempts=job.attempts + 1,
                        leased_until=None,
                        worker_id=None,
                        fail_reason=fail_reason,
                    )
                )
                actor_context = job.actor or coerce_actor_envelope(job.payload.get("actor"))
                self._insert_audit(
                    session=session,
                    tenant_id=job.tenant_id,
                    actor=f"worker:{worker_id}",
                    action="job_failed_poison",
                    trace_id=job.trace_id,
                    doc_id=str(job.doc_id),
                    job_id=job.id,
                    job_type=job.job_type,
                    actor_context=actor_context,
                )
        finally:
            session.close()

    @staticmethod
    def _insert_audit(
        *,
        session: Session,
        tenant_id: str,
        actor: str,
        action: str,
        trace_id: str,
        doc_id: str,
        job_id: int,
        job_type: str,
        actor_context: ActorEnvelope | None,
    ) -> None:
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id=tenant_id,
                actor=actor,
                action=action,
                obj_type="document",
                obj_id=trace_id,
                data=audit_data_with_actor(
                    {"doc_id": doc_id, "job_id": job_id, "job_type": job_type},
                    actor_context,
                ),
            )
        )


class JobWorker:
    def __init__(
        self,
        session_factory: sessionmaker[Session] | None,
        *,
        poll_seconds: float = POLL_SECONDS,
        max_attempts: int = MAX_ATTEMPTS,
        retry_delay_seconds: int = RETRY_DELAY_SECONDS,
        max_backoff_seconds: int = MAX_BACKOFF_SECONDS,
        lease_seconds: int = LEASE_SECONDS,
        heartbeat_seconds: int = HEARTBEAT_SECONDS,
        http_timeout: float = HTTP_TIMEOUT,
        toolgate_url: str = TOOLGATE_URL,
        toolgate_token: str = TOOLGATE_TOKEN,
        worker_id: str | None = None,
        worker_actor_id: str | None = None,
        clock: Callable[[], datetime] | None = None,
        rand: random.Random | None = None,
        repository: BaseJobRepository | None = None,
    ) -> None:
        if repository is None:
            if session_factory is None:  # pragma: no cover - defensive guard
                raise ValueError("session_factory required when repository is not provided")
            repository = PostgresJobRepository(session_factory)

        self._repo = repository
        self._poll_seconds = poll_seconds
        self._max_attempts = max(1, max_attempts)
        self._retry_delay = max(1, retry_delay_seconds)
        self._max_backoff = max_backoff_seconds
        self._lease_seconds = max(5, lease_seconds)
        self._heartbeat_seconds = max(0, heartbeat_seconds)
        self._http_timeout = http_timeout
        self._toolgate_url = toolgate_url.rstrip("/")
        self._toolgate_token = toolgate_token
        self._worker_id = worker_id or os.getenv("WORKER_ID") or f"{socket.gethostname()}-{os.getpid()}"
        self._worker_actor_id = (worker_actor_id or WORKER_ACTOR_ID).strip() or WORKER_ACTOR_ID
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._rand = rand or random.Random()
        self._jitter_factor = max(0.0, JITTER_FACTOR)
        self._poison_codes = set(POISON_REASON_CODES)
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    async def run_forever(self) -> None:
        logger.info(
            "worker_started",
            worker_id=self._worker_id,
            poll_seconds=self._poll_seconds,
            max_attempts=self._max_attempts,
            lease_seconds=self._lease_seconds,
        )
        while not self._stopped:
            processed = await self.process_once()
            if not processed:
                await asyncio.sleep(self._poll_seconds)
        logger.info("worker_stopped", worker_id=self._worker_id)

    async def process_once(self) -> bool:
        now = self._clock()
        try:
            job = self._repo.lease_job(now, self._worker_id, self._lease_seconds)
        except Exception as exc:  # pragma: no cover - defensive guard
            logger.exception("job_acquire_failed", error=str(exc))
            return False

        if not job:
            return False

        await self._process_job(job)
        return True

    async def _process_job(self, job: JobRecord) -> None:
        try:
            await self._run_with_heartbeat(job)
        except PoisonJobError as exc:
            self._repo.mark_poisoned(job, self._worker_id, str(exc))
            logger.error(
                "job_failed_poison",
                job_id=job.id,
                job_type=job.job_type,
                reason=str(exc),
            )
        except LeaseLostError as exc:
            logger.warning("lease_expired", job_id=job.id, job_type=job.job_type, error=str(exc))
            self._handle_failure(job, exc)
            logger.warning("job_timeout_requeue", job_id=job.id, job_type=job.job_type)
        except Exception as exc:
            self._handle_failure(job, exc)
        else:
            self._repo.mark_completed(job.id)
            logger.info("job_completed", job_id=job.id, job_type=job.job_type)

    async def _run_job_handler(self, job: JobRecord) -> None:
        if job.job_type == "leshiy_vet":
            await self._process_leshiy_job(job)
            return
        await self._process_pipeline_job(job)

    async def _run_with_heartbeat(self, job: JobRecord) -> None:
        if self._heartbeat_seconds <= 0:
            await self._run_job_handler(job)
            return

        process_task = asyncio.create_task(self._run_job_handler(job))
        heartbeat_task = asyncio.create_task(self._heartbeat_loop(job))

        done, _ = await asyncio.wait({process_task, heartbeat_task}, return_when=asyncio.FIRST_COMPLETED)
        if heartbeat_task in done:
            exc = heartbeat_task.exception()
            process_task.cancel()
            with suppress(asyncio.CancelledError):
                await process_task
            if exc and not isinstance(exc, asyncio.CancelledError):
                raise exc
        else:
            if process_task.exception():
                heartbeat_task.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat_task
                raise process_task.exception()
            heartbeat_task.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat_task
            await process_task

    async def _heartbeat_loop(self, job: JobRecord) -> None:
        while not self._stopped:
            await asyncio.sleep(self._heartbeat_seconds)
            now = self._clock()
            leased_until = now + timedelta(seconds=self._lease_seconds)
            try:
                touched = self._repo.touch_lease(job.id, self._worker_id, leased_until, now)
            except Exception as exc:  # pragma: no cover - defensive logging
                logger.warning("lease_touch_error", job_id=job.id, error=str(exc))
                touched = False
            if not touched:
                logger.warning("lease_extend_miss", job_id=job.id, worker_id=self._worker_id)
                raise LeaseLostError("lease_expired")
            logger.info("lease_extend_count", job_id=job.id, worker_id=self._worker_id, leased_until=leased_until.isoformat())

    async def _call_toolgate(
        self,
        *,
        job_type: str,
        tenant_id: str,
        trace_id: str,
        payload: dict[str, Any],
        actor_id: str,
    ) -> dict[str, Any]:
        url = f"{self._toolgate_url}/v1/jobs/execute"
        headers = {"X-Service-Token": self._toolgate_token}
        body = {
            "job_type": job_type,
            "trace_id": trace_id,
            "tenant_id": tenant_id,
            "payload": payload,
            "actor_id": actor_id,
        }
        async with httpx.AsyncClient(timeout=self._http_timeout) as client:
            response = await client.post(url, json=body, headers=headers)
            if response.status_code == 404:
                try:
                    error_payload = response.json()
                except ValueError:
                    error_payload = {}
                if (error_payload or {}).get("error") == "job_type_not_routable":
                    raise PoisonJobError("job_type_not_routable")
            response.raise_for_status()
        try:
            result = response.json()
        except ValueError as exc:
            raise RuntimeError("toolgate_invalid_response") from exc
        if not result.get("ok"):
            error = result.get("error") or "toolgate_error"
            raise RuntimeError(f"toolgate_error:{error}")
        return result

    async def _process_leshiy_job(self, job: JobRecord) -> None:
        doc_id = str(job.doc_id)
        tenant_id = job.tenant_id or job.payload.get("tenant_id")
        if not tenant_id:
            raise ValueError("leshiy_vet payload missing doc_id or tenant_id")
        actor_payload = job.actor or coerce_actor_envelope(job.payload.get("actor"))

        logger.info(
            "tool_call_started",
            job_id=job.id,
            doc_id=doc_id,
            job_type=job.job_type,
        )
        request_payload: dict[str, Any] = {"tenant_id": tenant_id, "doc_id": doc_id}
        if actor_payload:
            request_payload["actor"] = actor_payload
        actor_id = self._resolve_tool_actor(actor_payload)
        try:
            result = await self._call_toolgate(
                job_type=job.job_type,
                tenant_id=tenant_id,
                trace_id=job.trace_id,
                payload=request_payload,
                actor_id=actor_id,
            )
        except httpx.HTTPStatusError as exc:
            reason = self._poison_reason_from_http_error(exc)
            if reason:
                raise PoisonJobError(reason) from exc
            raise
        payload = result.get("data") or {}
        if not isinstance(payload, dict):
            payload = {"raw": payload}
        poison_reason = self._poison_reason_from_payload(payload)
        if poison_reason:
            raise PoisonJobError(poison_reason)
        resolved_tool = result.get("tool_name") or job.job_type
        logger.info(
            "tool_call_finished",
            job_id=job.id,
            doc_id=doc_id,
            job_type=job.job_type,
            tool_name=resolved_tool,
            status_code=result.get("status_code"),
        )

    async def _process_pipeline_job(self, job: JobRecord) -> None:
        tenant_id = job.tenant_id or job.payload.get("tenant_id")
        if not tenant_id:
            raise ValueError("job payload missing tenant_id")
        actor_payload = job.actor or coerce_actor_envelope(job.payload.get("actor"))
        actor_id = self._resolve_tool_actor(actor_payload)
        try:
            result = await self._call_toolgate(
                job_type=job.job_type,
                tenant_id=tenant_id,
                trace_id=job.trace_id,
                payload=job.payload,
                actor_id=actor_id,
            )
        except httpx.HTTPStatusError as exc:
            reason = self._poison_reason_from_http_error(exc)
            if reason:
                raise PoisonJobError(reason) from exc
            raise
        logger.info(
            "toolgate_pipeline_job_completed",
            job_id=job.id,
            job_type=job.job_type,
            pipeline_name=result.get("pipeline_name"),
            status_code=result.get("status_code"),
        )

    def _handle_failure(self, job: JobRecord, error: Exception) -> None:
        attempts = job.attempts + 1
        fail_reason = str(error)[:500]
        if attempts >= self._max_attempts:
            self._repo.mark_failed(job.id, attempts, fail_reason)
            logger.error(
                "job_failed_permanently",
                job_id=job.id,
                job_type=job.job_type,
                attempts=attempts,
                error=fail_reason,
            )
            return

        delay = min(self._retry_delay * (2 ** (attempts - 1)), self._max_backoff)
        jitter_window = delay * self._jitter_factor
        jitter = self._rand.uniform(0, jitter_window) if jitter_window > 0 else 0.0
        next_run = self._clock() + timedelta(seconds=delay + jitter)
        self._repo.reschedule(job.id, attempts, next_run, fail_reason)
        logger.warning(
            "job_retry_scheduled",
            job_id=job.id,
            job_type=job.job_type,
            attempts=attempts,
            next_run=next_run.isoformat(),
            error=fail_reason,
        )

    def _poison_reason_from_payload(self, payload: dict[str, Any]) -> str | None:
        reason_code = payload.get("reason_code")
        if isinstance(reason_code, str) and reason_code in self._poison_codes:
            return reason_code
        return None

    def _resolve_tool_actor(self, actor_payload: ActorEnvelope | None) -> str:
        if actor_payload:
            actor_id = actor_payload.get("actor_id")
            actor_type = actor_payload.get("actor_type")
            if actor_id and actor_type in {"app", "integration", "service"}:
                return actor_id
        return self._worker_actor_id

    def _poison_reason_from_http_error(self, exc: httpx.HTTPStatusError) -> str | None:
        try:
            body = exc.response.json()
        except ValueError:
            body = None
        candidates: list[str] = []
        if isinstance(body, dict):
            detail = body.get("detail") or body.get("error")
            if isinstance(detail, str):
                candidates.append(detail)
        if not candidates:
            candidates.append(exc.response.text or "")
        for candidate in candidates:
            for code in self._poison_codes:
                if code and code in candidate:
                    return code
        return None


async def main() -> None:
    session_factory = get_sessionmaker(os.getenv("DATABASE_URL"))
    worker = JobWorker(session_factory)
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _handle_signal(signame: str) -> None:
        logger.info("worker_signal_received", signal=signame)
        worker.stop()
        stop_event.set()

    for signame in ("SIGINT", "SIGTERM"):
        try:
            loop.add_signal_handler(getattr(signal, signame), _handle_signal, signame)
        except NotImplementedError:  # pragma: no cover - platform limitation
            signal.signal(getattr(signal, signame), lambda *_: _handle_signal(signame))

    worker_task = asyncio.create_task(worker.run_forever())
    await stop_event.wait()
    await worker_task


if __name__ == "__main__":  # pragma: no cover - script entrypoint
    try:
        asyncio.run(main())
    except KeyboardInterrupt:  # pragma: no cover - graceful shutdown
        logger.info("worker_shutdown")
