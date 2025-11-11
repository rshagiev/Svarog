from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

import httpx
import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.orm import Session, sessionmaker

from services.lib import get_logger
from . import models

logger = get_logger("gateway.ingest")
LESHIY_URL = os.getenv("LESHIY_URL", "http://leshiy:80").rstrip("/")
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


def _fetch_document(session_factory: Callable[[], Session], doc_id: uuid.UUID) -> dict[str, Any]:
    session = session_factory()
    try:
        row = (
            session.execute(
                sa.select(
                    models.documents.c.id,
                    models.documents.c.status,
                    models.documents.c.risk_score,
                    models.documents.c.reason_code,
                    models.documents.c.explanation,
                    models.documents.c.highlights,
                ).where(models.documents.c.id == doc_id)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    if not row:
        raise HTTPException(status_code=404, detail="document_not_found")
    return {
        "id": str(row["id"]),
        "status": row["status"],
        "risk_score": row["risk_score"],
        "reason_code": row["reason_code"],
        "explanation": row["explanation"],
        "highlights": limit_highlights(row["highlights"]),
    }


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


async def _call_leshiy(
    *,
    doc_id: uuid.UUID,
    tenant_id: str,
    session_factory: sessionmaker[Session],
    trace_id: str,
) -> None:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(f"{LESHIY_URL}/vet/{doc_id}", json={"tenant_id": tenant_id})
            response.raise_for_status()
    except httpx.HTTPError as exc:  # pragma: no cover - retried via HTTPException
        session = session_factory()
        try:
            _record_audit(
                session,
                tenant_id=tenant_id,
                actor="gateway",
                action="error_leshiy_call",
                obj_type="document",
                obj_id=trace_id,
                data={"error": str(exc), "doc_id": str(doc_id)},
            )
            session.commit()
        finally:
            session.close()
        logger.exception("leshiy_call_failed", trace_id=trace_id, error=str(exc))
        raise HTTPException(status_code=502, detail="leshiy_unavailable") from exc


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
        _record_duplicate_audit(
            session_factory,
            tenant_id=tenant_id,
            trace_id=trace_id,
            doc_id=existing_doc_id,
            checksum=checksum,
            size=len(content),
        )
        await _call_leshiy(
            doc_id=existing_doc_id,
            tenant_id=tenant_id,
            session_factory=session_factory,
            trace_id=trace_id,
        )
        document_snapshot = _fetch_document(session_factory, existing_doc_id)
        logger.info("ingest_duplicate_rechecked", doc_id=str(existing_doc_id), checksum=checksum)
        return {"trace_id": trace_id, "document": document_snapshot}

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

    job_values = {
        "type": "leshiy_vet",
        "payload": {"doc_id": str(doc_id)},
        "run_at": now,
        "status": "pending",
        "priority": 0,
        "attempts": 0,
        "created_at": now,
    }

    session = session_factory()
    try:
        session.execute(sa.insert(models.document_blobs).values({"doc_id": doc_id, "content": content}))
        session.execute(sa.insert(models.documents).values(doc_values))
        session.execute(sa.insert(models.jobs).values(job_values))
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
        session.commit()
    except Exception as exc:  # pragma: no cover - handled as 500
        session.rollback()
        logger.exception("ingest_failed", trace_id=trace_id, error=str(exc))
        raise HTTPException(status_code=500, detail="ingest_failed") from exc
    finally:
        session.close()

    await _call_leshiy(
        doc_id=doc_id,
        tenant_id=tenant_id,
        session_factory=session_factory,
        trace_id=trace_id,
    )

    document_snapshot = _fetch_document(session_factory, doc_id)

    logger.info(
        "ingest_processed",
        trace_id=trace_id,
        tenant_id=tenant_id,
        checksum=checksum,
        bytes=len(content),
        status=document_snapshot["status"],
    )

    return {"trace_id": trace_id, "document": document_snapshot}
