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
async def test_make_ingest_response_uses_snapshot(in_memory_db):
    trace_id = str(uuid.uuid4())
    in_memory_db.jobs.append(
        {
            "id": 1,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "pending",
            "tenant_id": "demo",
            "trace_id": trace_id,
            "payload": {"tenant_id": "demo", "trace_id": trace_id},
            "created_at": datetime.now(timezone.utc),
        }
    )

    snapshot = gateway_api._queue_header_snapshot("demo")
    response = gateway_api.make_ingest_response(
        status="received",
        trace_id=trace_id,
        depth=snapshot.tenant_pending,
        eta_seconds=snapshot.eta_seconds,
        status_code=200,
        extra_body={"doc_id": "doc"},
    )
    payload = json.loads(response.body.decode())
    assert payload["trace_id"] == trace_id
    assert response.headers["X-Queue-Depth"] == str(snapshot.tenant_pending)
    assert response.headers["X-Queue-ETA"] == str(snapshot.eta_seconds)


def test_throttled_response_contains_trace(in_memory_db):
    trace_id = str(uuid.uuid4())
    in_memory_db.jobs.append(
        {
            "id": 1,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "pending",
            "tenant_id": "demo",
            "trace_id": trace_id,
            "payload": {"tenant_id": "demo", "trace_id": trace_id},
            "created_at": datetime.now(timezone.utc),
        }
    )
    error = ingest_module.IngestThrottledError(retry_after=5, scope="tenant", reason="overflow")
    response = gateway_api._throttled_response(error, tenant_id="demo")
    payload = json.loads(response.body.decode())
    assert payload["status"] == "throttled"
    assert payload["trace_id"] == response.headers["X-Trace-Id"]
    assert response.headers["Retry-After"] == "5"


def test_serialize_persona_row_includes_recommended_domain():
    row = {
        "key": "hr_assistant",
        "label": "Ассистент по HR",
        "description": "demo",
        "system_prompt": "prompt",
        "input_policy_key": None,
        "output_policy_key": None,
        "file_policy_key": None,
        "created_at": datetime.now(timezone.utc),
    }

    payload = gateway_api._serialize_persona_row(row)

    assert payload["recommended_data_domain_key"] == "hr"
