"""seed chat guarded pipeline"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20251120_0001"
down_revision = "20251119_0002"
branch_labels = None
depends_on = None


DEMO_ACTOR_ID = uuid.UUID("64656d6f-2d61-646d-696e-000000000000")

CHAT_TEXT_TOOLS = [
    {
        "name": "chat_input_guard",
        "description": "Validates and normalizes chat prompts",
        "endpoint_url": "http://gateway:8080/internal/tools/chat-guard/input",
        "http_method": "POST",
        "request_schema": {
            "type": "object",
            "required": ["actor_id", "chat_session_id", "message_text"],
            "properties": {
                "actor_id": {"type": "string"},
                "chat_session_id": {"type": "string"},
                "message_text": {"type": "string"},
                "chat_context": {"type": "array", "items": {"type": "string"}},
                "user_metadata": {"type": "object"},
            },
            "additionalProperties": True,
        },
        "timeout_ms": 4000,
        "max_retries": 1,
        "retry_backoff_ms": 250,
    },
    {
        "name": "chat_llm",
        "description": "LLM-backed response generator for chat",
        "endpoint_url": "http://gateway:8080/internal/tools/chat-guard/llm",
        "http_method": "POST",
        "request_schema": {
            "type": "object",
            "required": ["actor_id", "chat_session_id", "message_text"],
            "properties": {
                "actor_id": {"type": "string"},
                "chat_session_id": {"type": "string"},
                "message_text": {"type": "string"},
                "chat_context": {"type": "array", "items": {"type": "string"}},
                "user_metadata": {"type": "object"},
            },
            "additionalProperties": True,
        },
        "timeout_ms": 15000,
        "max_retries": 1,
        "retry_backoff_ms": 500,
    },
    {
        "name": "chat_output_guard",
        "description": "Guards LLM responses before returning to the user",
        "endpoint_url": "http://gateway:8080/internal/tools/chat-guard/output",
        "http_method": "POST",
        "request_schema": {
            "type": "object",
            "required": ["actor_id", "chat_session_id", "response_text"],
            "properties": {
                "actor_id": {"type": "string"},
                "chat_session_id": {"type": "string"},
                "response_text": {"type": "string"},
                "user_metadata": {"type": "object"},
            },
            "additionalProperties": True,
        },
        "timeout_ms": 4000,
        "max_retries": 1,
        "retry_backoff_ms": 250,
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
            for tool in CHAT_TEXT_TOOLS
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
            for tool in CHAT_TEXT_TOOLS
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
    pipeline_id = uuid.uuid4()
    op.bulk_insert(
        pipelines_table,
        [
            {
                "id": pipeline_id,
                "name": "chat_guarded_v1",
                "description": "Guarded chat pipeline: input guard → LLM → output guard",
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
        ],
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM pipeline_steps WHERE pipeline_id IN (SELECT id FROM pipelines WHERE name = 'chat_guarded_v1')"
        )
    )
    op.execute(sa.text("DELETE FROM pipelines WHERE name = 'chat_guarded_v1'"))
    for tool in CHAT_TEXT_TOOLS:
        op.execute(
            sa.text(
                "DELETE FROM tool_permissions WHERE actor_id = :actor_id AND tool_name = :tool_name",
            ),
            {"actor_id": str(DEMO_ACTOR_ID), "tool_name": tool["name"]},
        )
        op.execute(sa.text("DELETE FROM tools WHERE name = :tool_name"), {"tool_name": tool["name"]})
