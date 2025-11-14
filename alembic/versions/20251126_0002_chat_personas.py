"""create chat personas catalog"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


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

    chat_personas_table = sa.table(
        "chat_personas",
        sa.column("key", sa.Text()),
        sa.column("label", sa.Text()),
        sa.column("description", sa.Text()),
        sa.column("system_prompt", sa.Text()),
        sa.column("input_policy_key", sa.Text()),
        sa.column("output_policy_key", sa.Text()),
        sa.column("file_policy_key", sa.Text()),
    )
    op.bulk_insert(chat_personas_table, CHAT_PERSONAS)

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
