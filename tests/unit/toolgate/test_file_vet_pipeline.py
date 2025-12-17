from __future__ import annotations

import uuid
from pathlib import Path

import pytest

import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models


@pytest.mark.asyncio
async def test_file_vet_pipeline_marks_file_ok(
    toolgate_sync_client,
    chat_file_factory,
    user_factory,
    tmp_path,
    monkeypatch,
) -> None:
    owner = user_factory(username="vet-ok", password="secret")
    file_path = tmp_path / "report.txt"
    file_path.write_text("safe content")
    uploads_dir = tmp_path / "uploads-vet-ok"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)
    file_id = chat_file_factory(
        owner_actor_id=uuid.UUID(owner["actor_id"]),
        stored_path=str(file_path),
        vet_status="uploaded",
    )

    response = toolgate_sync_client.post(
        "/v1/pipelines/file_vet_v1/execute",
        json={
            "trace_id": str(uuid.uuid4()),
            "tenant_id": gateway_api.CHAT_FILE_TENANT_ID,
            "payload": {"file_id": str(file_id)},
            "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
        },
        headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["final_output"]["vet_status"] == "vetted_ok"
    assert body["final_output"]["policy_key"] == "file_vet_default"

    session = gateway_api.SessionLocal()
    try:
        row = (
            session.execute(
                sa.select(gateway_models.chat_files.c.vet_status).where(gateway_models.chat_files.c.id == file_id)
            )
            .scalars()
            .first()
        )
    finally:
        session.close()
    assert row == "vetted_ok"
    session = gateway_api.SessionLocal()
    try:
        stored_path = (
            session.execute(
                sa.select(gateway_models.chat_files.c.stored_path).where(gateway_models.chat_files.c.id == file_id)
            )
            .scalars()
            .first()
        )
    finally:
        session.close()
    assert stored_path
    assert "/vetted/" in str(stored_path)


@pytest.mark.asyncio
async def test_file_vet_pipeline_blocks_malicious(
    toolgate_sync_client,
    chat_file_factory,
    user_factory,
    tmp_path,
    monkeypatch,
) -> None:
    owner = user_factory(username="vet-block", password="secret")
    file_path = tmp_path / "bad.txt"
    file_path.write_text("detected malware payload")
    uploads_dir = tmp_path / "uploads-vet-block"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)
    file_id = chat_file_factory(
        owner_actor_id=uuid.UUID(owner["actor_id"]),
        stored_path=str(file_path),
        vet_status="uploaded",
    )

    response = toolgate_sync_client.post(
        "/v1/pipelines/file_vet_v1/execute",
        json={
            "trace_id": str(uuid.uuid4()),
            "tenant_id": gateway_api.CHAT_FILE_TENANT_ID,
            "payload": {"file_id": str(file_id)},
            "actor_id": gateway_api.CHAT_PIPELINE_ACTOR_ID,
        },
        headers={"X-Service-Token": gateway_api.TOOLGATE_TOKEN},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["final_output"]["vet_status"] == "blocked"
    assert body["final_output"]["policy_key"] == "file_vet_default"

    session = gateway_api.SessionLocal()
    try:
        row = (
            session.execute(
                sa.select(
                    gateway_models.chat_files.c.vet_status,
                    gateway_models.chat_files.c.vet_reason,
                ).where(gateway_models.chat_files.c.id == file_id)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert row["vet_status"] == "blocked"
    assert row["vet_reason"]
