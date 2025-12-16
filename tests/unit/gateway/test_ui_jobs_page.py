from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from services.gateway import api as gateway_api
from .svarok_stub import SvarokStubFactory, StubResponse

OPS_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN}


@pytest.mark.asyncio
async def test_jobs_page_renders_with_stats(gateway_client, svarok_stub: SvarokStubFactory):
    svarok_stub.enqueue(
        "GET",
        "/jobs/stats",
        StubResponse(payload={"queued": 2, "leased": 1, "failed": 3, "pending_oldest_age_sec": 42}),
    )
    svarok_stub.enqueue(
        "GET",
        "/jobs/recent",
        StubResponse(payload={"items": [{"id": 10, "doc_id": "doc-a", "job_type": "leshiy_vet", "status": "failed", "attempts": 2, "run_at": "2024-01-01T00:00:00Z", "fail_reason": "boom"}]}),
        params={"status": "failed", "limit": 20},
    )
    svarok_stub.enqueue(
        "GET",
        "/jobs/recent",
        StubResponse(payload={"items": [{"id": 8, "doc_id": "doc-b", "job_type": "leshiy_vet", "status": "pending", "attempts": 0, "run_at": "2024-01-01T00:00:00Z", "fail_reason": None}]}),
        params={"status": "pending", "limit": 20},
    )

    response = await gateway_client.get("/jobs", headers=OPS_HEADERS)

    assert response.status_code == 200
    assert "Failed (последние 20)" in response.text
    assert "doc-a" in response.text
    assert "Queued" in response.text


@pytest.mark.asyncio
async def test_jobs_requeue_redirects_and_calls_core(gateway_client, svarok_stub: SvarokStubFactory):
    svarok_stub.enqueue("POST", "/jobs/55/requeue", StubResponse(status_code=200, payload={"status": "pending", "id": 55}))

    response = await gateway_client.post("/jobs/55/requeue", headers=OPS_HEADERS)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/jobs")
    assert any(call[0] == "POST" and call[1] == "/jobs/55/requeue" for call in svarok_stub.calls)


@pytest.mark.asyncio
async def test_jobs_clear_redirects_with_flash(gateway_client, svarok_stub: SvarokStubFactory):
    svarok_stub.enqueue("POST", "/jobs/clear", StubResponse(status_code=200, payload={"status": "ok", "deleted": 4}))

    response = await gateway_client.post("/jobs/clear", headers=OPS_HEADERS)

    assert response.status_code == 303
    location = response.headers["location"]
    parsed = urlparse(location)
    params = parse_qs(parsed.query)
    assert params.get("level") == ["success"]
    assert any(call[0] == "POST" and call[1] == "/jobs/clear" for call in svarok_stub.calls)
