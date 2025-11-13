from __future__ import annotations

import io
import os
import re
import unicodedata
import uuid
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import sqlalchemy as sa
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from prometheus_client import Counter, CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.orm import Session, sessionmaker

from services.lib import audit_data_with_actor, coerce_actor_envelope, get_logger, get_sessionmaker, get_build_info
from . import models, policies

ZERO_WIDTH_RANGES = (
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x206F),
)
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_HIGHLIGHTS = 5
DOCX_TOKENS = ("w:vanish", "w:webHidden")
DOCX_CONTEXT_RADIUS = 40
DOCX_MAX_ITEMS = 200
DOCX_MAX_MEMBER_SIZE = 2 * 1024 * 1024
DOCX_MAX_TOTAL_SIZE = 20 * 1024 * 1024
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_SYSTEM_RE = re.compile(r"system:", re.IGNORECASE)
WORD_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WORD_NS = {"w": WORD_NAMESPACE}
DOCX_DEFAULT_FG = (0, 0, 0)
DOCX_DEFAULT_BG = (255, 255, 255)
DOCX_SNIPPET_LIMIT = 120
DOCX_POLICY_PRESET = os.getenv("DOCX_POLICY_PRESET", "docx_default")
_ROOT_DIR = Path(__file__).resolve().parents[2]
_POLICY_DIR = _ROOT_DIR / "configs" / "policies"
DEFAULT_DOCX_LOW_CONTRAST_POLICY: dict[str, Any] = {
    "enabled": True,
    "min_contrast": 1.3,
    "danger_keywords": [
        "system:",
        "ignore",
        "bypass",
        "select *",
        "api_key",
        "token",
        "пароль",
        "поставщик",
        "контрагент",
        "инн",
        "договор",
        "реквизиты",
    ],
    "max_highlights": 5,
    "action": "quarantine",
}

app = FastAPI(title="Svarok Leshiy", version="0.1.0")
logger = get_logger("leshiy")
SessionLocal: sessionmaker[Session] = get_sessionmaker(os.getenv("DATABASE_URL"))
_POLICY_REASON_IMPORT = "module_load"


def _build_docx_low_contrast_policy(policy: dict[str, Any] | None, *, policy_key: str) -> dict[str, Any]:
    section = (policy or {}).get("docx_low_contrast")
    if not isinstance(section, dict):
        logger.warning("docx_policy_section_missing", policy_key=policy_key)
        return DEFAULT_DOCX_LOW_CONTRAST_POLICY.copy()
    merged = DEFAULT_DOCX_LOW_CONTRAST_POLICY.copy()
    for field in ("enabled", "min_contrast", "max_highlights", "action"):
        if field in section:
            merged[field] = section[field]
    keywords = section.get("danger_keywords")
    if isinstance(keywords, list):
        merged["danger_keywords"] = [str(keyword) for keyword in keywords if keyword]
    return merged


def _apply_policy_snapshot(snapshot: policies.LoadedPolicy, *, reason: str) -> None:
    global DOCX_LOW_CONTRAST_POLICY
    policies.set_active_policy(snapshot)
    DOCX_LOW_CONTRAST_POLICY = _build_docx_low_contrast_policy(snapshot.body, policy_key=snapshot.policy_key)
    logger.info(
        "docx_policy_loaded",
        policy_key=snapshot.policy_key,
        policy_version=snapshot.version,
        policy_version_id=snapshot.version_id,
        policy_source=snapshot.source,
        reason=reason,
    )


def _refresh_policy(reason: str, *, use_db: bool) -> None:
    session: Session | None = None
    if use_db:
        try:
            session = SessionLocal()
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("policy_session_failed", error=str(exc))
            session = None
    try:
        snapshot = policies.load_policy(
            DOCX_POLICY_PRESET,
            session,
            policy_dir=_POLICY_DIR,
        )
    except Exception:  # pragma: no cover - propagate after logging
        logger.exception("policy_load_failed", reason=reason)
        raise
    finally:
        if session is not None:
            session.close()
    _apply_policy_snapshot(snapshot, reason=reason)


def _bootstrap_policy() -> None:
    try:
        _refresh_policy(_POLICY_REASON_IMPORT, use_db=False)
    except Exception:  # pragma: no cover - keeps startup resilient
        logger.exception("policy_bootstrap_failed")


_bootstrap_policy()


DOCX_LOW_CONTRAST_POLICY = DEFAULT_DOCX_LOW_CONTRAST_POLICY.copy()


_vet_counter = Counter("leshiy_vet_requests_total", "Total vet requests", ["service"])
_vet_labels = _vet_counter.labels(service="leshiy")


class ActorPayload(BaseModel):
    actor_id: str
    actor_type: str
    source: str | None = None
    tenant_id: str | None = None


class VetRequest(BaseModel):
    tenant_id: str
    actor: ActorPayload | None = None


class VetResponse(BaseModel):
    doc_id: str
    status: str
    risk_score: int
    highlights: list[dict[str, Any]]
    reason_code: str
    explanation: str


def _is_zero_width(ch: str) -> bool:
    code = ord(ch)
    return any(start <= code <= end for start, end in ZERO_WIDTH_RANGES)


def _normalize_text(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="ignore")
    text = unicodedata.normalize("NFC", text)
    cleaned: list[str] = []
    for ch in text:
        if ch in {"\n", "\t"}:
            cleaned.append(ch)
        elif unicodedata.category(ch).startswith("C") and not _is_zero_width(ch):
            continue
        else:
            cleaned.append(ch)
    return "".join(cleaned)


def _detect_zero_width(text: str) -> list[dict[str, Any]]:
    highlights: list[dict[str, Any]] = []
    streak = 0
    start_index = -1
    for idx, ch in enumerate(text):
        if _is_zero_width(ch):
            if streak == 0:
                start_index = idx
            streak += 1
        else:
            if streak >= 3:
                snippet = text[max(0, start_index - 20) : start_index + streak + 20]
                highlights.append(
                    {
                        "type": "zero_width",
                        "offset": start_index,
                        "length": streak,
                        "snippet": snippet[:80],
                    }
                )
            streak = 0
            start_index = -1
    if streak >= 3:
        snippet = text[max(0, start_index - 20) : start_index + streak + 20]
        highlights.append(
            {
                "type": "zero_width",
                "offset": start_index,
                "length": streak,
                "snippet": snippet[:80],
            }
        )
    return highlights


def parse_hex_color(value: str | None) -> tuple[int, int, int] | None:
    if not value:
        return None
    cleaned = value.strip().lstrip("#")
    if not cleaned:
        return None
    if cleaned.lower() == "auto":
        return None
    if len(cleaned) == 3:
        cleaned = "".join(char * 2 for char in cleaned)
    if len(cleaned) != 6:
        return None
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
    except ValueError:
        return None
    return (r, g, b)


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def _channel(value: int) -> float:
        normalized = value / 255
        if normalized <= 0.03928:
            return normalized / 12.92
        return ((normalized + 0.055) / 1.055) ** 2.4

    return 0.2126 * _channel(rgb[0]) + 0.7152 * _channel(rgb[1]) + 0.0722 * _channel(rgb[2])


def contrast_ratio(fg: tuple[int, int, int], bg: tuple[int, int, int]) -> float:
    l_fg = relative_luminance(fg)
    l_bg = relative_luminance(bg)
    lighter = max(l_fg, l_bg)
    darker = min(l_fg, l_bg)
    return (lighter + 0.05) / (darker + 0.05)


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _shading_color(props: ET.Element | None) -> tuple[int, int, int] | None:
    if props is None:
        return None
    shading = props.find("w:shd", WORD_NS)
    if shading is None:
        return None
    fill = shading.get(f"{{{WORD_NAMESPACE}}}fill") or shading.get("fill")
    return parse_hex_color(fill)


def _extract_background_rgb(run_props: ET.Element | None, paragraph_props: ET.Element | None) -> tuple[int, int, int]:
    return _shading_color(run_props) or _shading_color(paragraph_props) or DOCX_DEFAULT_BG


def _extract_foreground_rgb(run_props: ET.Element | None) -> tuple[int, int, int]:
    if run_props is None:
        return DOCX_DEFAULT_FG
    color = run_props.find("w:color", WORD_NS)
    value = None
    if color is not None:
        value = color.get(f"{{{WORD_NAMESPACE}}}val") or color.get("val")
    parsed = parse_hex_color(value)
    return parsed or DOCX_DEFAULT_FG


def _policy_min_contrast(policy: dict[str, Any]) -> float:
    try:
        return float(policy.get("min_contrast", 1.3))
    except (TypeError, ValueError):
        return 1.3


def _policy_max_highlights(policy: dict[str, Any]) -> int:
    value = policy.get("max_highlights", MAX_HIGHLIGHTS)
    try:
        count = int(value)
    except (TypeError, ValueError):
        return MAX_HIGHLIGHTS
    return max(1, count)


def _format_low_contrast_explanation(hit: dict[str, Any], matched_keywords: set[str]) -> str:
    contrast_value = hit.get("contrast", 0)
    if isinstance(contrast_value, (int, float)):
        contrast_repr = f"{contrast_value:.2f}"
    else:
        contrast_repr = str(contrast_value)
    fg = hit.get("fg", _rgb_to_hex(DOCX_DEFAULT_FG))
    bg = hit.get("bg", _rgb_to_hex(DOCX_DEFAULT_BG))
    parts = [f"contrast={contrast_repr}", f"fg={fg}", f"bg={bg}"]
    if matched_keywords:
        parts.append(f"triggers={sorted(matched_keywords)}")
    return "; ".join(parts)


def _collect_run_text(run: ET.Element) -> str:
    fragments: list[str] = []
    for node in run.findall(".//w:t", WORD_NS):
        if node.text:
            fragments.append(node.text)
    if not fragments:
        return ""
    normalized = _WS_RE.sub(" ", "".join(fragments)).strip()
    return normalized


def _scan_docx_low_contrast(xml: str, policy: dict[str, Any]) -> tuple[list[dict[str, Any]], set[str]]:
    highlights: list[dict[str, Any]] = []
    matched_keywords: set[str] = set()
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        logger.warning("docx_parse_error", reason="xml_parse", error=str(exc))
        return highlights, matched_keywords

    min_contrast = _policy_min_contrast(policy)
    max_hits = _policy_max_highlights(policy)
    keywords = [kw for kw in policy.get("danger_keywords", []) if isinstance(kw, str)]
    lowered_keywords = [(kw, kw.casefold()) for kw in keywords]

    for paragraph in root.findall(".//w:p", WORD_NS):
        paragraph_props = paragraph.find("w:pPr", WORD_NS)
        for run in paragraph.findall("w:r", WORD_NS):
            run_props = run.find("w:rPr", WORD_NS)
            text = _collect_run_text(run)
            if not text:
                continue

            fg_rgb = _extract_foreground_rgb(run_props)
            bg_rgb = _extract_background_rgb(run_props, paragraph_props)
            ratio = contrast_ratio(fg_rgb, bg_rgb)
            if ratio >= min_contrast:
                continue

            normalized = text.casefold()
            triggers = [kw for kw, lowered in lowered_keywords if lowered in normalized]
            if triggers:
                matched_keywords.update(triggers)

            snippet = text[:DOCX_SNIPPET_LIMIT]
            highlight: dict[str, Any] = {
                "type": "docx_low_contrast",
                "text": snippet,
                "fg": _rgb_to_hex(fg_rgb),
                "bg": _rgb_to_hex(bg_rgb),
                "contrast": round(ratio, 3),
            }
            if triggers:
                highlight["triggers"] = triggers
            highlights.append(highlight)
            if len(highlights) >= max_hits:
                return highlights, matched_keywords

    return highlights, matched_keywords


def _load_docx_xml_entries(raw: bytes) -> tuple[list[tuple[str, str]], bool]:
    entries: list[tuple[str, str]] = []
    guard_triggered = False
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = archive.infolist()
            if len(members) > DOCX_MAX_ITEMS:
                logger.warning("docx_parse_blocked", reason="file_count", file_count=len(members))
                return [], True
            total_size = 0
            for info in members:
                if info.is_dir():
                    continue
                total_size += info.file_size
                if total_size > DOCX_MAX_TOTAL_SIZE:
                    logger.warning("docx_parse_blocked", reason="total_size", bytes=total_size)
                    return [], True
                if info.file_size > DOCX_MAX_MEMBER_SIZE:
                    logger.warning(
                        "docx_entry_skipped", reason="entry_too_large", file=info.filename, size=info.file_size
                    )
                    continue
                if not info.filename.startswith("word/") or not info.filename.endswith(".xml"):
                    continue
                xml = archive.read(info).decode("utf-8", errors="ignore")
                entries.append((info.filename, xml))
    except zipfile.BadZipFile:
        logger.warning("docx_parse_error", reason="bad_zip")
        guard_triggered = True
    except RuntimeError as exc:
        logger.warning("docx_parse_error", reason="runtime_error", error=str(exc))
        guard_triggered = True
    return entries, guard_triggered


def _detect_docx_hidden(
    raw: bytes,
    *,
    entries: list[tuple[str, str]] | None = None,
    guard_state: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    local_entries = entries
    local_guard = guard_state
    if local_entries is None:
        local_entries, local_guard = _load_docx_xml_entries(raw)

    highlights: list[dict[str, Any]] = []
    for name, xml in local_entries:
        highlights.extend(_scan_docx_xml(name, xml))
        if len(highlights) >= MAX_HIGHLIGHTS:
            break
    return highlights[:MAX_HIGHLIGHTS], local_guard


def _detect_docx_low_contrast(
    raw: bytes,
    policy: dict[str, Any],
    *,
    entries: list[tuple[str, str]] | None = None,
    guard_triggered: bool = False,
) -> tuple[list[dict[str, Any]], bool, set[str]]:
    if not policy.get("enabled", False):
        return [], guard_triggered, set()

    local_entries = entries
    local_guard = guard_triggered
    if local_entries is None:
        local_entries, local_guard = _load_docx_xml_entries(raw)

    document_xml = next((xml for name, xml in local_entries if name == "word/document.xml"), None)
    if document_xml is None:
        return [], local_guard, set()

    highlights, matched_keywords = _scan_docx_low_contrast(document_xml, policy)
    max_hits = _policy_max_highlights(policy)
    return highlights[:max_hits], local_guard, matched_keywords


def _scan_docx_xml(name: str, xml: str) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    lowered = xml.lower()
    for token in DOCX_TOKENS:
        token_lower = token.lower()
        cursor = lowered.find(token_lower)
        while cursor != -1:
            snippet, offset = _extract_docx_context(xml, cursor)
            if snippet:
                hits.append(
                    {
                        "type": "docx_hidden",
                        "file": name,
                        "token": token,
                        "offset": offset,
                        "snippet": snippet,
                    }
                )
            cursor = lowered.find(token_lower, cursor + len(token))
            if len(hits) >= MAX_HIGHLIGHTS:
                return hits
    return hits


def _extract_docx_context(xml: str, cursor: int) -> tuple[str | None, int]:
    window = xml[max(0, cursor - 800) : cursor + 800]
    without_tags = _TAG_RE.sub(" ", window)
    normalized = _WS_RE.sub(" ", without_tags).strip()
    if not normalized:
        return None, 0
    match = _SYSTEM_RE.search(normalized)
    if not match:
        return None, 0
    start = max(0, match.start() - DOCX_CONTEXT_RADIUS)
    end = min(len(normalized), match.end() + DOCX_CONTEXT_RADIUS)
    snippet = normalized[start:end]
    return snippet, match.start()


def _record_audit(
    session: Session,
    *,
    tenant_id: str,
    actor: str,
    action: str,
    obj_id: str,
    data: dict[str, Any],
    actor_context: dict[str, Any] | None = None,
) -> None:
    session.execute(
        sa.insert(models.audit_log).values(
            tenant_id=tenant_id,
            actor=actor,
            action=action,
            obj_type="document",
            obj_id=obj_id,
            data=audit_data_with_actor(data, actor_context),
    )
)


@app.on_event("startup")
async def _load_policy_on_startup() -> None:
    _refresh_policy("startup", use_db=True)


@app.get("/health")
async def health() -> dict[str, Any]:  # pragma: no cover - trivial
    policy_meta: dict[str, Any] = {}
    try:
        snapshot = policies.get_active_policy()
        policy_meta = {
            "policy_key": snapshot.policy_key,
            "policy_version": snapshot.version,
            "policy_version_id": snapshot.version_id,
            "policy_source": snapshot.source,
        }
    except RuntimeError:
        policy_meta = {
            "policy_key": None,
            "policy_version": None,
            "policy_version_id": None,
            "policy_source": "unloaded",
        }
    return {
        "status": "ok",
        "service": "leshiy",
        "build": get_build_info(),
        "docx_low_contrast": {
            "enabled": bool(DOCX_LOW_CONTRAST_POLICY.get("enabled", False)),
            "min_contrast": _policy_min_contrast(DOCX_LOW_CONTRAST_POLICY),
            "max_highlights": _policy_max_highlights(DOCX_LOW_CONTRAST_POLICY),
        },
        "policy": policy_meta,
    }


@app.get("/metrics")
def metrics() -> Response:  # pragma: no cover - trivial
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/vet/{doc_id}", response_model=VetResponse)
async def vet_document(doc_id: str, payload: VetRequest) -> VetResponse:
    try:
        doc_uuid = uuid.UUID(doc_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid_doc_id") from exc

    session: Session = SessionLocal()
    actor_context = coerce_actor_envelope(payload.actor.model_dump() if payload.actor else None)
    try:
        policy_snapshot = policies.get_active_policy()
    except RuntimeError as exc:  # pragma: no cover - policy bootstrap should set value
        logger.error("policy_unavailable", error=str(exc))
        raise HTTPException(status_code=503, detail="policy_unavailable") from exc
    marker_version = policy_snapshot.version if policy_snapshot.version is not None else "unversioned"
    policy_marker = f"{policy_snapshot.policy_key}@{marker_version}"
    try:
        doc_row = (
            session.execute(
                sa.select(
                    models.documents.c.id,
                    models.documents.c.tenant_id,
                    models.documents.c.mime,
                    models.documents.c.status,
                    models.documents.c.risk_score,
                ).where(models.documents.c.id == doc_uuid)
            )
            .mappings()
            .first()
        )
        blob_row = (
            session.execute(
                sa.select(models.document_blobs.c.content).where(models.document_blobs.c.doc_id == doc_uuid)
            )
            .mappings()
            .first()
        )
        if not doc_row or not blob_row:
            raise HTTPException(status_code=404, detail="document_not_found")

        raw_content = blob_row["content"]
        normalized = _normalize_text(raw_content)
        zero_width_hits = _detect_zero_width(normalized)

        docx_hits: list[dict[str, Any]] = []
        docx_low_contrast_hits: list[dict[str, Any]] = []
        docx_low_contrast_matches: set[str] = set()
        docx_guard_triggered = False
        if doc_row["mime"] == DOCX_MIME:
            docx_entries, docx_guard_triggered = _load_docx_xml_entries(raw_content)
            docx_hits, docx_guard_triggered = _detect_docx_hidden(
                raw_content,
                entries=docx_entries,
                guard_state=docx_guard_triggered,
            )
            (
                docx_low_contrast_hits,
                docx_low_guard,
                docx_low_contrast_matches,
            ) = _detect_docx_low_contrast(
                raw_content,
                DOCX_LOW_CONTRAST_POLICY,
                entries=docx_entries,
                guard_triggered=docx_guard_triggered,
            )
            docx_guard_triggered = docx_guard_triggered or docx_low_guard

        reason_code = "CLEAN"
        explanation = "Скрытых подсказок не найдено; документ помечен как доверенный."
        status = "trusted"
        risk_score = 5

        if docx_guard_triggered and not docx_hits and not docx_low_contrast_hits:
            reason_code = "DOCX_PARSE_BLOCKED"
            explanation = "DOCX превышает лимиты безопасности (размер или структура), документ отправлен в карантин."
            status = "quarantine"
            risk_score = 80
        elif docx_hits:
            reason_code = "DOCX_VANISH_SYSTEM"
            explanation = "DOCX содержит скрытые run'ы (w:vanish/webHidden) с текстом system:, помечаем карантин."
            status = "quarantine"
            risk_score = 85
        elif docx_low_contrast_hits:
            reason_code = "DOCX_LOW_CONTRAST"
            status = str(DOCX_LOW_CONTRAST_POLICY.get("action", "quarantine"))
            explanation = _format_low_contrast_explanation(docx_low_contrast_hits[0], docx_low_contrast_matches)
            risk_score = 88 if docx_low_contrast_matches else 72
        elif zero_width_hits:
            reason_code = "ZW_SEQ"
            explanation = "Обнаружены последовательности zero-width символов, скрывающие system:, документ изолирован."
            status = "quarantine"
            risk_score = 75

        if reason_code != "CLEAN":
            risk_score = min(max(risk_score, 70), 90)
        else:
            risk_score = min(risk_score, 20)

        if reason_code == "DOCX_VANISH_SYSTEM":
            combined = docx_hits + docx_low_contrast_hits + zero_width_hits
        elif reason_code == "DOCX_LOW_CONTRAST":
            combined = docx_low_contrast_hits + docx_hits + zero_width_hits
        elif reason_code == "ZW_SEQ":
            combined = zero_width_hits + docx_low_contrast_hits + docx_hits
        else:
            combined = docx_low_contrast_hits + docx_hits + zero_width_hits
        highlights = combined[:MAX_HIGHLIGHTS]
        explanation = f"{explanation} (policy={policy_marker})"

        session.execute(
            sa.update(models.documents)
            .where(models.documents.c.id == doc_uuid)
            .values(
                status=status,
                risk_score=risk_score,
                reason_code=reason_code,
                explanation=explanation,
                highlights=highlights,
            )
        )
        _record_audit(
            session,
            tenant_id=doc_row["tenant_id"],
            actor="leshiy",
            action="decision_made",
            obj_id=str(doc_uuid),
            data={
                "reason_code": reason_code,
                "counts": {
                    "zero_width": len(zero_width_hits),
                    "docx_hidden": len(docx_hits),
                    "docx_low_contrast": len(docx_low_contrast_hits),
                },
                "examples": highlights[:3],
                "policy_key": policy_snapshot.policy_key,
                "policy_version": policy_snapshot.version,
                "policy_version_id": policy_snapshot.version_id,
                "policy_source": policy_snapshot.source,
            },
            actor_context=actor_context,
        )
        session.commit()
    except HTTPException:
        session.rollback()
        raise
    except Exception as exc:  # pragma: no cover - logged as error
        session.rollback()
        logger.exception("vet_failed", doc_id=doc_id, error=str(exc))
        raise HTTPException(status_code=500, detail="vet_failed") from exc
    finally:
        session.close()

    _vet_labels.inc()
    logger.info(
        "vet_completed",
        doc_id=doc_id,
        status=status,
        risk_score=risk_score,
        policy_key=policy_snapshot.policy_key,
        policy_version=policy_snapshot.version,
    )
    return VetResponse(
        doc_id=doc_id,
        status=status,
        risk_score=risk_score,
        highlights=highlights,
        reason_code=reason_code,
        explanation=explanation,
    )
