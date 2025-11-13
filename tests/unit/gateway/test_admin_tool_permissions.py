from __future__ import annotations

import uuid

import pytest

from services.gateway import api as gateway_api

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


async def _create_actor(gateway_client, actor_type: str = "service") -> str:
    response = await gateway_client.post(
        "/admin/actors",
        json={"actor_type": actor_type, "display_name": "perm-test"},
        headers=ADMIN_HEADERS,
    )
    payload = response.json()
    return payload["actor"]["actor_id"]


@pytest.mark.asyncio
async def test_admin_tool_permission_crud_flow(gateway_client):
    actor_id = await _create_actor(gateway_client)

    create_resp = await gateway_client.post(
        "/admin/tool-permissions",
        json={"actor_id": actor_id, "tool_name": "test_echo", "effect": "allow"},
        headers=ADMIN_HEADERS,
    )
    assert create_resp.status_code == 200
    permission = create_resp.json()["permission"]
    permission_id = permission["id"]
    assert permission["effect"] == "allow"

    list_resp = await gateway_client.get(f"/admin/tool-permissions?actor_id={actor_id}", headers=ADMIN_HEADERS)
    assert list_resp.status_code == 200
    assert any(item["id"] == permission_id for item in list_resp.json()["items"])

    patch_resp = await gateway_client.patch(
        f"/admin/tool-permissions/{permission_id}",
        json={"effect": "deny"},
        headers=ADMIN_HEADERS,
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["permission"]["effect"] == "deny"

    delete_resp = await gateway_client.delete(f"/admin/tool-permissions/{permission_id}", headers=ADMIN_HEADERS)
    assert delete_resp.status_code == 200
    assert delete_resp.json()["deleted"] is True

    list_after = await gateway_client.get(f"/admin/tool-permissions?actor_id={actor_id}", headers=ADMIN_HEADERS)
    assert list_after.json()["items"] == []


@pytest.mark.asyncio
async def test_admin_tool_permission_conflict_and_missing_actor(gateway_client):
    actor_id = await _create_actor(gateway_client)
    body = {"actor_id": actor_id, "tool_name": "leshiy_vet", "effect": "allow"}

    ok_resp = await gateway_client.post("/admin/tool-permissions", json=body, headers=ADMIN_HEADERS)
    assert ok_resp.status_code == 200

    conflict_resp = await gateway_client.post("/admin/tool-permissions", json=body, headers=ADMIN_HEADERS)
    assert conflict_resp.status_code == 409

    missing_resp = await gateway_client.post(
        "/admin/tool-permissions",
        json={"actor_id": str(uuid.uuid4()), "tool_name": "leshiy_vet", "effect": "allow"},
        headers=ADMIN_HEADERS,
    )
    assert missing_resp.status_code == 404


@pytest.mark.asyncio
async def test_admin_tool_permission_update_delete_not_found(gateway_client):
    response_update = await gateway_client.patch(
        "/admin/tool-permissions/9999", json={"effect": "allow"}, headers=ADMIN_HEADERS
    )
    assert response_update.status_code == 404

    response_delete = await gateway_client.delete("/admin/tool-permissions/9999", headers=ADMIN_HEADERS)
    assert response_delete.status_code == 404
