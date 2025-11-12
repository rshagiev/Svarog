from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest


@pytest.mark.asyncio
async def test_status_endpoint_formats_kpi(gateway_client, in_memory_db):
    in_memory_db.kpi_row = {
        "generated_at": datetime.now(timezone.utc),
        "ingest_1h": 12,
        "quarantine_1h": 7,
        "p95_ms": 123.4,
        "decided_1h": 10,
        "errors_1h": 1,
    }
    in_memory_db.jobs.append(
        {
            "id": 1,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "pending",
            "payload": {"tenant_id": "demo"},
            "run_at": datetime.now(timezone.utc) - timedelta(seconds=30),
            "created_at": datetime.now(timezone.utc) - timedelta(minutes=5),
        }
    )

    response = await gateway_client.get("/status")
    assert response.status_code == 200
    data = response.json()
    assert data["p95_ms"] > 0
    assert data["ingest_1h"] == 12
    assert data["queue_depth_total"] >= 1
    assert isinstance(data["queue_depth_by_tenant"], list)
    assert any(entry["tenant_id"] == "demo" for entry in data["queue_depth_by_tenant"])
    assert data["oldest_pending_age_seconds"] is None or data["oldest_pending_age_seconds"] >= 0
