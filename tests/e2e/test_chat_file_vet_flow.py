from __future__ import annotations

import uuid
import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models


async def _login(client, username: str, password: str) -> str:
    response = await client.post("/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.asyncio
async def test_chat_file_vet_flow(
    gateway_client,
    user_factory,
    worker_runner,
    svarok_client,
    tmp_path,
    monkeypatch,
):
    user = user_factory(username="vet-e2e", password="secret")
    uploads_dir = tmp_path / "chat_vet"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)

    token = await _login(gateway_client, user["username"], user["password"])
    target_file = tmp_path / "payload.txt"
    target_file.write_text("demo vet content")

    response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("payload.txt", target_file.read_bytes(), "text/plain")},
    )
    assert response.status_code == 200
    file_uuid = uuid.UUID(response.json()["file_id"])

    session = gateway_api.SessionLocal()
    try:
        job_row = (
            session.execute(
                sa.select(gateway_models.jobs.c.trace_id).where(
                    gateway_models.jobs.c.doc_id == file_uuid,
                    gateway_models.jobs.c.job_type == gateway_api.CHAT_FILE_VET_JOB_TYPE,
                )
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert job_row is not None
    trace_id = str(job_row["trace_id"])

    await worker_runner()

    session = gateway_api.SessionLocal()
    try:
        vet_row = (
            session.execute(
                sa.select(gateway_models.chat_files.c.vet_status).where(gateway_models.chat_files.c.id == file_uuid)
            )
            .scalars()
            .first()
        )
    finally:
        session.close()
    assert vet_row == "vetted_ok"

    replay = await svarok_client.get(f"/replay/{trace_id}")
    assert replay.status_code == 200
    actions = [entry["action"] for entry in replay.json()["events"]]
    assert "job_leased" in actions
    assert "pipeline_completed" in actions
