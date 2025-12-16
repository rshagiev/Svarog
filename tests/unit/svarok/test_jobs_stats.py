from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest

ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


@pytest.mark.asyncio
async def test_jobs_stats_and_recent_endpoints(svarok_client, in_memory_db):
    now = datetime.now(timezone.utc)
    doc_pending = uuid.uuid4()
    doc_failed = uuid.uuid4()
    doc_completed = uuid.uuid4()
    in_memory_db.jobs.extend(
        [
            {
                "id": 1,
                "doc_id": doc_pending,
                "job_type": "leshiy_vet",
                "status": "pending",
                "attempts": 0,
                "run_at": now - timedelta(seconds=30),
                "created_at": now - timedelta(minutes=5),
            },
            {
                "id": 2,
                "doc_id": doc_failed,
                "job_type": "leshiy_vet",
                "status": "failed",
                "attempts": 3,
                "run_at": now - timedelta(minutes=10),
                "created_at": now - timedelta(minutes=10),
                "fail_reason": "http 500",
            },
            {
                "id": 3,
                "doc_id": doc_completed,
                "job_type": "leshiy_vet",
                "status": "completed",
                "attempts": 1,
                "run_at": now - timedelta(hours=1),
                "created_at": now - timedelta(hours=1),
            },
        ]
    )

    stats_response = await svarok_client.get("/jobs/stats", headers=ADMIN_HEADERS)
    assert stats_response.status_code == 200
    stats = stats_response.json()
    assert stats["queued"] == 1
    assert stats["failed"] == 1
    assert stats["leased"] == 0
    assert stats["pending_oldest_age_sec"] >= 30

    recent_response = await svarok_client.get("/jobs/recent", params={"status": "failed", "limit": 5}, headers=ADMIN_HEADERS)
    assert recent_response.status_code == 200
    payload = recent_response.json()
    assert len(payload["items"]) == 1
    failed_job = payload["items"][0]
    assert failed_job["doc_id"] == str(doc_failed)
    assert failed_job["fail_reason"] == "http 500"

    latest_response = await svarok_client.get("/jobs/recent", params={"limit": 2}, headers=ADMIN_HEADERS)
    assert latest_response.status_code == 200
    latest = latest_response.json()["items"]
    assert [job["id"] for job in latest] == [3, 2]
