from __future__ import annotations

import uuid

import pytest

from services.gateway import api as gateway_api

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


@pytest.mark.asyncio
async def test_admin_job_routes_crud_flow(gateway_client):
    job_type = f"echo_job_{uuid.uuid4().hex[:6]}"

    create_resp = await gateway_client.post(
        "/admin/job-routes",
        json={"job_type": job_type, "tool_name": "test_echo", "enabled": True},
        headers=ADMIN_HEADERS,
    )
    assert create_resp.status_code == 200
    route_payload = create_resp.json()["route"]
    assert route_payload["job_type"] == job_type
    assert route_payload["tool_name"] == "test_echo"

    list_resp = await gateway_client.get(f"/admin/job-routes?job_type={job_type}", headers=ADMIN_HEADERS)
    assert list_resp.status_code == 200
    assert list_resp.json()["items"][0]["job_type"] == job_type

    duplicate_resp = await gateway_client.post(
        "/admin/job-routes",
        json={"job_type": job_type, "tool_name": "test_echo", "enabled": True},
        headers=ADMIN_HEADERS,
    )
    assert duplicate_resp.status_code == 409

    patch_resp = await gateway_client.patch(
        f"/admin/job-routes/{job_type}",
        json={"tool_name": "leshiy_vet", "enabled": False},
        headers=ADMIN_HEADERS,
    )
    assert patch_resp.status_code == 200
    updated_route = patch_resp.json()["route"]
    assert updated_route["tool_name"] == "leshiy_vet"
    assert updated_route["enabled"] is False

    delete_resp = await gateway_client.delete(f"/admin/job-routes/{job_type}", headers=ADMIN_HEADERS)
    assert delete_resp.status_code == 200
    assert delete_resp.json()["deleted"] is True

    empty_resp = await gateway_client.get(f"/admin/job-routes?job_type={job_type}", headers=ADMIN_HEADERS)
    assert empty_resp.status_code == 200
    assert empty_resp.json()["items"] == []


@pytest.mark.asyncio
async def test_admin_job_route_validation_and_health(gateway_client):
    invalid_tool_resp = await gateway_client.post(
        "/admin/job-routes",
        json={"job_type": "invalid_job", "tool_name": "missing_tool", "enabled": True},
        headers=ADMIN_HEADERS,
    )
    assert invalid_tool_resp.status_code == 404

    bad_filter = await gateway_client.get("/admin/job-routes", params={"tool_name": "  "}, headers=ADMIN_HEADERS)
    assert bad_filter.status_code == 400

    health_resp = await gateway_client.get("/admin/health", headers=ADMIN_HEADERS)
    assert health_resp.status_code == 200
    body = health_resp.json()
    assert body["db"] == "up"
    assert isinstance(body["tools_count"], int)


@pytest.mark.asyncio
async def test_admin_job_route_patch_validation_and_delete_missing(gateway_client):
    job_type = f"temp_job_{uuid.uuid4().hex[:4]}"
    await gateway_client.post(
        "/admin/job-routes",
        json={"job_type": job_type, "tool_name": "test_echo", "enabled": True},
        headers=ADMIN_HEADERS,
    )

    empty_payload_resp = await gateway_client.patch(
        f"/admin/job-routes/{job_type}", json={}, headers=ADMIN_HEADERS
    )
    assert empty_payload_resp.status_code == 400

    invalid_tool_resp = await gateway_client.patch(
        f"/admin/job-routes/{job_type}",
        json={"tool_name": "missing_tool"},
        headers=ADMIN_HEADERS,
    )
    assert invalid_tool_resp.status_code == 404

    await gateway_client.delete(f"/admin/job-routes/{job_type}", headers=ADMIN_HEADERS)
    missing_delete = await gateway_client.delete(f"/admin/job-routes/{job_type}", headers=ADMIN_HEADERS)
    assert missing_delete.status_code == 404
