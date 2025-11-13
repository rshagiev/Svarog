from __future__ import annotations

import base64
import uuid

import pytest
from httpx import AsyncClient

import services.gateway.ingest as ingest_mod


def _basic_payload() -> dict[str, str]:
    return {
        "tenant_id": "demo",
        "source": "unit-tests",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"demo").decode("ascii"),
    }


@pytest.mark.asyncio
async def test_ingest_json_unsupported_mime_returns_415(gateway_client: AsyncClient) -> None:
    payload = _basic_payload() | {"mime": "image/gif"}
    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 415
    detail = response.json()["detail"].lower()
    assert "unsupported" in detail


@pytest.mark.asyncio
async def test_ingest_json_oversize_returns_413(
    monkeypatch: pytest.MonkeyPatch,
    gateway_client: AsyncClient,
) -> None:
    monkeypatch.setattr(ingest_mod, "MAX_UPLOAD_MB", 0)
    monkeypatch.setattr(ingest_mod, "MAX_UPLOAD_BYTES", 0)
    payload = _basic_payload()
    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 413
    detail = response.json()["detail"].lower()
    assert "file_too_large" in detail


@pytest.mark.asyncio
async def test_ingest_success_has_queue_headers(gateway_client: AsyncClient, in_memory_db) -> None:  # noqa: ARG001
    payload = _basic_payload() | {"content_base64": base64.b64encode(b"ok").decode("ascii")}
    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code in (200, 202)
    headers = response.headers
    assert headers["X-Queue-Depth"].isdigit()
    assert "X-Queue-ETA" in headers
    assert uuid.UUID(headers["X-Trace-Id"])  # raises if invalid


@pytest.mark.asyncio
async def test_ingest_throttled_has_headers(
    monkeypatch: pytest.MonkeyPatch,
    gateway_client: AsyncClient,
    in_memory_db,  # noqa: ARG001
) -> None:
    def _always_throttle(*args, **kwargs):
        raise ingest_mod.IngestThrottledError(retry_after=7, scope="tenant", reason="forced")

    monkeypatch.setattr(ingest_mod, "_enforce_backpressure", _always_throttle)
    payload = _basic_payload()
    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code == 429
    headers = response.headers
    assert headers["Retry-After"] == "7"
    assert "X-Queue-Depth" in headers
    assert "X-Queue-ETA" in headers
    assert uuid.UUID(headers["X-Trace-Id"])
