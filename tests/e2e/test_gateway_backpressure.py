from __future__ import annotations

import base64

import pytest

from services.gateway import ingest as ingest_module


@pytest.mark.asyncio
async def test_ingest_backpressure_return_429(monkeypatch: pytest.MonkeyPatch, gateway_client):
    monkeypatch.setattr(ingest_module, "MAX_PENDING_PER_TENANT", 1)
    monkeypatch.setattr(ingest_module, "MAX_PENDING_GLOBAL", 1000)

    async def _post(content: bytes):
        payload = {
            "tenant_id": "demo",
            "source": "cli",
            "mime": "text/plain",
            "content_base64": base64.b64encode(content).decode(),
        }
        return await gateway_client.post("/ingest", json=payload)

    responses = [await _post(f"doc-{idx}".encode("utf-8")) for idx in range(3)]

    assert responses[0].status_code in (200, 202)
    assert responses[1].status_code in (200, 202)
    assert responses[2].status_code == 429
    throttled_payload = responses[2].json()
    assert throttled_payload["status"] == "throttled"
    assert "trace_id" in throttled_payload
    throttled_headers = responses[2].headers
    assert throttled_headers.get("Retry-After")
    assert throttled_headers["X-Trace-Id"] == throttled_payload["trace_id"]
    assert "X-Queue-Depth" in throttled_headers
    assert "X-Queue-ETA" in throttled_headers

    accepted = responses[0]
    accepted_headers = accepted.headers
    body = accepted.json()
    assert accepted_headers["X-Trace-Id"] == body["trace_id"]
    assert "X-Queue-Depth" in accepted_headers
    assert "X-Queue-ETA" in accepted_headers


@pytest.mark.asyncio
async def test_ingest_headers_reflect_pending(gateway_client, in_memory_db):
    payload = {
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"from e2e").decode(),
    }
    response = await gateway_client.post("/ingest", json=payload)
    assert response.status_code in (200, 202)
    body = response.json()
    pending = sum(1 for job in in_memory_db.jobs if job.get("tenant_id") == "demo" and job.get("status") == "pending")
    assert response.headers["X-Queue-Depth"] == str(pending)
    assert response.headers["X-Trace-Id"] == body["trace_id"]
    assert "doc_id" in body
    assert "X-Queue-ETA" in response.headers
