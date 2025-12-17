from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest

from services.gateway import api as gateway_api


def test_public_serializers_hide_stored_path():
    file_id = uuid.uuid4()
    file_row = {
        "id": file_id,
        "original_name": "secret.txt",
        "mime_type": "text/plain",
        "size_bytes": 4,
        "vet_status": "vetted_ok",
        "vet_reason": None,
        "data_domain_id": uuid.uuid4(),
        "data_domain_key": "generic",
        "vet_policy_key": None,
        "vet_policy_version": None,
        "vet_policy_version_id": None,
        "vet_policy_source": None,
        "vet_trace_id": uuid.uuid4(),
        "created_at": datetime.now(timezone.utc),
        "stored_path": "/tmp/secret/path",
    }

    serialized = gateway_api._serialize_chat_file(file_row)
    assert "stored_path" not in serialized

    message_row = {
        "id": uuid.uuid4(),
        "role": "user",
        "message_text": "hello",
        "attachments": [file_id],
        "metadata": {},
        "trace_id": uuid.uuid4(),
        "chat_session_id": uuid.uuid4(),
        "created_at": datetime.now(timezone.utc),
    }
    history_entry = gateway_api._serialize_chat_history_message(message_row, {str(file_id): file_row})
    assert history_entry["files"], "expected serialized attachments"
    assert "stored_path" not in history_entry["files"][0]
    assert "stored_path" not in history_entry


@pytest.mark.asyncio
async def test_tool_chat_file_load_includes_stored_path(monkeypatch, tmp_path):
    file_id = uuid.uuid4()
    stored_path = tmp_path / "generic" / "vetted" / "file.bin"
    row = {
        "id": file_id,
        "original_name": "file.bin",
        "mime_type": "application/octet-stream",
        "size_bytes": 2,
        "vet_status": "vetted_ok",
        "vet_reason": None,
        "stored_path": str(stored_path),
    }

    class _DummyResult:
        def mappings(self):
            return self

        def first(self):
            return row

    class _DummySession:
        def execute(self, stmt):
            return _DummyResult()

        def close(self):
            pass

    monkeypatch.setattr(gateway_api, "SessionLocal", lambda: _DummySession())
    payload = gateway_api.ChatFileLoadRequest(file_id=file_id, include_content=False)

    response = await gateway_api.tool_chat_file_load(payload)

    assert response["ok"] is True
    assert response["stored_path"] == str(stored_path)
