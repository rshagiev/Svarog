from __future__ import annotations

import os
from datetime import datetime, timezone
import uuid

import pytest

from services.gateway import api as gateway_api
from .svarok_stub import StubResponse

EXPECTED_TOKEN = os.getenv("ADMIN_TOKEN", "dev-admin")
OPS_HEADERS = {"X-Admin-Token": gateway_api.SVAROK_ADMIN_TOKEN}


@pytest.fixture(autouse=True)
def _stub_pipeline_overview(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gateway_api, "_fetch_pipelines_overview", lambda: [])


@pytest.fixture(autouse=True)
def _stub_job_routes_overview(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gateway_api,
        "_fetch_job_routes_overview",
        lambda: [
            {
                "job_type": "leshiy_vet",
                "tool_name": "leshiy_vet",
                "route_kind": "tool",
                "pipeline_name": None,
                "enabled": True,
                "updated_at": "2025-11-13T00:00:00Z",
                "created_at": "2025-11-13T00:00:00Z",
            }
        ],
    )


@pytest.fixture(autouse=True)
def _stub_data_domain_overviews(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gateway_api,
        "_fetch_data_domains_overview",
        lambda: [
            {
                "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "key": "generic",
                "description": "Default domain",
                "actor_count": 3,
                "created_at": "2025-11-21T00:00:00Z",
            }
        ],
    )
    monkeypatch.setattr(
        gateway_api,
        "_fetch_data_access_overview",
        lambda: [
            {
                "id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                "actor_id": "11111111-1111-1111-1111-111111111111",
                "actor_display_name": "Demo User",
                "actor_username": "demo-user",
                "actor_type": "human",
                "data_domain_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "data_domain_key": "accounting",
                "data_domain_description": "Accounting data",
                "effect": "allow",
                "created_at": "2025-11-21T10:00:00Z",
            }
        ],
    )


@pytest.mark.asyncio
async def test_ops_page_renders_summary(
    gateway_client,
    svarok_stub,
    monkeypatch: pytest.MonkeyPatch,
    user_factory,
    persona_access_factory,
):
    summary_payload = {
        "counts": {"pending": 5, "leased": 2, "failed": 1, "failed_poison": 0, "completed": 10},
        "queue_depth_total": 7,
        "oldest_pending_age_seconds": 42,
        "top_tenants": [
            {"tenant_id": "demo", "pending": 4, "leased": 1, "total": 5},
        ],
        "tenant": None,
    }
    persona_user = user_factory(username="ops-persona-access", password="secret")
    persona_access_factory(actor_id=persona_user["actor_id"], persona_key="security_analyst")
    paths = [getattr(route, "path", None) for route in gateway_api.app.routes if hasattr(route, "path")]
    assert "/ops" in paths, paths
    svarok_stub.enqueue("GET", "/ops/queue", StubResponse(payload=summary_payload))
    monkeypatch.setattr(
        gateway_api,
        "_fetch_pipelines_overview",
        lambda: [
            {
                "id": "00000000-0000-0000-0000-000000000001",
                "name": "echo_double",
                "description": "demo",
                "enabled": True,
                "created_at": "2025-11-13T00:00:00Z",
                "step_count": 2,
            }
        ],
    )

    response = await gateway_client.get("/ops", headers=OPS_HEADERS)

    assert response.status_code == 200, response.text
    assert "Ops / Queue Control" in response.text
    assert "Демо-сценарий" in response.text
    assert 'name="trace_id"' in response.text
    assert "Job routes · inventory" in response.text
    assert "leshiy_vet" in response.text
    assert "Data domains" in response.text
    assert "Data access bindings" in response.text
    assert "Accounting data" in response.text
    assert "Persona access" in response.text
    assert any(call[3] and call[3].get("X-Admin-Token") == EXPECTED_TOKEN for call in svarok_stub.calls)
    assert "echo_double" in response.text
    assert "enabled" in response.text


def test_summarize_actor_domains_handles_duplicates():
    rows = [
        {
            "actor_id": "actor-1",
            "actor_display_name": "Demo",
            "actor_username": "demo-user",
            "actor_type": "human",
            "data_domain_key": "generic",
        },
        {
            "actor_id": "actor-1",
            "actor_display_name": "Demo",
            "actor_username": "demo-user",
            "actor_type": "human",
            "data_domain_key": "accounting",
        },
        {"actor_id": None, "data_domain_key": "ignored"},
    ]

    summary = gateway_api._summarize_actor_domains(rows)

    assert len(summary) == 1
    assert summary[0]["actor_id"] == "actor-1"
    assert summary[0]["actor_username"] == "demo-user"
    assert set(summary[0]["domains"]) == {"generic", "accounting"}


def test_ops_page_context_includes_llm_mode():
    context = gateway_api._ops_page_context(
        summary={"counts": {}},
        form={"tenant": "demo"},
        pipelines=[],
        job_routes=[],
        policies=[],
        data_domains=[],
        data_domain_access=[],
        blocked_threats=[],
        llm_mode="provider",
    )

    assert context["summary"] == {"counts": {}}
    assert context["form"]["tenant"] == "demo"
    assert context["llm_mode"] == "provider"


def test_event_data_payload_truncates_examples():
    payload = {"examples": list(range(10)), "value": 42}

    result = gateway_api._event_data_payload(payload)

    assert result["examples"] == [0, 1, 2, 3, 4]
    assert result["value"] == 42


def test_ops_headers_include_tokens(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gateway_api, "ADMIN_TOKEN", "admin-test")
    monkeypatch.setattr(gateway_api, "OPS_ACTOR_ID", "ops-actor")

    headers = gateway_api._ops_headers()

    assert headers["X-Admin-Token"] == "admin-test"
    assert headers["X-Ops-Actor"] == "ops-actor"


@pytest.mark.asyncio
async def test_ops_page_shows_llm_status_block(
    gateway_client,
    svarok_stub,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("SVAROK_LLM_MODE", "provider")
    summary_payload = {
        "counts": {"pending": 1, "leased": 0, "failed": 0, "failed_poison": 0, "completed": 2},
        "queue_depth_total": 1,
        "oldest_pending_age_seconds": 5,
        "top_tenants": [],
        "tenant": None,
    }
    svarok_stub.enqueue("GET", "/ops/queue", StubResponse(payload=summary_payload))

    response = await gateway_client.get("/ops", headers=OPS_HEADERS)

    assert response.status_code == 200, response.text
    assert "LLM режим" in response.text
    assert "подключена реальная модель" in response.text
    assert "Проверить LLM" in response.text
    assert "/admin/llm/health" in response.text


@pytest.mark.asyncio
async def test_ops_page_contains_chat_audit_panel(gateway_client, svarok_stub):
    summary_payload = {
        "counts": {"pending": 0, "leased": 0, "failed": 0, "failed_poison": 0, "completed": 0},
        "queue_depth_total": 0,
        "oldest_pending_age_seconds": 0,
        "top_tenants": [],
        "tenant": None,
    }
    svarok_stub.enqueue("GET", "/ops/queue", StubResponse(payload=summary_payload))

    response = await gateway_client.get("/ops", headers=OPS_HEADERS)

    assert response.status_code == 200, response.text
    assert "Chat Audit Explorer" in response.text
    assert 'id="chat-audit-form"' in response.text
    assert 'name="actor_id"' in response.text
    assert 'id="chat-audit-table-body"' in response.text


@pytest.mark.asyncio
async def test_ops_page_shows_persona_recommended_domain_hint(gateway_client, svarok_stub, monkeypatch):
    summary_payload = {
        "counts": {"pending": 0, "leased": 0, "failed": 0, "failed_poison": 0, "completed": 0},
        "queue_depth_total": 0,
        "oldest_pending_age_seconds": 0,
        "top_tenants": [],
        "tenant": None,
    }
    svarok_stub.enqueue("GET", "/ops/queue", StubResponse(payload=summary_payload))
    monkeypatch.setattr(
        gateway_api,
        "_fetch_personas_overview",
        lambda: [
            {
                "key": "hr_assistant",
                "label": "Ассистент по HR",
                "description": "HR help",
                "system_prompt": "strict hr tone",
                "system_prompt_preview": "strict hr tone",
                "input_policy_key": None,
                "output_policy_key": None,
                "file_policy_key": None,
                "created_at": "2025-12-16T00:00:00Z",
                "session_count": 0,
                "recommended_data_domain_key": "hr",
            }
        ],
    )

    response = await gateway_client.get("/ops", headers=OPS_HEADERS)

    assert response.status_code == 200, response.text
    assert "Recommended data domain: hr" in response.text


@pytest.mark.asyncio
async def test_ops_page_contains_policy_workbench(gateway_client, svarok_stub):
    summary_payload = {
        "counts": {"pending": 0, "leased": 0, "failed": 0, "failed_poison": 0, "completed": 0},
        "queue_depth_total": 0,
        "oldest_pending_age_seconds": 0,
        "top_tenants": [],
        "tenant": None,
    }
    svarok_stub.enqueue("GET", "/ops/queue", StubResponse(payload=summary_payload))

    response = await gateway_client.get("/ops", headers=OPS_HEADERS)

    assert response.status_code == 200, response.text
    assert "Chat Policy Workbench" in response.text
    assert 'id="policy-workbench-form"' in response.text
    assert 'id="policy-workbench-text"' in response.text
    assert 'id="policy-workbench-result"' in response.text


@pytest.mark.asyncio
async def test_ops_page_supports_tenant_query(gateway_client, svarok_stub):
    summary_payload = {
        "counts": {"pending": 1, "leased": 0, "failed": 0, "failed_poison": 0, "completed": 2},
        "queue_depth_total": 1,
        "oldest_pending_age_seconds": 5,
        "top_tenants": [],
        "tenant": {"tenant_id": "demo", "pending": 1, "leased": 0, "total": 1},
    }
    svarok_stub.enqueue(
        "GET",
        "/ops/queue",
        StubResponse(payload=summary_payload),
        params={"tenant": "demo"},
    )

    response = await gateway_client.get("/ops?tenant=demo", headers=OPS_HEADERS)

    assert response.status_code == 200, response.text
    assert "demo" in response.text
    assert any(call[2] == {"tenant": "demo"} for call in svarok_stub.calls)


@pytest.mark.asyncio
async def test_ops_batch_requeue_dry_run_shows_result(gateway_client, svarok_stub):
    svarok_stub.enqueue(
        "POST",
        "/ops/jobs/requeue-failed",
        StubResponse(payload={"status": "dry_run", "matched": 4, "would_requeue": 2}),
        params={"limit": 5, "dry_run": "true", "tenant": "demo"},
    )
    summary_payload = {
        "counts": {"pending": 3, "leased": 1, "failed": 0, "failed_poison": 0, "completed": 5},
        "queue_depth_total": 4,
        "oldest_pending_age_seconds": 12,
        "top_tenants": [],
        "tenant": {"tenant_id": "demo", "pending": 3, "leased": 1, "total": 4},
    }
    svarok_stub.enqueue(
        "GET",
        "/ops/queue",
        StubResponse(payload=summary_payload),
        params={"tenant": "demo"},
    )

    response = await gateway_client.post(
        "/ops/batch-requeue",
        data={"tenant": "demo", "limit": "5", "since": "", "action": "dry_run"},
        headers=OPS_HEADERS,
    )

    assert response.status_code == 200, response.text
    assert "Dry-run" in response.text
    # first call is POST
    first_call = svarok_stub.calls[0]
    assert first_call[0] == "POST"
    assert first_call[3]["X-Admin-Token"] == EXPECTED_TOKEN


@pytest.mark.asyncio
async def test_ops_batch_requeue_apply_flow(gateway_client, svarok_stub):
    svarok_stub.enqueue(
        "POST",
        "/ops/jobs/requeue-failed",
        StubResponse(payload={"status": "ok", "requeued": 1, "job_ids": [42], "trace_ids": ["abc"]}),
        params={
            "limit": 3,
            "dry_run": "false",
            "include_poison": "true",
            "since": "2025-01-01T00:00:00Z",
        },
    )
    summary_payload = {
        "counts": {"pending": 0, "leased": 0, "failed": 0, "failed_poison": 0, "completed": 1},
        "queue_depth_total": 0,
        "oldest_pending_age_seconds": 0,
        "top_tenants": [],
        "tenant": None,
    }
    svarok_stub.enqueue(
        "GET",
        "/ops/queue",
        StubResponse(payload=summary_payload),
    )

    response = await gateway_client.post(
        "/ops/batch-requeue",
        data={
            "tenant": "",
            "limit": "3",
            "since": "2025-01-01T00:00:00Z",
            "include_poison": "true",
            "action": "apply",
        },
        headers=OPS_HEADERS,
    )

    assert response.status_code == 200, response.text
    assert "Job IDs" in response.text, response.text
    assert "42" in response.text
    post_call = svarok_stub.calls[0]
    assert post_call[2]["include_poison"] == "true"
    assert post_call[2]["dry_run"] == "false"


@pytest.mark.asyncio
async def test_ops_batch_requeue_shows_error_detail(gateway_client, svarok_stub):
    svarok_stub.enqueue(
        "POST",
        "/ops/jobs/requeue-failed",
        StubResponse(status_code=500, payload={"detail": "include_poison disabled"}),
        params={"limit": 10, "dry_run": "true"},
    )
    summary_payload = {
        "counts": {"pending": 0, "leased": 0, "failed": 2, "failed_poison": 1, "completed": 0},
        "queue_depth_total": 2,
        "oldest_pending_age_seconds": 0,
        "top_tenants": [],
        "tenant": None,
    }
    svarok_stub.enqueue("GET", "/ops/queue", StubResponse(payload=summary_payload))

    response = await gateway_client.post(
        "/ops/batch-requeue",
        data={"tenant": "", "limit": "10", "since": "", "action": "dry_run"},
        headers=OPS_HEADERS,
    )

    assert response.status_code == 200
    assert "Svarok вернул 500: include_poison disabled" in response.text


@pytest.mark.asyncio
async def test_ops_doc_download_proxies_file(gateway_client, svarok_stub):
    doc_id = uuid.uuid4()
    svarok_stub.enqueue(
        "GET",
        f"/ops/doc/{doc_id}/download",
        StubResponse(
            content=b"payload",
            headers={"Content-Type": "text/plain", "Content-Disposition": 'attachment; filename="demo.bin"'},
        ),
    )

    response = await gateway_client.get(f"/ops/doc/download?doc_id={doc_id}", headers=OPS_HEADERS)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/plain")
    assert response.headers["content-disposition"] == 'attachment; filename="demo.bin"'
    assert response.content == b"payload"
    last_call = svarok_stub.calls[-1]
    assert last_call[0] == "GET"
    assert last_call[3]["X-Admin-Token"] == EXPECTED_TOKEN


@pytest.mark.asyncio
async def test_ops_doc_download_validates_uuid(gateway_client):
    response = await gateway_client.get("/ops/doc/download?doc_id=not-a-uuid", headers=OPS_HEADERS)
    assert response.status_code == 400
    assert response.json()["detail"] == "doc_id_invalid"


@pytest.mark.asyncio
async def test_ops_doc_download_requires_selector(gateway_client):
    response = await gateway_client.get("/ops/doc/download", headers=OPS_HEADERS)
    assert response.status_code == 400
    assert response.json()["detail"] == "doc_id_or_trace_required"


@pytest.mark.asyncio
async def test_ops_doc_download_accepts_trace_id(gateway_client, in_memory_db, svarok_stub):
    trace_id = uuid.uuid4()
    doc_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    in_memory_db.jobs.append(
        {
            "id": 1,
            "trace_id": trace_id,
            "doc_id": doc_id,
            "tenant_id": "demo",
            "status": "failed",
            "run_at": now,
        }
    )
    svarok_stub.enqueue(
        "GET",
        f"/ops/doc/{doc_id}/download",
        StubResponse(content=b"payload", headers={"Content-Type": "application/octet-stream"}),
    )

    response = await gateway_client.get(f"/ops/doc/download?trace_id={trace_id}", headers=OPS_HEADERS)

    assert response.status_code == 200
    assert response.content == b"payload"
    first_call = svarok_stub.calls[0]
    assert first_call[2] is None
    assert first_call[1] == f"/ops/doc/{doc_id}/download"
    assert first_call[3]["X-Admin-Token"] == EXPECTED_TOKEN


@pytest.mark.asyncio
async def test_ops_doc_download_validates_trace_id(gateway_client):
    response = await gateway_client.get("/ops/doc/download?trace_id=not-a-uuid", headers=OPS_HEADERS)
    assert response.status_code == 400
    assert response.json()["detail"] == "trace_id_invalid"


@pytest.mark.asyncio
async def test_ops_doc_download_passes_through_errors(gateway_client, svarok_stub):
    doc_id = uuid.uuid4()
    svarok_stub.enqueue(
        "GET",
        f"/ops/doc/{doc_id}/download",
        StubResponse(status_code=404, text="missing"),
    )

    response = await gateway_client.get(f"/ops/doc/download?doc_id={doc_id}", headers=OPS_HEADERS)

    assert response.status_code == 404
