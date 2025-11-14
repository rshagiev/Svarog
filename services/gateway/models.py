from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

metadata = sa.MetaData()

document_blobs = sa.Table(
    "document_blobs",
    metadata,
    sa.Column("doc_id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    sa.Column("content", sa.LargeBinary(), nullable=False),
)

documents = sa.Table(
    "documents",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
    sa.Column("tenant_id", sa.Text(), nullable=False),
    sa.Column("source", sa.Text(), nullable=False),
    sa.Column("mime", sa.Text(), nullable=False),
    sa.Column("status", sa.Text(), nullable=False),
    sa.Column("risk_score", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("reason_code", sa.Text(), nullable=True),
    sa.Column("explanation", sa.Text(), nullable=True),
    sa.Column(
        "highlights",
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

audit_log = sa.Table(
    "audit_log",
    metadata,
    sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
    sa.Column("tenant_id", sa.Text(), nullable=False),
    sa.Column("actor", sa.Text(), nullable=False),
    sa.Column("action", sa.Text(), nullable=False),
    sa.Column("obj_type", sa.Text(), nullable=False),
    sa.Column("obj_id", sa.Text(), nullable=False),
    sa.Column(
        "data",
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

policies = sa.Table(
    "policies",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column("key", sa.Text(), nullable=False, unique=True),
    sa.Column("description", sa.Text(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
)

policy_versions = sa.Table(
    "policy_versions",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "policy_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("policies.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("version", sa.Integer(), nullable=False),
    sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
    sa.Column("body", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.Column("created_by", sa.Text(), nullable=True),
    sa.UniqueConstraint("policy_id", "version", name="uq_policy_versions_policy_version"),
)

sa.Index("ix_policy_versions_policy_active", policy_versions.c.policy_id, policy_versions.c.is_active)

jobs = sa.Table(
    "jobs",
    metadata,
    sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
    sa.Column("doc_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("job_type", sa.Text(), nullable=False),
    sa.Column(
        "payload",
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column("tenant_id", sa.Text(), sa.Computed("(payload->>'tenant_id')", persisted=True)),
    sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=False),
    sa.Column("run_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("leased_until", sa.DateTime(timezone=True), nullable=True),
    sa.Column("worker_id", sa.Text(), nullable=True),
    sa.Column("fail_reason", sa.Text(), nullable=True),
    sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
    sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.UniqueConstraint("doc_id", "job_type", name="uq_jobs_doc_job_type"),
    sa.UniqueConstraint("trace_id", "job_type", name="uq_jobs_trace_type"),
)

tools = sa.Table(
    "tools",
    metadata,
    sa.Column("name", sa.Text(), primary_key=True, nullable=False),
    sa.Column("description", sa.Text(), nullable=True),
    sa.Column("endpoint_url", sa.Text(), nullable=False),
    sa.Column("http_method", sa.Text(), nullable=False, server_default="POST"),
    sa.Column("request_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column("timeout_ms", sa.Integer(), nullable=False, server_default="10000"),
    sa.Column("max_retries", sa.Integer(), nullable=False, server_default="2"),
    sa.Column("retry_backoff_ms", sa.Integer(), nullable=False, server_default="1000"),
    sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("qps_limit", sa.Integer(), nullable=False, server_default="0"),
    sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

job_tool_router = sa.Table(
    "job_tool_router",
    metadata,
    sa.Column("job_type", sa.Text(), primary_key=True, nullable=False),
    sa.Column("tool_name", sa.Text(), sa.ForeignKey("tools.name", ondelete="RESTRICT"), nullable=True),
    sa.Column("route_kind", sa.Text(), nullable=False, server_default=sa.text("'tool'")),
    sa.Column("pipeline_name", sa.Text(), nullable=True),
    sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.CheckConstraint("route_kind IN ('tool','pipeline')", name="ck_job_tool_router_route_kind"),
    sa.CheckConstraint(
        "("
        "route_kind = 'tool' AND tool_name IS NOT NULL AND pipeline_name IS NULL"
        ") OR ("
        "route_kind = 'pipeline' AND pipeline_name IS NOT NULL AND tool_name IS NULL"
        ")",
        name="ck_job_tool_router_target",
    ),
)

pipelines = sa.Table(
    "pipelines",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    sa.Column("name", sa.Text(), nullable=False),
    sa.Column("description", sa.Text(), nullable=True),
    sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.UniqueConstraint("name", name="uq_pipelines_name"),
)

pipeline_steps = sa.Table(
    "pipeline_steps",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    sa.Column(
        "pipeline_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("pipelines.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("step_order", sa.Integer(), nullable=False),
    sa.Column("step_name", sa.Text(), nullable=False),
    sa.Column("tool_name", sa.Text(), sa.ForeignKey("tools.name", ondelete="RESTRICT"), nullable=False),
    sa.Column("input_mode", sa.Text(), nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.UniqueConstraint("pipeline_id", "step_order", name="uq_pipeline_steps_pipeline_order"),
    sa.CheckConstraint(
        "input_mode IN ('initial_payload','previous_step_output')",
        name="ck_pipeline_steps_input_mode",
    ),
)

actors = sa.Table(
    "actors",
    metadata,
    sa.Column("actor_id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    sa.Column("actor_type", sa.Text(), nullable=False),
    sa.Column("display_name", sa.Text(), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

tool_permissions = sa.Table(
    "tool_permissions",
    metadata,
    sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
    sa.Column(
        "actor_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("actors.actor_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "tool_name",
        sa.Text(),
        sa.ForeignKey("tools.name", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("effect", sa.Text(), nullable=False),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.UniqueConstraint("actor_id", "tool_name", name="uq_tool_permissions_actor_tool"),
    sa.CheckConstraint("effect IN ('allow','deny')", name="ck_tool_permissions_effect"),
)

users = sa.Table(
    "users",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    sa.Column("username", sa.Text(), nullable=False),
    sa.Column("password_hash", sa.Text(), nullable=False),
    sa.Column(
        "actor_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("actors.actor_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.UniqueConstraint("username", name="uq_users_username"),
)

data_domains = sa.Table(
    "data_domains",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False, server_default=sa.text("gen_random_uuid()")),
    sa.Column("key", sa.Text(), nullable=False, unique=True),
    sa.Column("description", sa.Text(), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

data_domain_access = sa.Table(
    "data_domain_access",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False, server_default=sa.text("gen_random_uuid()")),
    sa.Column(
        "actor_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("actors.actor_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "data_domain_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("data_domains.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("effect", sa.Text(), nullable=False, server_default=sa.text("'allow'")),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.UniqueConstraint("actor_id", "data_domain_id", name="uq_data_domain_access_actor_domain"),
    sa.CheckConstraint("effect = 'allow'", name="ck_data_domain_access_effect"),
)

sa.Index(
    "ix_data_domain_access_domain",
    data_domain_access.c.data_domain_id,
)

chat_files = sa.Table(
    "chat_files",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    sa.Column(
        "owner_actor_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("actors.actor_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "data_domain_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("data_domains.id", ondelete="SET NULL"),
        nullable=True,
    ),
    sa.Column("original_name", sa.Text(), nullable=False),
    sa.Column("stored_path", sa.Text(), nullable=False),
    sa.Column("mime_type", sa.Text(), nullable=False),
    sa.Column("size_bytes", sa.BigInteger(), nullable=False),
    sa.Column("vet_status", sa.Text(), nullable=False, server_default=sa.text("'uploaded'")),
    sa.Column("vet_reason", sa.Text(), nullable=True),
    sa.Column("vet_policy_key", sa.Text(), nullable=True),
    sa.Column("vet_policy_version", sa.Integer(), nullable=True),
    sa.Column("vet_policy_version_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column("vet_policy_source", sa.Text(), nullable=True),
    sa.Column("vet_trace_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

sa.Index(
    "ix_chat_files_owner_actor_created_at",
    chat_files.c.owner_actor_id,
    chat_files.c.created_at,
)
sa.Index(
    "ix_chat_files_vet_status",
    chat_files.c.vet_status,
)

chat_personas = sa.Table(
    "chat_personas",
    metadata,
    sa.Column("key", sa.Text(), primary_key=True, nullable=False),
    sa.Column("label", sa.Text(), nullable=False),
    sa.Column("description", sa.Text(), nullable=True),
    sa.Column("system_prompt", sa.Text(), nullable=False),
    sa.Column("input_policy_key", sa.Text(), nullable=True),
    sa.Column("output_policy_key", sa.Text(), nullable=True),
    sa.Column("file_policy_key", sa.Text(), nullable=True),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)

persona_access = sa.Table(
    "persona_access",
    metadata,
    sa.Column(
        "id",
        postgresql.UUID(as_uuid=True),
        primary_key=True,
        nullable=False,
        server_default=sa.text("gen_random_uuid()"),
    ),
    sa.Column(
        "actor_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("actors.actor_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "persona_key",
        sa.Text(),
        sa.ForeignKey("chat_personas.key", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("effect", sa.Text(), nullable=False, server_default=sa.text("'allow'::text")),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.UniqueConstraint("actor_id", "persona_key", name="uq_persona_access_actor_persona"),
    sa.CheckConstraint("effect = 'allow'", name="ck_persona_access_effect"),
)

sa.Index(
    "ix_persona_access_actor_id",
    persona_access.c.actor_id,
)
sa.Index(
    "ix_persona_access_persona_key",
    persona_access.c.persona_key,
)

chat_sessions = sa.Table(
    "chat_sessions",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    sa.Column(
        "user_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("title", sa.Text(), nullable=False, server_default=sa.text("'New chat'::text")),
    sa.Column("persona_key", sa.Text(), nullable=True, server_default=sa.text("'generic'::text")),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.Column(
        "updated_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
)
sa.Index(
    "ix_chat_sessions_user_created_at",
    chat_sessions.c.user_id,
    chat_sessions.c.created_at,
)

chat_messages = sa.Table(
    "chat_messages",
    metadata,
    sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
    sa.Column(
        "owner_actor_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("actors.actor_id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("role", sa.Text(), nullable=False),
    sa.Column("message_text", sa.Text(), nullable=False),
    sa.Column(
        "attachments",
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
        server_default=sa.text("'[]'::jsonb"),
    ),
    sa.Column(
        "metadata",
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    ),
    sa.Column("trace_id", postgresql.UUID(as_uuid=True), nullable=True),
    sa.Column(
        "chat_session_id",
        postgresql.UUID(as_uuid=True),
        sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column(
        "created_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
)
sa.Index(
    "ix_chat_messages_owner_created_at",
    chat_messages.c.owner_actor_id,
    chat_messages.c.created_at,
)
sa.Index(
    "ix_chat_messages_session_created_at",
    chat_messages.c.chat_session_id,
    chat_messages.c.created_at,
)
