from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from typing import Any

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.orm import Session, sessionmaker

from services.lib import ActorEnvelope, audit_data_with_actor, get_logger, get_backpressure_snapshot
from services.lib.queue_metrics import BackpressureSnapshot
from . import models

logger = get_logger("gateway.ingest")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "5"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_PENDING_PER_TENANT = int(os.getenv("MAX_PENDING_PER_TENANT", "100"))
MAX_PENDING_GLOBAL = int(os.getenv("MAX_PENDING_GLOBAL", "10000"))
THROTTLE_RETRY_AFTER_SECONDS = 15
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ALLOWED_MIME_TYPES = {"text/plain", "application/pdf", DOCX_MIME}


class IngestThrottledError(RuntimeError):
    def __init__(self, *, retry_after: int, scope: str, reason: str) -> None:
        super().__init__(reason)
        self.retry_after = max(1, retry_after)
        self.scope = scope


def _compute_retry_after(backlog: int, limit: int) -> int:
    if limit <= 0:
        return THROTTLE_RETRY_AFTER_SECONDS
    overflow = max(0, backlog - limit)
    if overflow <= 0:
        return THROTTLE_RETRY_AFTER_SECONDS
    step = max(1, limit // 10)
    extra = min(overflow // step, 5) * 5
    return min(120, max(5, THROTTLE_RETRY_AFTER_SECONDS + extra))


def _record_throttle_audit(
    session_factory: sessionmaker[Session],
    *,
    tenant_id: str,
    scope: str,
    snapshot: BackpressureSnapshot,
    limit: int,
    actor_context: ActorEnvelope | None,
) -> None:
    session = session_factory()
    try:
        _record_audit(
            session,
            tenant_id=tenant_id,
            actor="gateway",
            action="ingest_throttled",
            obj_type="tenant",
            obj_id=tenant_id,
            data={
                "scope": scope,
                "tenant_backlog": snapshot.tenant_total,
                "tenant_pending": snapshot.tenant_pending,
                "tenant_leased": snapshot.tenant_leased,
                "tenant_limit": limit,
                "pending_global": snapshot.pending_global,
                "leased_global": snapshot.leased_global,
                "global_limit": MAX_PENDING_GLOBAL,
            },
            actor_context=actor_context,
        )
        session.commit()
    except Exception as exc:  # pragma: no cover - audit failures logged
        session.rollback()
        logger.warning(
            "ingest_throttle_audit_failed",
            tenant_id=tenant_id,
            scope=scope,
            error=str(exc),
        )
    finally:
        session.close()


def _enforce_backpressure(
    session_factory: sessionmaker[Session],
    tenant_id: str,
    actor_context: ActorEnvelope | None,
) -> None:
    snapshot = get_backpressure_snapshot(session_factory, models.jobs, tenant_id)
    if MAX_PENDING_PER_TENANT > 0 and snapshot.tenant_total > MAX_PENDING_PER_TENANT:
        retry_after = _compute_retry_after(snapshot.tenant_total, MAX_PENDING_PER_TENANT)
        _record_throttle_audit(
            session_factory,
            tenant_id=tenant_id,
            scope="tenant",
            snapshot=snapshot,
            limit=MAX_PENDING_PER_TENANT,
            actor_context=actor_context,
        )
        logger.warning(
            "ingest_throttled_tenant",
            tenant_id=tenant_id,
            backlog=snapshot.tenant_total,
            limit=MAX_PENDING_PER_TENANT,
            pending_global=snapshot.pending_global,
        )
        raise IngestThrottledError(retry_after=retry_after, scope="tenant", reason="tenant_backlog_exceeded")

    if MAX_PENDING_GLOBAL > 0 and snapshot.pending_global > MAX_PENDING_GLOBAL:
        retry_after = _compute_retry_after(snapshot.pending_global, MAX_PENDING_GLOBAL)
        _record_throttle_audit(
            session_factory,
            tenant_id=tenant_id,
            scope="global",
            snapshot=snapshot,
            limit=MAX_PENDING_GLOBAL,
            actor_context=actor_context,
        )
        logger.warning(
            "ingest_throttled_global",
            tenant_id=tenant_id,
            pending_global=snapshot.pending_global,
            limit=MAX_PENDING_GLOBAL,
        )
        raise IngestThrottledError(retry_after=retry_after, scope="global", reason="global_backlog_exceeded")


def limit_highlights(highlights: list[dict[str, Any]] | None, limit: int = 5) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for entry in highlights or []:
        items.append(
            {
                "text": entry.get("text", ""),
                "offset": entry.get("offset", 0),
                "length": entry.get("length", len(entry.get("text", "") or "")),
                "type": entry.get("type", "unknown"),
            }
        )
        if len(items) >= limit:
            break
    return items


def ensure_supported_mime(mime: str) -> None:
    if mime not in ALLOWED_MIME_TYPES:
        raise HTTPException(status_code=415, detail="unsupported_mime")


def _build_job_values(
    *,
    doc_id: uuid.UUID,
    tenant_id: str,
    trace_id: str,
    scheduled_at: datetime,
    actor: ActorEnvelope,
) -> dict[str, Any]:
    return {
        "doc_id": doc_id,
        "job_type": "leshiy_vet",
        "trace_id": uuid.UUID(trace_id) if isinstance(trace_id, str) else trace_id,
        "payload": {
            "doc_id": str(doc_id),
            "tenant_id": tenant_id,
            "trace_id": trace_id,
            "actor": actor,
        },
        "run_at": scheduled_at,
        "status": "pending",
        "priority": 0,
        "attempts": 0,
        "created_at": scheduled_at,
    }


def _upsert_job(session: Session, job_values: dict[str, Any]) -> None:
    existing = (
        session.execute(
            sa.select(models.jobs.c.id)
            .where(models.jobs.c.doc_id == job_values["doc_id"])
            .where(models.jobs.c.job_type == job_values["job_type"])
            .limit(1)
        )
        .mappings()
        .first()
    )
    if existing:
        session.execute(
            sa.update(models.jobs)
            .where(models.jobs.c.id == existing["id"])
            .values(
                trace_id=job_values["trace_id"],
                payload=job_values["payload"],
                run_at=job_values["run_at"],
                status="pending",
                priority=job_values["priority"],
                attempts=0,
                leased_until=None,
                worker_id=None,
                fail_reason=None,
            )
        )
    else:
        session.execute(sa.insert(models.jobs).values(job_values))


def _record_job_enqueued(
    session: Session,
    *,
    tenant_id: str,
    trace_id: str,
    doc_id: uuid.UUID,
    job_type: str,
    actor_context: ActorEnvelope | None,
) -> None:
    _record_audit(
        session,
        tenant_id=tenant_id,
        actor="gateway",
        action="job_enqueued",
        obj_type="document",
        obj_id=trace_id,
        data={"doc_id": str(doc_id), "job_type": job_type},
        actor_context=actor_context,
    )


def _save_job(
    session: Session,
    *,
    job_values: dict[str, Any],
    tenant_id: str,
    trace_id: str,
    actor_context: ActorEnvelope | None,
) -> None:
    _upsert_job(session, job_values)
    _record_job_enqueued(
        session,
        tenant_id=tenant_id,
        trace_id=trace_id,
        doc_id=job_values["doc_id"],
        job_type=job_values["job_type"],
        actor_context=actor_context,
    )


def _record_audit(
    session: Session,
    *,
    tenant_id: str,
    actor: str,
    action: str,
    obj_type: str,
    obj_id: str,
    data: dict[str, Any],
    actor_context: ActorEnvelope | None = None,
) -> None:
    session.execute(
        sa.insert(models.audit_log).values(
            tenant_id=tenant_id,
            actor=actor,
            action=action,
            obj_type=obj_type,
            obj_id=obj_id,
            data=audit_data_with_actor(data, actor_context),
        )
    )


def _lookup_document_by_checksum(session_factory: sessionmaker[Session], checksum: str) -> tuple[uuid.UUID | None, str | None]:
    session = session_factory()
    try:
        rows = (
            session.execute(
                sa.select(models.audit_log.c.obj_id, models.audit_log.c.data)
                .where(models.audit_log.c.action == "ingest_received")
                .order_by(models.audit_log.c.id.desc())
            )
            .mappings()
            .all()
        )
    finally:
        session.close()

    for row in rows:
        data = row["data"] or {}
        if data.get("sha256") == checksum and data.get("doc_id"):
            try:
                return uuid.UUID(data["doc_id"]), row["obj_id"]
            except (ValueError, TypeError):
                continue
    return None, None


def _record_duplicate_audit(
    session_factory: sessionmaker[Session],
    *,
    tenant_id: str,
    trace_id: str,
    doc_id: uuid.UUID,
    checksum: str,
    size: int,
    actor_context: ActorEnvelope | None,
) -> None:
    session = session_factory()
    try:
        _record_audit(
            session,
            tenant_id=tenant_id,
            actor="gateway",
            action="duplicate_reingest",
            obj_type="document",
            obj_id=trace_id,
            data={"doc_id": str(doc_id), "sha256": checksum, "size": size},
            actor_context=actor_context,
        )
        session.commit()
    finally:
        session.close()


async def ingest_document(
    session_factory: sessionmaker[Session],
    *,
    tenant_id: str,
    source: str,
    mime: str,
    content: bytes,
    actor: ActorEnvelope,
) -> dict[str, Any]:
    if not content:
        raise HTTPException(status_code=400, detail="empty_document")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"file_too_large_max_{MAX_UPLOAD_MB}mb")
    ensure_supported_mime(mime)
    _enforce_backpressure(session_factory, tenant_id, actor)

    checksum = hashlib.sha256(content).hexdigest()
    existing_doc_id, existing_trace = _lookup_document_by_checksum(session_factory, checksum)
    if existing_doc_id:
        trace_id = existing_trace or str(existing_doc_id)
        now = datetime.now(timezone.utc)
        _record_duplicate_audit(
            session_factory,
            tenant_id=tenant_id,
            trace_id=trace_id,
            doc_id=existing_doc_id,
            checksum=checksum,
            size=len(content),
            actor_context=actor,
        )
        job_values = _build_job_values(
            doc_id=existing_doc_id,
            tenant_id=tenant_id,
            trace_id=trace_id,
            scheduled_at=now,
            actor=actor,
        )
        session = session_factory()
        try:
            _save_job(
                session,
                job_values=job_values,
                tenant_id=tenant_id,
                trace_id=trace_id,
                actor_context=actor,
            )
            session.commit()
        except Exception as exc:  # pragma: no cover - converted to HTTP error
            session.rollback()
            logger.exception(
                "duplicate_job_enqueue_failed",
                trace_id=trace_id,
                doc_id=str(existing_doc_id),
                error=str(exc),
            )
            raise HTTPException(status_code=500, detail="ingest_failed") from exc
        finally:
            session.close()
        logger.info(
            "ingest_duplicate_enqueued",
            doc_id=str(existing_doc_id),
            trace_id=trace_id,
            checksum=checksum,
        )
        return {"doc_id": str(existing_doc_id), "trace_id": trace_id, "status": "rechecking_initiated"}

    doc_id = uuid.uuid4()
    trace_id = str(doc_id)
    now = datetime.now(timezone.utc)

    doc_values = {
        "id": doc_id,
        "tenant_id": tenant_id,
        "source": source,
        "mime": mime,
        "status": "received",
        "risk_score": 0,
        "reason_code": None,
        "explanation": None,
        "highlights": [],
        "created_at": now,
    }

    job_values = _build_job_values(
        doc_id=doc_id,
        tenant_id=tenant_id,
        trace_id=trace_id,
        scheduled_at=now,
        actor=actor,
    )

    session = session_factory()
    try:
        session.execute(sa.insert(models.document_blobs).values({"doc_id": doc_id, "content": content}))
        session.execute(sa.insert(models.documents).values(doc_values))
        _record_audit(
            session,
            tenant_id=tenant_id,
            actor="gateway",
            action="ingest_received",
            obj_type="document",
            obj_id=trace_id,
            data={
                "doc_id": str(doc_id),
                "mime": mime,
                "sha256": checksum,
                "size": len(content),
            },
            actor_context=actor,
        )
        _save_job(
            session,
            job_values=job_values,
            tenant_id=tenant_id,
            trace_id=trace_id,
            actor_context=actor,
        )
        session.commit()
    except Exception as exc:  # pragma: no cover - handled as 500
        session.rollback()
        logger.exception("ingest_failed", trace_id=trace_id, error=str(exc))
        raise HTTPException(status_code=500, detail="ingest_failed") from exc
    finally:
        session.close()

    logger.info(
        "ingest_enqueued",
        trace_id=trace_id,
        tenant_id=tenant_id,
        checksum=checksum,
        bytes=len(content),
        status="received",
    )

    return {"doc_id": str(doc_id), "trace_id": trace_id, "status": "received"}
