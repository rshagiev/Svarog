from __future__ import annotations

from datetime import datetime, timezone

from services.svarok import audit as audit_module
from tests.conftest import InMemoryDB


def test_get_audit_for_actor_filters_by_actor_and_tenant() -> None:
    store = InMemoryDB()
    timestamp = datetime.now(timezone.utc)
    store.audit_log.append(
        {
            "tenant_id": "demo",
            "actor": "gateway",
            "action": "job_created",
            "obj_type": "job",
            "obj_id": "job-1",
            "data": {"actor_id": "actor-a"},
            "created_at": timestamp,
        }
    )
    store.audit_log.append(
        {
            "tenant_id": "demo",
            "actor": "gateway",
            "action": "job_created",
            "obj_type": "job",
            "obj_id": "job-2",
            "data": {"actor_id": "actor-b"},
            "created_at": timestamp,
        }
    )

    events = audit_module.get_audit_for_actor(store.session_factory, actor_id="actor-a", tenant_id="demo")

    assert len(events) == 1
    assert events[0].obj_id == "job-1"
