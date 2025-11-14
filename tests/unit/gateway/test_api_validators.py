from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from services.gateway import api as gateway_api


def test_chat_llm_request_requires_text():
    with pytest.raises(ValidationError):
        gateway_api.ChatLLMRequest(
            actor_id="actor",
            chat_session_id="session",
            message_text="   ",
        )

    model = gateway_api.ChatLLMRequest(
        actor_id="actor",
        chat_session_id="session",
        message_text="describe report",
    )
    assert model.message_text == "describe report"


def test_chat_output_guard_request_requires_text():
    with pytest.raises(ValidationError):
        gateway_api.ChatOutputGuardRequest(
            actor_id="actor",
            chat_session_id="session",
            response_text="",
        )

    model = gateway_api.ChatOutputGuardRequest(
        actor_id="actor",
        chat_session_id="session",
        response_text="all good",
    )
    assert model.response_text == "all good"


def test_normalize_helpers_validate_inputs():
    with pytest.raises(ValueError):
        gateway_api._normalize_actor_type("invalid-role")
    assert gateway_api._normalize_actor_type("Human") == "human"

    with pytest.raises(ValueError):
        gateway_api._normalize_tool_name("  ")
    assert gateway_api._normalize_tool_name("chat_guarded_v1") == "chat_guarded_v1"

    with pytest.raises(ValueError):
        gateway_api._normalize_job_type("")
    assert gateway_api._normalize_job_type("chat_message") == "chat_message"

    with pytest.raises(ValueError):
        gateway_api._normalize_route_kind("workflow")
    assert gateway_api._normalize_route_kind(None) == "tool"

    assert gateway_api._normalize_pipeline_name(None) is None
    with pytest.raises(ValueError):
        gateway_api._normalize_pipeline_name("  ")
    assert gateway_api._normalize_pipeline_name("chat_guarded_v1") == "chat_guarded_v1"


def test_serialize_policy_helpers():
    policy_id = uuid.uuid4()
    policy = gateway_api._serialize_policy(
        {
            "id": policy_id,
            "key": "example",
            "description": "Demo",
            "active_version": 2,
            "active_version_id": uuid.uuid4(),
        }
    )
    assert policy["id"] == str(policy_id)
    assert policy["source"] == "db"

    version = gateway_api._serialize_policy_version(
        {
            "id": uuid.uuid4(),
            "version": "4",
            "is_active": True,
            "created_at": "2024-01-01T00:00:00Z",
            "created_by": "ops",
        }
    )
    assert version["version"] == 4
    assert version["is_active"] is True


def test_ensure_uuid_handles_inputs():
    sample = uuid.uuid4()
    assert gateway_api._ensure_uuid(sample) == sample
    assert gateway_api._ensure_uuid(str(sample)) == sample
    assert gateway_api._ensure_uuid("not-a-uuid") is None
