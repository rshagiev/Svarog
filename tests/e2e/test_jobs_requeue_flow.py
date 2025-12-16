from __future__ import annotations

import base64

import pytest
from httpx import AsyncClient

ADMIN_HEADERS = {"X-Admin-Token": "dev-admin", "X-Ops-Actor": "ops-e2e"}


@pytest.mark.asyncio
async def test_jobs_requeue_flow(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
    leshiy_sync_client,
    in_memory_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"system:fail-me").decode(),
    }

    ingest_response = await gateway_client.post("/ingest", json=payload)
    assert ingest_response.status_code in (200, 202)
    doc_id = ingest_response.json()["doc_id"]

    worker_runner.worker._max_attempts = 1  # type: ignore[attr-defined]

    original_post = leshiy_sync_client.post
    call_count = {"value": 0}

    def flaky_post(*args, **kwargs):  # noqa: D401
        call_count["value"] += 1
        if call_count["value"] == 1:
            class _Resp:
                status_code = 500
            return _Resp()
        return original_post(*args, **kwargs)

    monkeypatch.setattr(leshiy_sync_client, "post", flaky_post)

    await worker_runner()

    job = next(job for job in in_memory_db.jobs if str(job["doc_id"]) == doc_id)
    assert job["status"] == "failed"
    job_id = job["id"]
    trace_id = str(job.get("trace_id") or job["payload"].get("trace_id"))

    requeue_response = await svarok_client.post(f"/jobs/{job_id}/requeue", headers=ADMIN_HEADERS)
    assert requeue_response.status_code == 200

    await worker_runner()

    replay_response = await svarok_client.get(f"/replay/{doc_id}", headers=ADMIN_HEADERS)
    assert replay_response.status_code == 200
    replay_payload = replay_response.json()
    assert any(event["action"] == "decision_made" for event in replay_payload["events"])
    assert any(entry["action"] == "job_requeued" and entry["obj_id"] == trace_id for entry in in_memory_db.audit_log)


@pytest.mark.asyncio
async def test_ops_requeue_flow(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
    leshiy_sync_client,
    in_memory_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"reschedule-me").decode(),
    }

    ingest_response = await gateway_client.post("/ingest", json=payload)
    assert ingest_response.status_code in (200, 202)
    doc_id = ingest_response.json()["doc_id"]

    worker_runner.worker._max_attempts = 1  # type: ignore[attr-defined]

    original_post = leshiy_sync_client.post
    call_count = {"value": 0}

    def flaky_post(*args, **kwargs):  # noqa: D401
        call_count["value"] += 1
        if call_count["value"] == 1:
            class _Resp:
                status_code = 500
            return _Resp()
        return original_post(*args, **kwargs)

    monkeypatch.setattr(leshiy_sync_client, "post", flaky_post)
    await worker_runner()

    job = next(job for job in in_memory_db.jobs if str(job["doc_id"]) == doc_id)
    assert job["status"] == "failed"
    job_id = job["id"]
    trace_id = str(job.get("trace_id") or job["payload"].get("trace_id"))

    ops_response = await svarok_client.post(f"/ops/job/{job_id}/requeue", headers=ADMIN_HEADERS)
    assert ops_response.status_code == 200

    await worker_runner()

    replay_response = await svarok_client.get(f"/replay/{doc_id}", headers=ADMIN_HEADERS)
    assert replay_response.status_code == 200
    replay_payload = replay_response.json()
    assert any(event["action"] == "decision_made" for event in replay_payload["events"])
    assert any(entry["action"] == "job_requeued" and entry["obj_id"] == trace_id for entry in in_memory_db.audit_log)


@pytest.mark.asyncio
async def test_ops_batch_requeue_audits(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
    leshiy_sync_client,
    in_memory_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "content_base64": base64.b64encode(b"batch-me").decode(),
    }

    ingest_response = await gateway_client.post("/ingest", json=payload)
    assert ingest_response.status_code in (200, 202)
    doc_id = ingest_response.json()["doc_id"]

    worker_runner.worker._max_attempts = 1  # type: ignore[attr-defined]

    original_post = leshiy_sync_client.post
    call_count = {"value": 0}

    def flaky_post(*args, **kwargs):  # noqa: D401
        call_count["value"] += 1
        if call_count["value"] == 1:
            class _Resp:
                status_code = 500
            return _Resp()
        return original_post(*args, **kwargs)

    monkeypatch.setattr(leshiy_sync_client, "post", flaky_post)
    await worker_runner()

    job = next(job for job in in_memory_db.jobs if str(job["doc_id"]) == doc_id)
    assert job["status"] == "failed"
    trace_id = str(job.get("trace_id") or job["payload"].get("trace_id"))

    dry_resp = await svarok_client.post("/ops/jobs/requeue-failed?dry_run=true&limit=1", headers=ADMIN_HEADERS)
    assert dry_resp.status_code == 200
    dry_payload = dry_resp.json()
    assert dry_payload["status"] == "dry_run"
    dry_entry = next(entry for entry in in_memory_db.audit_log if entry["action"] == "jobs_requeue_dry_run")
    assert dry_entry["data"]["matched"] >= 1
    assert "trace_ids" not in dry_entry["data"]
    assert dry_entry["data"]["actor_id"] == "ops-e2e"
    assert dry_entry["data"]["actor_type"] == "ops"

    apply_resp = await svarok_client.post("/ops/jobs/requeue-failed?limit=1", headers=ADMIN_HEADERS)
    assert apply_resp.status_code == 200
    apply_payload = apply_resp.json()
    assert apply_payload["status"] == "ok"
    assert apply_payload["trace_ids"] == [trace_id]

    apply_entry = next(entry for entry in reversed(in_memory_db.audit_log) if entry["action"] == "jobs_requeue")
    assert trace_id in apply_entry["data"]["trace_ids"]
    assert apply_entry["data"]["actor_id"] == "ops-e2e"
    assert apply_entry["data"]["actor_type"] == "ops"
