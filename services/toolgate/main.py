from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Deque, Dict, Literal, Mapping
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
    route_kind: Literal["tool", "pipeline"]
    tool_name: str | None
    pipeline_name: str | None
    enabled: bool
    updated_at: datetime


@dataclass(slots=True)
class PipelineStepRecord:
    id: UUID
    pipeline_id: UUID
    step_order: int
    step_name: str
    tool_name: str
    input_mode: str
    created_at: datetime


@dataclass(slots=True)
class PipelineRecord:
    id: UUID
    name: str
    description: str | None
    enabled: bool
    created_at: datetime
    steps: list[PipelineStepRecord]


@dataclass(slots=True)
class CachedTool:
    record: ToolRecord
    fetched_at: float


class _EndpointFormatter(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


_POLICY_META_FIELDS = ("policy_key", "policy_version", "policy_version_id", "policy_source")


def _extract_policy_metadata(content: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(content, Mapping):
        return {}
    metadata: dict[str, Any] = {}
    for field in _POLICY_META_FIELDS:
        value = content.get(field)
        if value is None:
            inner = content.get("data")
            if isinstance(inner, Mapping):
                value = inner.get(field)
        if value is not None:
            metadata[field] = value
    return metadata


def _attach_policy_metadata(target: dict[str, Any], metadata: Mapping[str, Any]) -> None:
    for key, value in metadata.items():
        target[key] = value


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

    async def resolve_job_route(self, job_type: str) -> JobRouteRecord | None:
        return await asyncio.to_thread(self._load_route, job_type)

    def _load_route(self, job_type: str) -> JobRouteRecord | None:
        session = self._session_factory()
        try:
            stmt = (
                sa.select(
                    models.job_tool_router.c.job_type,
                    models.job_tool_router.c.route_kind,
                    models.job_tool_router.c.tool_name,
                    models.job_tool_router.c.pipeline_name,
                    models.job_tool_router.c.enabled,
                    models.job_tool_router.c.updated_at,
                )
                .where(models.job_tool_router.c.job_type == job_type)
                .limit(1)
            )
            row = session.execute(stmt).mappings().first()
            if not row:
                return None
            return self._row_to_route(row)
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
                    models.job_tool_router.c.route_kind,
                    models.job_tool_router.c.tool_name,
                    models.job_tool_router.c.pipeline_name,
                    models.job_tool_router.c.enabled,
                    models.job_tool_router.c.updated_at,
                )
                .order_by(models.job_tool_router.c.job_type.asc())
            )
            rows = session.execute(stmt).mappings().all()
            return [self._row_to_route(row) for row in rows]
        finally:
            session.close()

    @staticmethod
    def _row_to_route(row: Mapping[str, Any]) -> JobRouteRecord:
        return JobRouteRecord(
            job_type=row["job_type"],
            route_kind=row.get("route_kind") or "tool",
            tool_name=row.get("tool_name"),
            pipeline_name=row.get("pipeline_name"),
            enabled=bool(row.get("enabled", True)),
            updated_at=row["updated_at"],
        )


class PipelineError(Exception):
    """Base class for pipeline loading errors."""


class PipelineNotFoundError(PipelineError):
    """Raised when a pipeline with the requested name is missing."""


class PipelineDisabledError(PipelineError):
    """Raised when a pipeline is disabled."""


class PipelineStepsEmptyError(PipelineError):
    """Raised when a pipeline does not have steps configured."""


class PipelineStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    async def get(self, pipeline_name: str) -> PipelineRecord:
        return await asyncio.to_thread(self._load_pipeline, pipeline_name)

    def _load_pipeline(self, pipeline_name: str) -> PipelineRecord:
        session = self._session_factory()
        try:
            pipeline_row = (
                sa.select(
                    models.pipelines.c.id,
                    models.pipelines.c.name,
                    models.pipelines.c.description,
                    models.pipelines.c.enabled,
                    models.pipelines.c.created_at,
                )
                .where(models.pipelines.c.name == pipeline_name)
                .limit(1)
            )
            row = session.execute(pipeline_row).mappings().first()
            if not row:
                raise PipelineNotFoundError(pipeline_name)
            if not bool(row["enabled"]):
                raise PipelineDisabledError(pipeline_name)
            steps_stmt = (
                sa.select(
                    models.pipeline_steps.c.id,
                    models.pipeline_steps.c.pipeline_id,
                    models.pipeline_steps.c.step_order,
                    models.pipeline_steps.c.step_name,
                    models.pipeline_steps.c.tool_name,
                    models.pipeline_steps.c.input_mode,
                    models.pipeline_steps.c.created_at,
                )
                .where(models.pipeline_steps.c.pipeline_id == row["id"])
                .order_by(models.pipeline_steps.c.step_order.asc())
            )
            steps_rows = session.execute(steps_stmt).mappings().all()
            if not steps_rows:
                raise PipelineStepsEmptyError(pipeline_name)
            return PipelineRecord(
                id=row["id"],
                name=row["name"],
                description=row.get("description"),
                enabled=bool(row["enabled"]),
                created_at=row["created_at"],
                steps=[
                    PipelineStepRecord(
                        id=step["id"],
                        pipeline_id=step["pipeline_id"],
                        step_order=int(step["step_order"]),
                        step_name=step["step_name"],
                        tool_name=step["tool_name"],
                        input_mode=step["input_mode"],
                        created_at=step["created_at"],
                    )
                    for step in steps_rows
                ],
            )
        finally:
            session.close()

    async def list_overview(self) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._list_overview)

    def _list_overview(self) -> list[dict[str, Any]]:
        session = self._session_factory()
        try:
            rows = (
                session.execute(
                    sa.select(
                        models.pipelines.c.id,
                        models.pipelines.c.name,
                        models.pipelines.c.description,
                        models.pipelines.c.enabled,
                        models.pipelines.c.created_at,
                        sa.func.count(models.pipeline_steps.c.id).label("steps"),
                    )
                    .outerjoin(models.pipeline_steps, models.pipeline_steps.c.pipeline_id == models.pipelines.c.id)
                    .group_by(
                        models.pipelines.c.id,
                        models.pipelines.c.name,
                        models.pipelines.c.description,
                        models.pipelines.c.enabled,
                        models.pipelines.c.created_at,
                    )
                    .order_by(models.pipelines.c.name.asc())
                )
                .mappings()
                .all()
            )
            return [dict(row) for row in rows]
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
    tool_name: str | None = None
    job_type: str | None = None
    route_kind: Literal["tool", "pipeline"] = "tool"
    pipeline_name: str | None = None
    pipeline_result: dict[str, Any] | None = None
    status_code: int
    latency_ms: int
    data: Any | None = None
    error: str | None = None


class PipelineStepResult(BaseModel):
    step_order: int
    step_name: str
    tool_name: str
    input_mode: str
    status: Literal["completed", "failed"]
    status_code: int
    output: Any | None = None
    error: str | None = None


class PipelineExecuteRequest(BaseModel):
    trace_id: str = Field(..., min_length=1)
    tenant_id: str = Field(..., min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
    actor_id: UUID = Field(...)


class PipelineExecuteResponse(BaseModel):
    ok: bool
    pipeline_name: str
    trace_id: str
    steps: list[PipelineStepResult]
    final_output: Any | None = None
    error: str | None = None


registry = ToolRegistry(
    SessionLocal,
    cache_ttl=TOOL_CACHE_TTL_SECONDS,
    qps_default=TOOL_QPS_DEFAULT,
    concurrency_default=TOOL_CONCURRENCY_DEFAULT,
)
job_router = JobRouter(SessionLocal)
pipeline_store = PipelineStore(SessionLocal)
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
                error_message = (str(exc) or "").strip() or exc.__class__.__name__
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
    payload, status_code = await _execute_tool_envelope(body, job_type=job_type, tool_override=tool_override)
    return JSONResponse(status_code=status_code, content=payload)


async def _execute_tool_envelope(
    body: ExecuteRequest,
    *,
    job_type: str | None = None,
    tool_override: ToolRecord | None = None,
) -> tuple[dict[str, Any], int]:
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
        return content, 403

    try:
        await schema_validator.validate(tool, payload)
    except fastjsonschema.JsonSchemaException as exc:
        logger.warning(
            "tool_payload_invalid",
            tool_name=tool.name,
            trace_id=body.trace_id,
            reason=str(exc),
            job_type=job_type,
        )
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
        return content, 429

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
        data=data,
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
    metadata = _extract_policy_metadata(envelope.data if envelope else None)
    if metadata:
        audit_payload.update(metadata)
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
    return envelope.model_dump(exclude_none=True), status_code_out


def _pipeline_event_payload(
    pipeline: PipelineRecord,
    body: PipelineExecuteRequest,
) -> dict[str, Any]:
    return {
        "pipeline_id": str(pipeline.id),
        "pipeline_name": pipeline.name,
        "tenant_id": body.tenant_id,
        "trace_id": body.trace_id,
        "actor_id": str(body.actor_id),
    }


def _pipeline_step_payload(
    step: PipelineStepRecord,
    *,
    initial_payload: dict[str, Any],
    previous_output: Any,
) -> dict[str, Any]:
    if step.input_mode == "previous_step_output":
        if isinstance(previous_output, dict):
            logger.debug(
                "pipeline_step_previous_output",
                pipeline_step=step.step_name,
                keys=list(previous_output.keys()),
            )
            return dict(previous_output)
        if previous_output is None:
            return {}
        return {"output": previous_output}
    return dict(initial_payload)


async def lookup_pipeline(pipeline_name: str) -> PipelineRecord:
    return await pipeline_store.get(pipeline_name)


async def execute_pipeline(
    pipeline: PipelineRecord,
    body: PipelineExecuteRequest,
) -> tuple[dict[str, Any], int]:
    audit_payload = _pipeline_event_payload(pipeline, body)
    audit_logger.log(
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        action="pipeline_started",
        data={**audit_payload, "step_count": len(pipeline.steps)},
    )
    logger.info(
        "pipeline_started",
        pipeline_name=pipeline.name,
        trace_id=body.trace_id,
        step_count=len(pipeline.steps),
    )
    initial_payload = dict(body.payload or {})
    previous_output: Any = None
    steps: list[PipelineStepResult] = []
    for step in pipeline.steps:
        step_payload = _pipeline_event_payload(pipeline, body)
        step_payload.update(
            {
                "step_order": step.step_order,
                "step_name": step.step_name,
                "tool_name": step.tool_name,
                "input_mode": step.input_mode,
            }
        )
        audit_logger.log(
            tenant_id=body.tenant_id,
            trace_id=body.trace_id,
            action="pipeline_step_started",
            data=step_payload,
        )
        logger.info(
            "pipeline_step_started",
            pipeline_name=pipeline.name,
            trace_id=body.trace_id,
            step_order=step.step_order,
            tool_name=step.tool_name,
        )
        step_body = ExecuteRequest(
            tool_name=step.tool_name,
            trace_id=body.trace_id,
            tenant_id=body.tenant_id,
            payload=_pipeline_step_payload(step, initial_payload=initial_payload, previous_output=previous_output),
            actor_id=body.actor_id,
        )
        tool = await registry.get(step.tool_name)
        if not tool:
            reason = "tool_not_found"
            step_result = PipelineStepResult(
                step_order=step.step_order,
                step_name=step.step_name,
                tool_name=step.tool_name,
                input_mode=step.input_mode,
                status="failed",
                status_code=404,
                output=None,
                error=reason,
            )
            steps.append(step_result)
            _log_pipeline_failed(pipeline, body, step, reason=reason, status_code=404)
            response = _pipeline_response(pipeline, body, steps, ok=False, final_output=None, error=reason)
            return response, 404
        try:
            content, http_status = await _execute_tool_envelope(step_body, tool_override=tool)
        except HTTPException as exc:
            reason = exc.detail if isinstance(exc.detail, str) else "pipeline_step_error"
            status_code = exc.status_code
            step_result = PipelineStepResult(
                step_order=step.step_order,
                step_name=step.step_name,
                tool_name=step.tool_name,
                input_mode=step.input_mode,
                status="failed",
                status_code=status_code,
                output=None,
                error=str(reason),
            )
            steps.append(step_result)
            _log_pipeline_failed(pipeline, body, step, reason=str(reason), status_code=status_code)
            response = _pipeline_response(pipeline, body, steps, ok=False, final_output=None, error=str(reason))
            return response, status_code

        policy_metadata = _extract_policy_metadata(content)
        inner_data = content.get("data")
        inner_error = content.get("error")
        step_success = bool(content.get("ok"))
        if isinstance(inner_data, dict) and step_success:
            step_success = inner_data.get("ok", True)
            if not inner_error:
                inner_error = inner_data.get("error")
        step_status = "completed" if step_success else "failed"
        step_result = PipelineStepResult(
            step_order=step.step_order,
            step_name=step.step_name,
            tool_name=step.tool_name,
            input_mode=step.input_mode,
            status=step_status,
            status_code=int(content.get("status_code") or http_status),
            output=content.get("data"),
            error=inner_error,
        )
        steps.append(step_result)
        if step_success:
            previous_output = content.get("data")
            completed_payload = dict(step_payload)
            completed_payload.update({"status_code": step_result.status_code})
            if policy_metadata:
                completed_payload.update(policy_metadata)
            audit_logger.log(
                tenant_id=body.tenant_id,
                trace_id=body.trace_id,
                action="pipeline_step_completed",
                data=completed_payload,
            )
            logger.info(
                "pipeline_step_completed",
                pipeline_name=pipeline.name,
                trace_id=body.trace_id,
                step_order=step.step_order,
                tool_name=step.tool_name,
                status_code=step_result.status_code,
            )
            continue

        error_message = step_result.error or "pipeline_step_failed"
        status_code = http_status
        _log_pipeline_failed(
            pipeline,
            body,
            step,
            reason=error_message,
            status_code=status_code,
            policy_metadata=policy_metadata,
        )
        response = _pipeline_response(pipeline, body, steps, ok=False, final_output=None, error=error_message)
        return response, status_code

    final_output = previous_output if pipeline.steps else None
    completed_payload = {**audit_payload, "step_count": len(steps)}
    audit_logger.log(
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        action="pipeline_completed",
        data=completed_payload,
    )
    logger.info(
        "pipeline_completed",
        pipeline_name=pipeline.name,
        trace_id=body.trace_id,
        steps=len(steps),
    )
    response = _pipeline_response(pipeline, body, steps, ok=True, final_output=final_output)
    return response, 200


def _log_pipeline_failed(
    pipeline: PipelineRecord,
    body: PipelineExecuteRequest,
    step: PipelineStepRecord,
    *,
    reason: str,
    status_code: int,
    policy_metadata: Mapping[str, Any] | None = None,
) -> None:
    payload = _pipeline_event_payload(pipeline, body)
    payload.update(
        {
            "reason": reason,
            "status_code": status_code,
            "step_order": step.step_order,
            "step_name": step.step_name,
            "tool_name": step.tool_name,
        }
    )
    if policy_metadata:
        payload.update(policy_metadata)
    audit_logger.log(
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        action="pipeline_failed",
        data=payload,
    )
    logger.warning(
        "pipeline_failed",
        pipeline_name=pipeline.name,
        trace_id=body.trace_id,
        step_order=step.step_order,
        tool_name=step.tool_name,
        reason=reason,
        status_code=status_code,
    )


def _pipeline_response(
    pipeline: PipelineRecord,
    body: PipelineExecuteRequest,
    steps: list[PipelineStepResult],
    *,
    ok: bool,
    final_output: Any,
    error: str | None = None,
) -> dict[str, Any]:
    payload = {
        "ok": ok,
        "pipeline_name": pipeline.name,
        "trace_id": body.trace_id,
        "steps": [step.model_dump(exclude_none=True) for step in steps],
        "final_output": final_output,
    }
    if error:
        payload["error"] = error
    return payload


def _job_route_failure_response(
    body: JobExecuteRequest,
    *,
    reason: str,
    status_code: int,
    route: JobRouteRecord | None = None,
) -> JSONResponse:
    audit_payload = {
        "job_type": body.job_type,
        "reason": reason,
        "actor_id": str(body.actor_id),
        "tenant_id": body.tenant_id,
    }
    if route:
        audit_payload.update(
            {
                "route_kind": route.route_kind,
                "tool_name": route.tool_name,
                "pipeline_name": route.pipeline_name,
            }
        )
    audit_logger.log(
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        action="job_route_failed",
        data=audit_payload,
    )
    logger.warning(
        "job_route_failed",
        job_type=body.job_type,
        trace_id=body.trace_id,
        tenant_id=body.tenant_id,
        reason=reason,
        route_kind=getattr(route, "route_kind", None),
        tool_name=getattr(route, "tool_name", None),
        pipeline_name=getattr(route, "pipeline_name", None),
    )
    payload = {
        "ok": False,
        "job_type": body.job_type,
        "tool_name": route.tool_name if route else None,
        "pipeline_name": route.pipeline_name if route else None,
        "route_kind": route.route_kind if route else None,
        "error": reason,
        "status_code": status_code,
    }
    return JSONResponse(status_code=status_code, content=payload)


def _log_job_route_resolved(body: JobExecuteRequest, route: JobRouteRecord) -> None:
    payload = {
        "job_type": route.job_type,
        "tool_name": route.tool_name,
        "pipeline_name": route.pipeline_name,
        "route_kind": route.route_kind,
        "actor_id": str(body.actor_id),
        "tenant_id": body.tenant_id,
    }
    audit_logger.log(
        tenant_id=body.tenant_id,
        trace_id=body.trace_id,
        action="job_route_resolved",
        data=payload,
    )
    logger.info(
        "job_route_resolved",
        job_type=route.job_type,
        tool_name=route.tool_name,
        pipeline_name=route.pipeline_name,
        route_kind=route.route_kind,
        trace_id=body.trace_id,
        tenant_id=body.tenant_id,
    )


@app.post("/v1/execute", response_model=ExecuteResponse)
async def execute_tool(request: Request, body: ExecuteRequest) -> JSONResponse:
    _require_service_token(request)
    return await _execute_tool_request(body)


@app.post("/v1/pipelines/{pipeline_name}/execute", response_model=PipelineExecuteResponse)
async def execute_pipeline_endpoint(
    request: Request,
    pipeline_name: str,
    body: PipelineExecuteRequest,
) -> JSONResponse:
    _require_service_token(request)
    try:
        pipeline = await lookup_pipeline(pipeline_name)
    except PipelineNotFoundError as exc:
        raise HTTPException(status_code=404, detail="pipeline_not_found") from exc
    except PipelineDisabledError as exc:
        raise HTTPException(status_code=409, detail="pipeline_disabled") from exc
    except PipelineStepsEmptyError as exc:
        raise HTTPException(status_code=409, detail="pipeline_missing_steps") from exc
    payload, status_code = await execute_pipeline(pipeline, body)
    return JSONResponse(status_code=status_code, content=payload)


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
    route = await job_router.resolve_job_route(body.job_type)
    if not route or not route.enabled:
        return _job_route_failure_response(
            body,
            reason="job_type_not_routable",
            status_code=404,
            route=route,
        )

    if route.route_kind == "tool":
        if not route.tool_name:
            return _job_route_failure_response(body, reason="invalid_route", status_code=500, route=route)
        tool = await registry.get(route.tool_name)
        if not tool:
            return _job_route_failure_response(
                body,
                reason="job_type_not_routable",
                status_code=404,
                route=route,
            )
        _log_job_route_resolved(body, route)
        execute_body = ExecuteRequest(
            tool_name=tool.name,
            trace_id=body.trace_id,
            tenant_id=body.tenant_id,
            payload=body.payload,
            actor_id=body.actor_id,
        )
        return await _execute_tool_request(execute_body, job_type=body.job_type, tool_override=tool)

    if route.route_kind == "pipeline":
        pipeline_name = (route.pipeline_name or "").strip()
        if not pipeline_name:
            return _job_route_failure_response(body, reason="invalid_route", status_code=500, route=route)
        try:
            pipeline = await lookup_pipeline(pipeline_name)
        except PipelineNotFoundError:
            return _job_route_failure_response(body, reason="pipeline_not_found", status_code=404, route=route)
        except PipelineDisabledError:
            return _job_route_failure_response(body, reason="pipeline_disabled", status_code=409, route=route)
        except PipelineStepsEmptyError:
            return _job_route_failure_response(body, reason="pipeline_missing_steps", status_code=409, route=route)

        _log_job_route_resolved(body, route)
        pipeline_request = PipelineExecuteRequest(
            trace_id=body.trace_id,
            tenant_id=body.tenant_id,
            payload=body.payload,
            actor_id=body.actor_id,
        )
        started_at = time.monotonic()
        pipeline_payload, pipeline_status = await execute_pipeline(pipeline, pipeline_request)
        latency_ms = int((time.monotonic() - started_at) * 1000)
        envelope = ExecuteResponse(
            ok=bool(pipeline_payload.get("ok")),
            tool_name=None,
            job_type=body.job_type,
            route_kind="pipeline",
            pipeline_name=pipeline.name,
            pipeline_result=pipeline_payload,
            status_code=pipeline_status,
            latency_ms=latency_ms,
            data=pipeline_payload.get("final_output"),
            error=pipeline_payload.get("error"),
        )
        return JSONResponse(status_code=pipeline_status, content=envelope.model_dump(exclude_none=True))

    return _job_route_failure_response(body, reason="route_kind_not_supported", status_code=500, route=route)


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
    pipeline_rows = await pipeline_store.list_overview()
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
    pipelines_snapshot = [
        {
            "pipeline_id": str(row["id"]),
            "pipeline_name": row["name"],
            "description": row.get("description"),
            "enabled": bool(row["enabled"]),
            "step_count": int(row.get("steps") or 0),
            "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        }
        for row in pipeline_rows
    ]
    return {
        "tools": sorted(tools_snapshot, key=lambda item: item["tool_name"]),
        "cache_size": registry.cache_size(),
        "cache_ttl_seconds": TOOL_CACHE_TTL_SECONDS,
        "job_router": [
            {
                "job_type": route.job_type,
                "route_kind": route.route_kind,
                "tool_name": route.tool_name,
                "pipeline_name": route.pipeline_name,
                "enabled": route.enabled,
                "updated_at": route.updated_at.isoformat(),
            }
            for route in routes
        ],
        "pipelines": pipelines_snapshot,
    }
