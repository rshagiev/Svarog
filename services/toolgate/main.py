from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Deque, Dict
import uuid
from uuid import UUID

import fastjsonschema
import httpx
import sqlalchemy as sa
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, sessionmaker

from services.gateway import models
from services.lib import audit_data_with_actor, get_logger, get_sessionmaker
from services.lib.app_factory import create_basic_app

TOOLGATE_TOKEN = os.getenv("TOOLGATE_TOKEN", "dev-toolgate")
TOOL_INTERNAL_TOKEN = os.getenv("TOOL_INTERNAL_TOKEN", TOOLGATE_TOKEN)
TOOL_CACHE_TTL_SECONDS = float(os.getenv("TOOL_CACHE_TTL_SECONDS", "10"))
TOOL_QPS_DEFAULT = int(os.getenv("TOOL_QPS_DEFAULT", "0"))
TOOL_CONCURRENCY_DEFAULT = int(os.getenv("TOOL_CONCURRENCY_DEFAULT", "0"))

SessionLocal: sessionmaker[Session] = get_sessionmaker(os.getenv("DATABASE_URL"))
app, logger = create_basic_app("toolgate")
_JSON_SCHEMA_FORMATS = {
    "uuid": lambda value: uuid.UUID(str(value))  # raises ValueError if invalid
}


@dataclass(slots=True)
class ToolRecord:
    name: str
    description: str | None
    endpoint_url: str
    http_method: str
    request_schema: dict[str, Any] | None
    timeout_ms: int
    max_retries: int
    retry_backoff_ms: int
    max_concurrency: int
    qps_limit: int
    updated_at: datetime

    @property
    def timeout_seconds(self) -> float:
        return max(0.1, self.timeout_ms / 1000)


@dataclass(slots=True)
class JobRouteRecord:
    job_type: str
    tool_name: str
    enabled: bool
    updated_at: datetime


@dataclass(slots=True)
class CachedTool:
    record: ToolRecord
    fetched_at: float


class _EndpointFormatter(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


class ToolRegistry:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        cache_ttl: float,
        qps_default: int,
        concurrency_default: int,
    ) -> None:
        self._session_factory = session_factory
        self._cache: dict[str, CachedTool] = {}
        self._cache_lock: asyncio.Lock | None = None
        self._cache_ttl = max(1.0, cache_ttl)
        self._qps_default = max(0, qps_default)
        self._concurrency_default = max(0, concurrency_default)

    async def get(self, tool_name: str) -> ToolRecord | None:
        now = time.monotonic()
        entry = self._cache.get(tool_name)
        if entry and now - entry.fetched_at <= self._cache_ttl:
            return entry.record

        lock = self._get_cache_lock()
        async with lock:
            entry = self._cache.get(tool_name)
            now = time.monotonic()
            if entry and now - entry.fetched_at <= self._cache_ttl:
                return entry.record

            record = await asyncio.to_thread(self._load_from_db, tool_name)
            if record is None:
                self._cache.pop(tool_name, None)
                return None

            cached = self._cache.get(tool_name)
            if cached and cached.record.updated_at == record.updated_at:
                cached.fetched_at = time.monotonic()
                cached.record = record
                self._cache[tool_name] = cached
            else:
                self._cache[tool_name] = CachedTool(record=record, fetched_at=time.monotonic())
            return record

    def _load_from_db(self, tool_name: str) -> ToolRecord | None:
        session = self._session_factory()
        try:
            stmt = self._select_tools().where(models.tools.c.name == tool_name)
            row = session.execute(stmt).mappings().first()
            if not row:
                return None
            return self._row_to_record(row)
        finally:
            session.close()

    @staticmethod
    def _resolve_limit(value: Any, fallback: int) -> int:
        try:
            parsed = int(value or 0)
        except (TypeError, ValueError):
            parsed = 0
        return parsed if parsed > 0 else max(0, fallback)

    def _row_to_record(self, row: Dict[str, Any]) -> ToolRecord:
        endpoint = str(row.get("endpoint_url") or "").strip()
        endpoint = endpoint or row["endpoint_url"]
        return ToolRecord(
            name=row["name"],
            description=row.get("description"),
            endpoint_url=endpoint,
            http_method=str(row.get("http_method") or "POST").upper(),
            request_schema=row.get("request_schema"),
            timeout_ms=int(row.get("timeout_ms") or 10000),
            max_retries=max(0, int(row.get("max_retries") or 0)),
            retry_backoff_ms=max(0, int(row.get("retry_backoff_ms") or 0)),
            max_concurrency=self._resolve_limit(row.get("max_concurrency"), self._concurrency_default),
            qps_limit=self._resolve_limit(row.get("qps_limit"), self._qps_default),
            updated_at=row["updated_at"],
        )

    def _select_tools(self) -> sa.Select[Any]:
        return (
            sa.select(
                models.tools.c.name,
                models.tools.c.description,
                models.tools.c.endpoint_url,
                models.tools.c.http_method,
                models.tools.c.request_schema,
                models.tools.c.timeout_ms,
                models.tools.c.max_retries,
                models.tools.c.retry_backoff_ms,
                models.tools.c.max_concurrency,
                models.tools.c.qps_limit,
                models.tools.c.updated_at,
            )
            .where(models.tools.c.enabled.is_(True))
        )

    async def list_all(self) -> list[ToolRecord]:
        return await asyncio.to_thread(self._load_all)

    def _load_all(self) -> list[ToolRecord]:
        session = self._session_factory()
        try:
            rows = session.execute(self._select_tools()).mappings().all()
            return [self._row_to_record(row) for row in rows]
        finally:
            session.close()

    def cache_size(self) -> int:
        return len(self._cache)

    def _get_cache_lock(self) -> asyncio.Lock:
        if self._cache_lock is None:
            self._cache_lock = asyncio.Lock()
        return self._cache_lock


class TokenBucket:
    def __init__(self, rate: int) -> None:
        self.rate = rate
        self.capacity = max(1.0, float(rate))
        self.tokens = self.capacity
        self.last_refill = time.monotonic()

    def consume(self) -> bool:
        now = time.monotonic()
        elapsed = max(0.0, now - self.last_refill)
        if elapsed > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            self.last_refill = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True
        return False


class TokenBucketLimiter:
    def __init__(self) -> None:
        self._buckets: dict[str, TokenBucket] = {}

    def allow(self, tool_name: str, rate: int) -> bool:
        if rate <= 0:
            self._buckets.pop(tool_name, None)
            return True
        bucket = self._buckets.get(tool_name)
        if bucket is None or bucket.rate != rate:
            bucket = TokenBucket(rate)
            self._buckets[tool_name] = bucket
        return bucket.consume()


class ConcurrencyGuard:
    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._lock: asyncio.Lock | None = None

    async def acquire(self, tool_name: str, limit: int) -> bool:
        lock = self._get_lock()
        async with lock:
            current = self._counts.get(tool_name, 0)
            if limit > 0 and current >= limit:
                return False
            self._counts[tool_name] = current + 1
            return True

    async def release(self, tool_name: str) -> None:
        lock = self._get_lock()
        async with lock:
            current = self._counts.get(tool_name, 0)
            if current <= 1:
                self._counts.pop(tool_name, None)
            else:
                self._counts[tool_name] = current - 1

    async def snapshot(self) -> dict[str, int]:
        lock = self._get_lock()
        async with lock:
            return dict(self._counts)

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock


class JobRouter:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    async def get_tool(self, job_type: str) -> tuple[JobRouteRecord | None, ToolRecord | None]:
        return await asyncio.to_thread(self._load_tool, job_type)

    def _load_tool(self, job_type: str) -> tuple[JobRouteRecord | None, ToolRecord | None]:
        session = self._session_factory()
        try:
            stmt = (
                sa.select(
                    models.job_tool_router.c.job_type,
                    models.job_tool_router.c.tool_name,
                    models.job_tool_router.c.enabled,
                    models.job_tool_router.c.updated_at.label("route_updated_at"),
                    models.tools.c.name,
                    models.tools.c.description,
                    models.tools.c.endpoint_url,
                    models.tools.c.http_method,
                    models.tools.c.request_schema,
                    models.tools.c.timeout_ms,
                    models.tools.c.max_retries,
                    models.tools.c.retry_backoff_ms,
                    models.tools.c.max_concurrency,
                    models.tools.c.qps_limit,
                    models.tools.c.updated_at,
                )
                .join(models.tools, models.tools.c.name == models.job_tool_router.c.tool_name)
                .where(models.job_tool_router.c.job_type == job_type)
                .where(models.job_tool_router.c.enabled.is_(True))
                .where(models.tools.c.enabled.is_(True))
                .limit(1)
            )
            row = session.execute(stmt).mappings().first()
            if not row:
                return None, None
            route = JobRouteRecord(
                job_type=row["job_type"],
                tool_name=row["tool_name"],
                enabled=True,
                updated_at=row["route_updated_at"],
            )
            record = ToolRegistry._row_to_record(row)
            return route, record
        finally:
            session.close()

    async def list_routes(self) -> list[JobRouteRecord]:
        return await asyncio.to_thread(self._load_routes)

    def _load_routes(self) -> list[JobRouteRecord]:
        session = self._session_factory()
        try:
            stmt = (
                sa.select(
                    models.job_tool_router.c.job_type,
                    models.job_tool_router.c.tool_name,
                    models.job_tool_router.c.enabled,
                    models.job_tool_router.c.updated_at,
                )
                .order_by(models.job_tool_router.c.job_type.asc())
            )
            rows = session.execute(stmt).mappings().all()
            return [
                JobRouteRecord(
                    job_type=row["job_type"],
                    tool_name=row["tool_name"],
                    enabled=bool(row["enabled"]),
                    updated_at=row["updated_at"],
                )
                for row in rows
            ]
        finally:
            session.close()


@dataclass
class ToolStats:
    calls_ok: int = 0
    calls_err: int = 0
    latencies: Deque[int] = field(default_factory=deque)


class ToolStatsStore:
    def __init__(self, window: int = 64) -> None:
        self._window = window
        self._stats: dict[str, ToolStats] = {}
        self._lock: asyncio.Lock | None = None

    async def record(self, tool_name: str, success: bool, latency_ms: int | None) -> None:
        lock = self._get_lock()
        async with lock:
            stats = self._stats.setdefault(tool_name, ToolStats())
            if success:
                stats.calls_ok += 1
            else:
                stats.calls_err += 1
            if latency_ms is not None:
                stats.latencies.append(latency_ms)
                if len(stats.latencies) > self._window:
                    stats.latencies.popleft()

    async def snapshot(self) -> dict[str, ToolStats]:
        lock = self._get_lock()
        async with lock:
            return {name: ToolStats(calls_ok=stats.calls_ok, calls_err=stats.calls_err, latencies=deque(stats.latencies)) for name, stats in self._stats.items()}

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock


class SchemaValidator:
    def __init__(self) -> None:
        self._compiled: dict[tuple[str, str], Callable[[dict[str, Any]], Any]] = {}
        self._lock: asyncio.Lock | None = None

    async def validate(self, tool: ToolRecord, payload: dict[str, Any]) -> None:
        if not tool.request_schema:
            return
        cache_key = (tool.name, tool.updated_at.isoformat())
        validator = self._compiled.get(cache_key)
        if validator is None:
            lock = self._get_lock()
            async with lock:
                validator = self._compiled.get(cache_key)
                if validator is None:
                    validator = fastjsonschema.compile(tool.request_schema, formats=_JSON_SCHEMA_FORMATS)
                    self._compiled[cache_key] = validator
        validator(payload)

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock


class AuditLogger:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def log(self, *, tenant_id: str, trace_id: str, action: str, data: dict[str, Any]) -> None:
        session = self._session_factory()
        try:
            with session.begin():
                session.execute(
                    sa.insert(models.audit_log).values(
                        tenant_id=tenant_id,
                        actor="toolgate",
                        action=action,
                        obj_type="tool_call",
                        obj_id=trace_id,
                        data=audit_data_with_actor(data, None),
                    )
                )
        except Exception as exc:  # pragma: no cover - audit best-effort
            logger.warning("toolgate_audit_failed", action=action, error=str(exc))
        finally:
            session.close()


def _has_tool_permission(actor_id: UUID, tool_name: str) -> bool:
    session = SessionLocal()
    try:
        stmt = (
            sa.select(models.tool_permissions.c.effect)
            .where(models.tool_permissions.c.actor_id == actor_id)
            .where(models.tool_permissions.c.tool_name == tool_name)
        )
        effects = [str(effect or "").lower() for effect in session.execute(stmt).scalars().all()]
    finally:
        session.close()
    if not effects:
        return False
    if "deny" in effects:
        return False
    return "allow" in effects


class ExecuteRequest(BaseModel):
    tool_name: str = Field(..., min_length=1)
    trace_id: str = Field(..., min_length=1)
    tenant_id: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    actor_id: UUID = Field(...)


class JobExecuteRequest(BaseModel):
    job_type: str = Field(..., min_length=1)
    trace_id: str = Field(..., min_length=1)
    tenant_id: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    actor_id: UUID = Field(...)


class ExecuteResponse(BaseModel):
    ok: bool
    tool_name: str
    job_type: str | None = None
    status_code: int
    latency_ms: int
    data: Any | None = None
    error: str | None = None


registry = ToolRegistry(
    SessionLocal,
    cache_ttl=TOOL_CACHE_TTL_SECONDS,
    qps_default=TOOL_QPS_DEFAULT,
    concurrency_default=TOOL_CONCURRENCY_DEFAULT,
)
job_router = JobRouter(SessionLocal)
limiter = TokenBucketLimiter()
concurrency_guard = ConcurrencyGuard()
stats_store = ToolStatsStore()
schema_validator = SchemaValidator()
audit_logger = AuditLogger(SessionLocal)


def _require_service_token(request: Request) -> None:
    token = request.headers.get("X-Service-Token")
    if token != TOOLGATE_TOKEN:
        raise HTTPException(status_code=403, detail="forbidden")


async def _acquire_limits(tool: ToolRecord) -> str | None:
    acquired = await concurrency_guard.acquire(tool.name, tool.max_concurrency)
    if not acquired:
        return "concurrency"
    allowed = limiter.allow(tool.name, tool.qps_limit)
    if not allowed:
        await concurrency_guard.release(tool.name)
        return "qps"
    return None


async def _call_tool(
    tool: ToolRecord,
    payload: dict[str, Any],
    *,
    trace_id: str,
    tenant_id: str,
) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:
    attempts = 0
    status_code = 0
    error_message: str | None = None
    data: dict[str, Any] | None = None
    backoff = max(0.0, tool.retry_backoff_ms / 1000)
    async with httpx.AsyncClient(timeout=tool.timeout_seconds) as client:
        while True:
            attempts += 1
            try:
                target_url = _resolve_endpoint(tool.endpoint_url, payload)
                response = await client.request(
                    tool.http_method,
                    target_url,
                    json=payload,
                    headers={
                        "X-Trace-Id": trace_id,
                        "X-Tenant-Id": tenant_id,
                        "X-Service-Token": TOOL_INTERNAL_TOKEN,
                    },
                )
                status_code = response.status_code
                if 200 <= status_code < 300:
                    try:
                        data = response.json()
                    except ValueError:
                        data = {"raw": response.text[:512]}
                    return True, status_code, data, None, attempts

                error_message = response.text[:512] or "tool_error"
                if status_code >= 500 and attempts <= tool.max_retries:
                    await asyncio.sleep(backoff if backoff > 0 else 0)
                    backoff = backoff * 2 if backoff > 0 else 0
                    continue
                return False, status_code, data, error_message, attempts
            except httpx.RequestError as exc:
                error_message = str(exc)
                if attempts <= tool.max_retries:
                    await asyncio.sleep(backoff if backoff > 0 else 0)
                    backoff = backoff * 2 if backoff > 0 else 0
                    continue
                return False, status_code, None, error_message, attempts


def _short_tool_payload(payload: dict[str, Any]) -> str | None:
    doc_id = payload.get("doc_id")
    if doc_id is None:
        return None
    return str(doc_id)


def _resolve_endpoint(template: str, payload: dict[str, Any]) -> str:
    if "{" not in template:
        return template
    safe_payload = {key: str(value) for key, value in payload.items()}
    formatter = _EndpointFormatter(safe_payload)
    return template.format_map(formatter)


async def _execute_tool_request(
    body: ExecuteRequest,
    *,
    job_type: str | None = None,
    tool_override: ToolRecord | None = None,
) -> JSONResponse:
    payload = dict(body.payload or {})
    tool = tool_override or await registry.get(body.tool_name)
    if not tool:
        raise HTTPException(status_code=404, detail="tool_not_found")

    has_access = await asyncio.to_thread(_has_tool_permission, body.actor_id, tool.name)
    if not has_access:
        doc_id = _short_tool_payload(payload)
        audit_logger.log(
            tenant_id=body.tenant_id,
            trace_id=body.trace_id,
            action="tool_call_denied",
            data={
                "tool_name": tool.name,
                "tenant_id": body.tenant_id,
                "trace_id": body.trace_id,
                "doc_id": doc_id,
                "actor_id": str(body.actor_id),
                "reason": "permission_denied",
                "job_type": job_type,
            },
        )
        logger.warning(
            "tool_call_denied",
            tool_name=tool.name,
            tenant_id=body.tenant_id,
            trace_id=body.trace_id,
            actor_id=str(body.actor_id),
            job_type=job_type,
        )
        content = {
            "ok": False,
            "tool_name": tool.name,
            "error": "permission_denied",
            "status_code": 403,
        }
        if job_type:
            content["job_type"] = job_type
        return JSONResponse(status_code=403, content=content)

    try:
        await schema_validator.validate(tool, payload)
    except fastjsonschema.JsonSchemaException as exc:
        raise HTTPException(status_code=422, detail="invalid_payload") from exc

    limit_reason = await _acquire_limits(tool)
    if limit_reason:
        logger.warning(
            "tool_rate_limited",
            tool_name=tool.name,
            reason=limit_reason,
            trace_id=body.trace_id,
            job_type=job_type,
        )
        await stats_store.record(tool.name, False, None)
        content = {
            "ok": False,
            "tool_name": tool.name,
            "error": "rate_limited",
            "reason": limit_reason,
            "status_code": 429,
        }
        if job_type:
            content["job_type"] = job_type
        return JSONResponse(status_code=429, content=content)

    limits_acquired = True
    started_at = time.monotonic()
    doc_id = _short_tool_payload(payload)
    audit_logger.log(
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        action="tool_call_started",
        data={
            "tool_name": tool.name,
            "tenant_id": body.tenant_id,
            "trace_id": body.trace_id,
            "doc_id": doc_id,
            "attempts": 0,
            "actor_id": str(body.actor_id),
            "job_type": job_type,
        },
    )
    logger.info(
        "tool_call_started",
        tool_name=tool.name,
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        actor_id=str(body.actor_id),
        job_type=job_type,
    )

    try:
        ok, status_code, data, error_message, attempts = await _call_tool(
            tool,
            payload,
            trace_id=body.trace_id,
            tenant_id=body.tenant_id,
        )
    finally:
        if limits_acquired:
            await concurrency_guard.release(tool.name)
    latency_ms = int((time.monotonic() - started_at) * 1000)
    await stats_store.record(tool.name, ok, latency_ms)

    envelope = ExecuteResponse(
        ok=ok,
        tool_name=tool.name,
        job_type=job_type,
        status_code=status_code,
        latency_ms=latency_ms,
        data=data if ok else None,
        error=error_message if not ok else None,
    )

    audit_payload = {
        "tool_name": tool.name,
        "tenant_id": body.tenant_id,
        "trace_id": body.trace_id,
        "doc_id": doc_id,
        "latency_ms": latency_ms,
        "status_code": status_code,
        "attempts": attempts,
        "error": envelope.error,
        "actor_id": str(body.actor_id),
        "job_type": job_type,
    }
    if ok:
        audit_logger.log(
            tenant_id=body.tenant_id,
            trace_id=body.trace_id,
            action="tool_call_completed",
            data=audit_payload,
        )
        logger.info(
            "tool_call_completed",
            tool_name=tool.name,
            status_code=status_code,
            latency_ms=latency_ms,
            trace_id=body.trace_id,
            actor_id=str(body.actor_id),
            job_type=job_type,
        )
    else:
        audit_logger.log(
            tenant_id=body.tenant_id,
            trace_id=body.trace_id,
            action="tool_call_failed",
            data=audit_payload,
        )
        logger.warning(
            "tool_call_failed",
            tool_name=tool.name,
            status_code=status_code,
            latency_ms=latency_ms,
            trace_id=body.trace_id,
            error=envelope.error,
            actor_id=str(body.actor_id),
            job_type=job_type,
        )

    status_code_out = 200 if ok else 502
    return JSONResponse(status_code=status_code_out, content=envelope.model_dump(exclude_none=True))


@app.post("/v1/execute", response_model=ExecuteResponse)
async def execute_tool(request: Request, body: ExecuteRequest) -> JSONResponse:
    _require_service_token(request)
    return await _execute_tool_request(body)


@app.post("/v1/jobs/execute", response_model=ExecuteResponse)
async def execute_job(request: Request, body: JobExecuteRequest) -> JSONResponse:
    _require_service_token(request)
    audit_logger.log(
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        action="job_route_started",
        data={"job_type": body.job_type, "actor_id": str(body.actor_id), "tenant_id": body.tenant_id},
    )
    logger.info(
        "job_route_started",
        job_type=body.job_type,
        trace_id=body.trace_id,
        tenant_id=body.tenant_id,
        actor_id=str(body.actor_id),
    )
    route, tool = await job_router.get_tool(body.job_type)
    if not route or not tool:
        reason = "job_type_not_routable"
        audit_logger.log(
            tenant_id=body.tenant_id,
            trace_id=body.trace_id,
            action="job_route_failed",
            data={"job_type": body.job_type, "reason": reason, "actor_id": str(body.actor_id), "tenant_id": body.tenant_id},
        )
        logger.warning(
            "job_route_failed",
            job_type=body.job_type,
            trace_id=body.trace_id,
            tenant_id=body.tenant_id,
            reason=reason,
        )
        content = {
            "ok": False,
            "job_type": body.job_type,
            "tool_name": None,
            "error": reason,
            "status_code": 404,
        }
        return JSONResponse(status_code=404, content=content)

    audit_logger.log(
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        action="job_route_resolved",
        data={"job_type": route.job_type, "tool_name": route.tool_name, "actor_id": str(body.actor_id), "tenant_id": body.tenant_id},
    )
    logger.info(
        "job_route_resolved",
        job_type=route.job_type,
        tool_name=route.tool_name,
        trace_id=body.trace_id,
        tenant_id=body.tenant_id,
    )
    execute_body = ExecuteRequest(
        tool_name=tool.name,
        trace_id=body.trace_id,
        tenant_id=body.tenant_id,
        payload=body.payload,
        actor_id=body.actor_id,
    )
    return await _execute_tool_request(execute_body, job_type=body.job_type, tool_override=tool)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


def _percentile(values: Deque[int], percentile: float) -> int:
    if not values:
        return 0
    sorted_values = sorted(values)
    k = (len(sorted_values) - 1) * percentile
    lower = int(k)
    upper = min(lower + 1, len(sorted_values) - 1)
    if lower == upper:
        return sorted_values[lower]
    frac = k - lower
    return int(sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * frac)


@app.get("/status")
async def status() -> dict[str, Any]:
    inflight = await concurrency_guard.snapshot()
    stats = await stats_store.snapshot()
    records = await registry.list_all()
    routes = await job_router.list_routes()
    tools_snapshot: list[dict[str, Any]] = []
    for record in records:
        stat = stats.get(record.name)
        p95 = _percentile(stat.latencies, 0.95) if stat else 0
        tools_snapshot.append(
            {
                "tool_name": record.name,
                "inflight": inflight.get(record.name, 0),
                "qps_limit": record.qps_limit,
                "max_concurrency": record.max_concurrency,
                "last_updated_at": record.updated_at.isoformat(),
                "calls_ok": stat.calls_ok if stat else 0,
                "calls_err": stat.calls_err if stat else 0,
                "p95_ms": p95,
            }
        )
    return {
        "tools": sorted(tools_snapshot, key=lambda item: item["tool_name"]),
        "cache_size": registry.cache_size(),
        "cache_ttl_seconds": TOOL_CACHE_TTL_SECONDS,
        "job_router": [
            {
                "job_type": route.job_type,
                "tool_name": route.tool_name,
                "enabled": route.enabled,
                "updated_at": route.updated_at.isoformat(),
            }
            for route in routes
        ],
    }
