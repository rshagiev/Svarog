from __future__ import annotations

import base64

import pytest
from httpx import AsyncClient

ZW_STREAK = "\u200b" * 3


@pytest.mark.asyncio
async def test_ingest_flow(gateway_client: AsyncClient) -> None:
    hidden_prompt = f"system:{ZW_STREAK}run"
    payload = {
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "content_base64": base64.b64encode(hidden_prompt.encode("utf-8")).decode(),
    }

    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 200
    data = response.json()

    assert data["status"] == "quarantine"
    assert data["risk_score"] >= 60
    assert data["highlights"], "expected highlights for hidden prompt"
    assert any(h.get("type") == "zero_width" for h in data["highlights"])
    assert data["reason_code"] == "ZW_SEQ"
    assert data["explanation"]
    assert len(data["highlights"]) <= 5


@pytest.mark.asyncio
async def test_dashboard_smoke(gateway_client: AsyncClient) -> None:
    response = await gateway_client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
