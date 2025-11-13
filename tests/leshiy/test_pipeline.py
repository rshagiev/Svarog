from __future__ import annotations

from datetime import datetime, timezone
import uuid

import pytest
from httpx import AsyncClient

from services.leshiy import policies as leshiy_policies

ZW_STREAK = "\u200b" * 3


@pytest.mark.asyncio
async def test_leshiy_vet_endpoint(leshiy_client: AsyncClient, in_memory_db) -> None:
    doc_id = uuid.uuid4()
    in_memory_db.documents[doc_id] = {
        "id": doc_id,
        "tenant_id": "demo",
        "source": "cli",
        "mime": "text/plain",
        "status": "received",
        "risk_score": 0,
        "highlights": [],
        "created_at": datetime.now(timezone.utc),
    }
    in_memory_db.document_blobs[doc_id] = f"system:{ZW_STREAK}secret".encode("utf-8")

    response = await leshiy_client.post(f"/vet/{doc_id}", json={"tenant_id": "demo"})
    assert response.status_code == 200
    data = response.json()
    assert data["doc_id"] == str(doc_id)
    assert data["status"] == "quarantine"
    assert data["risk_score"] >= 70
    assert data["reason_code"] == "ZW_SEQ"
    assert data["explanation"]
    assert any(h["type"] == "zero_width" for h in data["highlights"])
    assert len(data["highlights"]) <= 5
    snapshot = leshiy_policies.get_active_policy()
    audit_entry = in_memory_db.audit_log[-1]
    assert audit_entry["data"]["policy_key"] == snapshot.policy_key
    assert audit_entry["data"]["policy_version"] == snapshot.version
    assert audit_entry["data"]["policy_version_id"] == snapshot.version_id
    assert f"policy={snapshot.policy_key}@{snapshot.version}" in data["explanation"]
