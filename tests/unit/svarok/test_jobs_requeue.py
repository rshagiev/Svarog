from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest


def _find_job(store, job_id: int) -> dict:
    for job in store.jobs:
        if job["id"] == job_id:
            return job
    raise AssertionError("job not found in store")


@pytest.mark.asyncio
async def test_jobs_requeue_happy_path(svarok_client, in_memory_db):
    now = datetime.now(timezone.utc)
    doc_id = uuid.uuid4()
    in_memory_db.jobs.append(
        {
            "id": 41,
            "doc_id": doc_id,
            "job_type": "leshiy_vet",
            "status": "failed",
            "attempts": 3,
            "payload": {"tenant_id": "demo"},
            "run_at": now - timedelta(minutes=5),
            "leased_until": now - timedelta(minutes=4),
            "worker_id": "worker-a",
            "fail_reason": "500",
            "created_at": now - timedelta(hours=1),
        }
    )

    response = await svarok_client.post("/jobs/41/requeue")

    assert response.status_code == 200
    payload = response.json()
    assert payload == {"status": "pending", "id": 41}

    job = _find_job(in_memory_db, 41)
    assert job["status"] == "pending"
    assert job["attempts"] == 0
    assert job["leased_until"] is None
    assert job["worker_id"] is None
    assert job["fail_reason"] is None
    assert job["run_at"] >= now

    assert len(in_memory_db.audit_log) == 1
    audit_entry = in_memory_db.audit_log[0]
    assert audit_entry["action"] == "job_requeued"
    assert audit_entry["actor"] == "ui"
    assert audit_entry["obj_id"] == "41"
    assert audit_entry["data"] == {"doc_id": str(doc_id), "job_type": "leshiy_vet"}


@pytest.mark.asyncio
async def test_jobs_requeue_rejects_non_failed(svarok_client, in_memory_db):
    in_memory_db.jobs.append(
        {
            "id": 99,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "pending",
            "attempts": 0,
        }
    )

    response = await svarok_client.post("/jobs/99/requeue")
    assert response.status_code == 409
    assert response.json()["detail"] == "not_failed"


@pytest.mark.asyncio
async def test_jobs_requeue_handles_unknown_job(svarok_client):
    response = await svarok_client.post("/jobs/555/requeue")
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_jobs_requeue_backfills_missing_payload(svarok_client, in_memory_db):
    doc_id = uuid.uuid4()
    in_memory_db.documents[doc_id] = {
        "id": doc_id,
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "status": "trusted",
        "risk_score": 0,
        "reason_code": None,
        "explanation": None,
        "highlights": [],
        "created_at": datetime.now(timezone.utc),
    }
    in_memory_db.jobs.append(
        {
            "id": 77,
            "doc_id": doc_id,
            "job_type": "leshiy_vet",
            "status": "failed",
            "attempts": 2,
            "payload": {},
        }
    )

    response = await svarok_client.post("/jobs/77/requeue")
    assert response.status_code == 200

    job = _find_job(in_memory_db, 77)
    assert job["payload"]["doc_id"] == str(doc_id)
    assert job["payload"]["tenant_id"] == "demo"
