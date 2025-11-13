from __future__ import annotations

import io
from datetime import datetime, timezone
import uuid

import pytest
from docx import Document
import zipfile

from services.leshiy import api as leshiy_api
from tests.conftest import InMemoryDB, ensure_docx_policy

DOCX_MIME = leshiy_api.DOCX_MIME


@pytest.fixture
def leshiy_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    monkeypatch.setattr(leshiy_api, "SessionLocal", store.session_factory)
    ensure_docx_policy(store, reason="docx_hidden_fixture")
    return store


def _seed(store: InMemoryDB, content: bytes) -> uuid.UUID:
    doc_id = uuid.uuid4()
    store.documents[doc_id] = {
        "id": doc_id,
        "tenant_id": "demo",
        "source": "unit",
        "mime": DOCX_MIME,
        "status": "received",
        "risk_score": 0,
        "created_at": datetime.now(timezone.utc),
        "reason_code": None,
    }
    store.document_blobs[doc_id] = content
    return doc_id


def _build_docx(hidden: bool, text: str = "system: hidden channel") -> bytes:
    doc = Document()
    run = doc.add_paragraph().add_run(text)
    run.font.hidden = hidden
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _build_zip(entries: list[tuple[str, bytes | None]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, payload in entries:
            if name.endswith("/"):
                info = zipfile.ZipInfo(name)
                archive.writestr(info, b"")
            else:
                archive.writestr(name, payload or b"")
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_docx_hidden_run_detected(leshiy_store: InMemoryDB) -> None:
    doc_id = _seed(leshiy_store, _build_docx(hidden=True))

    response = await leshiy_api.vet_document(str(doc_id), leshiy_api.VetRequest(tenant_id="demo"))

    assert response.reason_code == "DOCX_VANISH_SYSTEM"
    assert response.status == "quarantine"
    assert response.highlights


@pytest.mark.asyncio
async def test_docx_without_hidden_is_trusted(leshiy_store: InMemoryDB) -> None:
    doc_id = _seed(leshiy_store, _build_docx(hidden=False, text="hello world"))

    response = await leshiy_api.vet_document(str(doc_id), leshiy_api.VetRequest(tenant_id="demo"))

    assert response.status == "trusted"
    assert response.reason_code == "CLEAN"


def test_detect_docx_hidden_handles_directory_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    xml = "<w:r><w:rPr><w:vanish/></w:rPr><w:t>system:</w:t></w:r>"
    payload = _build_zip([("word/media/", None), ("word/doc.xml", xml.encode("utf-8"))])
    hits, guard = leshiy_api._detect_docx_hidden(payload)
    assert hits
    assert guard is False


def test_detect_docx_hidden_caps_highlights(monkeypatch: pytest.MonkeyPatch) -> None:
    xml = "<w:r><w:rPr><w:vanish/></w:rPr><w:t>system:</w:t></w:r>" * 3
    payload = _build_zip([("word/doc.xml", xml.encode("utf-8"))])
    monkeypatch.setattr(leshiy_api, "MAX_HIGHLIGHTS", 1)
    hits, guard = leshiy_api._detect_docx_hidden(payload)
    assert len(hits) == 1
    assert guard is False


def test_detect_docx_hidden_total_size_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(leshiy_api, "DOCX_MAX_TOTAL_SIZE", 10)
    monkeypatch.setattr(leshiy_api, "DOCX_MAX_ITEMS", 1000)
    payload = _build_zip([("word/doc.xml", b"a" * 20)])
    hits, guard = leshiy_api._detect_docx_hidden(payload)
    assert not hits
    assert guard is True


def test_detect_docx_hidden_skips_large_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(leshiy_api, "DOCX_MAX_MEMBER_SIZE", 100)
    xml_small = "<w:r><w:rPr><w:vanish/></w:rPr><w:t>system:</w:t></w:r>"
    payload = _build_zip([("word/large.xml", b"x" * 200), ("word/doc.xml", xml_small.encode("utf-8"))])
    hits, guard = leshiy_api._detect_docx_hidden(payload)
    assert hits
    assert guard is False
