"""update gateway tool endpoints to container port 80"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20251126_0001"
down_revision = "20251125_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE tools
            SET endpoint_url = regexp_replace(endpoint_url, '^http://gateway:8080/', 'http://gateway/')
            WHERE endpoint_url LIKE 'http://gateway:8080/%'
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE tools
            SET endpoint_url = regexp_replace(endpoint_url, '^http://gateway/', 'http://gateway:8080/')
            WHERE endpoint_url LIKE 'http://gateway/%'
              AND endpoint_url NOT LIKE 'http://gateway:%'
            """
        )
    )
