from __future__ import annotations

from datetime import datetime, timezone
import pytest

from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_status_rate_limit_allows_then_blocks(gateway_client, monkeypatch):
    limiter = gateway_api.TokenBucketLimiter(rate_per_sec=0.0, burst=3, ttl_seconds=60)
    monkeypatch.setattr(gateway_api, "_status_limiter", limiter)

    responses = [await gateway_client.get("/status") for _ in range(10)]
    codes = [resp.status_code for resp in responses]

    assert 200 in codes
    assert codes.count(429) >= 5


@pytest.mark.asyncio
async def test_status_returns_p95_overall_ms(gateway_client, monkeypatch: pytest.MonkeyPatch):
    class StubLimiter:
        def allow(self, _client_ip: str) -> bool:
            return True

    class StubQueueOverview:
        queue_depth_total = 0
        oldest_pending_age_seconds = None

        def serialize_top_tenants(self):
            return []

    class StubResult:
        def __init__(self, row):
            self._row = row

        def mappings(self):
            return self

        def first(self):
            return self._row

    class StubSession:
        def __init__(self, row):
            self._row = row

        def execute(self, *_args, **_kwargs):
            return StubResult(self._row)

        def close(self):
            return None

    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    row = {
        "generated_at": now,
        "ingest_1h": 1,
        "quarantine_1h": 0,
        "p95_ms": 111.0,
        "p95_overall_ms": 222.0,
        "decided_1h": 1,
        "errors_1h": 0,
    }

    monkeypatch.setattr(gateway_api, "_status_limiter", StubLimiter())
    monkeypatch.setattr(gateway_api, "get_queue_overview", lambda *_args, **_kwargs: StubQueueOverview())
    monkeypatch.setattr(gateway_api, "_queue_payload_for_status", lambda *_args, **_kwargs: (0, [], None))
    monkeypatch.setattr(gateway_api, "SessionLocal", lambda: StubSession(row))

    response = await gateway_client.get("/status")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["p95_ms"] == 111.0
    assert payload["p95_overall_ms"] == 222.0
