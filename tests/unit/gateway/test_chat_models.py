from __future__ import annotations

import pytest

from services.gateway import api as gateway_api


def test_chat_session_create_persona_allows_none():
    model = gateway_api.ChatSessionCreateRequest(persona_key=None)

    assert model.persona_key is None


def test_chat_session_update_persona_trims_and_allows_blank():
    model = gateway_api.ChatSessionUpdateRequest(persona_key="  demo ")
    assert model.persona_key == "demo"

    blank = gateway_api.ChatSessionUpdateRequest(persona_key="   ")
    assert blank.persona_key is None

    none_value = gateway_api.ChatSessionUpdateRequest(persona_key=None)
    assert none_value.persona_key is None


def test_chat_input_guard_requires_message_text():
    with pytest.raises(ValueError):
        gateway_api.ChatInputGuardRequest(
            actor_id="actor",
            chat_session_id="session",
            message_text="   ",
        )
