from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest

ADMIN_HEADERS = {"X-Admin-Token": "dev-admin", "X-Ops-Actor": "ops-tester"}


def _find_job(store, job_id: int) -> dict:
    for job in store.jobs:
        if job["id"] == job_id:
            return job
    raise AssertionError("job not found in store")


@pytest.mark.asyncio
async def test_jobs_requeue_happy_path(svarok_client, in_memory_db):
    now = datetime.now(timezone.utc)
    doc_id = uuid.uuid4()
    trace_id = str(uuid.uuid4())
    in_memory_db.jobs.append(
        {
            "id": 41,
            "doc_id": doc_id,
            "job_type": "leshiy_vet",
            "status": "failed",
            "attempts": 3,
            "tenant_id": "demo",
            "trace_id": trace_id,
            "payload": {"tenant_id": "demo", "trace_id": trace_id},
            "run_at": now - timedelta(minutes=5),
            "leased_until": now - timedelta(minutes=4),
            "worker_id": "worker-a",
            "fail_reason": "500",
            "created_at": now - timedelta(hours=1),
        }
    )

    response = await svarok_client.post("/jobs/41/requeue", headers=ADMIN_HEADERS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "pending"
    assert payload["id"] == 41
    assert payload["trace_id"] == trace_id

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
    assert audit_entry["obj_id"] == trace_id
    data = audit_entry["data"]
    assert data["doc_id"] == str(doc_id)
    assert data["job_id"] == 41
    assert data["job_type"] == "leshiy_vet"
    assert data["actor_id"] == "ui-admin"
    assert data["actor_type"] == "human"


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

    response = await svarok_client.post("/jobs/99/requeue", headers=ADMIN_HEADERS)
    assert response.status_code == 409
    assert response.json()["detail"] == "not_failed"


@pytest.mark.asyncio
async def test_jobs_requeue_handles_unknown_job(svarok_client):
    response = await svarok_client.post("/jobs/555/requeue", headers=ADMIN_HEADERS)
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

    response = await svarok_client.post("/jobs/77/requeue", headers=ADMIN_HEADERS)
    assert response.status_code == 200

    job = _find_job(in_memory_db, 77)
    assert job["payload"]["doc_id"] == str(doc_id)
    assert job["payload"]["tenant_id"] == "demo"


@pytest.mark.asyncio
async def test_jobs_clear_wipes_queue_and_logs_audit(svarok_client, in_memory_db):
    doc_a = uuid.uuid4()
    doc_b = uuid.uuid4()
    now = datetime.now(timezone.utc)
    in_memory_db.jobs.extend(
        [
            {
                "id": 501,
                "doc_id": doc_a,
                "job_type": "leshiy_vet",
                "status": "failed",
                "payload": {"tenant_id": "demo", "trace_id": str(doc_a)},
                "created_at": now,
            },
            {
                "id": 502,
                "doc_id": doc_b,
                "job_type": "leshiy_vet",
                "status": "pending",
                "payload": {"tenant_id": "demo", "trace_id": str(doc_b)},
                "created_at": now,
            },
        ]
    )

    response = await svarok_client.post("/jobs/clear", headers=ADMIN_HEADERS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["deleted"] == 2
    assert in_memory_db.jobs == []
    assert in_memory_db.audit_log
    audit_entry = in_memory_db.audit_log[-1]
    assert audit_entry["action"] == "jobs_cleared"
    assert audit_entry["tenant_id"] == "ops"
    assert audit_entry["data"]["deleted"] == 2


@pytest.mark.asyncio
async def test_ops_queue_requires_admin(svarok_client, in_memory_db):
    in_memory_db.jobs.append(
        {
            "id": 1,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "pending",
            "payload": {"tenant_id": "demo"},
            "created_at": datetime.now(timezone.utc) - timedelta(minutes=1),
        }
    )
    unauthorized = await svarok_client.get("/ops/queue")
    assert unauthorized.status_code == 403

    authorized = await svarok_client.get("/ops/queue", headers=ADMIN_HEADERS)
    assert authorized.status_code == 200
    payload = authorized.json()
    assert payload["counts"]["pending"] == 1
    assert payload["queue_depth_total"] == 1


@pytest.mark.asyncio
async def test_ops_single_requeue_allows_leased(svarok_client, in_memory_db):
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
            "id": 55,
            "doc_id": doc_id,
            "job_type": "leshiy_vet",
            "status": "leased",
            "payload": {},
            "leased_until": datetime.now(timezone.utc),
            "worker_id": "worker-a",
        }
    )

    response = await svarok_client.post("/ops/job/55/requeue", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    job = _find_job(in_memory_db, 55)
    assert job["status"] == "pending"
    assert job["leased_until"] is None
    assert job["worker_id"] is None
    assert any(
        entry["action"] == "job_requeued"
        and entry["actor"] == "ops"
        and entry["data"].get("actor_id") == "ops-tester"
        for entry in in_memory_db.audit_log
    )


@pytest.mark.asyncio
async def test_ops_batch_requeue_respects_include_poison(svarok_client, in_memory_db):
    doc_a = uuid.uuid4()
    doc_b = uuid.uuid4()
    now = datetime.now(timezone.utc)
    in_memory_db.documents[doc_a] = {"id": doc_a, "tenant_id": "demo", "status": "trusted", "source": "", "mime": "", "risk_score": 0, "reason_code": None, "explanation": None, "highlights": [], "created_at": now}
    in_memory_db.documents[doc_b] = {"id": doc_b, "tenant_id": "demo", "status": "trusted", "source": "", "mime": "", "risk_score": 0, "reason_code": None, "explanation": None, "highlights": [], "created_at": now}
    in_memory_db.jobs.extend(
        [
            {
                "id": 201,
                "doc_id": doc_a,
                "job_type": "leshiy_vet",
                "status": "failed",
                "payload": {},
                "created_at": now - timedelta(minutes=5),
            },
            {
                "id": 202,
                "doc_id": doc_b,
                "job_type": "leshiy_vet",
                "status": "failed_poison",
                "payload": {},
                "created_at": now - timedelta(minutes=4),
            },
        ]
    )

    resp = await svarok_client.post("/ops/jobs/requeue-failed", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["requeued"] == 1
    assert _find_job(in_memory_db, 201)["status"] == "pending"
    assert _find_job(in_memory_db, 202)["status"] == "failed_poison"

    resp = await svarok_client.post("/ops/jobs/requeue-failed?include_poison=true", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["requeued"] == 1
    assert _find_job(in_memory_db, 202)["status"] == "pending"


@pytest.mark.asyncio
async def test_requeue_dry_run_only_counts(svarok_client, in_memory_db):
    now = datetime.now(timezone.utc)
    in_memory_db.jobs.extend(
        [
            {
                "id": 301,
                "doc_id": uuid.uuid4(),
                "job_type": "leshiy_vet",
                "status": "failed",
                "payload": {"tenant_id": "demo"},
                "created_at": now - timedelta(minutes=10),
            },
            {
                "id": 302,
                "doc_id": uuid.uuid4(),
                "job_type": "leshiy_vet",
                "status": "failed",
                "payload": {"tenant_id": "demo"},
                "created_at": now - timedelta(minutes=9),
            },
        ]
    )

    resp = await svarok_client.post("/ops/jobs/requeue-failed?dry_run=true&limit=1", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    payload = resp.json()
    assert payload == {"status": "dry_run", "matched": 2, "would_requeue": 1}
    assert _find_job(in_memory_db, 301)["status"] == "failed"
    assert _find_job(in_memory_db, 302)["status"] == "failed"
    assert any(
        entry["action"] == "jobs_requeue_dry_run"
        and entry["actor"] == "admin"
        and entry["data"].get("actor_id") == "ops-tester"
        for entry in in_memory_db.audit_log
    )


@pytest.mark.asyncio
async def test_requeue_limit_cap(svarok_client, in_memory_db):
    now = datetime.now(timezone.utc)
    in_memory_db.jobs.append(
        {
            "id": 401,
            "doc_id": uuid.uuid4(),
            "job_type": "leshiy_vet",
            "status": "failed",
            "payload": {"tenant_id": "demo"},
            "created_at": now - timedelta(minutes=1),
        }
    )

    resp = await svarok_client.post("/ops/jobs/requeue-failed?dry_run=true&limit=99999", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    entry = next(item for item in in_memory_db.audit_log if item["action"] == "jobs_requeue_dry_run")
    assert entry["data"]["limit"] == 5000
    assert entry["data"]["actor_id"] == "ops-tester"
    assert entry["data"]["actor_type"] == "ops"


@pytest.mark.asyncio
async def test_requeue_audit_actions(svarok_client, in_memory_db):
    now = datetime.now(timezone.utc)
    doc_id = uuid.uuid4()
    in_memory_db.jobs.append(
        {
            "id": 501,
            "doc_id": doc_id,
            "job_type": "leshiy_vet",
            "status": "failed",
            "payload": {"tenant_id": "demo"},
            "created_at": now - timedelta(minutes=2),
        }
    )

    resp = await svarok_client.post("/ops/jobs/requeue-failed", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["requeued"] == 1
    assert any(
        entry["action"] == "jobs_requeue"
        and entry["actor"] == "admin"
        and entry["data"].get("actor_id") == "ops-tester"
        for entry in in_memory_db.audit_log
    )


@pytest.mark.asyncio
async def test_ops_doc_download_enforces_status(svarok_client, in_memory_db):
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
    in_memory_db.document_blobs[doc_id] = b"secret"

    no_token = await svarok_client.get(f"/ops/doc/{doc_id}/download")
    assert no_token.status_code == 403

    forbidden = await svarok_client.get(f"/ops/doc/{doc_id}/download", headers=ADMIN_HEADERS)
    assert forbidden.status_code == 403

    in_memory_db.documents[doc_id]["status"] = "quarantine"
    allowed = await svarok_client.get(f"/ops/doc/{doc_id}/download", headers=ADMIN_HEADERS)
    assert allowed.status_code == 200
    assert allowed.content == b"secret"
    assert "attachment" in allowed.headers.get("content-disposition", "")
    assert any(
        entry["action"] == "doc_downloaded"
        and entry["data"].get("actor_id") == "ops-tester"
        and entry["data"].get("actor_type") == "ops"
        for entry in in_memory_db.audit_log
    )
