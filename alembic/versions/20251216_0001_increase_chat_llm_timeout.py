"""increase chat_llm tool timeout

Toolgate executes tools with per-tool timeouts stored in DB (tools.timeout_ms).
The seeded chat_llm timeout (15s) is often too low for local Ollama on M1 and
causes pipeline failures surfaced as gateway "upstream_error".
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20251216_0001"
down_revision = "20251127_0001"
branch_labels = None
depends_on = None


_TOOL_NAME = "chat_llm"
_NEW_TIMEOUT_MS = 60000
_OLD_TIMEOUT_MS = 15000


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE tools
            SET timeout_ms = :timeout_ms
            WHERE name = :name
              AND (timeout_ms IS NULL OR timeout_ms < :timeout_ms)
            """
        ).bindparams(name=_TOOL_NAME, timeout_ms=_NEW_TIMEOUT_MS)
    )


def downgrade() -> None:
    # Best-effort revert: only roll back rows that we likely changed.
    op.execute(
        sa.text(
            """
            UPDATE tools
            SET timeout_ms = :old_timeout_ms
            WHERE name = :name
              AND timeout_ms = :new_timeout_ms
            """
        ).bindparams(
            name=_TOOL_NAME,
            old_timeout_ms=_OLD_TIMEOUT_MS,
            new_timeout_ms=_NEW_TIMEOUT_MS,
        )
    )

