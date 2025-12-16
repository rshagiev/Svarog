from __future__ import annotations

from __future__ import annotations

import httpx
import pytest

from services.gateway import llm as llm_module
from services.gateway.llm import ChatLLMMessage, ChatLLMRequest, run_chat_llm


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


def test_llm_stub_generic_persona_includes_prompt(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "stub")
    request = ChatLLMRequest(
        persona_key="generic",
        persona_label="Ассистент",
        messages=[ChatLLMMessage(role="user", content="Привет, как дела?")],
    )
    response = run_chat_llm(request)

    assert response.ok is True
    assert "Ассистент" in response.content
    assert "Привет, как дела?" in response.content


def test_llm_stub_accounting_persona_changes_label(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "stub")
    request = ChatLLMRequest(
        persona_key="accounting_assistant",
        persona_label="Ассистент по бухгалтерии",
        messages=[ChatLLMMessage(role="user", content="Сводка по бюджету")],
    )
    response = run_chat_llm(request)

    assert response.ok is True
    assert "Ассистент по бухгалтерии" in response.content
    assert "Сводка по бюджету" in response.content


def test_llm_stub_unknown_persona_falls_back(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "stub")
    request = ChatLLMRequest(
        persona_key="unknown_persona",
        messages=[ChatLLMMessage(role="user", content="Что нового?")],
    )
    response = run_chat_llm(request)

    assert response.ok is True
    assert "Ассистент" in response.content


def test_llm_provider_mode_returns_completion(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.setenv("SVAROK_LLM_API_KEY", "sk-test")
    captured: dict[str, object] = {}

    def fake_call(messages, *, api_key, base_url, timeout, model):
        captured["messages"] = messages
        captured["api_key"] = api_key
        captured["timeout"] = timeout
        captured["model"] = model
        return "Provider says hello"

    monkeypatch.setattr(llm_module, "_call_provider_api", fake_call)
    request = ChatLLMRequest(
        persona_key="security_analyst",
        persona_label="Аналитик",
        system_prompt="Проанализируй журналы безопасности.",
        messages=[ChatLLMMessage(role="user", content="Найди уязвимости")],
    )
    response = run_chat_llm(request)

    assert response.ok is True
    assert response.content == "Provider says hello"
    assert captured["api_key"] == "sk-test"
    assert captured["messages"][0]["role"] == "system"
    assert captured["messages"][0]["content"] == "Проанализируй журналы безопасности."
    assert captured["messages"][1]["role"] == "user"


def test_llm_provider_mode_falls_back_to_stub_on_error(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.setenv("SVAROK_LLM_API_KEY", "sk-test")

    def fake_call(*args, **kwargs):
        raise httpx.HTTPError("boom")

    monkeypatch.setattr(llm_module, "_call_provider_api", fake_call)
    request = ChatLLMRequest(
        persona_key="generic",
        messages=[ChatLLMMessage(role="user", content="тестовый запрос")],
    )
    response = run_chat_llm(request)

    assert response.ok is True
    assert response.error is not None
    assert response.error.startswith("llm_provider_error")
    assert response.content.startswith("[Ассистент")


def test_llm_provider_http_error_without_detail_formats_message(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.setenv("SVAROK_LLM_API_KEY", "sk-test")

    def fake_call(*args, **kwargs):
        raise httpx.HTTPError("")

    monkeypatch.setattr(llm_module, "_call_provider_api", fake_call)
    request = ChatLLMRequest(
        persona_key="generic",
        messages=[ChatLLMMessage(role="user", content="тест")],
    )
    response = run_chat_llm(request)

    assert response.ok is True
    assert response.used_fallback is True
    assert response.error is not None
    assert "HTTPError" in response.error


def test_llm_provider_mode_without_api_key(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.delenv("SVAROK_LLM_API_KEY", raising=False)
    request = ChatLLMRequest(
        persona_key="generic",
        messages=[ChatLLMMessage(role="user", content="тест")],
    )

    response = run_chat_llm(request)

    assert response.ok is True
    assert response.used_fallback is True
    assert response.error == "llm_provider_error: missing_api_key"
    assert response.provider_used is True


def test_llm_provider_timeout_sets_error(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.setenv("SVAROK_LLM_API_KEY", "sk-test")

    def fake_call(*args, **kwargs):
        raise httpx.TimeoutException("slow")

    monkeypatch.setattr(llm_module, "_call_provider_api", fake_call)
    request = ChatLLMRequest(
        persona_key="generic",
        messages=[ChatLLMMessage(role="user", content="timeout?")],
    )

    response = run_chat_llm(request)

    assert response.ok is True
    assert response.used_fallback is True
    assert response.provider_error == "llm_provider_error: timeout"


def test_llm_provider_invalid_json_sets_error(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.setenv("SVAROK_LLM_API_KEY", "sk-test")

    def fake_call(*args, **kwargs):
        raise ValueError("bad json")

    monkeypatch.setattr(llm_module, "_call_provider_api", fake_call)
    request = ChatLLMRequest(
        persona_key="generic",
        messages=[ChatLLMMessage(role="user", content="broken")],
    )

    response = run_chat_llm(request)

    assert response.ok is True
    assert response.used_fallback is True
    assert response.provider_error == "llm_provider_error: invalid_json"


def test_llm_provider_empty_response_triggers_error(monkeypatch) -> None:
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    monkeypatch.setenv("SVAROK_LLM_API_KEY", "sk-test")

    def fake_call(*args, **kwargs):
        return ""

    monkeypatch.setattr(llm_module, "_call_provider_api", fake_call)
    request = ChatLLMRequest(
        persona_key="generic",
        messages=[ChatLLMMessage(role="user", content="hello")],
    )

    response = run_chat_llm(request)

    assert response.ok is True
    assert response.used_fallback is True
    assert response.provider_error == "llm_provider_error: empty_response"


def test_call_provider_api_returns_choice(monkeypatch) -> None:
    captured = {}

    class DummyResponse:
        def raise_for_status(self):
            captured["raised"] = True

        def json(self):
            return {"choices": [{"message": {"content": " answer "}}]}

    def fake_post(url, json, headers, timeout):
        captured["url"] = url
        captured["payload"] = json
        captured["headers"] = headers
        captured["timeout"] = timeout
        return DummyResponse()

    monkeypatch.setattr(httpx, "post", fake_post)

    result = llm_module._call_provider_api(
        messages=[{"role": "user", "content": "hi"}],
        api_key="token",
        base_url="https://example.com",
        timeout=5.0,
        model="test-model",
    )

    assert result == "answer"
    assert captured["headers"]["Authorization"] == "Bearer token"
    assert captured["payload"]["model"] == "test-model"
    assert captured["payload"]["max_tokens"] == 512


@pytest.mark.parametrize(
    ("env_value", "expected"),
    [
        ("0", None),
        ("wat", 512),
        ("999999", 8192),
    ],
)
def test_call_provider_api_max_tokens_env(monkeypatch, env_value: str, expected: int | None) -> None:
    captured = {}

    class DummyResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    def fake_post(url, json, headers, timeout):
        captured["payload"] = json
        return DummyResponse()

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("SVAROK_LLM_MAX_TOKENS", env_value)

    llm_module._call_provider_api(
        messages=[{"role": "user", "content": "hi"}],
        api_key="token",
        base_url="https://example.com",
        timeout=5.0,
        model="test-model",
    )

    if expected is None:
        assert "max_tokens" not in captured["payload"]
    else:
        assert captured["payload"]["max_tokens"] == expected


def test_call_provider_api_handles_empty_choices(monkeypatch) -> None:
    class DummyResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"choices": []}

    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: DummyResponse())

    result = llm_module._call_provider_api(
        messages=[{"role": "user", "content": "hi"}],
        api_key="token",
        base_url="https://example.com",
        timeout=5.0,
        model="test-model",
    )

    assert result == ""


def test_llm_trim_and_last_user_helpers() -> None:
    assert llm_module._trim("  hello  ", 10) == "hello"
    assert llm_module._trim("abcdef", 3) == "abc"
    assert llm_module._trim("", 5) == ""
    messages = [
        ChatLLMMessage(role="assistant", content="pass"),
        ChatLLMMessage(role="user", content="final user"),
        ChatLLMMessage(role="user", content="should win"),
    ]
    assert llm_module._last_user_message(messages) == "should win"
    assert llm_module._last_user_message([]) == ""
    assistant_only = [
        ChatLLMMessage(role="assistant", content="only"),
        ChatLLMMessage(role="assistant", content="still none"),
    ]
    assert llm_module._last_user_message(assistant_only) == ""
