from __future__ import annotations

import pytest

from services.gateway import api as gateway_api

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


@pytest.mark.asyncio
async def test_admin_persona_access_crud(gateway_client, user_factory):
    user = user_factory(username="persona-access-admin", password="secret")
    actor_id = user["actor_id"]

    created = await gateway_client.post(
        "/admin/persona-access",
        headers=ADMIN_HEADERS,
        json={"actor_id": actor_id, "persona_key": "accounting_assistant"},
    )
    assert created.status_code == 200, created.text
    access = created.json()["access"]
    assert access["persona_key"] == "accounting_assistant"
    access_id = access["id"]

    listing = await gateway_client.get(
        "/admin/persona-access",
        headers=ADMIN_HEADERS,
        params={"actor_id": actor_id},
    )
    assert listing.status_code == 200
    items = listing.json()["items"]
    assert any(entry["id"] == access_id for entry in items)

    deleted = await gateway_client.delete(f"/admin/persona-access/{access_id}", headers=ADMIN_HEADERS)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    session = gateway_api.SessionLocal()
    try:
        store = getattr(session, "_store", None)
        audit_actions = []
        if store is not None:
            audit_actions = [row.get("action") for row in store.audit_log if isinstance(row, dict)]
    finally:
        session.close()
    assert "persona_access_granted" in audit_actions
    assert "persona_access_revoked" in audit_actions


@pytest.mark.asyncio
async def test_admin_persona_access_filters(gateway_client, user_factory):
    first = user_factory(username="persona-filter-a", password="secret")
    second = user_factory(username="persona-filter-b", password="secret")

    for actor_id, persona_key in [
        (first["actor_id"], "security_analyst"),
        (second["actor_id"], "accounting_assistant"),
    ]:
        resp = await gateway_client.post(
            "/admin/persona-access",
            headers=ADMIN_HEADERS,
            json={"actor_id": actor_id, "persona_key": persona_key},
        )
        assert resp.status_code == 200

    filtered = await gateway_client.get(
        "/admin/persona-access",
        headers=ADMIN_HEADERS,
        params={"persona_key": "security_analyst"},
    )
    assert filtered.status_code == 200
    items = filtered.json()["items"]
    assert items and all(entry["persona_key"] == "security_analyst" for entry in items)
    assert all(entry["actor_id"] == first["actor_id"] for entry in items)
