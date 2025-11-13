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

    session = gateway_api.SessionLocal()
    try:
        stored = (
            session.execute(
                sa.select(
                    gateway_models.chat_files.c.id,
                    gateway_models.chat_files.c.owner_actor_id,
                    gateway_models.chat_files.c.stored_path,
                    gateway_models.chat_files.c.size_bytes,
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
    assert Path(stored["stored_path"]).exists()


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
