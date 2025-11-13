"""chat file vetting flags"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20251119_0001"
down_revision = "20251118_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_files",
        sa.Column("vet_status", sa.Text(), nullable=False, server_default="uploaded"),
    )
    op.add_column(
        "chat_files",
        sa.Column("vet_reason", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        "ck_chat_files_vet_status",
        "chat_files",
        "vet_status IN ('uploaded','vetted_ok','blocked','error')",
    )
    op.create_index("ix_chat_files_vet_status", "chat_files", ["vet_status"])


def downgrade() -> None:
    op.drop_index("ix_chat_files_vet_status", table_name="chat_files")
    op.drop_constraint("ck_chat_files_vet_status", "chat_files", type_="check")
    op.drop_column("chat_files", "vet_reason")
    op.drop_column("chat_files", "vet_status")
