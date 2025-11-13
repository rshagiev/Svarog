from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from services.test_echo import main as test_echo_main


@pytest.mark.asyncio
async def test_echo_endpoint_returns_payload() -> None:
    transport = ASGITransport(app=test_echo_main.app)
    async with AsyncClient(transport=transport, base_url="http://test-echo") as client:
        response = await client.post("/echo", json={"payload": {"hello": "world"}})
        assert response.status_code == 200
        assert response.json() == {"ok": True, "echoed": {"hello": "world"}}


@pytest.mark.asyncio
async def test_healthz_endpoint_ok() -> None:
    transport = ASGITransport(app=test_echo_main.app)
    async with AsyncClient(transport=transport, base_url="http://test-echo") as client:
        response = await client.get("/healthz")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
