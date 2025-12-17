from __future__ import annotations
from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


def _domain_id(key: str) -> uuid.UUID:
    session = gateway_api.SessionLocal()
    try:
        value = (
            session.execute(sa.select(gateway_models.data_domains.c.id).where(gateway_models.data_domains.c.key == key))
            .scalars()
            .first()
        )
    finally:
        session.close()
    assert value is not None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


@pytest.mark.asyncio
async def test_admin_list_data_domains(gateway_client):
    response = await gateway_client.get("/admin/data-domains", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["items"]


@pytest.mark.asyncio
async def test_admin_create_data_domain_and_conflict(gateway_client):
    new_key = "legal_ops"
    response = await gateway_client.post(
        "/admin/data-domains",
        headers=ADMIN_HEADERS,
        json={"key": new_key, "description": "Legal ops docs"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["domain"]["key"] == new_key

    duplicate = await gateway_client.post(
        "/admin/data-domains",
        headers=ADMIN_HEADERS,
        json={"key": new_key, "description": "Duplicate"},
    )
    assert duplicate.status_code == 409


@pytest.mark.asyncio
async def test_admin_data_access_crud_and_filters(gateway_client, user_factory):
    user = user_factory(username="domain-admin-user", password="secret")
    actor_uuid = uuid.UUID(user["actor_id"])
    domain_id = _domain_id("generic")

    create_resp = await gateway_client.post(
        "/admin/data-access",
        headers=ADMIN_HEADERS,
        json={
            "actor_id": str(actor_uuid),
            "data_domain_id": str(domain_id),
            "effect": "allow",
        },
    )
    assert create_resp.status_code == 200
    access = create_resp.json()["access"]
    access_id = access["id"]
    assert access["actor_id"] == str(actor_uuid)

    list_resp = await gateway_client.get(
        f"/admin/data-access?actor_id={actor_uuid}",
        headers=ADMIN_HEADERS,
    )
    assert list_resp.status_code == 200
    items = list_resp.json()["items"]
    assert any(entry["id"] == access_id for entry in items)

    by_domain_resp = await gateway_client.get(
        f"/admin/data-access?data_domain_id={domain_id}",
        headers=ADMIN_HEADERS,
    )
    assert by_domain_resp.status_code == 200
    assert any(entry["id"] == access_id for entry in by_domain_resp.json()["items"])

    delete_resp = await gateway_client.delete(f"/admin/data-access/{access_id}", headers=ADMIN_HEADERS)
    assert delete_resp.status_code == 200
    assert delete_resp.json()["deleted"] is True

    missing = await gateway_client.delete(f"/admin/data-access/{access_id}", headers=ADMIN_HEADERS)
    assert missing.status_code == 404

    invalid = await gateway_client.delete("/admin/data-access/not-a-uuid", headers=ADMIN_HEADERS)
    assert invalid.status_code == 400


def test_fetch_data_domain_overviews(user_factory, grant_domain_access):
    user = user_factory(username="overview-user", password="secret")
    grant_domain_access(actor_id=uuid.UUID(user["actor_id"]), domain_key="accounting")
    overview = gateway_api._fetch_data_domains_overview()
    accounting = next(entry for entry in overview if entry["key"] == "accounting")
    assert accounting["actor_count"] >= 1


def test_fetch_data_access_overview_returns_metadata(user_factory, grant_domain_access):
    user = user_factory(username="access-user", password="secret")
    grant_domain_access(actor_id=uuid.UUID(user["actor_id"]), domain_key="hr")
    records = gateway_api._fetch_data_access_overview(limit=200)
    assert any(
        entry["actor_id"] == user["actor_id"] and entry["data_domain_key"] == "hr"
        for entry in records
    )
