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
