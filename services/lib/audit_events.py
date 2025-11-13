from __future__ import annotations

"""Shared definitions of audit-log actions used across services."""

from typing import Iterable, Set

_AUDIT_ACTIONS: tuple[str, ...] = (
    "ingest_received",
    "duplicate_reingest",
    "job_enqueued",
    "ingest_throttled",
    "job_leased",
    "decision_made",
    "job_failed_poison",
    "job_requeued",
    "jobs_requeue",
    "jobs_requeue_dry_run",
    "doc_downloaded",
    "tool_call_started",
    "tool_call_completed",
    "tool_call_failed",
    "tool_call_denied",
    "job_route_started",
    "job_route_resolved",
    "job_route_failed",
    "admin_actor_created",
    "admin_actor_updated",
    "admin_actor_deleted",
    "admin_tool_permission_created",
    "admin_tool_permission_updated",
    "admin_tool_permission_deleted",
    "admin_job_route_created",
    "admin_job_route_updated",
    "admin_job_route_deleted",
    "pipeline_started",
    "pipeline_step_started",
    "pipeline_step_completed",
    "pipeline_failed",
    "pipeline_completed",
)


def get_audit_actions() -> Set[str]:
    """Return the set of audit actions supported by the platform."""
    return set(_AUDIT_ACTIONS)


def iter_audit_actions() -> Iterable[str]:
    """Iterate through the canonical list of audit actions."""
    return _AUDIT_ACTIONS


__all__ = ["get_audit_actions", "iter_audit_actions"]
