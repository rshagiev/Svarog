from __future__ import annotations

import pytest

from services.gateway import api as gateway_api
from services.gateway import llm as llm_harness

ADMIN_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN or "dev-admin-token"}


@pytest.mark.asyncio
async def test_admin_llm_health_stub(monkeypatch: pytest.MonkeyPatch, gateway_client):
    monkeypatch.setenv("SVAROK_LLM_MODE", "stub")

    response = await gateway_client.get("/admin/llm/health", headers=ADMIN_HEADERS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "stub"
    assert payload["ok"] is True
    assert payload["provider_ok"] is False
    assert payload["used_fallback"] is False
    assert isinstance(payload["snippet"], str)
    assert payload["snippet"]


@pytest.mark.asyncio
async def test_admin_llm_health_provider(monkeypatch: pytest.MonkeyPatch, gateway_client):
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.setenv("SVAROK_LLM_API_KEY", "fake-key")

    def _fake_call_provider_api(messages, *, api_key, base_url, timeout, model):
        assert isinstance(messages, list)
        assert api_key == "fake-key"
        return "provider-ok"

    monkeypatch.setattr(llm_harness, "_call_provider_api", _fake_call_provider_api)

    response = await gateway_client.get("/admin/llm/health", headers=ADMIN_HEADERS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["mode"] == "provider"
    assert payload["ok"] is True
    assert payload["provider_ok"] is True
    assert payload["used_fallback"] is False
    assert payload["snippet"] == "provider-ok"
