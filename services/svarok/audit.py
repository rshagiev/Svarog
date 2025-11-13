from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session, sessionmaker

from services.svarok import models


@dataclass(frozen=True)
class AuditEvent:
    action: str
    actor: str
    obj_type: str
    obj_id: str
    tenant_id: str
    data: dict[str, Any]
    created_at: datetime


def get_audit_for_actor(
    session_factory: sessionmaker[Session],
    actor_id: str,
    tenant_id: str | None = None,
) -> list[AuditEvent]:
    session = session_factory()
    try:
        base_stmt = (
            sa.select(
                models.audit_log.c.action,
                models.audit_log.c.actor,
                models.audit_log.c.obj_type,
                models.audit_log.c.obj_id,
                models.audit_log.c.tenant_id,
                models.audit_log.c.data,
                models.audit_log.c.created_at,
            )
            .order_by(models.audit_log.c.created_at.asc())
        )
        if hasattr(session, "_store"):
            rows = session.execute(base_stmt).mappings().all()
            filtered = [
                row
                for row in rows
                if (row.get("data") or {}).get("actor_id") == actor_id
                and (tenant_id is None or row["tenant_id"] == tenant_id)
            ]
        else:
            stmt = base_stmt.where(models.audit_log.c.data["actor_id"].astext == actor_id)
            if tenant_id:
                stmt = stmt.where(models.audit_log.c.tenant_id == tenant_id)
            filtered = session.execute(stmt).mappings().all()
        return [
            AuditEvent(
                action=row["action"],
                actor=row["actor"],
                obj_type=row["obj_type"],
                obj_id=row["obj_id"],
                tenant_id=row["tenant_id"],
                data=row["data"],
                created_at=row["created_at"],
            )
            for row in filtered
        ]
    finally:
        session.close()


__all__ = ["AuditEvent", "get_audit_for_actor"]
