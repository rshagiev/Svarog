from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx
import json
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from sqlalchemy import exc as sa_exc
from sqlalchemy.sql import dml, selectable, operators as sqla_operators
from sqlalchemy.sql.elements import BooleanClauseList, BinaryExpression

import sys
import uuid
from urllib.parse import urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models
from services.leshiy import api as leshiy_api
from services.test_echo import main as test_echo_main
from services.svarok import api as svarok_api
from services.toolgate import main as toolgate_main
from services.worker import main as worker_main

DEMO_ACTOR_ID = uuid.UUID("64656d6f-2d61-646d-696e-000000000000")
CHAT_FILE_TOOL_NAMES = [
    "chat_file_loader",
    "chat_file_vet_guard",
    "chat_files_guard",
    "chat_files_loader",
    "chat_file_analysis",
]
CHAT_TEXT_TOOL_NAMES = [
    "chat_input_guard",
    "chat_llm",
    "chat_output_guard",
]
ALL_CHAT_TOOL_NAMES = [*CHAT_FILE_TOOL_NAMES, *CHAT_TEXT_TOOL_NAMES]


@dataclass
class InMemoryDB:
    documents: dict[Any, dict[str, Any]] = field(default_factory=dict)
    document_blobs: dict[Any, bytes] = field(default_factory=dict)
    jobs: list[dict[str, Any]] = field(default_factory=list)
    audit_log: list[dict[str, Any]] = field(default_factory=list)
    audit_seq: int = 0
    kpi_row: dict[str, Any] | None = None
    policies: dict[str, dict[str, Any]] = field(default_factory=dict)
    policy_versions: list[dict[str, Any]] = field(default_factory=list)
    actors: dict[str, dict[str, Any]] = field(default_factory=dict)
    data_domains: dict[str, dict[str, Any]] = field(default_factory=dict)
    data_domain_access: list[dict[str, Any]] = field(default_factory=list)
    tool_permissions: list[dict[str, Any]] = field(default_factory=list)
    job_tool_router: dict[str, dict[str, Any]] = field(default_factory=dict)
    tools: dict[str, dict[str, Any]] = field(default_factory=dict)
    pipelines: dict[Any, dict[str, Any]] = field(default_factory=dict)
    pipeline_steps: list[dict[str, Any]] = field(default_factory=list)
    users: dict[str, dict[str, Any]] = field(default_factory=dict)
    chat_files: dict[str, dict[str, Any]] = field(default_factory=dict)
    chat_messages: list[dict[str, Any]] = field(default_factory=list)
    chat_personas: dict[str, dict[str, Any]] = field(default_factory=dict)
    chat_sessions: dict[str, dict[str, Any]] = field(default_factory=dict)
    persona_access: list[dict[str, Any]] = field(default_factory=list)

    def session_factory(self) -> "FakeSession":
        return FakeSession(self)


def _seed_chat_file_pipelines(store: InMemoryDB) -> None:
    now = datetime.now(timezone.utc)
    vet_pipeline_id = uuid.uuid4()
    analysis_pipeline_id = uuid.uuid4()
    store.pipelines[vet_pipeline_id] = {
        "id": vet_pipeline_id,
        "name": "file_vet_v1",
        "description": "Chat file vetting pipeline",
        "enabled": True,
        "created_at": now,
    }
    store.pipelines[analysis_pipeline_id] = {
        "id": analysis_pipeline_id,
        "name": "file_analysis_guarded_v1",
        "description": "Guarded chat file analysis pipeline",
        "enabled": True,
        "created_at": now,
    }
    store.pipeline_steps.extend(
        [
            {
                "id": uuid.uuid4(),
                "pipeline_id": vet_pipeline_id,
                "step_order": 1,
                "step_name": "load_file",
                "tool_name": "chat_file_loader",
                "input_mode": "initial_payload",
                "created_at": now,
            },
            {
                "id": uuid.uuid4(),
                "pipeline_id": vet_pipeline_id,
                "step_order": 2,
                "step_name": "vet_guard",
                "tool_name": "chat_file_vet_guard",
                "input_mode": "previous_step_output",
                "created_at": now,
            },
            {
                "id": uuid.uuid4(),
                "pipeline_id": analysis_pipeline_id,
                "step_order": 1,
                "step_name": "ensure_vetted",
                "tool_name": "chat_files_guard",
                "input_mode": "initial_payload",
                "created_at": now,
            },
            {
                "id": uuid.uuid4(),
                "pipeline_id": analysis_pipeline_id,
                "step_order": 2,
                "step_name": "load_files",
                "tool_name": "chat_files_loader",
                "input_mode": "initial_payload",
                "created_at": now,
            },
            {
                "id": uuid.uuid4(),
                "pipeline_id": analysis_pipeline_id,
                "step_order": 3,
                "step_name": "analyze_files",
                "tool_name": "chat_file_analysis",
                "input_mode": "previous_step_output",
                "created_at": now,
            },
        ]
    )
    store.job_tool_router["chat_file_vet"] = {
        "job_type": "chat_file_vet",
        "tool_name": None,
        "route_kind": "pipeline",
        "pipeline_name": "file_vet_v1",
        "enabled": True,
        "created_at": now,
        "updated_at": now,
    }
    store.job_tool_router["chat_file_analysis"] = {
        "job_type": "chat_file_analysis",
        "tool_name": None,
        "route_kind": "pipeline",
        "pipeline_name": "file_analysis_guarded_v1",
        "enabled": True,
        "created_at": now,
        "updated_at": now,
    }


def _seed_chat_guarded_pipeline(store: InMemoryDB) -> None:
    now = datetime.now(timezone.utc)
    pipeline_id = uuid.uuid4()
    store.pipelines[pipeline_id] = {
        "id": pipeline_id,
        "name": "chat_guarded_v1",
        "description": "Guarded chat pipeline",
        "enabled": True,
        "created_at": now,
    }
    store.pipeline_steps.extend(
        [
            {
                "id": uuid.uuid4(),
                "pipeline_id": pipeline_id,
                "step_order": 1,
                "step_name": "input_guard",
                "tool_name": "chat_input_guard",
                "input_mode": "initial_payload",
                "created_at": now,
            },
            {
                "id": uuid.uuid4(),
                "pipeline_id": pipeline_id,
                "step_order": 2,
                "step_name": "generate_response",
                "tool_name": "chat_llm",
                "input_mode": "previous_step_output",
                "created_at": now,
            },
            {
                "id": uuid.uuid4(),
                "pipeline_id": pipeline_id,
                "step_order": 3,
                "step_name": "output_guard",
                "tool_name": "chat_output_guard",
                "input_mode": "previous_step_output",
                "created_at": now,
            },
        ]
    )
    store.job_tool_router["chat_message"] = {
        "job_type": "chat_message",
        "tool_name": None,
        "route_kind": "pipeline",
        "pipeline_name": "chat_guarded_v1",
        "enabled": True,
        "created_at": now,
        "updated_at": now,
    }


def _seed_chat_personas(store: InMemoryDB) -> None:
    if store.chat_personas:
        return
    now = datetime.now(timezone.utc)
    personas = [
        {
            "key": "generic",
            "label": "Обычный ассистент",
            "description": "Базовый режим без специализации.",
            "system_prompt": "Ты — нейтральный ассистент Svarog. Отвечай кратко и уточняй детали.",
            "input_policy_key": None,
            "output_policy_key": None,
            "file_policy_key": None,
        },
        {
            "key": "accounting_assistant",
            "label": "Ассистент по бухгалтерии",
            "description": "Помогает с бухучётом и отчётностью.",
            "system_prompt": "Ты помогаешь с бухгалтерией, указываешь на регуляторные требования и риски.",
            "input_policy_key": None,
            "output_policy_key": None,
            "file_policy_key": None,
        },
        {
            "key": "hr_assistant",
            "label": "Ассистент по HR",
            "description": "Поддерживает кадровые процессы и onboarding.",
            "system_prompt": "Ты ведёшь кадровый документооборот и следишь за соблюдением процедур и конфиденциальности.",
            "input_policy_key": None,
            "output_policy_key": None,
            "file_policy_key": None,
        },
        {
            "key": "security_analyst",
            "label": "Ассистент по безопасности",
            "description": "Фокус на расследованиях и логах.",
            "system_prompt": "Ты анализируешь инциденты безопасности, формируешь гипотезы и действия.",
            "input_policy_key": None,
            "output_policy_key": None,
            "file_policy_key": None,
        },
    ]
    for persona in personas:
        entry = dict(persona)
        entry["created_at"] = now
        store.chat_personas[entry["key"]] = entry

def _seed_data_domains(store: InMemoryDB) -> None:
    if store.data_domains:
        return
    now = datetime.now(timezone.utc)
    seeds = (
        ("generic", "Default data domain"),
        ("accounting", "Accounting and finance data"),
        ("hr", "HR and staffing"),
        ("security", "Security / incident response / secrets"),
    )
    for key, description in seeds:
        normalized_key = key.strip().lower()
        domain_id = uuid.uuid4()
        store.data_domains[str(domain_id)] = {
            "id": domain_id,
            "key": normalized_key,
            "description": description,
            "created_at": now,
        }


def _grant_domain_access_entry(store: InMemoryDB, *, actor_id: uuid.UUID, domain_key: str) -> None:
    domain_row = next((row for row in store.data_domains.values() if row.get("key") == domain_key), None)
    if not domain_row:
        return
    exists = any(
        entry.get("actor_id") == actor_id and entry.get("data_domain_id") == domain_row["id"]
        for entry in store.data_domain_access
    )
    if exists:
        return
    store.data_domain_access.append(
        {
            "id": uuid.uuid4(),
            "actor_id": actor_id,
            "data_domain_id": domain_row["id"],
            "effect": "allow",
            "created_at": datetime.now(timezone.utc),
        }
    )


def _seed_policy_defaults(store: InMemoryDB) -> None:
    policy_dir = ROOT_DIR / "configs" / "policies"
    presets = {
        "docx_default": "pol-preset-docx_default.json",
        "chat_input_default": "pol-preset-chat_input_default.json",
        "chat_output_default": "pol-preset-chat_output_default.json",
        "file_vet_default": "pol-preset-file_vet_default.json",
    }
    now = datetime.now(timezone.utc)
    for key, filename in presets.items():
        path = policy_dir / filename
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        version_value = payload.get("version")
        try:
            version = int(version_value)
        except (TypeError, ValueError):
            version = 1
        policy_id = uuid.uuid4()
        store.policies[str(policy_id)] = {
            "id": policy_id,
            "key": key,
            "description": payload.get("description"),
            "created_at": now,
        }
        store.policy_versions.append(
            {
                "id": uuid.uuid4(),
                "policy_id": policy_id,
                "version": version,
                "is_active": True,
                "body": payload,
                "created_at": now,
                "created_by": "tests",
            }
        )


def ensure_docx_policy(store: InMemoryDB, *, reason: str = "tests_seed") -> None:
    from services.leshiy import policies as policy_loader

    target_key = leshiy_api.DOCX_POLICY_PRESET
    has_docx = any(entry.get("key") == target_key for entry in store.policies.values())
    if not has_docx:
        _seed_policy_defaults(store)
        has_docx = any(entry.get("key") == target_key for entry in store.policies.values())
        if not has_docx:
            raise AssertionError("docx policy seeding failed")
    policy_loader.invalidate_policy_cache(target_key)
    leshiy_api._refresh_policy(reason, use_db=True)


class ToolRegistryStub:
    def __init__(self) -> None:
        now = datetime.now(timezone.utc)
        self.records: dict[str, toolgate_main.ToolRecord] = {
            "leshiy_vet": toolgate_main.ToolRecord(
                name="leshiy_vet",
                description="stub",
                endpoint_url="http://leshiy:80/vet/{doc_id}",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["doc_id", "tenant_id"],
                    "properties": {
                        "doc_id": {"type": "string"},
                        "tenant_id": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=5000,
                max_retries=0,
                retry_backoff_ms=1000,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "test_echo": toolgate_main.ToolRecord(
                name="test_echo",
                description="Echo tool for testing RBAC and multi-tool pipeline",
                endpoint_url="http://test-echo:8080/echo",
                http_method="POST",
                request_schema=None,
                timeout_ms=2000,
                max_retries=0,
                retry_backoff_ms=0,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "chat_file_loader": toolgate_main.ToolRecord(
                name="chat_file_loader",
                description="Loads chat file metadata and content",
                endpoint_url="http://gateway/internal/tools/chat-file/load",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["file_id"],
                    "properties": {
                        "file_id": {"type": "string"},
                        "include_content": {"type": "boolean"},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=5000,
                max_retries=1,
                retry_backoff_ms=250,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "chat_file_vet_guard": toolgate_main.ToolRecord(
                name="chat_file_vet_guard",
                description="Applies guardrails to chat files",
                endpoint_url="http://gateway/internal/tools/chat-file/vet",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["file_id", "content_b64"],
                    "properties": {
                        "file_id": {"type": "string"},
                        "content_b64": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=5000,
                max_retries=1,
                retry_backoff_ms=250,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "chat_files_guard": toolgate_main.ToolRecord(
                name="chat_files_guard",
                description="Checks vetted status for chat files",
                endpoint_url="http://gateway/internal/tools/chat-files/guard",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["file_ids"],
                    "properties": {
                        "file_ids": {"type": "array", "items": {"type": "string"}},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=5000,
                max_retries=1,
                retry_backoff_ms=250,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "chat_files_loader": toolgate_main.ToolRecord(
                name="chat_files_loader",
                description="Loads vetted chat files for downstream analysis",
                endpoint_url="http://gateway/internal/tools/chat-files/load",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["file_ids"],
                    "properties": {
                        "file_ids": {"type": "array", "items": {"type": "string"}},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=5000,
                max_retries=1,
                retry_backoff_ms=250,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "chat_file_analysis": toolgate_main.ToolRecord(
                name="chat_file_analysis",
                description="Performs guarded analysis for chat attachments",
                endpoint_url="http://gateway/internal/tools/chat-files/analyze",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["files", "message_text"],
                    "properties": {
                        "files": {"type": "array", "items": {"type": "object"}},
                        "message_text": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=15000,
                max_retries=1,
                retry_backoff_ms=500,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "chat_input_guard": toolgate_main.ToolRecord(
                name="chat_input_guard",
                description="Guards chat prompts before LLM",
                endpoint_url="http://gateway/internal/tools/chat-guard/input",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["actor_id", "chat_session_id", "message_text"],
                    "properties": {
                        "actor_id": {"type": "string"},
                        "chat_session_id": {"type": "string"},
                        "message_text": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=5000,
                max_retries=1,
                retry_backoff_ms=250,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "chat_llm": toolgate_main.ToolRecord(
                name="chat_llm",
                description="Generates chat responses",
                endpoint_url="http://gateway/internal/tools/chat-guard/llm",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["actor_id", "chat_session_id", "message_text"],
                    "properties": {
                        "actor_id": {"type": "string"},
                        "chat_session_id": {"type": "string"},
                        "message_text": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=15000,
                max_retries=1,
                retry_backoff_ms=500,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
            "chat_output_guard": toolgate_main.ToolRecord(
                name="chat_output_guard",
                description="Guards LLM responses",
                endpoint_url="http://gateway/internal/tools/chat-guard/output",
                http_method="POST",
                request_schema={
                    "type": "object",
                    "required": ["actor_id", "chat_session_id", "response_text"],
                    "properties": {
                        "actor_id": {"type": "string"},
                        "chat_session_id": {"type": "string"},
                        "response_text": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                timeout_ms=5000,
                max_retries=1,
                retry_backoff_ms=250,
                max_concurrency=0,
                qps_limit=0,
                updated_at=now,
            ),
        }

    async def get(self, tool_name: str) -> toolgate_main.ToolRecord | None:
        return self.records.get(tool_name)

    async def list_all(self) -> list[toolgate_main.ToolRecord]:
        return list(self.records.values())

    def cache_size(self) -> int:
        return len(self.records)


class JobRouterStub:
    def __init__(self, store: InMemoryDB) -> None:
        self._store = store

    async def resolve_job_route(self, job_type: str) -> toolgate_main.JobRouteRecord | None:
        entry = self._store.job_tool_router.get(job_type)
        if not entry or not entry.get("enabled", True):
            return None
        return self._row_to_route(entry)

    async def list_routes(self) -> list[toolgate_main.JobRouteRecord]:
        routes: list[toolgate_main.JobRouteRecord] = []
        for job_type in sorted(self._store.job_tool_router.keys()):
            entry = self._store.job_tool_router[job_type]
            routes.append(self._row_to_route(entry))
        return routes

    @staticmethod
    def _row_to_route(entry: dict[str, Any]) -> toolgate_main.JobRouteRecord:
        return toolgate_main.JobRouteRecord(
            job_type=entry["job_type"],
            route_kind=entry.get("route_kind", "tool"),
            tool_name=entry.get("tool_name"),
            pipeline_name=entry.get("pipeline_name"),
            enabled=bool(entry.get("enabled", True)),
            updated_at=entry.get("updated_at") or datetime.now(timezone.utc),
        )


def _hydrate_job_entry(entry: dict[str, Any]) -> None:
    payload = entry.get("payload") or {}
    tenant_id = entry.get("tenant_id") or payload.get("tenant_id")
    if tenant_id:
        entry["tenant_id"] = tenant_id
    trace_id = entry.get("trace_id") or payload.get("trace_id") or payload.get("doc_id") or entry.get("doc_id")
    if trace_id:
        entry["trace_id"] = str(trace_id)


def _where_value(clause: Any) -> tuple[str, Any] | None:
    if clause is None:
        return None
    if hasattr(clause, "left") and hasattr(clause, "right"):
        column = getattr(clause.left, "key", getattr(clause.left, "name", None))
        value = getattr(clause.right, "value", None)
        return column, value
    return None


def _matches_clause(clause: Any, row: dict[str, Any]) -> bool:
    if isinstance(clause, BooleanClauseList):
        if clause.operator == sqla_operators.and_:
            return all(_matches_clause(child, row) for child in clause.clauses)
        if clause.operator == sqla_operators.or_:
            return any(_matches_clause(child, row) for child in clause.clauses)
        return True
    if isinstance(clause, BinaryExpression):
        key = getattr(clause.left, "key", getattr(clause.left, "name", None))
        value = getattr(clause.right, "value", clause.right)
        op = clause.operator
        left_value = row.get(key)
        if op == sqla_operators.eq:
            return left_value == value
        if op == sqla_operators.ne:
            return left_value != value
        if op == sqla_operators.le:
            return False if left_value is None else left_value <= value
        if op == sqla_operators.ge:
            return False if left_value is None else left_value >= value
        if op == sqla_operators.lt:
            return False if left_value is None else left_value < value
        if op == sqla_operators.gt:
            return False if left_value is None else left_value > value
        if op == sqla_operators.is_:
            return left_value is value or left_value == getattr(value, "value", value)
        if op == sqla_operators.isnot:
            return left_value is not value and left_value != getattr(value, "value", value)
        if op == sqla_operators.in_op:
            return left_value in (value or [])
    return True


def _order_rows(rows: list[dict[str, Any]], clauses: list[Any]) -> list[dict[str, Any]]:
    if not clauses:
        return rows
    ordered = list(rows)
    for clause in reversed(clauses):
        column = getattr(clause, "element", clause)
        key = getattr(column, "key", getattr(column, "name", None))
        if not key:
            continue
        modifier = getattr(clause, "modifier", None)
        reverse = getattr(modifier, "__name__", "") == "desc_op"
        ordered.sort(key=lambda row: row.get(key), reverse=reverse)
    return ordered


def _resolve_clause_value(clause: Any) -> int | None:
    if clause is None:
        return None
    if hasattr(clause, "value"):
        return clause.value
    return clause


def _jobs_kpi_snapshot(store: InMemoryDB) -> dict[str, Any]:
    queued = 0
    leased = 0
    failed = 0
    pending_times: list[datetime] = []
    for job in store.jobs:
        status = job.get("status")
        if status == "pending":
            queued += 1
            run_at = job.get("run_at")
            if isinstance(run_at, datetime):
                pending_times.append(run_at)
        elif status == "leased":
            leased += 1
        elif status == "failed":
            failed += 1
    pending_oldest_age_sec = None
    if pending_times:
        oldest = min(pending_times)
        pending_oldest_age_sec = max(
            0,
            int((datetime.now(timezone.utc) - oldest).total_seconds()),
        )
    return {
        "queued": queued,
        "leased": leased,
        "failed": failed,
        "pending_oldest_age_sec": pending_oldest_age_sec,
    }


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]], rowcount: int | None = None) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self._rows)

    def scalars(self) -> "FakeScalarResult":
        return FakeScalarResult(self._rows)

    def _scalar_values(self) -> list[Any]:
        return FakeScalarResult(self._rows).all()

    def scalar(self) -> Any | None:
        values = self._scalar_values()
        return values[0] if values else None

    def scalar_one(self) -> Any:
        values = self._scalar_values()
        if len(values) != 1:
            raise ValueError(f"Expected exactly one row, got {len(values)}")
        return values[0]

    def scalar_one_or_none(self) -> Any | None:
        values = self._scalar_values()
        if not values:
            return None
        if len(values) > 1:
            raise ValueError(f"Expected at most one row, got {len(values)}")
        return values[0]


class FakeScalarResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        values: list[Any] = []
        for row in self._rows:
            if isinstance(row, dict):
                if row:
                    values.append(next(iter(row.values())))
            else:
                values.append(row)
        return values

    def first(self) -> Any | None:
        values = self.all()
        return values[0] if values else None

    def __iter__(self) -> Iterator[Any]:
        return iter(self.all())


class _IntegrityStub(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.pgcode = code
        self.sqlstate = code


class FakeSession:
    def __init__(self, store: InMemoryDB) -> None:
        self._store = store

    def begin(self) -> "FakeSession":  # pragma: no cover - trivial
        return self

    def __enter__(self) -> "FakeSession":  # pragma: no cover - trivial
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - trivial
        return None

    def execute(self, statement: Any) -> FakeResult:
        if isinstance(statement, dml.Insert):
            return self._handle_insert(statement)
        if isinstance(statement, dml.Update):
            return self._handle_update(statement)
        if isinstance(statement, dml.Delete):
            return self._handle_delete(statement)
        if isinstance(statement, selectable.Select):
            return self._handle_select(statement)
        if isinstance(statement, sa.sql.elements.TextClause):
            text = statement.text.lower()
            if "kpi_realtime" in text and self._store.kpi_row:
                return FakeResult([self._store.kpi_row])
            if "kpi_jobs_realtime" in text:
                return FakeResult([_jobs_kpi_snapshot(self._store)])
            return FakeResult([])
        raise NotImplementedError(f"Unsupported statement: {statement}")

    def _handle_insert(self, statement: dml.Insert) -> FakeResult:
        table = statement.table.name
        values = statement.compile().params
        if table == "document_blobs":
            self._store.document_blobs[values["doc_id"]] = values["content"]
        elif table == "documents":
            self._store.documents[values["id"]] = values.copy()
        elif table == "jobs":
            entry = values.copy()
            entry.setdefault("id", len(self._store.jobs) + 1)
            entry.setdefault("status", "pending")
            entry.setdefault("attempts", 0)
            entry.setdefault("priority", 0)
            entry.setdefault("run_at", datetime.now(timezone.utc))
            entry.setdefault("doc_id", entry.get("doc_id"))
            entry.setdefault("job_type", entry.get("job_type", "leshiy_vet"))
            entry.setdefault("leased_until", None)
            entry.setdefault("worker_id", None)
            entry.setdefault("fail_reason", None)
            _hydrate_job_entry(entry)
            self._store.jobs.append(entry)
        elif table == "audit_log":
            self._store.audit_seq += 1
            entry = values.copy()
            entry.setdefault("id", self._store.audit_seq)
            entry.setdefault("created_at", datetime.now(timezone.utc))
            self._store.audit_log.append(entry)
        elif table == "policies":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("created_at", datetime.now(timezone.utc))
            policy_id = entry["id"]
            if isinstance(policy_id, str):
                policy_id = uuid.UUID(policy_id)
                entry["id"] = policy_id
            self._store.policies[str(policy_id)] = entry
        elif table == "policy_versions":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("created_at", datetime.now(timezone.utc))
            entry.setdefault("is_active", False)
            policy_id = entry.get("policy_id")
            if isinstance(policy_id, str):
                entry["policy_id"] = uuid.UUID(policy_id)
            version_id = entry["id"]
            if isinstance(version_id, str):
                entry["id"] = uuid.UUID(version_id)
            self._store.policy_versions.append(entry)
        elif table == "actors":
            entry = values.copy()
            entry.setdefault("created_at", datetime.now(timezone.utc))
            actor_id = entry.get("actor_id")
            if isinstance(actor_id, str):
                actor_id = uuid.UUID(actor_id)
                entry["actor_id"] = actor_id
            if actor_id is not None:
                self._store.actors[str(actor_id)] = entry
        elif table == "data_domains":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("created_at", datetime.now(timezone.utc))
            domain_id = entry.get("id")
            if isinstance(domain_id, str):
                domain_id = uuid.UUID(domain_id)
                entry["id"] = domain_id
            entry["key"] = (entry.get("key") or "").strip().lower()
            if any(existing.get("key") == entry["key"] for existing in self._store.data_domains.values()):
                raise sa_exc.IntegrityError("duplicate key", params=None, orig=None)
            self._store.data_domains[str(domain_id)] = entry
        elif table == "data_domain_access":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("created_at", datetime.now(timezone.utc))
            for key in ("id", "actor_id", "data_domain_id"):
                value = entry.get(key)
                if isinstance(value, str):
                    entry[key] = uuid.UUID(value)
            existing = [
                row
                for row in self._store.data_domain_access
                if not (
                    row.get("actor_id") == entry["actor_id"]
                    and row.get("data_domain_id") == entry["data_domain_id"]
                )
            ]
            existing.append(entry)
            self._store.data_domain_access = existing
        elif table == "tool_permissions":
            entry = values.copy()
            entry.setdefault("id", len(self._store.tool_permissions) + 1)
            entry.setdefault("created_at", datetime.now(timezone.utc))
            actor_id = entry.get("actor_id")
            if isinstance(actor_id, str):
                entry["actor_id"] = uuid.UUID(actor_id)
            self._store.tool_permissions.append(entry)
        elif table == "users":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("created_at", datetime.now(timezone.utc))
            actor_id = entry.get("actor_id")
            if isinstance(actor_id, str):
                actor_id = uuid.UUID(actor_id)
                entry["actor_id"] = actor_id
            username = entry.get("username")
            if any(existing.get("username") == username for existing in self._store.users.values()):
                raise sa_exc.IntegrityError("duplicate user", params=None, orig=_IntegrityStub("23505"))
            if actor_id is None or str(actor_id) not in self._store.actors:
                raise sa_exc.IntegrityError("fk_users_actor_id", params=None, orig=_IntegrityStub("23503"))
            user_id = entry["id"]
            if isinstance(user_id, str):
                user_id = uuid.UUID(user_id)
                entry["id"] = user_id
            self._store.users[str(user_id)] = entry
        elif table == "chat_files":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("created_at", datetime.now(timezone.utc))
            owner_actor_id = entry.get("owner_actor_id")
            if isinstance(owner_actor_id, str):
                entry["owner_actor_id"] = uuid.UUID(owner_actor_id)
            domain_id = entry.get("data_domain_id")
            if isinstance(domain_id, str):
                entry["data_domain_id"] = uuid.UUID(domain_id)
            entry.setdefault("vet_status", "uploaded")
            entry.setdefault("vet_reason", None)
            entry.setdefault("vet_policy_key", None)
            entry.setdefault("vet_policy_version", None)
            entry.setdefault("vet_policy_version_id", None)
            entry.setdefault("vet_policy_source", None)
            entry.setdefault("vet_trace_id", None)
            file_id = entry["id"]
            self._store.chat_files[str(file_id)] = entry
        elif table == "chat_messages":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("created_at", datetime.now(timezone.utc))
            owner_actor_id = entry.get("owner_actor_id")
            if isinstance(owner_actor_id, str):
                entry["owner_actor_id"] = uuid.UUID(owner_actor_id)
            trace_id = entry.get("trace_id")
            if isinstance(trace_id, str):
                entry["trace_id"] = uuid.UUID(trace_id)
            attachments = entry.get("attachments")
            if attachments is None:
                entry["attachments"] = []
            metadata = entry.get("metadata")
            if metadata is None:
                entry["metadata"] = {}
            session_id = entry.get("chat_session_id")
            if isinstance(session_id, str):
                entry["chat_session_id"] = uuid.UUID(session_id)
            self._store.chat_messages.append(entry)
        elif table == "chat_sessions":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("created_at", datetime.now(timezone.utc))
            entry.setdefault("updated_at", entry["created_at"])
            session_id = entry.get("id")
            if isinstance(session_id, str):
                entry["id"] = uuid.UUID(session_id)
                session_id = entry["id"]
            user_id = entry.get("user_id")
            if isinstance(user_id, str):
                entry["user_id"] = uuid.UUID(user_id)
            self._store.chat_sessions[str(session_id)] = entry
        elif table == "chat_personas":
            entry = values.copy()
            entry.setdefault("created_at", datetime.now(timezone.utc))
            key = (entry.get("key") or "").strip()
            if not key:
                raise sa_exc.IntegrityError("persona_key_required", params=None, orig=_IntegrityStub("23505"))
            if key in self._store.chat_personas:
                raise sa_exc.IntegrityError("persona_exists", params=None, orig=_IntegrityStub("23505"))
            self._store.chat_personas[key] = entry
        elif table == "persona_access":
            entry = values.copy()
            entry.setdefault("id", uuid.uuid4())
            entry.setdefault("effect", "allow")
            entry.setdefault("created_at", datetime.now(timezone.utc))
            actor_id = entry.get("actor_id")
            if isinstance(actor_id, str):
                entry["actor_id"] = uuid.UUID(actor_id)
            persona_key = (entry.get("persona_key") or "").strip()
            entry["persona_key"] = persona_key
            duplicate = any(
                existing.get("actor_id") == entry.get("actor_id") and existing.get("persona_key") == persona_key
                for existing in self._store.persona_access
            )
            if duplicate:
                raise sa_exc.IntegrityError("persona_access_exists", params=None, orig=_IntegrityStub("23505"))
            self._store.persona_access.append(entry)
        elif table == "job_tool_router":
            entry = values.copy()
            entry.setdefault("created_at", datetime.now(timezone.utc))
            entry.setdefault("updated_at", datetime.now(timezone.utc))
            entry.setdefault("route_kind", "tool")
            if entry["route_kind"] == "tool":
                entry["pipeline_name"] = None
            else:
                entry["tool_name"] = None
            job_type = entry.get("job_type")
            if job_type:
                self._store.job_tool_router[job_type] = entry
        elif table == "tools":
            entry = values.copy()
            entry.setdefault("created_at", datetime.now(timezone.utc))
            entry.setdefault("updated_at", datetime.now(timezone.utc))
            name = entry.get("name")
            if name:
                self._store.tools[name] = entry
        elif table == "pipelines":
            entry = values.copy()
            entry.setdefault("created_at", datetime.now(timezone.utc))
            pipeline_id = entry.get("id") or uuid.uuid4()
            entry["id"] = pipeline_id
            self._store.pipelines[pipeline_id] = entry
        elif table == "pipeline_steps":
            entry = values.copy()
            entry.setdefault("created_at", datetime.now(timezone.utc))
            entry.setdefault("id", uuid.uuid4())
            self._store.pipeline_steps.append(entry)
        return FakeResult([])

    def _handle_update(self, statement: dml.Update) -> FakeResult:
        table = statement.table.name
        if table == "documents":
            records = list(self._store.documents.values())
        elif table == "jobs":
            records = self._store.jobs
        elif table == "actors":
            records = list(self._store.actors.values())
        elif table == "data_domains":
            records = list(self._store.data_domains.values())
        elif table == "data_domain_access":
            records = self._store.data_domain_access
        elif table == "tool_permissions":
            records = self._store.tool_permissions
        elif table == "users":
            records = list(self._store.users.values())
        elif table == "chat_files":
            records = list(self._store.chat_files.values())
        elif table == "chat_messages":
            records = self._store.chat_messages
        elif table == "job_tool_router":
            records = list(self._store.job_tool_router.values())
        elif table == "policy_versions":
            records = self._store.policy_versions
        elif table == "policies":
            records = list(self._store.policies.values())
        elif table == "chat_sessions":
            records = list(self._store.chat_sessions.values())
        elif table == "chat_personas":
            records = list(self._store.chat_personas.values())
        elif table == "persona_access":
            records = self._store.persona_access
        else:
            return FakeResult([])
        target = _where_value(statement.whereclause)
        if not target:
            return FakeResult([])
        column, value = target
        record = None
        for candidate in records:
            if candidate.get(column) == value:
                record = candidate
                break
        if not record:
            return FakeResult([], rowcount=0)
        for key, bind in statement._values.items():
            column_name = getattr(key, "key", getattr(key, "name", key))
            record[column_name] = bind.value if hasattr(bind, "value") else bind
        if table == "jobs":
            _hydrate_job_entry(record)
        return FakeResult([], rowcount=1)

    def _handle_delete(self, statement: dml.Delete) -> FakeResult:
        table = statement.table.name
        target = _where_value(statement.whereclause)
        removed = 0
        if target is None:
            if table == "jobs":
                removed = len(self._store.jobs)
                self._store.jobs = []
                return FakeResult([], rowcount=removed)
            return FakeResult([], rowcount=0)
        column, value = target
        removed = 0
        if table == "actors":
            keys_to_remove = [key for key, row in self._store.actors.items() if row.get(column) == value]
            for key in keys_to_remove:
                self._store.actors.pop(key, None)
                removed += 1
        elif table == "tool_permissions":
            remaining: list[dict[str, Any]] = []
            for entry in self._store.tool_permissions:
                if entry.get(column) == value:
                    removed += 1
                    continue
                remaining.append(entry)
            self._store.tool_permissions = remaining
        elif table == "data_domains":
            keys_to_remove = [key for key, row in self._store.data_domains.items() if row.get(column) == value]
            for key in keys_to_remove:
                domain_row = self._store.data_domains.pop(key, None)
                if not domain_row:
                    continue
                removed += 1
                domain_id = domain_row.get("id")
                if not domain_id:
                    continue
                self._store.data_domain_access = [
                    entry for entry in self._store.data_domain_access if entry.get("data_domain_id") != domain_id
                ]
        elif table == "data_domain_access":
            remaining = []
            for entry in self._store.data_domain_access:
                if entry.get(column) == value:
                    removed += 1
                    continue
                remaining.append(entry)
            self._store.data_domain_access = remaining
        elif table == "job_tool_router":
            job_type = value if column == "job_type" else None
            if job_type and job_type in self._store.job_tool_router:
                self._store.job_tool_router.pop(job_type, None)
                removed = 1
        elif table == "users":
            keys_to_remove = [key for key, row in self._store.users.items() if row.get(column) == value]
            for key in keys_to_remove:
                self._store.users.pop(key, None)
                removed += 1
        elif table == "chat_files":
            keys_to_remove = [key for key, row in self._store.chat_files.items() if row.get(column) == value]
            for key in keys_to_remove:
                self._store.chat_files.pop(key, None)
                removed += 1
        elif table == "chat_sessions":
            keys_to_remove = [key for key, row in self._store.chat_sessions.items() if row.get(column) == value]
            for key in keys_to_remove:
                self._store.chat_sessions.pop(key, None)
                removed += 1
        elif table == "chat_personas":
            keys_to_remove = [key for key, row in self._store.chat_personas.items() if row.get(column) == value]
            for key in keys_to_remove:
                self._store.chat_personas.pop(key, None)
                removed += 1
        elif table == "persona_access":
            remaining = []
            for entry in self._store.persona_access:
                if entry.get(column) == value:
                    removed += 1
                    continue
                remaining.append(entry)
            self._store.persona_access = remaining
        elif table == "jobs":
            remaining_jobs: list[dict[str, Any]] = []
            for entry in self._store.jobs:
                if entry.get(column) == value:
                    removed += 1
                    continue
                remaining_jobs.append(entry)
            self._store.jobs = remaining_jobs
        else:
            return FakeResult([], rowcount=0)
        return FakeResult([], rowcount=removed)

    def _handle_select(self, statement: selectable.Select) -> FakeResult:
        froms = statement.get_final_froms()
        table = None
        if froms:
            first_from = froms[0]
            table = getattr(first_from, "name", None)
            if table is None and hasattr(first_from, "left"):
                table = getattr(first_from.left, "name", None)
        columns = [col.key for col in statement.selected_columns]
        data: list[dict[str, Any]] = []
        def _table_name(column: Any) -> str | None:
            source = getattr(column, "table", None)
            if source is None and hasattr(column, "element"):
                source = getattr(column.element, "table", None)
            return getattr(source, "name", None)

        target_tables = {_table_name(column) for column in statement.selected_columns}
        if "policies" in target_tables and "policy_versions" in target_tables:
            rows = []
            for policy in self._store.policies.values():
                for version in self._store.policy_versions:
                    if version.get("policy_id") == policy.get("id"):
                        combined = dict(policy)
                        combined.update(version)
                        combined.setdefault("version_id", version.get("id"))
                        combined.setdefault("policy_key", policy.get("key"))
                        rows.append(combined)
            table = "policies_policy_versions"
        elif table == "documents":
            rows = list(self._store.documents.values())
        elif table == "document_blobs":
            rows = [
                {"doc_id": doc_id, "content": content}
                for doc_id, content in self._store.document_blobs.items()
            ]
        elif table == "audit_log":
            rows = list(self._store.audit_log)
        elif table == "policy_versions":
            rows = list(self._store.policy_versions)
        elif table == "policies":
            request_version_details = any(
                column in columns for column in ("version", "is_active", "version_id")
            )
            if request_version_details:
                rows = []
                for policy_row in self._store.policies.values():
                    versions = [
                        entry for entry in self._store.policy_versions if entry.get("policy_id") == policy_row.get("id")
                    ]
                    if not versions:
                        combined = dict(policy_row)
                        combined["policy_id"] = policy_row.get("id")
                        rows.append(combined)
                        continue
                    for entry in versions:
                        combined = dict(policy_row)
                        combined["policy_id"] = policy_row.get("id")
                        combined["version"] = entry.get("version")
                        combined["is_active"] = entry.get("is_active")
                        combined["version_id"] = entry.get("id")
                        rows.append(combined)
            else:
                rows = list(self._store.policies.values())
            if "active_version" in columns or "active_version_id" in columns:
                enriched: list[dict[str, Any]] = []
                for row in rows:
                    enriched_row = dict(row)
                    active_entry = next(
                        (
                            entry
                            for entry in self._store.policy_versions
                            if entry.get("policy_id") == row.get("id") and entry.get("is_active")
                        ),
                        None,
                    )
                    enriched_row["active_version"] = (active_entry or {}).get("version")
                    enriched_row["active_version_id"] = (active_entry or {}).get("id")
                    enriched.append(enriched_row)
                rows = enriched
        elif table == "jobs":
            rows = list(self._store.jobs)
        elif table == "actors":
            rows = list(self._store.actors.values())
        elif table == "data_domains":
            rows = list(self._store.data_domains.values())
        elif table == "data_domain_access":
            rows = list(self._store.data_domain_access)
        elif table == "tool_permissions":
            rows = list(self._store.tool_permissions)
        elif table == "chat_messages":
            rows = list(self._store.chat_messages)
        elif table == "users":
            rows = list(self._store.users.values())
        elif table == "chat_personas":
            rows = list(self._store.chat_personas.values())
        elif table == "chat_files":
            rows = list(self._store.chat_files.values())
        elif table == "persona_access":
            rows = list(self._store.persona_access)
        elif table == "job_tool_router":
            rows = list(self._store.job_tool_router.values())
        elif table == "tools":
            rows = list(self._store.tools.values())
        elif table == "chat_sessions":
            rows = list(self._store.chat_sessions.values())
        elif table == "pipelines":
            rows = list(self._store.pipelines.values())
            if "step_count" in columns:
                counts: dict[Any, int] = {}
                for step_row in self._store.pipeline_steps:
                    key = step_row.get("pipeline_id")
                    counts[key] = counts.get(key, 0) + 1
                enriched: list[dict[str, Any]] = []
                for row in rows:
                    enriched_row = dict(row)
                    enriched_row["step_count"] = counts.get(row.get("id"), 0)
                    enriched.append(enriched_row)
                rows = enriched
        elif table == "pipeline_steps":
            rows = list(self._store.pipeline_steps)
        else:
            rows = []
        criteria = getattr(statement, "_where_criteria", [])
        for clause in criteria:
            rows = [row for row in rows if _matches_clause(clause, row)]
        target = _where_value(statement.whereclause)
        if target:
            key, value = target
            rows = [row for row in rows if row.get(key) == value]
        order_by = list(getattr(statement, "_order_by_clauses", []))
        if order_by:
            rows = _order_rows(rows, order_by)
        offset_value = _resolve_clause_value(getattr(statement, "_offset_clause", None))
        limit_value = _resolve_clause_value(getattr(statement, "_limit_clause", None))
        if offset_value:
            rows = rows[offset_value:]
        if limit_value is not None:
            rows = rows[:limit_value]
        if table == "audit_log":
            rows.sort(key=lambda row: row.get("created_at"))
        for row in rows:
            data.append({col: row.get(col) for col in columns})
        return FakeResult(data, rowcount=len(data))

    def commit(self) -> None:  # pragma: no cover - no-op for fake
        return

    def rollback(self) -> None:  # pragma: no cover - no-op for fake
        return

    def close(self) -> None:  # pragma: no cover - no-op for fake
        return


@pytest.fixture
def in_memory_db(monkeypatch: pytest.MonkeyPatch) -> InMemoryDB:
    store = InMemoryDB()
    _seed_data_domains(store)
    _seed_chat_personas(store)
    monkeypatch.setattr(gateway_api, "SessionLocal", store.session_factory)
    gateway_api.persona_store.set_session_factory(store.session_factory)
    gateway_api.persona_store.invalidate()
    monkeypatch.setattr(leshiy_api, "SessionLocal", store.session_factory)
    monkeypatch.setattr(svarok_api, "SessionLocal", store.session_factory)
    monkeypatch.setattr(toolgate_main, "SessionLocal", store.session_factory)
    registry_stub = ToolRegistryStub()
    monkeypatch.setattr(toolgate_main, "registry", registry_stub)
    monkeypatch.setattr(toolgate_main, "pipeline_store", toolgate_main.PipelineStore(store.session_factory))
    monkeypatch.setattr(toolgate_main, "audit_logger", toolgate_main.AuditLogger(toolgate_main.SessionLocal))
    monkeypatch.setattr(toolgate_main, "limiter", toolgate_main.TokenBucketLimiter())
    monkeypatch.setattr(toolgate_main, "concurrency_guard", toolgate_main.ConcurrencyGuard())
    monkeypatch.setattr(toolgate_main, "stats_store", toolgate_main.ToolStatsStore())
    monkeypatch.setattr(toolgate_main, "schema_validator", toolgate_main.SchemaValidator())
    job_router_stub = JobRouterStub(store)
    monkeypatch.setattr(toolgate_main, "job_router", job_router_stub)
    setattr(store, "tool_registry", registry_stub)
    setattr(store, "job_router", job_router_stub)
    for tool in registry_stub.records.values():
        timestamp = datetime.now(timezone.utc)
        store.tools[tool.name] = {
            "name": tool.name,
            "description": tool.description,
            "endpoint_url": tool.endpoint_url,
            "http_method": tool.http_method,
            "enabled": True,
            "created_at": timestamp,
            "updated_at": timestamp,
        }
    store.actors[str(DEMO_ACTOR_ID)] = {
        "actor_id": DEMO_ACTOR_ID,
        "actor_type": "service",
        "display_name": "Demo Admin",
        "created_at": datetime.now(timezone.utc),
    }
    _grant_domain_access_entry(store, actor_id=DEMO_ACTOR_ID, domain_key="generic")
    permission_names = ["leshiy_vet", "test_echo", *ALL_CHAT_TOOL_NAMES]
    for idx, tool_name in enumerate(permission_names, start=1):
        store.tool_permissions.append(
            {
                "id": idx,
                "actor_id": DEMO_ACTOR_ID,
                "tool_name": tool_name,
                "effect": "allow",
                "created_at": datetime.now(timezone.utc),
            }
        )
    now = datetime.now(timezone.utc)
    store.job_tool_router["leshiy_vet"] = {
        "job_type": "leshiy_vet",
        "tool_name": "leshiy_vet",
        "route_kind": "tool",
        "pipeline_name": None,
        "enabled": True,
        "created_at": now,
        "updated_at": now,
    }
    store.job_tool_router["echo_test"] = {
        "job_type": "echo_test",
        "tool_name": "test_echo",
        "route_kind": "tool",
        "pipeline_name": None,
        "enabled": True,
        "created_at": now,
        "updated_at": now,
    }
    _seed_chat_file_pipelines(store)
    _seed_chat_guarded_pipeline(store)
    _seed_policy_defaults(store)
    assert store.policies, "policy store seeding failed"
    ensure_docx_policy(store, reason="in_memory_db")
    return store


def _data_domain_id(session: Any, key: str) -> uuid.UUID:
    row = (
        session.execute(
            sa.select(gateway_models.data_domains.c.id).where(gateway_models.data_domains.c.key == key)
        )
        .scalars()
        .first()
    )
    if not row:
        raise AssertionError(f"data domain {key} not found")
    return row if isinstance(row, uuid.UUID) else uuid.UUID(str(row))


@pytest.fixture
def user_factory(in_memory_db: InMemoryDB):  # noqa: ARG001
    def _create_user(
        *,
        username: str = "demo_user",
        password: str = "secret",
        actor_id: uuid.UUID | None = None,
        actor_type: str = "human",
    ) -> dict[str, str]:
        session = gateway_api.SessionLocal()
        actor_uuid = actor_id or uuid.uuid4()
        user_id = uuid.uuid4()
        try:
            session.execute(
                sa.insert(gateway_models.actors).values(
                    actor_id=actor_uuid,
                    actor_type=actor_type,
                    display_name=username,
                )
            )
            session.execute(
                sa.insert(gateway_models.users).values(
                    id=user_id,
                    username=username,
                    password_hash=gateway_api.hash_password(password),
                    actor_id=actor_uuid,
                )
            )
            domain_id = _data_domain_id(session, "generic")
            existing_access = (
                session.execute(
                    sa.select(gateway_models.data_domain_access.c.id).where(
                        gateway_models.data_domain_access.c.actor_id == actor_uuid,
                        gateway_models.data_domain_access.c.data_domain_id == domain_id,
                    )
                )
                .scalars()
                .first()
            )
            if not existing_access:
                session.execute(
                    sa.insert(gateway_models.data_domain_access).values(
                        id=uuid.uuid4(),
                        actor_id=actor_uuid,
                        data_domain_id=domain_id,
                        effect="allow",
                    )
                )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        return {
            "user_id": str(user_id),
            "actor_id": str(actor_uuid),
            "username": username,
            "password": password,
        }

    return _create_user


@pytest.fixture
def chat_file_factory(in_memory_db: InMemoryDB):  # noqa: ARG001
    def _create_chat_file(
        *,
        owner_actor_id: uuid.UUID,
        original_name: str = "sample.txt",
        stored_path: str | None = None,
        mime_type: str = "text/plain",
        size_bytes: int = 5,
        vet_status: str = "uploaded",
        vet_reason: str | None = None,
        data_domain_key: str = "generic",
    ) -> uuid.UUID:
        session = gateway_api.SessionLocal()
        file_id = uuid.uuid4()
        try:
            domain_id = _data_domain_id(session, data_domain_key)
            session.execute(
                sa.insert(gateway_models.chat_files).values(
                    id=file_id,
                    owner_actor_id=owner_actor_id,
                    data_domain_id=domain_id,
                    original_name=original_name,
                    stored_path=stored_path or f"/tmp/{file_id}",
                    mime_type=mime_type,
                    size_bytes=size_bytes,
                    vet_status=vet_status,
                    vet_reason=vet_reason,
                )
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
        return file_id

    return _create_chat_file


@pytest.fixture
def grant_domain_access(in_memory_db: InMemoryDB):  # noqa: ARG001
    def _grant(
        *,
        actor_id: uuid.UUID | str,
        domain_key: str,
    ) -> None:
        actor_uuid = actor_id if isinstance(actor_id, uuid.UUID) else uuid.UUID(str(actor_id))
        session = gateway_api.SessionLocal()
        try:
            domain_id = _data_domain_id(session, domain_key)
            existing = (
                session.execute(
                    sa.select(gateway_models.data_domain_access.c.id).where(
                        gateway_models.data_domain_access.c.actor_id == actor_uuid,
                        gateway_models.data_domain_access.c.data_domain_id == domain_id,
                    )
                )
                .scalars()
                .first()
            )
            if existing:
                return
            session.execute(
                sa.insert(gateway_models.data_domain_access).values(
                    id=uuid.uuid4(),
                    actor_id=actor_uuid,
                    data_domain_id=domain_id,
                    effect="allow",
                )
            )
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    return _grant


@pytest.fixture
def persona_access_factory(in_memory_db: InMemoryDB):  # noqa: ARG001
    def _grant(
        *,
        actor_id: uuid.UUID | str,
        persona_key: str,
        effect: str = "allow",
    ) -> uuid.UUID:
        actor_uuid = actor_id if isinstance(actor_id, uuid.UUID) else uuid.UUID(str(actor_id))
        normalized_key = gateway_api._sanitize_persona_key(persona_key)
        session = gateway_api.SessionLocal()
        try:
            existing = (
                session.execute(
                    sa.select(gateway_models.persona_access.c.id).where(
                        gateway_models.persona_access.c.actor_id == actor_uuid,
                        gateway_models.persona_access.c.persona_key == normalized_key,
                    )
                )
                .scalars()
                .first()
            )
            if existing:
                return existing if isinstance(existing, uuid.UUID) else uuid.UUID(str(existing))
            access_id = uuid.uuid4()
            session.execute(
                sa.insert(gateway_models.persona_access).values(
                    id=access_id,
                    actor_id=actor_uuid,
                    persona_key=normalized_key,
                    effect=effect,
                )
            )
            session.commit()
            return access_id
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    return _grant


@pytest.fixture
def leshiy_sync_client(in_memory_db: InMemoryDB) -> Iterator[TestClient]:  # noqa: ARG001
    client = TestClient(leshiy_api.app)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def test_echo_sync_client(in_memory_db: InMemoryDB) -> Iterator[TestClient]:  # noqa: ARG001
    client = TestClient(test_echo_main.app)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def gateway_sync_client(in_memory_db: InMemoryDB) -> Iterator[TestClient]:  # noqa: ARG001
    client = TestClient(gateway_api.app)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
def toolgate_sync_client(
    monkeypatch: pytest.MonkeyPatch,
    in_memory_db: InMemoryDB,  # noqa: ARG001
    leshiy_sync_client: TestClient,
    test_echo_sync_client: TestClient,
    gateway_sync_client: TestClient,
) -> Iterator[TestClient]:
    async def _call_tool_stub(
        tool: toolgate_main.ToolRecord,
        payload: dict[str, Any],
        *,
        trace_id: str,
        tenant_id: str,
    ) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:
        target = toolgate_main._resolve_endpoint(tool.endpoint_url, payload)
        path = urlparse(target).path or "/"
        if tool.name == "leshiy_vet":
            client = leshiy_sync_client
        elif tool.name == "test_echo":
            client = test_echo_sync_client
        elif tool.name in ALL_CHAT_TOOL_NAMES:
            client = gateway_sync_client
        else:
            return False, 400, None, f"unknown_tool:{tool.name}", 1
        resp = client.post(path, json=payload, headers={"X-Service-Token": toolgate_main.TOOL_INTERNAL_TOKEN})
        if resp.status_code >= 400:
            return False, resp.status_code, None, resp.text, 1
        return True, resp.status_code, resp.json(), None, 1

    monkeypatch.setattr(toolgate_main, "_call_tool", _call_tool_stub)

    client = TestClient(toolgate_main.app)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture
async def gateway_client(
    in_memory_db: InMemoryDB,  # noqa: ARG001
) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=gateway_api.app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture
def worker_runner(
    monkeypatch: pytest.MonkeyPatch,
    in_memory_db: InMemoryDB,  # noqa: ARG001
    leshiy_sync_client: TestClient,
    test_echo_sync_client: TestClient,
    gateway_sync_client: TestClient,
    toolgate_sync_client: TestClient,
) -> Callable[[int], Awaitable[None]]:
    worker = worker_main.JobWorker(gateway_api.SessionLocal, heartbeat_seconds=0)

    async def _call_toolgate_via_app(
        self: worker_main.JobWorker,
        *,
        job_type: str,
        tenant_id: str,
        trace_id: str,
        payload: dict[str, Any],
        actor_id: str,
    ) -> dict[str, Any]:
        body = {
            "job_type": job_type,
            "trace_id": trace_id,
            "tenant_id": tenant_id,
            "payload": payload,
            "actor_id": actor_id,
        }
        response = toolgate_sync_client.post(
            "/v1/jobs/execute",
            json=body,
            headers={"X-Service-Token": toolgate_main.TOOLGATE_TOKEN},
        )
        if response.status_code == 404:
            payload_json = response.json()
            if payload_json.get("error") == "job_type_not_routable":
                raise worker_main.PoisonJobError("job_type_not_routable")
        if response.status_code >= 400:
            request = httpx.Request("POST", "/v1/jobs/execute")
            raise httpx.HTTPStatusError(
                "toolgate stub error",
                request=request,
                response=httpx.Response(status_code=response.status_code, request=request, content=response.content),
            )
        result = response.json()
        if not result.get("ok"):
            error = result.get("error") or "toolgate_error"
            raise RuntimeError(error)
        return result

    async def _call_tool_stub(
        tool: toolgate_main.ToolRecord,
        payload: dict[str, Any],
        *,
        trace_id: str,
        tenant_id: str,
    ) -> tuple[bool, int, dict[str, Any] | None, str | None, int]:
        target = toolgate_main._resolve_endpoint(tool.endpoint_url, payload)
        path = urlparse(target).path or "/"
        if tool.name == "leshiy_vet":
            client = leshiy_sync_client
        elif tool.name == "test_echo":
            client = test_echo_sync_client
        elif tool.name in ALL_CHAT_TOOL_NAMES:
            client = gateway_sync_client
        else:
            return False, 400, None, f"unknown_tool:{tool.name}", 1
        resp = client.post(path, json=payload, headers={"X-Service-Token": toolgate_main.TOOL_INTERNAL_TOKEN})
        if resp.status_code >= 400:
            return False, resp.status_code, None, resp.text, 1
        return True, resp.status_code, resp.json(), None, 1

    worker._call_toolgate = _call_toolgate_via_app.__get__(worker, worker_main.JobWorker)
    monkeypatch.setattr(toolgate_main, "_call_tool", _call_tool_stub)

    async def _run(max_cycles: int = 5) -> None:
        for _ in range(max_cycles):
            processed = await worker.process_once()
            if not processed:
                break

    _run.worker = worker  # type: ignore[attr-defined]
    return _run


@pytest.fixture
async def leshiy_client(in_memory_db: InMemoryDB) -> AsyncIterator[AsyncClient]:  # noqa: ARG001
    transport = ASGITransport(app=leshiy_api.app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture
async def svarok_client(in_memory_db: InMemoryDB) -> AsyncIterator[AsyncClient]:  # noqa: ARG001
    transport = ASGITransport(app=svarok_api.app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
@pytest.fixture(autouse=True)
def _reset_policy_cache() -> Iterator[None]:
    from services.leshiy import policies as policy_loader

    policy_loader.policy_store.clear()
    policy_loader.invalidate_policy_cache()
    try:
        yield
    finally:
        policy_loader.policy_store.clear()
        policy_loader.invalidate_policy_cache()
