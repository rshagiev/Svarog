from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest

from services.gateway import api as gateway_api
from services.gateway import ingest as ingest_module


def test_format_generated_at_parses_string() -> None:
    iso_value, compact = gateway_api._format_generated_at("2025-01-02T03:04:05Z")
    assert iso_value.endswith("Z")
    assert "UTC" in compact


@pytest.mark.asyncio
async def test_queue_headers_reflect_pending(in_memory_db):
    in_memory_db.jobs.append(
        {
            "id": 1,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "pending",
            "payload": {"tenant_id": "demo"},
            "created_at": datetime.now(timezone.utc),
        }
    )

    headers = gateway_api._queue_headers("demo")
    assert headers["X-Queue-Depth"] == "1"
    assert headers["X-Queue-ETA"] == "-1"


def test_throttled_response_contains_trace(in_memory_db):
    in_memory_db.jobs.append(
        {
            "id": 1,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "pending",
            "payload": {"tenant_id": "demo"},
            "created_at": datetime.now(timezone.utc),
        }
    )
    error = ingest_module.IngestThrottledError(retry_after=5, scope="tenant", reason="overflow")
    response = gateway_api._throttled_response(error, tenant_id="demo")
    payload = json.loads(response.body.decode())
    assert payload["status"] == "throttled"
    assert payload["trace_id"] == response.headers["X-Trace-Id"]
    assert response.headers["Retry-After"] == "5"
