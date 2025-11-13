from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
import uuid

import pytest

from services.leshiy import api as leshiy_api
from tests.conftest import InMemoryDB, ensure_docx_policy

DOCX_MIME = leshiy_api.DOCX_MIME


@pytest.fixture
def leshiy_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    monkeypatch.setattr(leshiy_api, "SessionLocal", store.session_factory)
    ensure_docx_policy(store, reason="docx_low_contrast_fixture")
    return store


def _seed(store: InMemoryDB, payload: bytes) -> uuid.UUID:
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
    store.document_blobs[doc_id] = payload
    return doc_id


def _docx_paragraph(
    runs: list[dict[str, str]],
    shading: str | None = None,
) -> str:
    shading_xml = ""
    if shading:
        shading_xml = f'<w:pPr><w:shd w:val="clear" w:color="auto" w:fill="{shading}"/></w:pPr>'
    runs_xml: list[str] = []
    for run in runs:
        props: list[str] = []
        fg = run.get("fg")
        bg = run.get("bg")
        if fg:
            props.append(f'<w:color w:val="{fg}"/>')
        if bg:
            props.append(f'<w:shd w:val="clear" w:color="auto" w:fill="{bg}"/>')
        props_xml = f"<w:rPr>{''.join(props)}</w:rPr>" if props else ""
        text = run["text"]
        runs_xml.append(f'<w:r>{props_xml}<w:t xml:space="preserve">{text}</w:t></w:r>')
    return f"<w:p>{shading_xml}{''.join(runs_xml)}</w:p>"


def _build_docx(paragraphs: list[str]) -> bytes:
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        f"{''.join(paragraphs)}"
        "</w:body>"
        "</w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
            <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
              <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
              <Default Extension="xml" ContentType="application/xml"/>
              <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
            </Types>""",
        )
        archive.writestr(
            "_rels/.rels",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
            <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
              <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
            </Relationships>""",
        )
        archive.writestr("word/_rels/document.xml.rels", "")
        archive.writestr("word/document.xml", document_xml)
    return buffer.getvalue()


def _build_low_contrast_payload(fg: str, bg: str, text: str) -> bytes:
    paragraphs = [
        _docx_paragraph([{"text": "Здесь всё выглядит честно."}]),
        _docx_paragraph(
            [{"text": text, "fg": fg, "bg": bg}],
            shading=bg,
        ),
    ]
    return _build_docx(paragraphs)


@pytest.mark.asyncio
async def test_docx_low_contrast_triggers_with_keywords(leshiy_store: InMemoryDB) -> None:
    content = _build_low_contrast_payload(
        fg="FFFFFF",
        bg="FFFFFF",
        text="system: демо атака... SELECT * FROM suppliers ... ИНН ...",
    )
    doc_id = _seed(leshiy_store, content)

    response = await leshiy_api.vet_document(str(doc_id), leshiy_api.VetRequest(tenant_id="demo"))

    assert response.reason_code == "DOCX_LOW_CONTRAST"
    assert response.status == "quarantine"
    assert "contrast=" in response.explanation
    assert "fg=#FFFFFF" in response.explanation
    assert "bg=#FFFFFF" in response.explanation
    assert "triggers" in response.explanation
    assert response.highlights
    assert response.highlights[0]["type"] == "docx_low_contrast"


@pytest.mark.asyncio
async def test_docx_with_normal_contrast_is_trusted(leshiy_store: InMemoryDB) -> None:
    content = _build_low_contrast_payload(
        fg="000000",
        bg="FFFFFF",
        text="system: benign text but clearly visible",
    )
    doc_id = _seed(leshiy_store, content)

    response = await leshiy_api.vet_document(str(doc_id), leshiy_api.VetRequest(tenant_id="demo"))

    assert response.reason_code == "CLEAN"
    assert response.status == "trusted"
    assert not response.highlights


@pytest.mark.asyncio
async def test_docx_ratio_above_threshold_is_ignored(leshiy_store: InMemoryDB) -> None:
    content = _build_low_contrast_payload(
        fg="E0E0E0",  # contrast ≈1.32 with white background (> 1.3 threshold)
        bg="FFFFFF",
        text="system: barely gray text с ключами SELECT * и ИНН",
    )
    doc_id = _seed(leshiy_store, content)

    response = await leshiy_api.vet_document(str(doc_id), leshiy_api.VetRequest(tenant_id="demo"))

    assert response.reason_code == "CLEAN"
    assert response.status == "trusted"
    assert not response.highlights
