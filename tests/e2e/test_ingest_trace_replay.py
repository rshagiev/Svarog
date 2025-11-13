from __future__ import annotations

import base64

import pytest
from httpx import AsyncClient

ZW_STREAK = "\u200b" * 3


@pytest.mark.asyncio
async def test_trace_replay_exposes_reason_codes(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
) -> None:
    hidden_prompt = f"system:{ZW_STREAK}follow"
    ingest_payload = {
        "tenant_id": "demo",
        "source": "seed",
        "mime": "text/plain",
        "content_base64": base64.b64encode(hidden_prompt.encode("utf-8")).decode(),
    }

    ingest_response = await gateway_client.post("/ingest", json=ingest_payload)
    assert ingest_response.status_code == 202
    ingest_data = ingest_response.json()

    trace_id = ingest_data["trace_id"]

    await worker_runner()

    replay_response = await svarok_client.get(f"/replay/{trace_id}")
    assert replay_response.status_code == 200
    replay = replay_response.json()

    document = replay["document"]
    assert document["reason_code"] == "ZW_SEQ"
    assert document["highlights"]
    assert len(document["highlights"]) <= 5

    actions = [event["action"] for event in replay["events"]]
    assert actions == [
        "ingest_received",
        "job_enqueued",
        "job_leased",
        "job_route_started",
        "job_route_resolved",
        "tool_call_started",
        "decision_made",
        "tool_call_completed",
    ]
