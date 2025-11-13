from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


def _ensure_pipeline(name: str) -> None:
    session = gateway_api.SessionLocal()
    try:
        existing = (
            session.execute(
                sa.select(gateway_api.models.pipelines.c.id).where(gateway_api.models.pipelines.c.name == name)
            )
            .mappings()
            .first()
        )
        if existing:
            return
        session.execute(
            sa.insert(gateway_api.models.pipelines).values(
                id=uuid.uuid4(),
                name=name,
                description="test",
                enabled=True,
            )
        )
        session.commit()
    finally:
        session.close()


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
    assert route_payload["route_kind"] == "tool"
    assert route_payload["pipeline_name"] is None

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


@pytest.mark.asyncio
async def test_admin_job_routes_support_pipeline_targets(gateway_client):
    job_type = f"pipeline_job_{uuid.uuid4().hex[:6]}"
    pipeline_name = f"echo_chain_{uuid.uuid4().hex[:4]}"
    _ensure_pipeline(pipeline_name)
    create_resp = await gateway_client.post(
        "/admin/job-routes",
        json={
            "job_type": job_type,
            "route_kind": "pipeline",
            "pipeline_name": pipeline_name,
            "enabled": True,
        },
        headers=ADMIN_HEADERS,
    )
    assert create_resp.status_code == 200
    route_payload = create_resp.json()["route"]
    assert route_payload["route_kind"] == "pipeline"
    assert route_payload["pipeline_name"] == pipeline_name
    assert route_payload["tool_name"] is None


@pytest.mark.asyncio
async def test_admin_job_routes_pipeline_requires_name(gateway_client):
    job_type = f"pipeline_job_{uuid.uuid4().hex[:4]}"
    response = await gateway_client.post(
        "/admin/job-routes",
        json={
            "job_type": job_type,
            "route_kind": "pipeline",
            "enabled": True,
        },
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_admin_job_routes_patch_switch_route_kind(gateway_client):
    job_type = f"switch_job_{uuid.uuid4().hex[:4]}"
    _ensure_pipeline("switch_pipeline")
    await gateway_client.post(
        "/admin/job-routes",
        json={"job_type": job_type, "tool_name": "test_echo", "enabled": True},
        headers=ADMIN_HEADERS,
    )
    patch_to_pipeline = await gateway_client.patch(
        f"/admin/job-routes/{job_type}",
        json={"route_kind": "pipeline", "pipeline_name": "switch_pipeline"},
        headers=ADMIN_HEADERS,
    )
    assert patch_to_pipeline.status_code == 200
    assert patch_to_pipeline.json()["route"]["route_kind"] == "pipeline"
    assert patch_to_pipeline.json()["route"]["tool_name"] is None

    patch_back_tool = await gateway_client.patch(
        f"/admin/job-routes/{job_type}",
        json={"route_kind": "tool", "tool_name": "leshiy_vet"},
        headers=ADMIN_HEADERS,
    )
    assert patch_back_tool.status_code == 200
    body = patch_back_tool.json()["route"]
    assert body["route_kind"] == "tool"
    assert body["tool_name"] == "leshiy_vet"
    assert body["pipeline_name"] is None


@pytest.mark.asyncio
async def test_admin_job_routes_filters_route_kind_and_pipeline(gateway_client):
    job_type = f"filter_job_{uuid.uuid4().hex[:4]}"
    pipeline_name = f"filter_pipeline_{uuid.uuid4().hex[:4]}"
    _ensure_pipeline(pipeline_name)
    await gateway_client.post(
        "/admin/job-routes",
        json={
            "job_type": job_type,
            "route_kind": "pipeline",
            "pipeline_name": pipeline_name,
            "enabled": True,
        },
        headers=ADMIN_HEADERS,
    )
    response = await gateway_client.get(
        "/admin/job-routes",
        params={"route_kind": "pipeline", "pipeline_name": pipeline_name},
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["job_type"] == job_type
