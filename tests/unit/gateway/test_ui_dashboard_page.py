from __future__ import annotations

from datetime import datetime, timezone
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


def test_fetch_dashboard_metrics_includes_p95_overall_ms(monkeypatch: pytest.MonkeyPatch):
    class StubQueueOverview:
        queue_depth_total = 0
        oldest_pending_age_seconds = None

        def serialize_top_tenants(self):
            return []

    class StubResult:
        def __init__(self, row):
            self._row = row

        def mappings(self):
            return self

        def first(self):
            return self._row

    class StubSession:
        def __init__(self, row):
            self._row = row

        def execute(self, *_args, **_kwargs):
            return StubResult(self._row)

        def close(self):
            return None

    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    row = {
        "generated_at": now,
        "ingest_1h": 1,
        "quarantine_1h": 0,
        "p95_ms": 123.0,
        "p95_overall_ms": 456.0,
        "decided_1h": 1,
        "errors_1h": 0,
    }

    monkeypatch.setattr(gateway_api, "get_queue_overview", lambda *_args, **_kwargs: StubQueueOverview())
    monkeypatch.setattr(gateway_api, "SessionLocal", lambda: StubSession(row))

    metrics = gateway_api._fetch_dashboard_metrics()

    assert metrics is not None
    assert metrics["p95_ms"] == 123.0
    assert metrics["p95_overall_ms"] == 456.0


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
