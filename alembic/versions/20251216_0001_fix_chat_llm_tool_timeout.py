"""increase chat_llm tool timeout for provider mode

The `chat_llm` tool calls the gateway's internal LLM harness which can take up to
`SVAROK_LLM_TIMEOUT` seconds (often 30s for local Ollama). The previous 15s tool
timeout caused toolgate retries and surfaced as `upstream_error` in the gateway.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20251216_0001"
down_revision = "20251127_0001"
branch_labels = None
depends_on = None


_CHAT_LLM_TOOL_NAME = "chat_llm"
_NEW_TIMEOUT_MS = 40_000
_NEW_MAX_RETRIES = 0

_OLD_TIMEOUT_MS = 15_000
_OLD_MAX_RETRIES = 1


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            UPDATE tools
               SET timeout_ms = :timeout_ms,
                   max_retries = :max_retries
             WHERE name = :name
            """
        ),
        {"timeout_ms": _NEW_TIMEOUT_MS, "max_retries": _NEW_MAX_RETRIES, "name": _CHAT_LLM_TOOL_NAME},
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            UPDATE tools
               SET timeout_ms = :timeout_ms,
                   max_retries = :max_retries
             WHERE name = :name
            """
        ),
        {"timeout_ms": _OLD_TIMEOUT_MS, "max_retries": _OLD_MAX_RETRIES, "name": _CHAT_LLM_TOOL_NAME},
    )
