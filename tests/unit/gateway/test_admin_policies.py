from __future__ import annotations

import pytest

from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_admin_list_policy_versions_returns_rows(gateway_client) -> None:
    listing = await gateway_client.get(
        "/admin/policies",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
    )
    assert listing.status_code == 200
    policies = listing.json()["items"]
    assert policies, "expected seeded policies"
    target = policies[0]

    response = await gateway_client.get(
        f"/admin/policies/{target['id']}/versions",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["policy_id"] == target["id"]
    assert payload["policy_key"] == target["key"]
    assert payload["items"]
    assert payload["items"][0]["version"] >= 1


@pytest.mark.asyncio
async def test_admin_policy_versions_validates_uuid(gateway_client) -> None:
    response = await gateway_client.get(
        "/admin/policies/not-a-uuid/versions",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
    )
    assert response.status_code == 400
    payload = response.json()
    assert payload["ok"] is False
    assert payload["error"] == "bad_request"


@pytest.mark.asyncio
async def test_admin_activate_policy_validates_uuid(gateway_client) -> None:
    response = await gateway_client.post(
        "/admin/policies/not-a-uuid/activate",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
        json={"version": 1},
    )
    assert response.status_code == 400
    payload = response.json()
    assert payload["reason"] == "invalid_policy_id"


@pytest.mark.asyncio
async def test_admin_activate_policy_handles_missing_version(gateway_client) -> None:
    listing = await gateway_client.get(
        "/admin/policies",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
    )
    policy_id = listing.json()["items"][0]["id"]
    response = await gateway_client.post(
        f"/admin/policies/{policy_id}/activate",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
        json={"version": 999},
    )
    assert response.status_code == 404
    payload = response.json()
    assert payload["reason"] == "version_not_found"


@pytest.mark.asyncio
async def test_admin_policy_versions_handles_missing_policy(gateway_client) -> None:
    response = await gateway_client.get(
        "/admin/policies/00000000-0000-0000-0000-000000000000/versions",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
    )
    assert response.status_code == 404
    payload = response.json()
    assert payload["reason"] == "policy_not_found"


@pytest.mark.asyncio
async def test_admin_activate_policy_handles_missing_policy(gateway_client) -> None:
    response = await gateway_client.post(
        "/admin/policies/00000000-0000-0000-0000-000000000000/activate",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
        json={"version": 1},
    )
    assert response.status_code == 404
    payload = response.json()
    assert payload["reason"] == "policy_not_found"


@pytest.mark.asyncio
async def test_admin_activate_policy_bubbles_unknown_errors(gateway_client, monkeypatch) -> None:
    listing = await gateway_client.get(
        "/admin/policies",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
    )
    policy_id = listing.json()["items"][0]["id"]

    def _boom(*args, **kwargs):
        raise gateway_api.PolicyActivationError("unexpected")

    monkeypatch.setattr(gateway_api, "_activate_policy_version_record", _boom)

    with pytest.raises(gateway_api.PolicyActivationError):
        await gateway_client.post(
            f"/admin/policies/{policy_id}/activate",
            headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
            json={"version": 1},
        )
