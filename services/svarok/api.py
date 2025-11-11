from __future__ import annotations

import os
import uuid
from typing import Any

import sqlalchemy as sa
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel
from prometheus_client import Gauge, CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.orm import Session, sessionmaker

from services.lib import get_logger, get_sessionmaker, get_build_info
from . import models

app = FastAPI(title="Svarok Core", version="0.1.0")
logger = get_logger("svarok")
SessionLocal: sessionmaker[Session] = get_sessionmaker(os.getenv("DATABASE_URL"))

_policy_gauge = Gauge("svarok_policies_loaded", "Loaded policy count")


class ReplayEvent(BaseModel):
    action: str
    actor: str
    data: dict[str, Any]
    created_at: str


class ReplayResponse(BaseModel):
    trace_id: str
    document: dict[str, Any] | None
    events: list[ReplayEvent]


def _limit_highlights(highlights: list[dict[str, Any]] | None, limit: int = 5) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for entry in highlights or []:
        result.append(
            {
                "text": entry.get("text", ""),
                "offset": entry.get("offset", 0),
                "length": entry.get("length", len(entry.get("text", "") or "")),
                "type": entry.get("type", "unknown"),
            }
        )
        if len(result) >= limit:
            break
    return result


def _event_data_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    payload = payload or {}
    return {
        "reason_code": payload.get("reason_code"),
        "counts": payload.get("counts"),
        "examples": (payload.get("examples") or [])[:5],
    }


@app.get("/health")
async def health() -> dict[str, Any]:  # pragma: no cover - trivial
    return {"status": "ok", "service": "svarok", "build": get_build_info()}


@app.get("/metrics")
def metrics() -> Response:  # pragma: no cover - trivial
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/policies")
async def list_policies() -> list[dict[str, str]]:
    session: Session = SessionLocal()
    try:
        rows = (
            session.execute(
                sa.select(models.policy_versions.c.policy_id, models.policy_versions.c.version)
            )
            .mappings()
            .all()
        )
    finally:
        session.close()
    _policy_gauge.set(len(rows))
    return [dict(row) for row in rows]


@app.get("/replay/{trace_id}", response_model=ReplayResponse)
async def replay(trace_id: str) -> ReplayResponse:
    try:
        doc_uuid = uuid.UUID(trace_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="invalid_trace_id") from exc

    session: Session = SessionLocal()
    try:
        events = (
            session.execute(
                sa.select(
                    models.audit_log.c.action,
                    models.audit_log.c.actor,
                    models.audit_log.c.data,
                    models.audit_log.c.created_at,
                )
                .where(models.audit_log.c.obj_id == trace_id)
                .order_by(models.audit_log.c.created_at.asc())
            )
            .mappings()
            .all()
        )
        doc_row = (
            session.execute(
                sa.select(
                    models.documents.c.id,
                    models.documents.c.status,
                    models.documents.c.risk_score,
                    models.documents.c.reason_code,
                    models.documents.c.explanation,
                    models.documents.c.highlights,
                ).where(models.documents.c.id == doc_uuid)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()

    if not events and not doc_row:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} не найден")

    document_payload = None
    if doc_row:
        document_payload = {
            "doc_id": str(doc_row["id"]),
            "status": doc_row["status"],
            "risk_score": doc_row["risk_score"],
            "reason_code": doc_row["reason_code"],
            "explanation": doc_row["explanation"],
            "highlights": _limit_highlights(doc_row["highlights"]),
        }

    event_payload = [
        ReplayEvent(
            action=row["action"],
            actor=row["actor"],
            data=_event_data_payload(row["data"]),
            created_at=row["created_at"].isoformat(),
        )
        for row in events
    ]

    return ReplayResponse(trace_id=trace_id, document=document_payload, events=event_payload)
