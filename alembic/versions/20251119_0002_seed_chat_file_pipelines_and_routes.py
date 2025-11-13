"""seed chat file pipelines and job routes"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20251119_0002"
down_revision = "20251119_0001"
branch_labels = None
depends_on = None


DEMO_ACTOR_ID = uuid.UUID("64656d6f-2d61-646d-696e-000000000000")

CHAT_FILE_TOOLS = [
    {
        "name": "chat_file_loader",
        "description": "Loads chat file metadata and bytes",
        "endpoint_url": "http://gateway:8080/internal/tools/chat-file/load",
        "http_method": "POST",
        "request_schema": {
            "type": "object",
            "required": ["file_id"],
            "properties": {
                "file_id": {"type": "string", "format": "uuid"},
                "include_content": {"type": "boolean"},
            },
            "additionalProperties": True,
        },
        "timeout_ms": 5000,
        "max_retries": 1,
        "retry_backoff_ms": 250,
    },
    {
        "name": "chat_file_vet_guard",
        "description": "Applies guardrails to chat files and updates vet status",
        "endpoint_url": "http://gateway:8080/internal/tools/chat-file/vet",
        "http_method": "POST",
        "request_schema": {
            "type": "object",
            "required": ["file_id", "content_b64", "original_name", "mime_type"],
            "properties": {
                "file_id": {"type": "string", "format": "uuid"},
                "content_b64": {"type": "string"},
                "original_name": {"type": "string"},
                "mime_type": {"type": "string"},
                "size_bytes": {"type": "integer"},
            },
            "additionalProperties": True,
        },
        "timeout_ms": 5000,
        "max_retries": 1,
        "retry_backoff_ms": 250,
    },
    {
        "name": "chat_files_guard",
        "description": "Ensures chat files are vetted before analysis",
        "endpoint_url": "http://gateway:8080/internal/tools/chat-files/guard",
        "http_method": "POST",
        "request_schema": {
            "type": "object",
            "required": ["file_ids"],
            "properties": {
                "file_ids": {"type": "array", "items": {"type": "string", "format": "uuid"}},
                "actor_id": {"type": "string"},
                "message_text": {"type": "string"},
            },
            "additionalProperties": True,
        },
        "timeout_ms": 5000,
        "max_retries": 1,
        "retry_backoff_ms": 250,
    },
    {
        "name": "chat_files_loader",
        "description": "Loads vetted chat files for downstream analysis",
        "endpoint_url": "http://gateway:8080/internal/tools/chat-files/load",
        "http_method": "POST",
        "request_schema": {
            "type": "object",
            "required": ["file_ids"],
            "properties": {
                "file_ids": {"type": "array", "items": {"type": "string", "format": "uuid"}},
                "message_text": {"type": "string"},
                "actor_id": {"type": "string"},
            },
            "additionalProperties": True,
        },
        "timeout_ms": 5000,
        "max_retries": 1,
        "retry_backoff_ms": 250,
    },
    {
        "name": "chat_file_analysis",
        "description": "Runs guarded analysis for chat attachments",
        "endpoint_url": "http://gateway:8080/internal/tools/chat-files/analyze",
        "http_method": "POST",
        "request_schema": {
            "type": "object",
            "required": ["files", "message_text"],
            "properties": {
                "files": {"type": "array", "items": {"type": "object"}},
                "message_text": {"type": "string"},
                "actor_id": {"type": "string"},
            },
            "additionalProperties": True,
        },
        "timeout_ms": 15000,
        "max_retries": 1,
        "retry_backoff_ms": 500,
    },
]


def upgrade() -> None:
    tools_table = sa.table(
        "tools",
        sa.column("name", sa.Text()),
        sa.column("description", sa.Text()),
        sa.column("endpoint_url", sa.Text()),
        sa.column("http_method", sa.Text()),
        sa.column("request_schema", postgresql.JSONB(astext_type=sa.Text())),
        sa.column("timeout_ms", sa.Integer()),
        sa.column("max_retries", sa.Integer()),
        sa.column("retry_backoff_ms", sa.Integer()),
        sa.column("max_concurrency", sa.Integer()),
        sa.column("qps_limit", sa.Integer()),
        sa.column("enabled", sa.Boolean()),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(
        tools_table,
        [
            {
                "name": tool["name"],
                "description": tool["description"],
                "endpoint_url": tool["endpoint_url"],
                "http_method": tool["http_method"],
                "request_schema": tool["request_schema"],
                "timeout_ms": tool["timeout_ms"],
                "max_retries": tool["max_retries"],
                "retry_backoff_ms": tool["retry_backoff_ms"],
                "max_concurrency": 0,
                "qps_limit": 0,
                "enabled": True,
            }
            for tool in CHAT_FILE_TOOLS
        ],
    )

    tool_permissions_table = sa.table(
        "tool_permissions",
        sa.column("actor_id", postgresql.UUID(as_uuid=True)),
        sa.column("tool_name", sa.Text()),
        sa.column("effect", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        tool_permissions_table,
        [
            {
                "actor_id": DEMO_ACTOR_ID,
                "tool_name": tool["name"],
                "effect": "allow",
                "created_at": now,
            }
            for tool in CHAT_FILE_TOOLS
        ],
    )

    pipelines_table = sa.table(
        "pipelines",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("name", sa.Text()),
        sa.column("description", sa.Text()),
        sa.column("enabled", sa.Boolean()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    vet_pipeline_id = uuid.uuid4()
    analysis_pipeline_id = uuid.uuid4()
    op.bulk_insert(
        pipelines_table,
        [
            {
                "id": vet_pipeline_id,
                "name": "file_vet_v1",
                "description": "Automatic vetting pipeline for chat uploads",
                "enabled": True,
                "created_at": now,
            },
            {
                "id": analysis_pipeline_id,
                "name": "file_analysis_guarded_v1",
                "description": "Guarded analysis for vetted chat files",
                "enabled": True,
                "created_at": now,
            },
        ],
    )

    pipeline_steps_table = sa.table(
        "pipeline_steps",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("pipeline_id", postgresql.UUID(as_uuid=True)),
        sa.column("step_order", sa.Integer()),
        sa.column("step_name", sa.Text()),
        sa.column("tool_name", sa.Text()),
        sa.column("input_mode", sa.Text()),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        pipeline_steps_table,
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
        ],
    )

    job_router_table = sa.table(
        "job_tool_router",
        sa.column("job_type", sa.Text()),
        sa.column("tool_name", sa.Text()),
        sa.column("route_kind", sa.Text()),
        sa.column("pipeline_name", sa.Text()),
        sa.column("enabled", sa.Boolean()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.bulk_insert(
        job_router_table,
        [
            {
                "job_type": "chat_file_vet",
                "tool_name": None,
                "route_kind": "pipeline",
                "pipeline_name": "file_vet_v1",
                "enabled": True,
                "created_at": now,
                "updated_at": now,
            },
            {
                "job_type": "chat_file_analysis",
                "tool_name": None,
                "route_kind": "pipeline",
                "pipeline_name": "file_analysis_guarded_v1",
                "enabled": True,
                "created_at": now,
                "updated_at": now,
            },
        ],
    )


def downgrade() -> None:
    for job_type in ("chat_file_vet", "chat_file_analysis"):
        op.execute(sa.text("DELETE FROM job_tool_router WHERE job_type = :job_type"), {"job_type": job_type})

    op.execute(
        sa.text(
            "DELETE FROM pipeline_steps WHERE pipeline_id IN (SELECT id FROM pipelines WHERE name IN ('file_vet_v1','file_analysis_guarded_v1'))"
        )
    )
    op.execute(
        sa.text("DELETE FROM pipelines WHERE name IN ('file_vet_v1','file_analysis_guarded_v1')")
    )

    for tool in CHAT_FILE_TOOLS:
        op.execute(
            sa.text(
                "DELETE FROM tool_permissions WHERE actor_id = :actor_id AND tool_name = :tool_name",
            ),
            {"actor_id": str(DEMO_ACTOR_ID), "tool_name": tool["name"]},
        )
        op.execute(
            sa.text(
                "DELETE FROM tools WHERE name = :tool_name",
            ),
            {"tool_name": tool["name"]},
        )
