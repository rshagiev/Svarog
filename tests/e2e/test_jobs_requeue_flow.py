from __future__ import annotations

import base64

import pytest
from httpx import AsyncClient

ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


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

    requeue_response = await svarok_client.post(f"/jobs/{job_id}/requeue")
    assert requeue_response.status_code == 200

    await worker_runner()

    replay_response = await svarok_client.get(f"/replay/{doc_id}")
    assert replay_response.status_code == 200
    replay_payload = replay_response.json()
    assert any(event["action"] == "decision_made" for event in replay_payload["events"])
    assert any(entry["action"] == "job_requeued" and entry["obj_id"] == str(job_id) for entry in in_memory_db.audit_log)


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

    ops_response = await svarok_client.post(f"/ops/job/{job_id}/requeue", headers=ADMIN_HEADERS)
    assert ops_response.status_code == 200

    await worker_runner()

    replay_response = await svarok_client.get(f"/replay/{doc_id}")
    assert replay_response.status_code == 200
    replay_payload = replay_response.json()
    assert any(event["action"] == "decision_made" for event in replay_payload["events"])
    assert any(entry["action"] == "job_requeued" and entry["obj_id"] == str(job_id) for entry in in_memory_db.audit_log)
