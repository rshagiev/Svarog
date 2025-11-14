from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


@pytest.mark.asyncio
async def test_admin_list_personas(gateway_client):
    response = await gateway_client.get("/admin/personas", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["personas"]


@pytest.mark.asyncio
async def test_admin_create_persona_and_conflict(gateway_client):
    persona_payload = {
        "key": "demo_persona",
        "label": "Демо персона",
        "description": "Новая роль для демонстраций",
        "system_prompt": "Ты говоришь лаконично и подчёркиваешь риски.",
        "input_policy_key": "chat_input_demo",
        "output_policy_key": "chat_output_demo",
        "file_policy_key": "file_vet_demo",
    }
    created = await gateway_client.post("/admin/personas", headers=ADMIN_HEADERS, json=persona_payload)
    assert created.status_code == 200
    body = created.json()
    assert body["persona"]["key"] == "demo_persona"
    assert body["persona"]["system_prompt"].startswith("Ты говоришь")

    duplicate = await gateway_client.post("/admin/personas", headers=ADMIN_HEADERS, json=persona_payload)
    assert duplicate.status_code == 409


@pytest.mark.asyncio
async def test_admin_update_persona(gateway_client):
    response = await gateway_client.patch(
        "/admin/personas/generic",
        headers=ADMIN_HEADERS,
        json={"label": "Новый ассистент", "system_prompt": "Обновлённый промт"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["persona"]["label"] == "Новый ассистент"
    assert body["persona"]["system_prompt"] == "Обновлённый промт"


@pytest.mark.asyncio
async def test_admin_delete_persona_blocks_in_use(gateway_client, user_factory):
    create_resp = await gateway_client.post(
        "/admin/personas",
        headers=ADMIN_HEADERS,
        json={
            "key": "temp_persona",
            "label": "Временная персона",
            "system_prompt": "Используется только в тесте",
        },
    )
    assert create_resp.status_code == 200

    user = user_factory(username="persona-owner", password="secret")
    login = await gateway_client.post(
        "/auth/login",
        json={"username": user["username"], "password": user["password"]},
    )
    token = login.json()["access_token"]
    create_session = await gateway_client.post(
        "/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
        json={"title": "Persona demo", "persona_key": "temp_persona"},
    )
    assert create_session.status_code == 201
    assert create_session.json()["session"]["persona_key"] == "temp_persona"
    session = gateway_api.SessionLocal()
    try:
        assert gateway_api._persona_usage_count(session, "temp_persona") > 0
    finally:
        session.close()

    in_use = await gateway_client.delete("/admin/personas/temp_persona", headers=ADMIN_HEADERS)
    assert in_use.status_code == 400

    session = gateway_api.SessionLocal()
    try:
        session.execute(
            sa.delete(gateway_models.chat_sessions).where(
                gateway_models.chat_sessions.c.persona_key == "temp_persona"
            )
        )
        session.commit()
    finally:
        session.close()

    deleted = await gateway_client.delete("/admin/personas/temp_persona", headers=ADMIN_HEADERS)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
