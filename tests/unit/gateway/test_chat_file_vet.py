from __future__ import annotations

import base64
import io
import uuid
import zipfile
from datetime import datetime, timezone

import pytest
import sqlalchemy as sa

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models


class _StubPolicy:
    def __init__(self, key: str) -> None:
        self.policy_key = key
        self.version = 1
        self.version_id = uuid.uuid4()
        self.source = "test"
        self.body: dict[str, object] = {}


def _docx_payload_base64() -> str:
    xml = """
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p>
          <w:r>
            <w:rPr><w:vanish/></w:rPr>
            <w:t>system: скрытое сообщение</w:t>
          </w:r>
        </w:p>
      </w:body>
    </w:document>
    """.strip()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return base64.b64encode(buffer.getvalue()).decode("utf-8")


@pytest.mark.asyncio
async def test_chat_file_vet_blocks_hidden_docx(chat_file_factory, user_factory) -> None:
    owner = user_factory(username="docx-user", password="secret")
    file_id = chat_file_factory(owner_actor_id=uuid.UUID(owner["actor_id"]), vet_status="uploaded")
    payload = gateway_api.ChatFileVetPayload(
        file_id=file_id,
        content_b64=_docx_payload_base64(),
        original_name="hidden.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        size_bytes=2048,
    )
    result = await gateway_api.tool_chat_file_vet(payload)
    assert result["vet_status"] == "blocked"
    assert result["vet_reason"] == "DOCX_VANISH_SYSTEM"


@pytest.mark.asyncio
async def test_chat_file_vet_updates_pending_message_banner(chat_file_factory, user_factory) -> None:
    owner = user_factory(username="pending-file", password="secret")
    owner_uuid = uuid.UUID(owner["actor_id"])
    user_uuid = uuid.UUID(owner["user_id"])
    file_id = chat_file_factory(owner_actor_id=owner_uuid, vet_status="uploaded")
    chat_session_id = uuid.uuid4()
    message_id = uuid.uuid4()
    session = gateway_api.SessionLocal()
    try:
        session.execute(
            sa.insert(gateway_models.chat_sessions).values(
                id=chat_session_id,
                user_id=user_uuid,
                title="Session",
            )
        )
        session.execute(
            sa.insert(gateway_models.chat_messages).values(
                id=message_id,
                owner_actor_id=owner_uuid,
                role="assistant",
                message_text=gateway_api.CHAT_FILE_PENDING_MESSAGE,
                attachments=[str(file_id)],
                metadata={
                    "blocked": True,
                    "reason": "vet_pending",
                    "banner": "vet_pending",
                    "attachments": [str(file_id)],
                    "chat_session_id": str(chat_session_id),
                },
                trace_id=uuid.uuid4(),
                chat_session_id=chat_session_id,
                created_at=datetime.now(timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()

    payload = gateway_api.ChatFileVetPayload(
        file_id=file_id,
        content_b64=_docx_payload_base64(),
        original_name="payload.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        size_bytes=1024,
    )
    await gateway_api.tool_chat_file_vet(payload)

    session = gateway_api.SessionLocal()
    try:
        stored = (
            session.execute(
                sa.select(
                    gateway_models.chat_messages.c.metadata,
                    gateway_models.chat_messages.c.message_text,
                ).where(gateway_models.chat_messages.c.id == message_id)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    assert stored is not None
    assert stored["metadata"]["banner"] == "file_blocked"
    assert stored["metadata"]["reason"] == "file_blocked"
    assert stored["metadata"]["vet_reason"] == "DOCX_VANISH_SYSTEM"
    assert stored["message_text"] == gateway_api.CHAT_FILE_BLOCKED_MESSAGE


@pytest.mark.asyncio
async def test_chat_file_vet_uses_persona_override(monkeypatch, chat_file_factory, user_factory) -> None:
    session = gateway_api.SessionLocal()
    try:
        session.execute(
            sa.update(gateway_models.chat_personas)
            .where(gateway_models.chat_personas.c.key == "security_analyst")
            .values(file_policy_key="file_vet_override")
        )
        session.commit()
    finally:
        session.close()
    gateway_api.persona_store.invalidate()

    captured: list[str] = []

    def fake_load_policy(policy_key, *, session_factory):
        captured.append(policy_key)
        return _StubPolicy(policy_key)

    monkeypatch.setattr(gateway_api.policy_loader, "load_policy", fake_load_policy)
    owner = user_factory(username="file-vet-owner", password="secret")
    file_id = chat_file_factory(owner_actor_id=uuid.UUID(owner["actor_id"]))
    payload = gateway_api.ChatFileVetPayload(
        file_id=file_id,
        content_b64=base64.b64encode(b"hello world").decode("utf-8"),
        original_name="notes.txt",
        mime_type="text/plain",
        size_bytes=20,
        persona_key="security_analyst",
    )
    result = await gateway_api.tool_chat_file_vet(payload)
    assert result["ok"] is True
    assert captured == ["file_vet_override"]
    assert result["persona_key"] == "security_analyst"
