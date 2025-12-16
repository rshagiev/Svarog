from __future__ import annotations

import pytest

from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_dashboard_page_renders_with_stubbed_data(monkeypatch: pytest.MonkeyPatch, gateway_client):
    monkeypatch.setattr(
        gateway_api,
        "_fetch_dashboard_metrics",
        lambda: {
            "generated_at": "now",
            "generated_at_iso": "2025-01-01T00:00:00Z",
            "ingest_1h": 10,
            "quarantine_1h": 2,
            "p95_ms": 120.0,
            "decided_1h": 8,
            "errors_1h": 1,
        },
    )
    monkeypatch.setattr(
        gateway_api,
        "_fetch_recent_documents",
        lambda: [
            {
                "id": "doc-1",
                "created_at": "2025-01-01",
                "status": "Completed",
                "reason_code": None,
                "mime": "application/pdf",
                "size": 2048,
            }
        ],
    )
    monkeypatch.setattr(
        gateway_api,
        "_fetch_recent_chat_files",
        lambda: [
            {
                "id": "file-1",
                "original_name": "report.pdf",
                "username": "demo",
                "created_at": "2025-01-01",
                "vet_status": "Clean",
                "vet_reason": None,
                "data_domain_key": "generic",
                "mime_type": "application/pdf",
                "size_bytes": 1024,
                "vet_trace_id": None,
            }
        ],
    )

    async def fake_queue_stats():
        return {"queued": 1, "leased": 0, "failed": 0, "pending_oldest_age_sec": 5}

    monkeypatch.setattr(gateway_api, "_fetch_queue_stats", fake_queue_stats)

    response = await gateway_client.get("/")

    assert response.status_code == 200, response.text
    assert "Ingest / 1h" in response.text
    assert "Последние документы" in response.text
    assert "Последние файлы чата" in response.text
    assert 'data-ingest-modal-open' in response.text
    assert "/ingest/upload" in response.text


def test_get_llm_mode_from_env_helper(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    assert gateway_api._get_llm_mode_from_env() == "provider"
    monkeypatch.setenv("SVAROK_LLM_MODE", "unexpected")
    assert gateway_api._get_llm_mode_from_env() == "stub"


@pytest.mark.asyncio
async def test_ingest_page_renders(gateway_client):
    response = await gateway_client.get("/ingest")

    assert response.status_code == 200
    assert "Загрузить документ" in response.text


@pytest.mark.asyncio
async def test_admin_page_renders(gateway_client):
    response = await gateway_client.get("/admin")

    assert response.status_code == 200
    assert "Svarok Admin Console" in response.text
