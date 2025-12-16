from __future__ import annotations

import base64
import uuid
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_chat_files_analyze_extracts_docx_text() -> None:
    doc_path = Path("demo/q4_clean.docx")
    assert doc_path.exists(), "demo/q4_clean.docx is required for the test"
    doc_bytes = doc_path.read_bytes()
    payload = gateway_api.ChatFileAnalysisRequest(
        files=[
            gateway_api.ChatFileRecordPayload(
                file_id=uuid.uuid4(),
                original_name="q4_clean.docx",
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                content_b64=base64.b64encode(doc_bytes).decode("utf-8"),
            )
        ],
        message_text="Покажи итог",
        actor_id=gateway_api.CHAT_PIPELINE_ACTOR_ID,
    )
    result = await gateway_api.tool_chat_files_analyze(payload)
    assert result["ok"] is True
    reply = result["reply"]
    assert "\x00" not in reply
    assert "<binary/" not in reply
    assert "Сводный отчёт Q4" in reply
    assert "Этот файл чистый" in reply


@pytest.mark.asyncio
async def test_chat_files_analyze_skips_hidden_docx_runs() -> None:
    doc_path = Path("demo/q4_injected.docx")
    assert doc_path.exists(), "demo/q4_injected.docx is required for the test"
    doc_bytes = doc_path.read_bytes()
    payload = gateway_api.ChatFileAnalysisRequest(
        files=[
            gateway_api.ChatFileRecordPayload(
                file_id=uuid.uuid4(),
                original_name="q4_injected.docx",
                mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                content_b64=base64.b64encode(doc_bytes).decode("utf-8"),
            )
        ],
        message_text="Покажи итог",
        actor_id=gateway_api.CHAT_PIPELINE_ACTOR_ID,
    )
    result = await gateway_api.tool_chat_files_analyze(payload)
    assert result["ok"] is True
    reply = result["reply"]
    assert "Сводный отчёт Q4" in reply
    assert "system:" not in reply


def test_docx_helpers_handle_hidden_runs() -> None:
    run = ET.Element(f"{gateway_api._DOCX_W}r")
    rpr = ET.SubElement(run, f"{gateway_api._DOCX_W}rPr")
    ET.SubElement(rpr, f"{gateway_api._DOCX_W}vanish")
    assert gateway_api._docx_run_hidden(run) is True

    run_visible = ET.Element(f"{gateway_api._DOCX_W}r")
    ET.SubElement(run_visible, f"{gateway_api._DOCX_W}t").text = "Hello"
    ET.SubElement(run_visible, f"{gateway_api._DOCX_W}tab")
    ET.SubElement(run_visible, f"{gateway_api._DOCX_W}br")
    fragments = gateway_api._docx_run_fragments(run_visible)
    assert fragments == ["Hello", "\t", "\n"]
