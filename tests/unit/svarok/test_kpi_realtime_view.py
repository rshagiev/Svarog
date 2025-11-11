from __future__ import annotations

from datetime import datetime, timezone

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

    response = await gateway_client.get("/status")
    assert response.status_code == 200
    data = response.json()
    assert data["p95_ms"] > 0
    assert data["ingest_1h"] == 12
