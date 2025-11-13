from __future__ import annotations

import pytest

from services.gateway import api as gateway_api

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


async def _create_actor(gateway_client, actor_type: str = "service") -> str:
    response = await gateway_client.post(
        "/admin/actors",
        json={"actor_type": actor_type, "display_name": "demo-service"},
        headers=ADMIN_HEADERS,
    )
    payload = response.json()
    return payload["actor"]["actor_id"]


@pytest.mark.asyncio
async def test_admin_actor_requests_require_token(gateway_client):
    response = await gateway_client.get("/admin/actors")
    assert response.status_code == 403
    payload = response.json()
    assert payload["reason"] == "invalid_admin_token"


@pytest.mark.asyncio
async def test_admin_actor_crud_flow(gateway_client):
    actor_id = await _create_actor(gateway_client)

    get_resp = await gateway_client.get(f"/admin/actors/{actor_id}", headers=ADMIN_HEADERS)
    assert get_resp.status_code == 200
    assert get_resp.json()["actor"]["actor_id"] == actor_id

    list_resp = await gateway_client.get("/admin/actors?actor_type=service", headers=ADMIN_HEADERS)
    assert list_resp.status_code == 200
    assert any(item["actor_id"] == actor_id for item in list_resp.json()["items"])

    patch_resp = await gateway_client.patch(
        f"/admin/actors/{actor_id}",
        json={"display_name": "ops-demo"},
        headers=ADMIN_HEADERS,
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["actor"]["display_name"] == "ops-demo"

    delete_resp = await gateway_client.delete(f"/admin/actors/{actor_id}", headers=ADMIN_HEADERS)
    assert delete_resp.status_code == 200
    assert delete_resp.json()["deleted"] is True

    missing_resp = await gateway_client.get(f"/admin/actors/{actor_id}", headers=ADMIN_HEADERS)
    assert missing_resp.status_code == 404


@pytest.mark.asyncio
async def test_admin_actor_patch_requires_fields(gateway_client):
    actor_id = await _create_actor(gateway_client)
    response = await gateway_client.patch(f"/admin/actors/{actor_id}", json={}, headers=ADMIN_HEADERS)
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_admin_actor_invalid_filter(gateway_client):
    response = await gateway_client.get("/admin/actors?actor_type=unknown", headers=ADMIN_HEADERS)
    assert response.status_code == 400
