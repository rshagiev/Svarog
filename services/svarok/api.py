from __future__ import annotations

import os
import hmac
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Form
from fastapi.responses import HTMLResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from prometheus_client import Gauge, CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.orm import Session, sessionmaker

from services.lib import (
    audit_data_with_actor,
    BackpressureSnapshot,
    QueueOverview,
    get_backpressure_snapshot,
    get_build_info,
    get_logger,
    get_queue_overview,
    get_sessionmaker,
)
from . import models

app = FastAPI(title="Svarok Core", version="0.1.0")
logger = get_logger("svarok")
SessionLocal: sessionmaker[Session] = get_sessionmaker(os.getenv("DATABASE_URL"))
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "dev-admin")
_BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(_BASE_DIR / "templates"))

_policy_gauge = Gauge("svarok_policies_loaded", "Loaded policy count")
BATCH_REQUEUE_DEFAULT_LIMIT = 1000
BATCH_REQUEUE_MAX_LIMIT = 5000
BATCH_REQUEUE_CHUNK_SIZE = 1000
OPS_ACTOR_HEADER = "X-Ops-Actor"
UI_ACTOR_HEADER = "X-Actor-Id"
DEFAULT_OPS_ACTOR_ID = os.getenv("OPS_ACTOR_ID", "ops-admin")
DEFAULT_UI_ACTOR_ID = os.getenv("UI_ACTOR_ID", "ui-admin")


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
    trace_id: str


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
    trace_id: str | None = None


class JobsClearResponse(BaseModel):
    status: str = "ok"
    deleted: int


class QueueOpsTenant(BaseModel):
    tenant_id: str
    pending: int
    leased: int
    total: int


class QueueOpsResponse(BaseModel):
    counts: dict[str, int]
    queue_depth_total: int
    oldest_pending_age_seconds: int | None
    top_tenants: list[QueueOpsTenant]
    tenant: QueueOpsTenant | None = None


class BatchRequeueResponse(BaseModel):
    status: str
    requeued: int
    job_ids: list[int]
    trace_ids: list[str] = Field(default_factory=list)


class BatchRequeueDryRunResponse(BaseModel):
    status: str
    matched: int
    would_requeue: int


def _actor_payload(actor_id: str, actor_type: str) -> dict[str, str]:
    normalized = actor_id.strip() if actor_id else ""
    if not normalized:
        normalized = DEFAULT_OPS_ACTOR_ID if actor_type == "ops" else DEFAULT_UI_ACTOR_ID
    return {"actor_id": normalized, "actor_type": actor_type}


def _ops_actor(request: Request | None = None) -> dict[str, str]:
    header_value = (request.headers.get(OPS_ACTOR_HEADER) if request else None) or ""
    return _actor_payload(header_value, "ops")


def _ui_actor(request: Request | None = None) -> dict[str, str]:
    header_value = (request.headers.get(UI_ACTOR_HEADER) if request else None) or ""
    return _actor_payload(header_value, "human")


def _require_admin(x_admin_token: str | None = Header(default=None, alias="X-Admin-Token")) -> None:
    expected = (ADMIN_TOKEN or "").strip()
    provided = (x_admin_token or "").strip()
    if not expected or not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="forbidden")


def _require_admin_or_bypass(x_admin_token: str | None = Header(default=None, alias="X-Admin-Token")) -> None:
    if (os.getenv("SVAROK_UNSAFE_PUBLIC_OPS") or "").strip() == "1":
        return
    _require_admin(x_admin_token)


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


def _load_job_for_requeue(
    session: Session,
    job_id: int,
    allowed_statuses: tuple[str, ...],
    conflict_detail: str,
) -> dict[str, Any]:
    row = (
        session.execute(
            sa.select(
                models.jobs.c.id,
                models.jobs.c.status,
                models.jobs.c.doc_id,
                models.jobs.c.job_type,
                models.jobs.c.payload,
                models.jobs.c.tenant_id,
                models.jobs.c.trace_id,
            )
            .where(models.jobs.c.id == job_id)
            .with_for_update()
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="not_found")
    row_dict = dict(row)
    if row_dict["status"] not in allowed_statuses:
        raise HTTPException(status_code=409, detail=conflict_detail)
    return row_dict


def _prepare_job_payload(session: Session, row: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    payload = dict(row.get("payload") or {})
    doc_id = str(row["doc_id"])
    payload.setdefault("doc_id", doc_id)
    tenant_id = row.get("tenant_id") or payload.get("tenant_id")
    if not tenant_id:
        tenant_row = (
            session.execute(sa.select(models.documents.c.tenant_id).where(models.documents.c.id == row["doc_id"]))
            .mappings()
            .first()
        )
        tenant_id = (tenant_row or {}).get("tenant_id") or "unknown"
    payload["tenant_id"] = tenant_id
    trace_value = row.get("trace_id") or payload.get("trace_id") or doc_id
    payload["trace_id"] = str(trace_value)
    return payload, tenant_id, str(trace_value)


def _apply_requeue_update(session: Session, job_id: int, payload: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc)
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


def _insert_requeue_audit(
    session: Session,
    *,
    tenant_id: str,
    actor: str,
    job_id: int,
    doc_id: str,
    job_type: str,
    trace_id: str,
    actor_context: dict[str, str],
) -> None:
    session.execute(
        sa.insert(models.audit_log).values(
            tenant_id=tenant_id,
            actor=actor,
            action="job_requeued",
            obj_type="document",
            obj_id=trace_id,
            data=audit_data_with_actor(
                {"doc_id": doc_id, "job_id": job_id, "job_type": job_type},
                actor_context,
            ),
        )
    )


def _fetch_requeue_candidates(
    session: Session,
    statuses: tuple[str, ...],
    since: datetime | None,
    *,
    fetch_limit: int,
    for_update: bool,
) -> list[dict[str, Any]]:
    stmt = (
        sa.select(
            models.jobs.c.id,
            models.jobs.c.doc_id,
            models.jobs.c.job_type,
            models.jobs.c.payload,
            models.jobs.c.created_at,
            models.jobs.c.tenant_id,
            models.jobs.c.trace_id,
        )
        .where(_status_clause(statuses))
        .order_by(models.jobs.c.id.asc())
        .limit(fetch_limit)
    )
    if since:
        stmt = stmt.where(models.jobs.c.created_at >= since)
    if for_update:
        stmt = stmt.with_for_update(skip_locked=True)
    return session.execute(stmt).mappings().all()


def _count_requeue_candidates(
    session: Session,
    statuses: tuple[str, ...],
    tenant: str | None,
    since: datetime | None,
) -> int:
    offset = 0
    total = 0
    chunk_size = BATCH_REQUEUE_CHUNK_SIZE
    while True:
        stmt = (
            sa.select(
                models.jobs.c.id,
                models.jobs.c.doc_id,
                models.jobs.c.job_type,
                models.jobs.c.payload,
            )
            .where(_status_clause(statuses))
            .order_by(models.jobs.c.id.asc())
            .limit(chunk_size)
            .offset(offset)
        )
        if since:
            stmt = stmt.where(models.jobs.c.created_at >= since)
        rows = session.execute(stmt).mappings().all()
        if not rows:
            break
        for row in rows:
            _, tenant_id, _ = _prepare_job_payload(session, row)
            if tenant and tenant_id != tenant:
                continue
            total += 1
        if len(rows) < chunk_size:
            break
        offset += chunk_size
    return total


def _status_clause(statuses: tuple[str, ...]) -> sa.ClauseElement:
    if not statuses:
        return sa.literal(False)
    if len(statuses) == 1:
        return models.jobs.c.status == statuses[0]
    return sa.or_(*[models.jobs.c.status == status for status in statuses])


def _record_requeue_attempt(
    session: Session,
    *,
    tenant: str | None,
    action: str,
    include_poison: bool,
    limit: int,
    extra: dict[str, Any],
    trace_ids: list[str] | None = None,
    actor_context: dict[str, str],
) -> None:
    payload = {"tenant": tenant, "include_poison": include_poison, "limit": limit}
    payload.update(extra)
    if trace_ids is not None:
        payload["trace_ids"] = trace_ids
    session.execute(
        sa.insert(models.audit_log).values(
            tenant_id=tenant or "ops",
            actor="admin",
            action=action,
            obj_type="job",
            obj_id="batch",
            data=audit_data_with_actor(payload, actor_context),
        )
    )


def _queue_tenant_payload(tenant_id: str, pending: int, leased: int) -> QueueOpsTenant:
    return QueueOpsTenant(tenant_id=tenant_id, pending=pending, leased=leased, total=pending + leased)


def _parse_since_value(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


@app.get("/health")
async def health() -> dict[str, Any]:  # pragma: no cover - trivial
    return {"status": "ok", "service": "svarok", "build": get_build_info()}


@app.get("/metrics")
def metrics() -> Response:  # pragma: no cover - trivial
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/policies")
async def list_policies() -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.policies.c.id.label("policy_id"),
                models.policies.c.key.label("policy_key"),
                models.policy_versions.c.id.label("version_id"),
                models.policy_versions.c.version,
                models.policy_versions.c.is_active,
            )
            .select_from(
                models.policies.join(models.policy_versions, models.policy_versions.c.policy_id == models.policies.c.id)
            )
            .order_by(models.policies.c.key.asc(), models.policy_versions.c.version.desc())
        )
        rows = session.execute(stmt).mappings().all()
    finally:
        session.close()
    _policy_gauge.set(len(rows))
    return [
        {
            "policy_id": str(row["policy_id"]),
            "policy_key": row["policy_key"],
            "version": int(row["version"]),
            "version_id": str(row["version_id"]),
            "is_active": bool(row["is_active"]),
        }
        for row in rows
    ]


@app.get("/replay/{trace_id}", response_model=ReplayResponse, dependencies=[Depends(_require_admin_or_bypass)])
async def replay(trace_id: str) -> ReplayResponse:
    try:
        trace_uuid = uuid.UUID(trace_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="invalid_trace_id") from exc

    session: Session = SessionLocal()
    try:
        job_row = (
            session.execute(
                sa.select(models.jobs.c.doc_id)
                .where(models.jobs.c.trace_id == trace_uuid)
                .order_by(models.jobs.c.id.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        doc_uuid = (job_row or {}).get("doc_id") or trace_uuid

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


@app.get("/jobs/stats", response_model=JobStatsResponse, dependencies=[Depends(_require_admin_or_bypass)])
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


@app.get("/jobs/recent", response_model=JobsRecentResponse, dependencies=[Depends(_require_admin_or_bypass)])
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
                models.jobs.c.trace_id,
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
                trace_id=str(row.get("trace_id") or row["doc_id"]),
            )
        )
    logger.info(
        "jobs_recent_loaded",
        status=status.value if status else None,
        count=len(items),
    )
    return JobsRecentResponse(items=items)


@app.get(
    "/ops/queue",
    response_model=QueueOpsResponse,
    dependencies=[Depends(_require_admin)],
)
async def ops_queue_summary(
    tenant: str | None = Query(default=None),
) -> QueueOpsResponse:
    overview: QueueOverview = get_queue_overview(SessionLocal, models.jobs, top_n=10)
    tenant_payload = None
    if tenant:
        snapshot: BackpressureSnapshot = get_backpressure_snapshot(SessionLocal, models.jobs, tenant)
        tenant_payload = _queue_tenant_payload(tenant, snapshot.tenant_pending, snapshot.tenant_leased)

    top_tenants = [
        _queue_tenant_payload(entry.tenant_id, entry.pending, entry.leased)
        for entry in overview.top_tenants
    ]

    return QueueOpsResponse(
        counts=overview.counts,
        queue_depth_total=overview.queue_depth_total,
        oldest_pending_age_seconds=overview.oldest_pending_age_seconds,
        top_tenants=top_tenants,
        tenant=tenant_payload,
    )


@app.get(
    "/ops",
    response_class=HTMLResponse,
    dependencies=[Depends(_require_admin)],
)
async def ops_dashboard(request: Request, tenant: str | None = Query(default=None)) -> HTMLResponse:
    summary = await ops_queue_summary(tenant=tenant)
    context = {
        "request": request,
        "summary": summary,
        "form": {
            "tenant": tenant or "",
            "limit": BATCH_REQUEUE_DEFAULT_LIMIT,
            "include_poison": False,
            "since": "",
        },
        "result": None,
        "result_action": None,
        "max_limit": BATCH_REQUEUE_MAX_LIMIT,
    }
    return templates.TemplateResponse(request, "ops.html", context)


@app.post(
    "/ops",
    response_class=HTMLResponse,
    dependencies=[Depends(_require_admin)],
)
async def ops_dashboard_action(
    request: Request,
    action: str = Form("dry_run"),
    tenant: str = Form(""),
    limit: int = Form(BATCH_REQUEUE_DEFAULT_LIMIT),
    include_poison: bool = Form(False),
    since: str = Form(""),
) -> HTMLResponse:
    tenant_value = tenant.strip()
    dry_run = action != "apply"
    since_dt = _parse_since_value(since.strip())
    safe_limit = max(1, min(limit, BATCH_REQUEUE_MAX_LIMIT))
    actor_context = _ops_actor(request)
    result = await _ops_jobs_requeue_failed_impl(
        tenant=tenant_value or None,
        limit=safe_limit,
        since=since_dt,
        include_poison=include_poison,
        dry_run=dry_run,
        actor_context=actor_context,
    )
    summary = await ops_queue_summary(tenant=tenant_value or None)
    context = {
        "request": request,
        "summary": summary,
        "result": result,
        "result_action": "dry_run" if dry_run else "apply",
        "form": {
            "tenant": tenant_value,
            "limit": safe_limit,
            "include_poison": include_poison,
            "since": since,
        },
        "max_limit": BATCH_REQUEUE_MAX_LIMIT,
    }
    return templates.TemplateResponse(request, "ops.html", context)


@app.post("/jobs/{job_id}/requeue", response_model=JobRequeueResponse, dependencies=[Depends(_require_admin_or_bypass)])
async def jobs_requeue(job_id: int, request: Request) -> JobRequeueResponse:
    session: Session = SessionLocal()
    job_type = None
    doc_id = None
    trace_id = None
    actor_context = _ui_actor(request)
    try:
        with session.begin():
            row = _load_job_for_requeue(session, job_id, ("failed",), "not_failed")
            payload, tenant_id, trace_id = _prepare_job_payload(session, row)
            doc_id = str(row["doc_id"])
            job_type = row["job_type"]
            _apply_requeue_update(session, job_id, payload)
            _insert_requeue_audit(
                session,
                tenant_id=tenant_id,
                actor="ui",
                job_id=job_id,
                doc_id=doc_id,
                job_type=job_type,
                trace_id=trace_id,
                actor_context=actor_context,
            )
    finally:
        session.close()

    logger.info("job_requeued", job_id=job_id, job_type=job_type, doc_id=doc_id, trace_id=trace_id)
    return JobRequeueResponse(status="pending", id=job_id, trace_id=trace_id)


@app.post("/jobs/clear", response_model=JobsClearResponse, dependencies=[Depends(_require_admin_or_bypass)])
async def jobs_clear(request: Request) -> JobsClearResponse:
    session: Session = SessionLocal()
    deleted_count = 0
    actor_context = _ui_actor(request)
    try:
        with session.begin():
            job_ids = session.execute(sa.select(models.jobs.c.id)).scalars().all()
            deleted_count = len(job_ids)
            session.execute(sa.delete(models.jobs))
            session.execute(
                sa.insert(models.audit_log).values(
                    tenant_id="ops",
                    actor="ui",
                    action="jobs_cleared",
                    obj_type="queue",
                    obj_id="jobs",
                    data=audit_data_with_actor({"deleted": deleted_count}, actor_context),
                )
            )
    finally:
        session.close()
    logger.info("jobs_queue_cleared", deleted=deleted_count)
    return JobsClearResponse(deleted=deleted_count)


@app.post(
    "/ops/job/{job_id}/requeue",
    response_model=JobRequeueResponse,
    dependencies=[Depends(_require_admin)],
)
async def ops_job_requeue(job_id: int, request: Request) -> JobRequeueResponse:
    session: Session = SessionLocal()
    job_type = None
    doc_id = None
    trace_id = None
    actor_context = _ops_actor(request)
    try:
        with session.begin():
            row = _load_job_for_requeue(session, job_id, ("failed", "leased", "pending"), "not_requeueable")
            payload, tenant_id, trace_id = _prepare_job_payload(session, row)
            doc_id = str(row["doc_id"])
            job_type = row["job_type"]
            _apply_requeue_update(session, job_id, payload)
            _insert_requeue_audit(
                session,
                tenant_id=tenant_id,
                actor="ops",
                job_id=job_id,
                doc_id=doc_id,
                job_type=job_type,
                trace_id=trace_id,
                actor_context=actor_context,
            )
    finally:
        session.close()

    logger.info("ops_job_requeued", job_id=job_id, job_type=job_type, doc_id=doc_id, trace_id=trace_id)
    return JobRequeueResponse(status="pending", id=job_id, trace_id=trace_id)


@app.post(
    "/ops/jobs/requeue-failed",
    response_model=BatchRequeueResponse | BatchRequeueDryRunResponse,
    dependencies=[Depends(_require_admin)],
)
async def ops_jobs_requeue_failed(
    request: Request,
    tenant: str | None = Query(default=None),
    limit: int = Query(default=BATCH_REQUEUE_DEFAULT_LIMIT, ge=1),
    since: datetime | None = Query(default=None),
    include_poison: bool = Query(default=False),
    dry_run: bool = Query(default=False),
) -> BatchRequeueResponse | BatchRequeueDryRunResponse:
    return await _ops_jobs_requeue_failed_impl(
        tenant=tenant,
        limit=limit,
        since=since,
        include_poison=include_poison,
        dry_run=dry_run,
        actor_context=_ops_actor(request),
    )


async def _ops_jobs_requeue_failed_impl(
    *,
    tenant: str | None,
    limit: int,
    since: datetime | None,
    include_poison: bool,
    dry_run: bool,
    actor_context: dict[str, str],
) -> BatchRequeueResponse | BatchRequeueDryRunResponse:
    session: Session = SessionLocal()
    job_ids: list[int] = []
    trace_ids: list[str] = []
    statuses_list = ["failed"]
    if include_poison:
        statuses_list.append("failed_poison")
    statuses = tuple(statuses_list)
    cap = min(limit, BATCH_REQUEUE_MAX_LIMIT)

    try:
        if dry_run:
            matched = _count_requeue_candidates(session, statuses, tenant, since)
            would_requeue = min(matched, cap)
            session.rollback()
            with session.begin():
                _record_requeue_attempt(
                    session,
                    tenant=tenant,
                    action="jobs_requeue_dry_run",
                    include_poison=include_poison,
                    limit=cap,
                    extra={
                        "matched": matched,
                        "would_requeue": would_requeue,
                        "since": since.isoformat() if since else None,
                    },
                    actor_context=actor_context,
                )
            logger.info(
                "ops_jobs_batch_dry_run",
                matched=matched,
                would_requeue=would_requeue,
                tenant=tenant,
                include_poison=include_poison,
            )
            return BatchRequeueDryRunResponse(status="dry_run", matched=matched, would_requeue=would_requeue)

        remaining = cap
        while remaining > 0:
            batch_target = min(remaining, BATCH_REQUEUE_CHUNK_SIZE)
            fetch_limit = batch_target if tenant is None else batch_target * 5
            with session.begin():
                rows = _fetch_requeue_candidates(
                    session,
                    statuses,
                    since,
                    fetch_limit=fetch_limit,
                    for_update=True,
                )
                logger.info(
                    "ops_jobs_batch_candidates",
                    fetched=len(rows),
                    include_poison=include_poison,
                    tenant=tenant,
                )
                batch_ids: list[int] = []
                batch_traces: list[str] = []
                for row in rows:
                    if len(batch_ids) >= batch_target:
                        break
                    payload, tenant_id, trace_id = _prepare_job_payload(session, row)
                    if tenant and tenant_id != tenant:
                        continue
                    job_id = int(row["id"])
                    _apply_requeue_update(session, job_id, payload)
                    _insert_requeue_audit(
                        session,
                        tenant_id=tenant_id,
                        actor="ops",
                        job_id=job_id,
                        doc_id=str(row["doc_id"]),
                        job_type=row["job_type"],
                        trace_id=trace_id,
                        actor_context=actor_context,
                    )
                    batch_ids.append(job_id)
                    batch_traces.append(trace_id)
                if not batch_ids:
                    break
                job_ids.extend(batch_ids)
                trace_ids.extend(batch_traces)
                remaining -= len(batch_ids)

        with session.begin():
            _record_requeue_attempt(
                session,
                tenant=tenant,
                action="jobs_requeue",
                include_poison=include_poison,
                limit=cap,
                extra={
                    "requeued": len(job_ids),
                    "job_ids": job_ids,
                    "since": since.isoformat() if since else None,
                },
                trace_ids=trace_ids,
                actor_context=actor_context,
            )
    finally:
        session.close()

    logger.info(
        "ops_jobs_batch_requeued",
        count=len(job_ids),
        tenant=tenant,
        include_poison=include_poison,
    )
    return BatchRequeueResponse(status="ok", requeued=len(job_ids), job_ids=job_ids, trace_ids=trace_ids)


@app.get(
    "/ops/doc/{doc_id}/download",
    dependencies=[Depends(_require_admin)],
)
async def ops_doc_download(doc_id: uuid.UUID, request: Request) -> Response:
    session: Session = SessionLocal()
    content: bytes | None = None
    mime_type = "application/octet-stream"
    actor_context = _ops_actor(request)
    try:
        row = (
            session.execute(
                sa.select(
                    models.documents.c.id,
                    models.documents.c.tenant_id,
                    models.documents.c.status,
                    models.documents.c.mime,
                ).where(models.documents.c.id == doc_id)
            )
            .mappings()
            .first()
        )
        blob_row = (
            session.execute(
                sa.select(models.document_blobs.c.content).where(models.document_blobs.c.doc_id == doc_id)
            )
            .mappings()
            .first()
        )
        if not row or not blob_row:
            raise HTTPException(status_code=404, detail="not_found")
        if row["status"] not in {"quarantine", "failed"}:
            raise HTTPException(status_code=403, detail="doc_not_quarantined")
        content = blob_row["content"]
        mime_type = row["mime"] or "application/octet-stream"
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id=row["tenant_id"],
                actor="ops",
                action="doc_downloaded",
                obj_type="document",
                obj_id=str(doc_id),
                data=audit_data_with_actor({"status": row["status"]}, actor_context),
            )
        )
        session.commit()
    except HTTPException:
        session.rollback()
        raise
    finally:
        session.close()

    headers = {"Content-Disposition": f'attachment; filename=\"{doc_id}.bin\"'}
    return Response(content=content or b"", media_type=mime_type, headers=headers)
