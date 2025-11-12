from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from typing import Any

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.orm import Session, sessionmaker

from services.lib import get_logger
from . import models

logger = get_logger("gateway.ingest")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "5"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ALLOWED_MIME_TYPES = {"text/plain", "application/pdf", DOCX_MIME}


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


def _build_job_values(*, doc_id: uuid.UUID, tenant_id: str, trace_id: str, scheduled_at: datetime) -> dict[str, Any]:
    return {
        "doc_id": doc_id,
        "job_type": "leshiy_vet",
        "payload": {"doc_id": str(doc_id), "tenant_id": tenant_id, "trace_id": trace_id},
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
) -> None:
    _record_audit(
        session,
        tenant_id=tenant_id,
        actor="gateway",
        action="job_enqueued",
        obj_type="document",
        obj_id=trace_id,
        data={"doc_id": str(doc_id), "job_type": job_type},
    )


def _save_job(
    session: Session,
    *,
    job_values: dict[str, Any],
    tenant_id: str,
    trace_id: str,
) -> None:
    _upsert_job(session, job_values)
    _record_job_enqueued(
        session,
        tenant_id=tenant_id,
        trace_id=trace_id,
        doc_id=job_values["doc_id"],
        job_type=job_values["job_type"],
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
) -> None:
    session.execute(
        sa.insert(models.audit_log).values(
            tenant_id=tenant_id,
            actor=actor,
            action=action,
            obj_type=obj_type,
            obj_id=obj_id,
            data=data,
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
) -> dict[str, Any]:
    if not content:
        raise HTTPException(status_code=400, detail="empty_document")
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"file_too_large_max_{MAX_UPLOAD_MB}mb")
    ensure_supported_mime(mime)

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
        )
        job_values = _build_job_values(doc_id=existing_doc_id, tenant_id=tenant_id, trace_id=trace_id, scheduled_at=now)
        session = session_factory()
        try:
            _save_job(session, job_values=job_values, tenant_id=tenant_id, trace_id=trace_id)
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

    job_values = _build_job_values(doc_id=doc_id, tenant_id=tenant_id, trace_id=trace_id, scheduled_at=now)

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
        )
        _save_job(session, job_values=job_values, tenant_id=tenant_id, trace_id=trace_id)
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
