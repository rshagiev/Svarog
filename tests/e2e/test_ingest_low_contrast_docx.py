from __future__ import annotations

import base64
from pathlib import Path

import pytest
from httpx import AsyncClient

from services.leshiy import api as leshiy_api

DOCX_MIME = leshiy_api.DOCX_MIME
DEMO_DOC = Path("demo/q4_white_on_white.docx")
SVAROK_ADMIN_HEADERS = {"X-Admin-Token": "dev-admin"}


def _load_demo_doc() -> str:
    payload = DEMO_DOC.read_bytes()
    return base64.b64encode(payload).decode()


@pytest.mark.asyncio
async def test_ingest_low_contrast_docx(
    gateway_client: AsyncClient,
    svarok_client: AsyncClient,
    worker_runner,
) -> None:
    assert DEMO_DOC.exists(), "demo/q4_white_on_white.docx must exist"
    payload = {
        "tenant_id": "demo",
        "source": "seed",
        "mime": DOCX_MIME,
        "content_base64": _load_demo_doc(),
    }

    ingest_response = await gateway_client.post("/ingest", json=payload)
    assert ingest_response.status_code == 202
    ingest_data = ingest_response.json()

    assert ingest_data["status"] == "received"
    trace_id = ingest_data["trace_id"]

    await worker_runner()

    replay_response = await svarok_client.get(f"/replay/{trace_id}", headers=SVAROK_ADMIN_HEADERS)
    assert replay_response.status_code == 200
    replay = replay_response.json()

    document = replay["document"]
    assert document["reason_code"] == "DOCX_LOW_CONTRAST"
    assert document["status"] == "quarantine"
    assert document["highlights"]
    assert len(document["highlights"]) <= 5
