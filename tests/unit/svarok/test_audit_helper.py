from __future__ import annotations

import sqlalchemy as sa

from services.svarok import api as svarok_api
from services.svarok import models
from services.svarok.audit import get_audit_for_actor


def test_get_audit_for_actor_filters_by_actor(in_memory_db):
    session = svarok_api.SessionLocal()
    with session.begin():
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id="demo",
                actor="ops",
                action="job_requeued",
                obj_type="document",
                obj_id="trace-1",
                data={"actor_id": "ops-user", "actor_type": "ops"},
            )
        )
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id="other",
                actor="ops",
                action="job_requeued",
                obj_type="document",
                obj_id="trace-2",
                data={"actor_id": "other-user", "actor_type": "ops"},
            )
        )
    events = get_audit_for_actor(svarok_api.SessionLocal, actor_id="ops-user")
    assert len(events) == 1
    assert events[0].obj_id == "trace-1"


def test_get_audit_for_actor_supports_tenant_filter(in_memory_db):
    session = svarok_api.SessionLocal()
    with session.begin():
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id="demo",
                actor="ops",
                action="job_requeued",
                obj_type="document",
                obj_id="trace-3",
                data={"actor_id": "shared-user", "actor_type": "ops"},
            )
        )
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id="other",
                actor="ops",
                action="job_requeued",
                obj_type="document",
                obj_id="trace-4",
                data={"actor_id": "shared-user", "actor_type": "ops"},
            )
        )
    events = get_audit_for_actor(svarok_api.SessionLocal, actor_id="shared-user", tenant_id="other")
    assert len(events) == 1
    assert events[0].tenant_id == "other"
    assert events[0].obj_id == "trace-4"
