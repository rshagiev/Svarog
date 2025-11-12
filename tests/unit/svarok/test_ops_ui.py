from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from httpx import AsyncClient

ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


def _seed_job(store, *, status: str = "failed") -> int:
    doc_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    store.documents[doc_id] = {
        "id": doc_id,
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "status": "quarantine",
        "risk_score": 0,
        "reason_code": None,
        "explanation": None,
        "highlights": [],
        "created_at": now,
    }
    store.jobs.append(
        {
            "id": len(store.jobs) + 1,
            "doc_id": doc_id,
            "job_type": "leshiy_vet",
            "status": status,
            "attempts": 1,
            "tenant_id": "demo",
            "trace_id": str(doc_id),
            "payload": {"tenant_id": "demo", "trace_id": str(doc_id)},
            "run_at": now,
            "created_at": now,
        }
    )
    return store.jobs[-1]["id"]


@pytest.mark.asyncio
async def test_ops_dashboard_requires_admin(svarok_client: AsyncClient, in_memory_db) -> None:  # noqa: ANN001
    unauth = await svarok_client.get("/ops")
    assert unauth.status_code == 403

    _seed_job(in_memory_db, status="failed")
    response = await svarok_client.get("/ops", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    assert "Ops / Queue" in response.text


@pytest.mark.asyncio
async def test_ops_dashboard_apply_flow(svarok_client: AsyncClient, in_memory_db) -> None:  # noqa: ANN001
    job_id = _seed_job(in_memory_db, status="failed")
    response = await svarok_client.post(
        "/ops",
        headers=ADMIN_HEADERS,
        data={"tenant": "", "limit": "5", "since": "", "action": "apply"},
    )
    assert response.status_code == 200
    assert "requeued" in response.text.lower()
    job = next(job for job in in_memory_db.jobs if job["id"] == job_id)
    assert job["status"] == "pending"


@pytest.mark.asyncio
async def test_ops_dashboard_dry_run_shows_summary(svarok_client: AsyncClient, in_memory_db) -> None:  # noqa: ANN001
    _seed_job(in_memory_db, status="failed")
    response = await svarok_client.post(
        "/ops",
        headers=ADMIN_HEADERS,
        data={"tenant": "", "limit": "1", "since": "", "action": "dry_run"},
    )
    assert response.status_code == 200
    assert "dry-run" in response.text.lower()
