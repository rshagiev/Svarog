from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import exc as sa_exc

from services.gateway import api as gateway_api

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


async def _create_actor(gateway_client, actor_type: str = "human") -> str:
    response = await gateway_client.post(
        "/admin/actors",
        json={"actor_type": actor_type, "display_name": "admin-ui"},
        headers=ADMIN_HEADERS,
    )
    response.raise_for_status()
    return response.json()["actor"]["actor_id"]


@pytest.mark.asyncio
async def test_admin_users_require_token(gateway_client):
    response = await gateway_client.get("/admin/users")
    assert response.status_code == 403
    assert response.json()["reason"] == "invalid_admin_token"


@pytest.mark.asyncio
async def test_admin_user_crud_flow(gateway_client):
    actor_id = await _create_actor(gateway_client)
    username = f"ui-{uuid.uuid4().hex[:8]}"

    create_resp = await gateway_client.post(
        "/admin/users",
        json={"username": username, "password": "secret", "actor_id": actor_id},
        headers=ADMIN_HEADERS,
    )
    assert create_resp.status_code == 200
    user_id = create_resp.json()["user"]["id"]

    list_resp = await gateway_client.get(f"/admin/users?username={username}", headers=ADMIN_HEADERS)
    assert list_resp.status_code == 200
    assert any(item["id"] == user_id for item in list_resp.json()["items"])

    get_resp = await gateway_client.get(f"/admin/users/{user_id}", headers=ADMIN_HEADERS)
    assert get_resp.status_code == 200
    assert get_resp.json()["user"]["username"] == username

    patch_resp = await gateway_client.patch(
        f"/admin/users/{user_id}",
        json={"password": "new-secret"},
        headers=ADMIN_HEADERS,
    )
    assert patch_resp.status_code == 200

    login_resp = await gateway_client.post("/auth/login", json={"username": username, "password": "new-secret"})
    assert login_resp.status_code == 200

    audit_resp = await gateway_client.get("/admin/audit-log?limit=5", headers=ADMIN_HEADERS)
    assert audit_resp.status_code == 200
    assert audit_resp.json()["items"]

    delete_resp = await gateway_client.delete(f"/admin/users/{user_id}", headers=ADMIN_HEADERS)
    assert delete_resp.status_code == 200
    assert delete_resp.json()["deleted"] is True

    missing_resp = await gateway_client.get(f"/admin/users/{user_id}", headers=ADMIN_HEADERS)
    assert missing_resp.status_code == 404


@pytest.mark.asyncio
async def test_admin_user_validations(gateway_client):
    actor_id = await _create_actor(gateway_client)
    username = f"ui-{uuid.uuid4().hex[:6]}"

    conflict_resp = await gateway_client.post(
        "/admin/users",
        json={"username": username, "password": "secret", "actor_id": actor_id},
        headers=ADMIN_HEADERS,
    )
    assert conflict_resp.status_code == 200

    dup_resp = await gateway_client.post(
        "/admin/users",
        json={"username": username, "password": "secret", "actor_id": actor_id},
        headers=ADMIN_HEADERS,
    )
    assert dup_resp.status_code == 409

    missing_actor_resp = await gateway_client.post(
        "/admin/users",
        json={
            "username": f"{username}-2",
            "password": "secret",
            "actor_id": "00000000-0000-0000-0000-000000000000",
        },
        headers=ADMIN_HEADERS,
    )
    assert missing_actor_resp.status_code == 404

    user_id = conflict_resp.json()["user"]["id"]
    bad_patch = await gateway_client.patch(f"/admin/users/{user_id}", json={}, headers=ADMIN_HEADERS)
    assert bad_patch.status_code == 400

    missing_user = await gateway_client.get(
        "/admin/users/00000000-0000-0000-0000-000000000000", headers=ADMIN_HEADERS
    )
    assert missing_user.status_code == 404


@pytest.mark.asyncio
async def test_admin_replay_requires_valid_trace(gateway_client):
    response = await gateway_client.get(
        "/admin/replay/00000000-0000-0000-0000-000000000000",
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_admin_user_fk_violation_returns_not_found(monkeypatch, gateway_client):
    phantom_actor_id = uuid.uuid4()
    original_get_actor_row = gateway_api._get_actor_row

    def fake_get_actor_row(session, actor_id):
        if actor_id == phantom_actor_id:
            return {
                "actor_id": phantom_actor_id,
                "actor_type": "human",
                "display_name": "phantom",
            }
        return original_get_actor_row(session, actor_id)

    monkeypatch.setattr(gateway_api, "_get_actor_row", fake_get_actor_row)

    response = await gateway_client.post(
        "/admin/users",
        json={
            "username": f"phantom-{uuid.uuid4().hex[:6]}",
            "password": "secret",
            "actor_id": str(phantom_actor_id),
        },
        headers=ADMIN_HEADERS,
    )
    assert response.status_code == 404
    payload = response.json()
    assert payload["reason"] == "actor_not_found"
    assert payload["error"] == "not_found"


def test_integrity_helper_handles_missing_origin():
    err = sa_exc.IntegrityError("duplicate entry", params=None, orig=None)
    assert gateway_api._integrity_error_code(err) is None
    assert gateway_api._is_unique_violation(err)
    fk_err = sa_exc.IntegrityError("fk_users_actor_id", params=None, orig=None)
    assert gateway_api._is_foreign_key_violation(fk_err)


def test_integrity_helper_handles_pg_codes():
    unique_err = sa_exc.IntegrityError(
        "duplicate key",
        params=None,
        orig=SimpleNamespace(pgcode="23505", sqlstate="23505"),
    )
    assert gateway_api._is_unique_violation(unique_err)
    fk_err = sa_exc.IntegrityError(
        "foreign key violation",
        params=None,
        orig=SimpleNamespace(pgcode="23503", sqlstate="23503"),
    )
    assert gateway_api._is_foreign_key_violation(fk_err)
