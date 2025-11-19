"""create chat personas catalog"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "20251126_0002"
down_revision = "20251126_0001"
branch_labels = None
depends_on = None


CHAT_PERSONAS = (
    {
        "key": "generic",
        "label": "Обычный ассистент",
        "description": "Базовый режим без специализации.",
        "system_prompt": "Ты — нейтральный ассистент Svarog. Отвечай кратко и по делу, уточняй контекст при необходимости и избегай домыслов.",
    },
    {
        "key": "accounting_assistant",
        "label": "Ассистент по бухгалтерии",
        "description": "Помогает с бухгалтерскими вопросами и документооборотом.",
        "system_prompt": "Ты помогаешь разбираться в бухгалтерии и финансовых операциях. Говори на понятном языке, опирайся на нормативы и предупреждай о рисках несоблюдения.",
    },
    {
        "key": "security_analyst",
        "label": "Ассистент по безопасности",
        "description": "Фокус на расследованиях и анализе инцидентов.",
        "system_prompt": "Ты помогаешь с анализом инцидентов и логов безопасности. В ответах выделяй риски, гипотезы и рекомендуй дальнейшие шаги расследования.",
    },
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    table_exists = inspector.has_table("chat_personas")

    if not table_exists:
        op.create_table(
            "chat_personas",
            sa.Column("key", sa.Text(), primary_key=True, nullable=False),
            sa.Column("label", sa.Text(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("system_prompt", sa.Text(), nullable=False),
            sa.Column("input_policy_key", sa.Text(), nullable=True),
            sa.Column("output_policy_key", sa.Text(), nullable=True),
            sa.Column("file_policy_key", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    insert_stmt = sa.text(
        """
        INSERT INTO chat_personas (key, label, description, system_prompt, input_policy_key, output_policy_key, file_policy_key)
        VALUES (:key, :label, :description, :system_prompt, :input_policy_key, :output_policy_key, :file_policy_key)
        ON CONFLICT (key) DO NOTHING
        """
    )
    for persona in CHAT_PERSONAS:
        payload = {
            "key": persona["key"],
            "label": persona["label"],
            "description": persona.get("description"),
            "system_prompt": persona["system_prompt"],
            "input_policy_key": persona.get("input_policy_key"),
            "output_policy_key": persona.get("output_policy_key"),
            "file_policy_key": persona.get("file_policy_key"),
        }
        bind.execute(insert_stmt, payload)

    op.execute(
        sa.text(
            """
            UPDATE chat_sessions
            SET persona_key = :default_key
            WHERE persona_key IS NULL OR persona_key = :legacy_default
            """
        ).bindparams(default_key="generic", legacy_default="default")
    )
    op.alter_column(
        "chat_sessions",
        "persona_key",
        server_default=sa.text("'generic'::text"),
    )


def downgrade() -> None:
    op.alter_column(
        "chat_sessions",
        "persona_key",
        server_default=sa.text("'default'::text"),
    )
    op.execute(
        sa.text(
            """
            UPDATE chat_sessions
            SET persona_key = :legacy_default
            WHERE persona_key = :default_key
            """
        ).bindparams(default_key="generic", legacy_default="default")
    )
    op.drop_table("chat_personas")
