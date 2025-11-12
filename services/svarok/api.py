from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import sqlalchemy as sa
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from prometheus_client import Gauge, CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.orm import Session, sessionmaker

from services.lib import get_logger, get_sessionmaker, get_build_info
from . import models

app = FastAPI(title="Svarok Core", version="0.1.0")
logger = get_logger("svarok")
SessionLocal: sessionmaker[Session] = get_sessionmaker(os.getenv("DATABASE_URL"))

_policy_gauge = Gauge("svarok_policies_loaded", "Loaded policy count")


class ReplayEvent(BaseModel):
    action: str
    actor: str
    data: dict[str, Any]
    created_at: str


class ReplayResponse(BaseModel):
    trace_id: str
    document: dict[str, Any] | None
    events: list[ReplayEvent]


class JobStatsResponse(BaseModel):
    queued: int = 0
    leased: int = 0
    failed: int = 0
    pending_oldest_age_sec: int | None = None


class JobSummary(BaseModel):
    id: int
    doc_id: str
    job_type: str
    status: str
    attempts: int
    run_at: str | None
    leased_until: str | None
    worker_id: str | None
    fail_reason: str | None
    created_at: str


class JobsRecentResponse(BaseModel):
    items: list[JobSummary]


class JobStatusFilter(str, Enum):
    pending = "pending"
    leased = "leased"
    failed = "failed"
    completed = "completed"


class JobRequeueResponse(BaseModel):
    status: str
    id: int


def _limit_highlights(highlights: list[dict[str, Any]] | None, limit: int = 5) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for entry in highlights or []:
        result.append(
            {
                "text": entry.get("text", ""),
                "offset": entry.get("offset", 0),
                "length": entry.get("length", len(entry.get("text", "") or "")),
                "type": entry.get("type", "unknown"),
            }
        )
        if len(result) >= limit:
            break
    return result


def _event_data_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(payload or {})
    examples = data.get("examples")
    if isinstance(examples, list):
        data["examples"] = examples[:5]
    return data


def _isoformat(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


@app.get("/health")
async def health() -> dict[str, Any]:  # pragma: no cover - trivial
    return {"status": "ok", "service": "svarok", "build": get_build_info()}


@app.get("/metrics")
def metrics() -> Response:  # pragma: no cover - trivial
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/policies")
async def list_policies() -> list[dict[str, str]]:
    session: Session = SessionLocal()
    try:
        rows = (
            session.execute(
                sa.select(models.policy_versions.c.policy_id, models.policy_versions.c.version)
            )
            .mappings()
            .all()
        )
    finally:
        session.close()
    _policy_gauge.set(len(rows))
    return [dict(row) for row in rows]


@app.get("/replay/{trace_id}", response_model=ReplayResponse)
async def replay(trace_id: str) -> ReplayResponse:
    try:
        doc_uuid = uuid.UUID(trace_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="invalid_trace_id") from exc

    session: Session = SessionLocal()
    try:
        events = (
            session.execute(
                sa.select(
                    models.audit_log.c.action,
                    models.audit_log.c.actor,
                    models.audit_log.c.data,
                    models.audit_log.c.created_at,
                )
                .where(models.audit_log.c.obj_id == trace_id)
                .order_by(models.audit_log.c.created_at.asc())
            )
            .mappings()
            .all()
        )
        doc_row = (
            session.execute(
                sa.select(
                    models.documents.c.id,
                    models.documents.c.status,
                    models.documents.c.risk_score,
                    models.documents.c.reason_code,
                    models.documents.c.explanation,
                    models.documents.c.highlights,
                ).where(models.documents.c.id == doc_uuid)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()

    if not events and not doc_row:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} не найден")

    document_payload = None
    if doc_row:
        document_payload = {
            "doc_id": str(doc_row["id"]),
            "status": doc_row["status"],
            "risk_score": doc_row["risk_score"],
            "reason_code": doc_row["reason_code"],
            "explanation": doc_row["explanation"],
            "highlights": _limit_highlights(doc_row["highlights"]),
        }

    event_payload = [
        ReplayEvent(
            action=row["action"],
            actor=row["actor"],
            data=_event_data_payload(row["data"]),
            created_at=row["created_at"].isoformat(),
        )
        for row in events
    ]

    return ReplayResponse(trace_id=trace_id, document=document_payload, events=event_payload)


@app.get("/jobs/stats", response_model=JobStatsResponse)
async def jobs_stats() -> JobStatsResponse:
    session: Session = SessionLocal()
    try:
        row = session.execute(sa.text("SELECT * FROM kpi_jobs_realtime")).mappings().first()
    finally:
        session.close()

    payload = JobStatsResponse()
    if row:
        row = dict(row)
        payload = JobStatsResponse(
            queued=int(row.get("queued") or 0),
            leased=int(row.get("leased") or 0),
            failed=int(row.get("failed") or 0),
            pending_oldest_age_sec=(int(row["pending_oldest_age_sec"]) if row.get("pending_oldest_age_sec") is not None else None),
        )
    logger.info(
        "jobs_stats_rendered",
        queued=payload.queued,
        leased=payload.leased,
        failed=payload.failed,
        pending_oldest_age_sec=payload.pending_oldest_age_sec,
    )
    return payload


@app.get("/jobs/recent", response_model=JobsRecentResponse)
async def jobs_recent(
    status: JobStatusFilter | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
) -> JobsRecentResponse:
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.jobs.c.id,
                models.jobs.c.doc_id,
                models.jobs.c.job_type,
                models.jobs.c.status,
                models.jobs.c.attempts,
                models.jobs.c.run_at,
                models.jobs.c.leased_until,
                models.jobs.c.worker_id,
                models.jobs.c.fail_reason,
                models.jobs.c.created_at,
            )
            .order_by(models.jobs.c.id.desc())
            .limit(limit)
        )
        if status:
            stmt = stmt.where(models.jobs.c.status == status.value)
        rows = session.execute(stmt).mappings().all()
    finally:
        session.close()

    items: list[JobSummary] = []
    for raw in rows:
        row = dict(raw)
        items.append(
            JobSummary(
                id=int(row["id"]),
                doc_id=str(row["doc_id"]),
                job_type=row["job_type"],
                status=row["status"],
                attempts=int(row.get("attempts") or 0),
                run_at=_isoformat(row.get("run_at")),
                leased_until=_isoformat(row.get("leased_until")),
                worker_id=row.get("worker_id"),
                fail_reason=row.get("fail_reason"),
                created_at=_isoformat(row.get("created_at")),
            )
        )
    logger.info(
        "jobs_recent_loaded",
        status=status.value if status else None,
        count=len(items),
    )
    return JobsRecentResponse(items=items)


@app.post("/jobs/{job_id}/requeue", response_model=JobRequeueResponse)
async def jobs_requeue(job_id: int) -> JobRequeueResponse:
    session: Session = SessionLocal()
    job_type = None
    doc_id = None
    try:
        with session.begin():
            row = (
                session.execute(
                    sa.select(
                        models.jobs.c.id,
                        models.jobs.c.status,
                        models.jobs.c.doc_id,
                        models.jobs.c.job_type,
                        models.jobs.c.payload,
                    )
                    .where(models.jobs.c.id == job_id)
                    .with_for_update()
                )
                .mappings()
                .first()
            )
            if not row:
                raise HTTPException(status_code=404, detail="not_found")
            row = dict(row)
            if row["status"] != "failed":
                raise HTTPException(status_code=409, detail="not_failed")

            now = datetime.now(timezone.utc)
            payload = dict(row.get("payload") or {})
            doc_id = str(row["doc_id"])
            payload.setdefault("doc_id", doc_id)
            tenant_id = payload.get("tenant_id")
            if not tenant_id:
                tenant_row = (
                    session.execute(
                        sa.select(models.documents.c.tenant_id).where(models.documents.c.id == row["doc_id"])
                    )
                    .mappings()
                    .first()
                )
                tenant_id = (tenant_row or {}).get("tenant_id") or "unknown"
            payload["tenant_id"] = tenant_id
            payload.setdefault("trace_id", payload.get("trace_id") or doc_id)

            session.execute(
                sa.update(models.jobs)
                .where(models.jobs.c.id == job_id)
                .values(
                    status="pending",
                    attempts=0,
                    run_at=now,
                    leased_until=None,
                    worker_id=None,
                    fail_reason=None,
                    payload=payload,
                )
            )
            job_type = row["job_type"]
            session.execute(
                sa.insert(models.audit_log).values(
                    tenant_id=tenant_id,
                    actor="ui",
                    action="job_requeued",
                    obj_type="job",
                    obj_id=str(job_id),
                    data={"doc_id": doc_id, "job_type": job_type},
                )
            )
    finally:
        session.close()

    logger.info("job_requeued", job_id=job_id, job_type=job_type, doc_id=doc_id)
    return JobRequeueResponse(status="pending", id=job_id)
