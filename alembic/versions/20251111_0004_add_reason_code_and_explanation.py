"""add reason metadata to documents"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20251111_0004"
down_revision = "20251111_0003"
branch_labels = None
depends_on = None


def _documents_columns() -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return {col["name"] for col in inspector.get_columns("documents")}


def upgrade() -> None:
    columns = _documents_columns()

    if "highlights" not in columns:
        op.add_column(
            "documents",
            sa.Column(
                "highlights",
                postgresql.JSONB(astext_type=sa.Text()),
                nullable=False,
                server_default=sa.text("'[]'::jsonb"),
            ),
        )

    op.add_column("documents", sa.Column("reason_code", sa.Text(), nullable=True))
    op.add_column("documents", sa.Column("explanation", sa.Text(), nullable=True))

    op.create_index("idx_documents_status_created_at", "documents", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_documents_status_created_at", table_name="documents")
    op.drop_column("documents", "explanation")
    op.drop_column("documents", "reason_code")
