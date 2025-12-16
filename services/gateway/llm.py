from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional

import httpx

from services.lib import get_logger

logger = get_logger("gateway.llm")


class LLMMode(str, Enum):
    STUB = "stub"
    PROVIDER = "provider"


_DEFAULT_PERSONA_LABEL = "Ассистент"
_DEFAULT_SYSTEM_PROMPT = "You are a helpful assistant."
_SNIPPET_LIMIT = 200
_PROVIDER_MAX_USER_CHARS = 2000
_PROVIDER_DEFAULT_MAX_TOKENS = 512


@dataclass
class ChatLLMMessage:
    role: str  # "user" | "assistant" | "system"
    content: str


@dataclass
class ChatLLMRequest:
    persona_key: str
    messages: List[ChatLLMMessage]
    trace_id: Optional[str] = None
    chat_session_id: Optional[str] = None
    actor_id: Optional[str] = None
    persona_label: Optional[str] = None
    system_prompt: Optional[str] = None


@dataclass
class ChatLLMResponse:
    ok: bool
    content: str
    error: Optional[str] = None
    llm_mode: LLMMode = LLMMode.STUB
    provider_used: bool = False
    provider_error: Optional[str] = None
    used_fallback: bool = False


def get_llm_mode() -> LLMMode:
    raw = (os.getenv("SVAROK_LLM_MODE") or "stub").strip().lower()
    if raw == LLMMode.PROVIDER.value:
        return LLMMode.PROVIDER
    return LLMMode.STUB


def _trim(text: str, max_len: int) -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len]


def _last_user_message(messages: List[ChatLLMMessage] | None) -> str:
    if not messages:
        return ""
    for message in reversed(messages):
        if (message.role or "").strip().lower() == "user":
            return message.content or ""
    return ""


def _persona_label_text(value: str | None) -> str:
    text = (value or "").strip()
    return text or _DEFAULT_PERSONA_LABEL


def _system_prompt_text(value: str | None) -> str:
    text = (value or "").strip()
    return text or _DEFAULT_SYSTEM_PROMPT


def _run_stub_backend(request: ChatLLMRequest) -> ChatLLMResponse:
    label = _persona_label_text(request.persona_label)
    last_user = _last_user_message(request.messages)
    snippet = _trim(last_user, _SNIPPET_LIMIT) or "нет текста запроса"
    content = f"[{label}] LLM пока отключён. Последний запрос: {snippet}"
    return ChatLLMResponse(ok=True, content=content, llm_mode=LLMMode.STUB)


def _provider_settings() -> tuple[str, float, str]:
    api_url = os.getenv("SVAROK_LLM_API_URL", "https://api.openai.com/v1/chat/completions")
    timeout = float(os.getenv("SVAROK_LLM_TIMEOUT", "10"))
    model = os.getenv("SVAROK_LLM_MODEL", "gpt-4o-mini")
    return api_url, timeout, model


def _provider_max_tokens() -> int | None:
    raw = (os.getenv("SVAROK_LLM_MAX_TOKENS") or "").strip()
    if not raw:
        return _PROVIDER_DEFAULT_MAX_TOKENS
    try:
        value = int(raw)
    except ValueError:
        return _PROVIDER_DEFAULT_MAX_TOKENS
    if value <= 0:
        return None
    return max(1, min(value, 8192))


def _call_provider_api(
    messages: list[dict[str, str]],
    *,
    api_key: str,
    base_url: str,
    timeout: float,
    model: str,
) -> str:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0,
    }
    max_tokens = _provider_max_tokens()
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    response = httpx.post(base_url, json=payload, headers=headers, timeout=timeout)
    response.raise_for_status()
    body = response.json()
    choices = body.get("choices") or []
    if not choices:
        return ""
    first = choices[0] or {}
    message = first.get("message") or {}
    return (message.get("content") or "").strip()


def _run_provider_backend(request: ChatLLMRequest) -> ChatLLMResponse:
    api_key = (os.getenv("SVAROK_LLM_API_KEY") or "").strip()
    if not api_key:
        error = "llm_provider_error: missing_api_key"
        return ChatLLMResponse(
            ok=False,
            content="",
            error=error,
            llm_mode=LLMMode.PROVIDER,
            provider_used=True,
            provider_error=error,
        )
    last_user = _trim(_last_user_message(request.messages), _PROVIDER_MAX_USER_CHARS)
    prompt = last_user or "нет текста запроса"
    messages = [
        {"role": "system", "content": _system_prompt_text(request.system_prompt)},
        {"role": "user", "content": prompt},
    ]
    base_url, timeout, model = _provider_settings()
    try:
        completion = _call_provider_api(
            messages,
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            model=model,
        )
        if not completion:
            error = "llm_provider_error: empty_response"
            return ChatLLMResponse(
                ok=False,
                content="",
                error=error,
                llm_mode=LLMMode.PROVIDER,
                provider_used=True,
                provider_error=error,
            )
        return ChatLLMResponse(
            ok=True,
            content=completion,
            llm_mode=LLMMode.PROVIDER,
            provider_used=True,
        )
    except httpx.TimeoutException:
        error = "llm_provider_error: timeout"
        return ChatLLMResponse(
            ok=False,
            content="",
            error=error,
            llm_mode=LLMMode.PROVIDER,
            provider_used=True,
            provider_error=error,
        )
    except httpx.HTTPError as exc:
        detail = _trim(str(exc), 200)
        suffix = f" ({base_url})" if base_url else ""
        if detail:
            error = f"llm_provider_error: {exc.__class__.__name__}{suffix}: {detail}"
        else:
            error = f"llm_provider_error: {exc.__class__.__name__}{suffix}"
        return ChatLLMResponse(
            ok=False,
            content="",
            error=error,
            llm_mode=LLMMode.PROVIDER,
            provider_used=True,
            provider_error=error,
        )
    except ValueError:
        error = "llm_provider_error: invalid_json"
        return ChatLLMResponse(
            ok=False,
            content="",
            error=error,
            llm_mode=LLMMode.PROVIDER,
            provider_used=True,
            provider_error=error,
        )


def run_chat_llm(request: ChatLLMRequest) -> ChatLLMResponse:
    """
    Harness v2: stub by default, optional provider backend with safe fallback.
    """
    try:
        mode = get_llm_mode()
        if mode == LLMMode.PROVIDER:
            provider_response = _run_provider_backend(request)
            if provider_response.ok:
                return provider_response
            logger.warning(
                "chat_llm_provider_failed",
                error=provider_response.error,
                trace_id=request.trace_id,
                actor_id=request.actor_id,
                chat_session_id=request.chat_session_id,
            )
            fallback = _run_stub_backend(request)
            return ChatLLMResponse(
                ok=fallback.ok,
                content=fallback.content,
                error=provider_response.error,
                llm_mode=fallback.llm_mode,
                provider_used=provider_response.provider_used,
                provider_error=provider_response.provider_error or provider_response.error,
                used_fallback=True,
            )
        return _run_stub_backend(request)
    except Exception as exc:  # pragma: no cover - defensive guardrail
        logger.exception(
            "chat_llm_stub_failed",
            error=str(exc),
            trace_id=getattr(request, "trace_id", None),
            actor_id=getattr(request, "actor_id", None),
            chat_session_id=getattr(request, "chat_session_id", None),
        )
        return ChatLLMResponse(ok=False, content="", error="llm_stub_failed", llm_mode=LLMMode.STUB)
