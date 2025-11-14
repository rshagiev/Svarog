from __future__ import annotations

from datetime import datetime

from services.svarok import audit as audit_module


class ResultWrapper:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return list(self._rows)


class StoreSession:
    def __init__(self, rows):
        self._rows = rows
        self._store = True

    def execute(self, stmt):  # noqa: ARG002
        return ResultWrapper(self._rows)

    def close(self):
        pass


class FilteringSession:
    def __init__(self, rows, actor_id, tenant_id=None):
        self._rows = rows
        self._actor = actor_id
        self._tenant = tenant_id

    def execute(self, stmt):  # noqa: ARG002
        filtered = [
            row
            for row in self._rows
            if row["data"].get("actor_id") == self._actor and (self._tenant is None or row["tenant_id"] == self._tenant)
        ]
        return ResultWrapper(filtered)

    def close(self):
        pass


def _sample_rows():
    created = datetime.now()
    return [
        {
            "action": "create",
            "actor": "ops",
            "obj_type": "chat",
            "obj_id": "1",
            "tenant_id": "acme",
            "data": {"actor_id": "actor-a"},
            "created_at": created,
        },
        {
            "action": "delete",
            "actor": "ops",
            "obj_type": "chat",
            "obj_id": "2",
            "tenant_id": "other",
            "data": {"actor_id": "actor-b"},
            "created_at": created,
        },
    ]


def test_get_audit_for_actor_in_memory_branch():
    rows = _sample_rows()

    def factory():
        return StoreSession(rows)

    events = audit_module.get_audit_for_actor(factory, actor_id="actor-a", tenant_id="acme")
    assert len(events) == 1
    assert events[0].obj_id == "1"


def test_get_audit_for_actor_database_branch():
    rows = _sample_rows()

    def factory():
        return FilteringSession(rows, actor_id="actor-b", tenant_id="other")

    events = audit_module.get_audit_for_actor(factory, actor_id="actor-b", tenant_id="other")
    assert len(events) == 1
    assert events[0].obj_id == "2"
