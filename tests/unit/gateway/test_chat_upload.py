from __future__ import annotations

from pathlib import Path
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
async def test_chat_upload_success(gateway_client, user_factory, tmp_path, monkeypatch):
    user = user_factory(username="uploader", password="secret")
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)

    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("test.txt", b"hello", "text/plain")},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    file_uuid = uuid.UUID(body["file_id"])
    assert body["data_domain_key"] == "generic"

    session = gateway_api.SessionLocal()
    try:
        stored = (
            session.execute(
                sa.select(
                    gateway_models.chat_files.c.id,
                    gateway_models.chat_files.c.owner_actor_id,
                    gateway_models.chat_files.c.stored_path,
                    gateway_models.chat_files.c.size_bytes,
                    gateway_models.chat_files.c.vet_status,
                    gateway_models.chat_files.c.data_domain_id,
                ).where(gateway_models.chat_files.c.id == file_uuid)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert stored is not None
    assert str(stored["owner_actor_id"]) == user["actor_id"]
    assert stored["size_bytes"] == 5
    assert stored["vet_status"] == "uploaded"
    assert Path(stored["stored_path"]).exists()
    assert "/quarantine/" in str(stored["stored_path"])
    assert "/generic/" in str(stored["stored_path"])
    domain_row = (
        session.execute(
            sa.select(gateway_models.data_domains.c.id).where(gateway_models.data_domains.c.key == "generic")
        )
        .scalars()
        .first()
    )
    assert stored["data_domain_id"] == domain_row
    assert body["vet_status"] == "uploaded"


@pytest.mark.asyncio
async def test_chat_upload_sets_explicit_domain(
    gateway_client,
    user_factory,
    tmp_path,
    monkeypatch,
):
    user = user_factory(username="accountant", password="secret")
    uploads_dir = tmp_path / "uploads-domain"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        data={"data_domain_key": "accounting"},
        files={"file": ("report.txt", b"balance", "text/plain")},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["data_domain_key"] == "accounting"
    file_uuid = uuid.UUID(payload["file_id"])

    session = gateway_api.SessionLocal()
    try:
        stored_domain = (
            session.execute(
                sa.select(gateway_models.chat_files.c.data_domain_id).where(gateway_models.chat_files.c.id == file_uuid)
            )
            .scalars()
            .first()
        )
        accounting_id = (
            session.execute(
                sa.select(gateway_models.data_domains.c.id).where(gateway_models.data_domains.c.key == "accounting")
            )
            .scalars()
            .first()
        )
    finally:
        session.close()
    assert stored_domain == accounting_id
    stored_path = (
        session.execute(
            sa.select(gateway_models.chat_files.c.stored_path).where(gateway_models.chat_files.c.id == file_uuid)
        )
        .scalars()
        .first()
    )
    assert "/accounting/quarantine/" in str(stored_path)


@pytest.mark.asyncio
async def test_chat_upload_rejects_unknown_domain(
    gateway_client,
    user_factory,
    tmp_path,
    monkeypatch,
):
    user = user_factory(username="bad_domain", password="secret")
    uploads_dir = tmp_path / "uploads-unknown"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        data={"data_domain_key": "nonexistent"},
        files={"file": ("note.txt", b"oops", "text/plain")},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "invalid_data_domain"


@pytest.mark.asyncio
async def test_chat_upload_missing_file_returns_400(gateway_client, user_factory, monkeypatch, tmp_path):
    user = user_factory(username="no_file", password="secret")
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", tmp_path / "uploads2")
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={},
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "file_required"


@pytest.mark.asyncio
async def test_chat_upload_requires_auth(gateway_client, user_factory, tmp_path, monkeypatch):
    user_factory(username="upload_auth", password="secret")
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", tmp_path / "uploads3")

    response = await gateway_client.post(
        "/chat/upload",
        files={"file": ("test.txt", b"hello", "text/plain")},
    )

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_chat_upload_enqueues_vet_job(gateway_client, user_factory, tmp_path, monkeypatch):
    user = user_factory(username="vetjob", password="secret")
    uploads_dir = tmp_path / "uploads4"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("notes.txt", b"safe content", "text/plain")},
    )

    assert response.status_code == 200
    file_uuid = uuid.UUID(response.json()["file_id"])
    session = gateway_api.SessionLocal()
    try:
        job_row = (
            session.execute(
                sa.select(gateway_models.jobs.c.job_type, gateway_models.jobs.c.doc_id).where(
                    gateway_models.jobs.c.doc_id == file_uuid
                )
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert job_row is not None
    assert job_row["job_type"] == gateway_api.CHAT_FILE_VET_JOB_TYPE


@pytest.mark.asyncio
async def test_chat_upload_vet_job_updates_status(
    gateway_client,
    user_factory,
    tmp_path,
    monkeypatch,
    worker_runner,
):
    user = user_factory(username="vetrun", password="secret")
    uploads_dir = tmp_path / "uploads5"
    uploads_dir.mkdir()
    monkeypatch.setattr(gateway_api, "CHAT_UPLOAD_DIR", uploads_dir)
    token = await _login(gateway_client, user["username"], user["password"])

    response = await gateway_client.post(
        "/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": ("notes.txt", b"clean text", "text/plain")},
    )

    assert response.status_code == 200
    file_uuid = uuid.UUID(response.json()["file_id"])

    await worker_runner()

    session = gateway_api.SessionLocal()
    try:
        row = (
            session.execute(
                sa.select(gateway_models.chat_files.c.vet_status, gateway_models.chat_files.c.vet_reason).where(
                    gateway_models.chat_files.c.id == file_uuid
                )
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert row is not None
    assert row["vet_status"] == "vetted_ok"
    assert row["vet_reason"] is None
    stored_path = (
        session.execute(
            sa.select(gateway_models.chat_files.c.stored_path).where(gateway_models.chat_files.c.id == file_uuid)
        )
        .scalars()
        .first()
    )
    assert stored_path
    assert "/vetted/" in str(stored_path)
