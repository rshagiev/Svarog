from __future__ import annotations

import uuid
import base64

import pytest

from services.gateway import api as gateway_api
from tests.unit.gateway.svarok_stub import StubResponse


def _basic_auth_header(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    return f"Basic {token}"


@pytest.mark.asyncio
async def test_ops_page_requires_ops_auth(gateway_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GATEWAY_UNSAFE_PUBLIC_OPS", raising=False)
    monkeypatch.delenv("OPS_BASIC_AUTH_PASSWORD", raising=False)

    response = await gateway_client.get("/ops")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_jobs_clear_requires_ops_auth(gateway_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GATEWAY_UNSAFE_PUBLIC_OPS", raising=False)
    monkeypatch.delenv("OPS_BASIC_AUTH_PASSWORD", raising=False)

    response = await gateway_client.post("/jobs/clear")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_replay_page_requires_ops_auth(gateway_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GATEWAY_UNSAFE_PUBLIC_OPS", raising=False)
    monkeypatch.delenv("OPS_BASIC_AUTH_PASSWORD", raising=False)

    response = await gateway_client.get(f"/replay/{uuid.uuid4()}")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_ops_basic_auth_missing_header_returns_401(gateway_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GATEWAY_UNSAFE_PUBLIC_OPS", raising=False)
    monkeypatch.setenv("OPS_BASIC_AUTH_USER", "ops")
    monkeypatch.setenv("OPS_BASIC_AUTH_PASSWORD", "pw")

    response = await gateway_client.get("/ops")
    assert response.status_code == 401
    assert "www-authenticate" in {k.lower() for k in response.headers}


@pytest.mark.asyncio
async def test_ops_basic_auth_invalid_base64_returns_401(gateway_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GATEWAY_UNSAFE_PUBLIC_OPS", raising=False)
    monkeypatch.setenv("OPS_BASIC_AUTH_USER", "ops")
    monkeypatch.setenv("OPS_BASIC_AUTH_PASSWORD", "pw")

    response = await gateway_client.get("/ops", headers={"Authorization": "Basic !!!"})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_ops_basic_auth_wrong_password_returns_401(gateway_client, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GATEWAY_UNSAFE_PUBLIC_OPS", raising=False)
    monkeypatch.setenv("OPS_BASIC_AUTH_USER", "ops")
    monkeypatch.setenv("OPS_BASIC_AUTH_PASSWORD", "pw")

    response = await gateway_client.get("/ops", headers={"Authorization": _basic_auth_header("ops", "wrong")})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_ops_basic_auth_allows_jobs_clear(gateway_client, monkeypatch: pytest.MonkeyPatch, svarok_stub):
    monkeypatch.delenv("GATEWAY_UNSAFE_PUBLIC_OPS", raising=False)
    monkeypatch.setenv("OPS_BASIC_AUTH_USER", "ops")
    monkeypatch.setenv("OPS_BASIC_AUTH_PASSWORD", "pw")

    svarok_stub.enqueue("POST", "/jobs/clear", StubResponse(status_code=200, payload={"status": "ok", "deleted": 0}))
    response = await gateway_client.post(
        "/jobs/clear",
        headers={"Authorization": _basic_auth_header("ops", "pw")},
    )
    assert response.status_code == 303


@pytest.mark.asyncio
async def test_ops_dev_bypass_allows_jobs_clear(gateway_client, monkeypatch: pytest.MonkeyPatch, svarok_stub):
    monkeypatch.setenv("GATEWAY_UNSAFE_PUBLIC_OPS", "1")
    monkeypatch.delenv("OPS_BASIC_AUTH_PASSWORD", raising=False)

    svarok_stub.enqueue("POST", "/jobs/clear", StubResponse(status_code=200, payload={"status": "ok", "deleted": 0}))
    response = await gateway_client.post("/jobs/clear")
    assert response.status_code == 303
