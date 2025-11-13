from __future__ import annotations

from typing import Any, Literal, Mapping, TypedDict, cast

ActorType = Literal["human", "app", "integration", "ops"]

ALLOWED_ACTOR_TYPES: set[str] = {"human", "app", "integration", "ops"}


class ActorEnvelope(TypedDict):
    actor_id: str
    actor_type: ActorType
    source: str
    tenant_id: str


def sanitize_actor_type(value: str | None, default: ActorType = "human") -> ActorType:
    if not value:
        return default
    lowered = value.strip().lower()
    if lowered in ALLOWED_ACTOR_TYPES:
        return cast(ActorType, lowered)
    return default


def build_actor_envelope(
    *,
    actor_id: str | None,
    actor_type: str | None,
    source: str,
    tenant_id: str,
    fallback_actor_id: str = "anonymous",
    default_type: ActorType = "human",
) -> ActorEnvelope:
    resolved_id = (actor_id or "").strip()
    fallback = fallback_actor_id.strip() or "anonymous"
    if not resolved_id:
        resolved_id = fallback
    resolved_source = source.strip() or "unknown"
    resolved_tenant = tenant_id.strip() or "unknown"
    resolved_type = sanitize_actor_type(actor_type, default_type)
    return {
        "actor_id": resolved_id,
        "actor_type": resolved_type,
        "source": resolved_source,
        "tenant_id": resolved_tenant,
    }


def coerce_actor_envelope(candidate: Mapping[str, Any] | None) -> ActorEnvelope | None:
    if not candidate:
        return None
    actor_id = str(candidate.get("actor_id") or "").strip()
    if not actor_id:
        return None
    actor_type = sanitize_actor_type(str(candidate.get("actor_type") or ""))
    source = str(candidate.get("source") or "unknown").strip() or "unknown"
    tenant = str(candidate.get("tenant_id") or "unknown").strip() or "unknown"
    return {
        "actor_id": actor_id,
        "actor_type": actor_type,
        "source": source,
        "tenant_id": tenant,
    }


def audit_data_with_actor(data: dict[str, Any], actor: ActorEnvelope | None) -> dict[str, Any]:
    payload = dict(data)
    if actor:
        payload["actor_id"] = actor["actor_id"]
        payload["actor_type"] = actor["actor_type"]
    return payload


__all__ = [
    "ActorType",
    "ActorEnvelope",
    "ALLOWED_ACTOR_TYPES",
    "audit_data_with_actor",
    "build_actor_envelope",
    "coerce_actor_envelope",
    "sanitize_actor_type",
]
