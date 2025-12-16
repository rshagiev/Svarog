from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models
from services.leshiy import policies as policy_loader

SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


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

    replay = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay.status_code == 200
    actions = [entry["action"] for entry in replay.json()["events"]]
    assert "job_leased" in actions
    assert "pipeline_completed" in actions
    vet_policy_event = next(
        event
        for event in replay.json()["events"]
        if event["action"] == "pipeline_step_completed" and event["data"].get("tool_name") == "chat_file_vet_guard"
    )
    assert vet_policy_event["data"]["policy_key"] == "file_vet_default"
    assert vet_policy_event["data"]["policy_version"] == 1

    # Добавляем новую версию file vet политики и активируем
    admin_response = await gateway_client.get(
        "/admin/policies",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
    )
    assert admin_response.status_code == 200
    policies = admin_response.json()["items"]
    policy_entry = next(policy for policy in policies if policy["key"] == "file_vet_default")
    policy_uuid = uuid.UUID(policy_entry["id"])

    session = gateway_api.SessionLocal()
    try:
        with session.begin():
            session.execute(
                sa.insert(gateway_models.policy_versions).values(
                    id=uuid.uuid4(),
                    policy_id=policy_uuid,
                    version=2,
                    is_active=False,
                    body={"blocked_keywords": ["malware"], "max_size_mb": 25},
                    created_at=datetime.now(timezone.utc),
                    created_by="test",
                )
            )
    finally:
        session.close()
    policy_loader.invalidate_policy_cache("file_vet_default")
    activate_resp = await gateway_client.post(
        f"/admin/policies/{policy_uuid}/activate",
        headers={"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN},
        json={"version": 2},
    )
    assert activate_resp.status_code == 200
    policy_loader.invalidate_policy_cache("file_vet_default")

    # Загружаем новый файл и убеждаемся, что pipeline использует обновлённую политику
    second_file = tmp_path / "payload_v2.txt"
    second_file.write_text("demo vet content updated")
    response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("payload_v2.txt", second_file.read_bytes(), "text/plain")},
    )
    assert response.status_code == 200
    second_file_uuid = uuid.UUID(response.json()["file_id"])
    session = gateway_api.SessionLocal()
    try:
        job_row = (
            session.execute(
                sa.select(gateway_models.jobs.c.trace_id).where(
                    gateway_models.jobs.c.doc_id == second_file_uuid,
                    gateway_models.jobs.c.job_type == gateway_api.CHAT_FILE_VET_JOB_TYPE,
                )
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert job_row is not None
    second_trace = str(job_row["trace_id"])

    await worker_runner()

    replay_v2 = await svarok_client.get(f"/replay/{second_trace}", headers=SVAROK_ADMIN_HEADERS)
    assert replay_v2.status_code == 200
    vet_event_v2 = next(
        event
        for event in replay_v2.json()["events"]
        if event["action"] == "pipeline_step_completed" and event["data"].get("tool_name") == "chat_file_vet_guard"
    )
    assert vet_event_v2["data"]["policy_version"] == 2
    assert vet_event_v2["data"]["policy_source"] == "db"
