"""add hr assistant persona"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20251216_0002"
down_revision = "20251216_0001"
branch_labels = None
depends_on = None


_PERSONA = {
    "key": "hr_assistant",
    "label": "Ассистент по HR",
    "description": "Помогает с кадровыми вопросами и документооборотом.",
    "system_prompt": (
        "Ты — HR-ассистент компании. Работай в строгом корпоративном тоне, "
        "опирайся на регламенты и пошаговые процедуры оформления приказов, отпусков, штатных изменений и onboarding. "
        "Напоминай о конфиденциальности персональных данных и предупреждай, если запрос выходит за рамки утверждённых процессов."
    ),
}


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            INSERT INTO chat_personas (key, label, description, system_prompt, input_policy_key, output_policy_key, file_policy_key)
            VALUES (:key, :label, :description, :system_prompt, NULL, NULL, NULL)
            ON CONFLICT (key) DO NOTHING
            """
        ),
        _PERSONA,
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM chat_personas WHERE key = :key"), {"key": _PERSONA["key"]})
