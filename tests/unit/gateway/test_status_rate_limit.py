from __future__ import annotations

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
