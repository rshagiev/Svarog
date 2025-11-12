from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from typing import Any, Callable

import sqlalchemy as sa
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import ColumnElement

from .logging import get_logger

logger = get_logger("queue_metrics")

SessionFactory = Callable[[], Session]


@dataclass(slots=True)
class TenantQueueDepth:
    tenant_id: str
    pending: int
    leased: int

    @property
    def total(self) -> int:
        return self.pending + self.leased

    def asdict(self) -> dict[str, int | str]:
        return {
            "tenant_id": self.tenant_id,
            "pending": self.pending,
            "leased": self.leased,
            "total": self.total,
        }


@dataclass(slots=True)
class BackpressureSnapshot:
    tenant_pending: int
    tenant_leased: int
    pending_global: int
    leased_global: int

    @property
    def tenant_total(self) -> int:
        return self.tenant_pending + self.tenant_leased

    @property
    def queue_depth_total(self) -> int:
        return self.pending_global + self.leased_global


@dataclass(slots=True)
class QueueHeaderMetrics:
    tenant_pending: int
    processing_rate_eps: float | None
    eta_seconds: int

    def as_headers(self) -> dict[str, str]:
        eta_value = self.eta_seconds if self.eta_seconds >= 0 else -1
        return {
            "X-Queue-Depth": str(self.tenant_pending),
            "X-Queue-ETA": str(eta_value),
        }


@dataclass(slots=True)
class QueueOverview:
    counts: dict[str, int]
    queue_depth_total: int
    oldest_pending_age_seconds: int | None
    top_tenants: list[TenantQueueDepth]

    def serialize_top_tenants(self) -> list[dict[str, int | str]]:
        return [tenant.asdict() for tenant in self.top_tenants]


def get_backpressure_snapshot(
    session_factory: SessionFactory,
    jobs_table: sa.Table,
    tenant_id: str,
) -> BackpressureSnapshot:
    session = session_factory()
    try:
        store = getattr(session, "_store", None)
        if store is not None:
            return _backpressure_from_store(store, tenant_id)
        return _backpressure_via_sql(session, jobs_table, tenant_id)
    finally:
        session.close()


def get_queue_overview(
    session_factory: SessionFactory,
    jobs_table: sa.Table,
    *,
    top_n: int = 5,
) -> QueueOverview:
    session = session_factory()
    try:
        store = getattr(session, "_store", None)
        if store is not None:
            return _queue_overview_from_store(store, top_n)
        return _queue_overview_via_sql(session, jobs_table, top_n)
    finally:
        session.close()


def get_queue_header_metrics(
    session_factory: SessionFactory,
    jobs_table: sa.Table,
    audit_log_table: sa.Table,
    tenant_id: str,
    *,
    window_seconds: int = 300,
) -> QueueHeaderMetrics:
    snapshot = get_backpressure_snapshot(session_factory, jobs_table, tenant_id)
    tenant_pending = snapshot.tenant_pending
    processing_rate = _estimate_processing_rate_eps(session_factory, audit_log_table, tenant_id, window_seconds)

    if tenant_pending <= 0:
        eta_seconds = 0
    elif processing_rate is None:
        eta_seconds = -1
    else:
        eta_seconds = max(0, int(math.ceil(tenant_pending / max(1.0, processing_rate))))

    return QueueHeaderMetrics(
        tenant_pending=tenant_pending,
        processing_rate_eps=processing_rate,
        eta_seconds=eta_seconds,
    )


def _case_count(condition: ColumnElement[bool]) -> ColumnElement[int]:
    return sa.func.sum(sa.case((condition, 1), else_=0))


def _tenant_column(jobs_table: sa.Table) -> sa.ColumnElement[str]:
    tenant_col = getattr(jobs_table.c, "tenant_id", None)
    if tenant_col is not None:
        return tenant_col
    payload = jobs_table.c.payload
    return sa.func.coalesce(payload["tenant_id"].astext, sa.literal("unknown"))


def _backpressure_via_sql(session: Session, jobs_table: sa.Table, tenant_id: str) -> BackpressureSnapshot:
    tenant_expr = _tenant_column(jobs_table)
    stmt: Select = (
        sa.select(
            _case_count(sa.and_(jobs_table.c.status == "pending", tenant_expr == tenant_id)).label("tenant_pending"),
            _case_count(sa.and_(jobs_table.c.status == "leased", tenant_expr == tenant_id)).label("tenant_leased"),
            _case_count(jobs_table.c.status == "pending").label("pending_global"),
            _case_count(jobs_table.c.status == "leased").label("leased_global"),
        ).select_from(jobs_table)
    )
    row = session.execute(stmt).mappings().first() or {}
    return BackpressureSnapshot(
        tenant_pending=int(row.get("tenant_pending") or 0),
        tenant_leased=int(row.get("tenant_leased") or 0),
        pending_global=int(row.get("pending_global") or 0),
        leased_global=int(row.get("leased_global") or 0),
    )


def _queue_overview_via_sql(session: Session, jobs_table: sa.Table, top_n: int) -> QueueOverview:
    now = datetime.now(timezone.utc)
    counts_stmt: Select = sa.select(
        _case_count(jobs_table.c.status == "pending").label("pending"),
        _case_count(jobs_table.c.status == "leased").label("leased"),
        _case_count(jobs_table.c.status == "failed").label("failed"),
        _case_count(jobs_table.c.status == "failed_poison").label("failed_poison"),
        _case_count(jobs_table.c.status == "completed").label("completed"),
    ).select_from(jobs_table)
    counts_row = session.execute(counts_stmt).mappings().first() or {}
    counts = {
        "pending": int(counts_row.get("pending") or 0),
        "leased": int(counts_row.get("leased") or 0),
        "failed": int(counts_row.get("failed") or 0),
        "failed_poison": int(counts_row.get("failed_poison") or 0),
        "completed": int(counts_row.get("completed") or 0),
    }

    oldest_stmt: Select = (
        sa.select(
            sa.func.min(
                sa.func.coalesce(
                    jobs_table.c.run_at,
                    jobs_table.c.created_at,
                )
            ).label("oldest_run_at")
        )
        .where(jobs_table.c.status == "pending")
        .select_from(jobs_table)
    )
    oldest_row = session.execute(oldest_stmt).mappings().first() or {}
    oldest_run_at = oldest_row.get("oldest_run_at")
    oldest_age = None
    if isinstance(oldest_run_at, datetime):
        oldest_age = max(0, int((now - oldest_run_at).total_seconds()))

    tenant_expr = _tenant_column(jobs_table)
    pending_case = _case_count(jobs_table.c.status == "pending")
    leased_case = _case_count(jobs_table.c.status == "leased")
    tenant_stmt: Select = (
        sa.select(
            tenant_expr.label("tenant_id"),
            pending_case.label("pending"),
            leased_case.label("leased"),
        )
        .group_by(tenant_expr)
        .order_by((pending_case + leased_case).desc(), pending_case.desc())
        .limit(top_n)
    )
    tenant_rows = session.execute(tenant_stmt).mappings().all()

    tenants: list[TenantQueueDepth] = []
    for row in tenant_rows:
        tenant_id = row.get("tenant_id") or "unknown"
        tenants.append(
            TenantQueueDepth(
                tenant_id=str(tenant_id),
                pending=int(row.get("pending") or 0),
                leased=int(row.get("leased") or 0),
            )
        )

    queue_depth_total = counts["pending"] + counts["leased"]
    return QueueOverview(
        counts=counts,
        queue_depth_total=queue_depth_total,
        oldest_pending_age_seconds=oldest_age,
        top_tenants=tenants,
    )


def _estimate_processing_rate_eps(
    session_factory: SessionFactory,
    audit_log_table: sa.Table,
    tenant_id: str,
    window_seconds: int,
) -> float | None:
    if window_seconds <= 0:
        return None
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=window_seconds)
    session = session_factory()
    try:
        store = getattr(session, "_store", None)
        if store is not None:
            return _processing_rate_from_store(store, tenant_id, cutoff, window_seconds)
        return _processing_rate_via_sql(session, audit_log_table, tenant_id, cutoff, window_seconds)
    finally:
        session.close()


def _processing_rate_via_sql(
    session: Session,
    audit_log_table: sa.Table,
    tenant_id: str,
    cutoff: datetime,
    window_seconds: int,
) -> float | None:
    stmt = (
        sa.select(sa.func.count().label("decision_count"))
        .where(audit_log_table.c.tenant_id == tenant_id)
        .where(audit_log_table.c.action == "decision_made")
        .where(audit_log_table.c.created_at >= cutoff)
    )
    row = session.execute(stmt).mappings().first()
    count = int(row.get("decision_count") or 0) if row else 0
    if count <= 0:
        return None
    return count / float(window_seconds)


def _processing_rate_from_store(store: Any, tenant_id: str, cutoff: datetime, window_seconds: int) -> float | None:
    count = 0
    for entry in store.audit_log:
        if (entry.get("tenant_id") == tenant_id and entry.get("action") == "decision_made"):
            created_at = entry.get("created_at")
            if isinstance(created_at, datetime) and created_at >= cutoff:
                count += 1
    if count <= 0:
        return None
    return count / float(window_seconds)


def _job_tenant(job: dict[str, Any]) -> str:
    payload = job.get("payload") or {}
    return job.get("tenant_id") or payload.get("tenant_id") or "unknown"


def _backpressure_from_store(store: Any, tenant_id: str) -> BackpressureSnapshot:
    tenant_pending = 0
    tenant_leased = 0
    pending_global = 0
    leased_global = 0

    for job in store.jobs:
        status = (job.get("status") or "pending").lower()
        job_tenant = _job_tenant(job)
        if status == "pending":
            pending_global += 1
            if job_tenant == tenant_id:
                tenant_pending += 1
        elif status == "leased":
            leased_global += 1
            if job_tenant == tenant_id:
                tenant_leased += 1

    return BackpressureSnapshot(
        tenant_pending=tenant_pending,
        tenant_leased=tenant_leased,
        pending_global=pending_global,
        leased_global=leased_global,
    )


def _queue_overview_from_store(store: Any, top_n: int) -> QueueOverview:
    now = datetime.now(timezone.utc)
    counts = {
        "pending": 0,
        "leased": 0,
        "failed": 0,
        "failed_poison": 0,
        "completed": 0,
    }
    tenant_stats: dict[str, dict[str, int]] = defaultdict(lambda: {"pending": 0, "leased": 0})
    oldest_age = None

    for job in store.jobs:
        status = (job.get("status") or "pending").lower()
        tenant_id = _job_tenant(job)

        if status == "pending":
            counts["pending"] += 1
            tenant_stats[tenant_id]["pending"] += 1
            run_at = job.get("run_at") or job.get("created_at")
            if isinstance(run_at, datetime):
                age = max(0, int((now - run_at).total_seconds()))
                if oldest_age is None or age > oldest_age:
                    oldest_age = age
        elif status == "leased":
            counts["leased"] += 1
            tenant_stats[tenant_id]["leased"] += 1
        elif status == "failed":
            counts["failed"] += 1
        elif status == "failed_poison":
            counts["failed_poison"] += 1
        elif status == "completed":
            counts["completed"] += 1
        else:
            counts.setdefault(status, 0)
            counts[status] += 1

    tenants_sorted = sorted(
        tenant_stats.items(),
        key=lambda item: (item[1]["pending"] + item[1]["leased"], item[0]),
        reverse=True,
    )
    tenants = [
        TenantQueueDepth(
            tenant_id=tenant_id,
            pending=stats["pending"],
            leased=stats["leased"],
        )
        for tenant_id, stats in tenants_sorted[:top_n]
    ]

    queue_depth_total = counts["pending"] + counts["leased"]
    return QueueOverview(
        counts=counts,
        queue_depth_total=queue_depth_total,
        oldest_pending_age_seconds=oldest_age,
        top_tenants=tenants,
    )
