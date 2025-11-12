from __future__ import annotations

import base64
import binascii
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import mimetypes
import sqlalchemy as sa
import threading
import time

mimetypes.add_type(
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".docx",
    strict=False,
)

from fastapi import File, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from prometheus_client import Counter, CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.orm import Session, sessionmaker

import httpx

from services.lib import (
    QueueHeaderMetrics,
    QueueOverview,
    get_logger,
    get_sessionmaker,
    get_build_info,
    get_queue_header_metrics,
    get_queue_overview,
)
from . import models
from .ingest import (
    MAX_UPLOAD_MB,
    IngestThrottledError,
    ensure_supported_mime,
    ingest_document,
    limit_highlights,
)

app = FastAPI(title="Svarok Gateway", version="0.1.0")
logger = get_logger("gateway")
SessionLocal: sessionmaker[Session] = get_sessionmaker(os.getenv("DATABASE_URL"))
SVAROK_URL = os.getenv("SVAROK_URL", "http://svarok:80").rstrip("/")
SVAROK_TIMEOUT = float(os.getenv("GATEWAY_SVAROK_TIMEOUT", "5"))

_BASE_DIR = Path(__file__).resolve().parent
_UI_DIR = _BASE_DIR / "ui"
templates = Jinja2Templates(directory=str(_UI_DIR / "templates"))
app.mount("/ui/static", StaticFiles(directory=str(_UI_DIR / "static")), name="ui_static")

_ingest_counter = Counter("ingest_requests_total", "Total ingest requests", ["service"])
_gateway_counter = _ingest_counter.labels(service="gateway")


class TokenBucketLimiter:
    def __init__(self, rate_per_sec: float, burst: int, ttl_seconds: int = 120) -> None:
        self.rate = rate_per_sec
        self.burst = float(burst)
        self.ttl = ttl_seconds
        self._buckets: dict[str, dict[str, float]] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        expired = [key for key, data in self._buckets.items() if now - data["updated"] > self.ttl]
        for key in expired:
            self._buckets.pop(key, None)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            bucket = self._buckets.get(key)
            if not bucket:
                bucket = {"tokens": self.burst, "updated": now}
            else:
                elapsed = max(0.0, now - bucket["updated"])
                bucket["tokens"] = min(self.burst, bucket["tokens"] + elapsed * self.rate)
                bucket["updated"] = now
            if bucket["tokens"] < 1:
                self._buckets[key] = bucket
                return False
            bucket["tokens"] -= 1
            self._buckets[key] = bucket
            return True


_status_limiter = TokenBucketLimiter(rate_per_sec=5.0, burst=10, ttl_seconds=120)


class HealthResponse(BaseModel):
    status: str = Field(default="ok")
    service: str = Field(default="gateway")
    build: dict[str, str] = Field(default_factory=get_build_info)


class QueueTenant(BaseModel):
    tenant_id: str
    pending: int
    leased: int
    total: int


class StatusResponse(BaseModel):
    generated_at: datetime
    ingest_1h: int
    quarantine_1h: int
    p95_ms: float
    decided_1h: int
    errors_1h: int
    queue_depth_total: int = 0
    queue_depth_by_tenant: list[QueueTenant] = Field(default_factory=list)
    oldest_pending_age_seconds: int | None = None


class IngestRequest(BaseModel):
    tenant_id: str
    source: str
    mime: str
    content_base64: str


class IngestResponse(BaseModel):
    doc_id: str
    trace_id: str
    status: str


def _detect_mime(upload: UploadFile) -> str:
    if upload.content_type and upload.content_type != "application/octet-stream":
        return upload.content_type

    if upload.filename:
        guessed, _ = mimetypes.guess_type(upload.filename)
        if guessed:
            return guessed
    return "application/octet-stream"


def _format_generated_at(value: Any) -> tuple[str, str]:
    """
    Returns a compact timestamp for UI while keeping the original ISO string for tooltips.
    """
    if isinstance(value, datetime):
        dt = value
    else:
        dt = None
        raw = str(value)
        if raw:
            normalized = raw.replace("Z", "+00:00")
            try:
                dt = datetime.fromisoformat(normalized)
            except ValueError:
                dt = None

    if not dt:
        compact = str(value)
        return compact, compact

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)

    iso_value = dt.isoformat().replace("+00:00", "Z")
    compact_value = dt.strftime("%d.%m.%Y %H:%M:%S UTC")
    return iso_value, compact_value


def _fetch_dashboard_metrics() -> dict[str, Any] | None:
    queue_overview = get_queue_overview(SessionLocal, models.jobs)
    session: Session = SessionLocal()
    try:
        row = session.execute(sa.text("SELECT * FROM kpi_realtime")).mappings().first()
    finally:
        session.close()

    if not row:
        return None

    iso_generated_at, compact_generated_at = _format_generated_at(row["generated_at"])
    queue_entries = _parse_queue_entries(row.get("queue_depth_by_tenant"), queue_overview.serialize_top_tenants())
    queue_depth_total = _coerce_int(row.get("queue_depth_total"), queue_overview.queue_depth_total) or 0
    oldest_pending_age = _coerce_int(row.get("oldest_pending_age_seconds"), queue_overview.oldest_pending_age_seconds)

    return {
        "generated_at": compact_generated_at,
        "generated_at_iso": iso_generated_at,
        "ingest_1h": row["ingest_1h"],
        "quarantine_1h": row["quarantine_1h"],
        "p95_ms": float(row["p95_ms"]),
        "decided_1h": row["decided_1h"],
        "errors_1h": row["errors_1h"],
        "queue_depth_total": queue_depth_total,
        "queue_depth_by_tenant": queue_entries,
        "oldest_pending_age_seconds": oldest_pending_age,
    }


def _queue_payload_for_status(row: dict[str, Any] | None, overview: QueueOverview) -> tuple[int, list[QueueTenant], int | None]:
    fallback_entries = overview.serialize_top_tenants()
    row_entries = None
    if row:
        row_entries = row.get("queue_depth_by_tenant")
    queue_entries = _parse_queue_entries(row_entries, fallback_entries)
    tenants = _build_queue_tenants(queue_entries)
    if not tenants and fallback_entries:
        tenants = _build_queue_tenants(fallback_entries)

    queue_total = _coerce_int(row.get("queue_depth_total") if row else None, overview.queue_depth_total) or 0
    oldest_age = _coerce_int(row.get("oldest_pending_age_seconds") if row else None, overview.oldest_pending_age_seconds)
    return queue_total, tenants, oldest_age


def _fetch_recent_documents(limit: int = 10) -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        size_subquery = (
            sa.select(sa.func.octet_length(models.document_blobs.c.content))
            .where(models.document_blobs.c.doc_id == models.documents.c.id)
            .scalar_subquery()
        )
        rows = (
            session.execute(
                sa.select(
                    models.documents.c.id,
                    models.documents.c.created_at,
                    models.documents.c.status,
                    models.documents.c.reason_code,
                    models.documents.c.mime,
                    sa.func.coalesce(size_subquery, 0).label("size"),
                )
                .order_by(models.documents.c.created_at.desc())
                .limit(limit)
            )
            .mappings()
            .all()
        )
    finally:
        session.close()

    documents: list[dict[str, Any]] = []
    for row in rows:
        created_at = row["created_at"]
        documents.append(
            {
                "id": str(row["id"]),
                "created_at": created_at.strftime("%Y-%m-%d %H:%M:%S") if isinstance(created_at, datetime) else str(created_at),
                "status": row["status"],
                "reason_code": row["reason_code"],
                "mime": row["mime"],
                "size": int(row["size"] or 0),
            }
        )
    return documents


async def _fetch_queue_stats() -> dict[str, Any] | None:
    async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
        return await _svarok_get(client, "/jobs/stats")


def _parse_queue_entries(value: Any, fallback: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(value, list):
        entries = [entry for entry in value if isinstance(entry, dict)]
        if entries:
            return entries
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            decoded = None
        if isinstance(decoded, list):
            entries = [entry for entry in decoded if isinstance(entry, dict)]
            if entries:
                return entries
    return fallback


def _build_queue_tenants(entries: list[dict[str, Any]]) -> list[QueueTenant]:
    tenants: list[QueueTenant] = []
    for entry in entries:
        try:
            tenant_id = str(entry.get("tenant_id") or "unknown")
            pending = int(entry.get("pending") or 0)
            leased = int(entry.get("leased") or 0)
            total = int(entry.get("total") or (pending + leased))
        except (TypeError, ValueError):
            continue
        tenants.append(QueueTenant(tenant_id=tenant_id, pending=pending, leased=leased, total=total))
    return tenants


def _coerce_int(value: Any, default: int | None = None) -> int | None:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _queue_header_snapshot(tenant_id: str) -> QueueHeaderMetrics:
    try:
        return get_queue_header_metrics(SessionLocal, models.jobs, models.audit_log, tenant_id)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("queue_header_metrics_failed", tenant_id=tenant_id, error=str(exc))
        return QueueHeaderMetrics(tenant_pending=0, processing_rate_eps=None, eta_seconds=-1)


def make_ingest_response(
    status: str,
    trace_id: str,
    depth: int,
    eta_seconds: int | None,
    *,
    status_code: int,
    extra_headers: dict[str, str] | None = None,
    extra_body: dict[str, Any] | None = None,
) -> JSONResponse:
    headers = dict(extra_headers or {})
    eta_value = eta_seconds if eta_seconds is not None else -1
    headers["X-Queue-Depth"] = str(depth)
    headers["X-Queue-ETA"] = str(eta_value)
    headers["X-Trace-Id"] = trace_id
    body = {"status": status, "trace_id": trace_id}
    if extra_body:
        body.update(extra_body)
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def _throttled_response(error: IngestThrottledError, tenant_id: str) -> JSONResponse:
    trace_id = str(uuid.uuid4())
    metrics = _queue_header_snapshot(tenant_id)
    headers = {"Retry-After": str(error.retry_after)}
    return make_ingest_response(
        status="throttled",
        trace_id=trace_id,
        depth=metrics.tenant_pending,
        eta_seconds=metrics.eta_seconds,
        status_code=429,
        extra_headers=headers,
    )


async def _svarok_get(
    client: httpx.AsyncClient,
    path: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    try:
        response = await client.get(path, params=params)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "svarok_get_failed",
            path=path,
            status=exc.response.status_code,
            detail=exc.response.text[:200],
        )
    except Exception as exc:  # pragma: no cover - network edge
        logger.warning("svarok_get_error", path=path, error=str(exc))
    return None


def _redirect_with_flash(message: str, level: str) -> RedirectResponse:
    query = urlencode({"flash": message, "level": level})
    return RedirectResponse(url=f"/jobs?{query}", status_code=303)


def _event_data_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(payload or {})
    examples = data.get("examples")
    if isinstance(examples, list):
        data["examples"] = examples[:5]
    return data


def _load_replay_payload(trace_id: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        trace_uuid = uuid.UUID(trace_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Trace ID имеет неверный формат") from exc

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

    doc_payload = None
    if doc_row:
        doc_payload = {
            "id": str(doc_row["id"]),
            "status": doc_row["status"],
            "risk_score": doc_row["risk_score"],
            "reason_code": doc_row["reason_code"],
            "explanation": doc_row["explanation"],
            "highlights": limit_highlights(doc_row["highlights"]),
        }

    event_payload: list[dict[str, Any]] = []
    for row in events:
        event_payload.append(
            {
                "action": row["action"],
                "actor": row["actor"],
                "created_at": row["created_at"].isoformat(),
                "data": _event_data_payload(row["data"]),
            }
        )
    return doc_payload, event_payload


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:  # pragma: no cover - trivial
    return HealthResponse()


async def _probe_internal_service(client: httpx.AsyncClient, service: str) -> dict[str, Any]:  # pragma: no cover - diagnostics
    url = f"http://{service}/health"
    try:
        response = await client.get(url, timeout=2.0)
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            data.setdefault("service", service)
            data.setdefault("status", "ok")
            return data
        return {"service": service, "status": "ok", "details": data}
    except Exception as exc:
        logger.warning("health_probe_failed", service=service, error=str(exc))
        return {"service": service, "status": "error", "error": str(exc)}


@app.get("/health/cluster")
async def health_cluster() -> dict[str, Any]:  # pragma: no cover - diagnostics endpoint
    diagnostics: dict[str, Any] = {
        "gateway": {
            "status": "ok",
            "service": "gateway",
            "build": get_build_info(),
        }
    }
    async with httpx.AsyncClient() as client:
        diagnostics["leshiy"] = await _probe_internal_service(client, "leshiy")
        diagnostics["svarok"] = await _probe_internal_service(client, "svarok")
    return diagnostics


@app.get("/metrics")
def metrics() -> Response:  # pragma: no cover - exercised via Prometheus
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/status", response_model=StatusResponse)
async def status(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    if not _status_limiter.allow(client_ip):
        return JSONResponse(status_code=429, content={"detail": "rate_limited"})

    queue_overview = get_queue_overview(SessionLocal, models.jobs)
    session: Session = SessionLocal()
    try:
        row = session.execute(sa.text("SELECT * FROM kpi_realtime")).mappings().first()
    finally:
        session.close()

    row_data = dict(row) if row else None
    queue_depth_total, queue_tenants, oldest_pending_age = _queue_payload_for_status(row_data, queue_overview)

    if not row_data:
        now = datetime.now(timezone.utc)
        return StatusResponse(
            generated_at=now,
            ingest_1h=0,
            quarantine_1h=0,
            p95_ms=0.0,
            decided_1h=0,
            errors_1h=0,
            queue_depth_total=queue_depth_total,
            queue_depth_by_tenant=queue_tenants,
            oldest_pending_age_seconds=oldest_pending_age,
        )

    return StatusResponse(
        generated_at=row_data["generated_at"],
        ingest_1h=row_data["ingest_1h"],
        quarantine_1h=row_data["quarantine_1h"],
        p95_ms=float(row_data["p95_ms"]),
        decided_1h=row_data["decided_1h"],
        errors_1h=row_data["errors_1h"],
        queue_depth_total=queue_depth_total,
        queue_depth_by_tenant=queue_tenants,
        oldest_pending_age_seconds=oldest_pending_age,
    )


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    kpi = _fetch_dashboard_metrics()
    documents = _fetch_recent_documents()
    queue_stats = await _fetch_queue_stats()
    context = {"kpi": kpi, "documents": documents, "queue_stats": queue_stats}
    return templates.TemplateResponse(request, "dashboard.html", context)


@app.get("/ingest", response_class=HTMLResponse)
async def ingest_form(request: Request) -> HTMLResponse:
    context = {
        "defaults": {"tenant_id": "demo", "source": "investor_demo"},
        "max_upload_mb": MAX_UPLOAD_MB,
    }
    return templates.TemplateResponse(request, "ingest.html", context)


@app.get("/jobs", response_class=HTMLResponse)
async def jobs_page(request: Request) -> HTMLResponse:
    flash_message = request.query_params.get("flash")
    flash_level = request.query_params.get("level", "info")
    stats: dict[str, Any] | None = None
    failed_payload: dict[str, Any] | None = None
    pending_payload: dict[str, Any] | None = None
    async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
        stats = await _svarok_get(client, "/jobs/stats")
        failed_payload = await _svarok_get(client, "/jobs/recent", params={"status": "failed", "limit": 20})
        pending_payload = await _svarok_get(client, "/jobs/recent", params={"status": "pending", "limit": 20})

    context = {
        "stats": stats,
        "failed_jobs": (failed_payload or {}).get("items", []),
        "pending_jobs": (pending_payload or {}).get("items", []),
        "flash_message": flash_message,
        "flash_level": flash_level,
    }
    return templates.TemplateResponse(request, "jobs.html", context)


@app.post("/jobs/{job_id}/requeue")
async def jobs_requeue_action(job_id: int) -> RedirectResponse:
    try:
        async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
            response = await client.post(f"/jobs/{job_id}/requeue")
    except Exception as exc:  # pragma: no cover - network edge
        logger.error("jobs_requeue_request_failed", job_id=job_id, error=str(exc))
        return _redirect_with_flash("Svarok недоступен, попробуйте позже", "error")

    if response.status_code == 200:
        logger.info("jobs_requeue_ui_success", job_id=job_id)
        return _redirect_with_flash(f"Задача {job_id} возвращена в очередь", "success")
    if response.status_code == 409:
        logger.info("jobs_requeue_ui_conflict", job_id=job_id)
        return _redirect_with_flash("Можно requeue только задачи в статусе failed", "warning")
    if response.status_code == 404:
        logger.info("jobs_requeue_ui_missing", job_id=job_id)
        return _redirect_with_flash("Задача не найдена", "warning")

    logger.error("jobs_requeue_ui_error", job_id=job_id, status=response.status_code, body=response.text[:200])
    return _redirect_with_flash("Svarok вернул ошибку, попробуйте позже", "error")


@app.post("/ingest/upload")
async def ingest_upload(
    tenant_id: str = Form("demo"),
    source: str = Form("investor_demo"),
    document: UploadFile = File(...),
):
    filename = document.filename or "document"
    content = await document.read()
    mime = _detect_mime(document)
    ensure_supported_mime(mime)
    try:
        result = await ingest_document(
            SessionLocal,
            tenant_id=tenant_id.strip() or "demo",
            source=source.strip() or "investor_demo",
            mime=mime,
            content=content,
        )
    except IngestThrottledError as exc:
        raise HTTPException(
            status_code=429,
            detail="ingest_throttled",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    _gateway_counter.inc()
    logger.info("ui_ingest_uploaded", filename=filename, trace_id=result["trace_id"])
    return RedirectResponse(url=f"/replay/{result['doc_id']}", status_code=303)


@app.post("/ingest", response_model=IngestResponse)
async def ingest(payload: IngestRequest) -> JSONResponse:
    try:
        document_bytes = base64.b64decode(payload.content_base64)
    except binascii.Error as exc:
        logger.warning("ingest_invalid_base64")
        raise HTTPException(status_code=400, detail="invalid_base64") from exc

    try:
        result = await ingest_document(
            SessionLocal,
            tenant_id=payload.tenant_id,
            source=payload.source,
            mime=payload.mime,
            content=document_bytes,
        )
    except IngestThrottledError as exc:
        logger.info("ingest_throttled_response", tenant_id=payload.tenant_id, scope=exc.scope)
        return _throttled_response(exc, payload.tenant_id)
    _gateway_counter.inc()
    response = IngestResponse(
        doc_id=result["doc_id"],
        trace_id=result["trace_id"],
        status=result["status"],
    )
    status_code = 202 if result["status"] == "received" else 200
    snapshot = _queue_header_snapshot(payload.tenant_id)
    return make_ingest_response(
        status=response.status,
        trace_id=response.trace_id,
        depth=snapshot.tenant_pending,
        eta_seconds=snapshot.eta_seconds,
        status_code=status_code,
        extra_body={"doc_id": response.doc_id},
    )


@app.get("/replay/{trace_id}", response_class=HTMLResponse, name="ui_replay")
async def replay_page(trace_id: str, request: Request) -> HTMLResponse:
    document, events = _load_replay_payload(trace_id)
    context = {"document": document, "events": events, "trace_id": trace_id}
    return templates.TemplateResponse(request, "replay.html", context)
