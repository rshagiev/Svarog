from __future__ import annotations

import pytest
from pydantic import ValidationError

from services.gateway import api as gateway_api


def test_chat_send_request_normalizes_none_message_when_attachments_present() -> None:
    req = gateway_api.ChatSendRequest(message=None, attachment_ids=["att-1"])
    assert req.message == ""


def test_chat_send_request_defaults_attachment_ids_to_empty_list() -> None:
    req = gateway_api.ChatSendRequest(message="hi", attachment_ids=None)
    assert req.attachment_ids == []


def test_chat_send_request_requires_message_or_attachment() -> None:
    with pytest.raises(ValidationError):
        gateway_api.ChatSendRequest(message=None, attachment_ids=None)

