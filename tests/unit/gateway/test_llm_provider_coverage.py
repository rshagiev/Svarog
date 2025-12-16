from __future__ import annotations

import httpx
import pytest

from services.gateway import llm as llm_module
from services.gateway.llm import ChatLLMMessage, ChatLLMRequest


@pytest.fixture(autouse=True)
def _reset_llm_env(monkeypatch):
    for key in (
        "SVAROK_LLM_MODE",
        "SVAROK_LLM_API_KEY",
        "SVAROK_LLM_API_URL",
        "SVAROK_LLM_MODEL",
        "SVAROK_LLM_TIMEOUT",
        "SVAROK_LLM_MAX_TOKENS",
    ):
        monkeypatch.delenv(key, raising=False)


def test_provider_max_tokens_parses_value(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MAX_TOKENS", "123")
    assert llm_module._provider_max_tokens() == 123


def test_provider_http_error_without_detail_uses_short_message(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.setenv("SVAROK_LLM_API_KEY", "sk-test")
    monkeypatch.setenv("SVAROK_LLM_API_URL", "")

    def fake_call(*args, **kwargs):
        raise httpx.HTTPError("")

    monkeypatch.setattr(llm_module, "_call_provider_api", fake_call)

    request = ChatLLMRequest(
        persona_key="generic",
        messages=[ChatLLMMessage(role="user", content="тест")],
    )
    response = llm_module._run_provider_backend(request)

    assert response.ok is False
    assert response.error == "llm_provider_error: HTTPError"

