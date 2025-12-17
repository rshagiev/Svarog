from __future__ import annotations

import json
import subprocess
import textwrap
from pathlib import Path

import pytest

from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_chat_profile_includes_personas(gateway_client, user_factory):
    user = user_factory(username="profile-user", password="secret")
    login = await gateway_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    assert login.status_code == 200
    token = login.json()["access_token"]

    response = await gateway_client.get("/chat/profile", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    payload = response.json()
    personas = payload.get("personas") or []
    assert personas, "profile should include personas from chat_personas"
    first = personas[0]
    assert "system_prompt_preview" in first
    assert "input_policy_key" in first
    assert "recommended_data_domain_key" in first


@pytest.mark.asyncio
async def test_chat_profile_filters_personas_by_access(gateway_client, user_factory, persona_access_factory):
    user = user_factory(username="profile-filtered", password="secret")
    persona_access_factory(actor_id=user["actor_id"], persona_key="generic")
    persona_access_factory(actor_id=user["actor_id"], persona_key="accounting_assistant")
    token_response = await gateway_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    token = token_response.json()["access_token"]

    response = await gateway_client.get("/chat/profile", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    payload = response.json()
    persona_keys = {persona["key"] for persona in payload.get("personas", [])}
    assert persona_keys == {"generic", "accounting_assistant"}
    assert payload["default_persona"] in persona_keys


@pytest.mark.asyncio
async def test_chat_profile_retains_all_personas_without_bindings(gateway_client, user_factory, persona_access_factory):
    user = user_factory(username="profile-unrestricted", password="secret")
    token_response = await gateway_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    token = token_response.json()["access_token"]

    response = await gateway_client.get("/chat/profile", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    payload = response.json()
    personas = payload.get("personas") or []
    # ensure the seeded personas are visible when нет привязок
    assert any(entry["key"] == gateway_api.DEFAULT_CHAT_PERSONA_KEY for entry in personas)


@pytest.mark.asyncio
async def test_chat_profile_includes_hr_persona_with_recommended_domain(gateway_client, user_factory):
    user = user_factory(username="profile-hr", password="secret")
    login = await gateway_client.post("/auth/login", json={"username": user["username"], "password": user["password"]})
    token = login.json()["access_token"]

    response = await gateway_client.get("/chat/profile", headers={"Authorization": f"Bearer {token}"})
    payload = response.json()
    personas = payload.get("personas") or []
    hr_entry = next((entry for entry in personas if entry.get("key") == "hr_assistant"), None)
    assert hr_entry, "hr_assistant persona should be exposed"
    assert hr_entry["recommended_data_domain_key"] == "hr"


def test_persona_recommended_domains_exist_in_data_domain_catalog():
    session = gateway_api.SessionLocal()
    try:
        result = session.execute(
            gateway_api.sa.select(gateway_api.models.data_domains.c.key)
        ).scalars()
        existing_keys = {key for key in result if key}
    finally:
        session.close()
    for persona_key, domain_key in gateway_api.PERSONA_RECOMMENDED_DOMAIN_MAP.items():
        assert domain_key in existing_keys, f"{persona_key} points to missing data domain '{domain_key}'"


def _run_domain_helper(accessible, recommended):
    root = Path(__file__).resolve().parents[3]
    module_path = root / "services" / "gateway" / "ui" / "static" / "chat-domain-helper.mjs"
    module_url = f"file://{module_path.as_posix()}"
    script = textwrap.dedent(
        f"""
        import {{ selectPersonaDomain }} from "{module_url}";
        const result = selectPersonaDomain({json.dumps(accessible)}, {json.dumps(recommended)});
        console.log(JSON.stringify(result));
        """
    )
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        check=True,
        capture_output=True,
        text=True,
        cwd=root,
    )
    return json.loads(completed.stdout.strip())


def test_chat_console_domain_fallback_logic():
    only_generic = _run_domain_helper(["generic"], "accounting")
    assert only_generic["domainKey"] == "generic"
    assert only_generic["showBanner"] is True
    assert only_generic["missingKey"] == "accounting"

    has_accounting = _run_domain_helper(["generic", "accounting"], "accounting")
    assert has_accounting["domainKey"] == "accounting"
    assert has_accounting["showBanner"] is False
    assert has_accounting["missingKey"] is None
