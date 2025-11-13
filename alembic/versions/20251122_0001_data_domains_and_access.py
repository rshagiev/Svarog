"""introduce data domains and access bindings"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20251122_0001"
down_revision = "20251121_0002"
branch_labels = None
depends_on = None


DATA_DOMAIN_SEEDS = (
    ("generic", "Дефолтный домен для файлов без специальной маркировки"),
    ("accounting", "Файлы и сообщения бухгалтерии"),
    ("hr", "HR / кадровые документы"),
)

data_domains_table = sa.table(
    "data_domains",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("key", sa.Text()),
    sa.column("description", sa.Text()),
    sa.column("created_at", sa.DateTime(timezone=True)),
)

data_domain_access_table = sa.table(
    "data_domain_access",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("actor_id", postgresql.UUID(as_uuid=True)),
    sa.column("data_domain_id", postgresql.UUID(as_uuid=True)),
    sa.column("effect", sa.Text()),
    sa.column("created_at", sa.DateTime(timezone=True)),
)

chat_files_table = sa.table(
    "chat_files",
    sa.column("id", postgresql.UUID(as_uuid=True)),
    sa.column("data_domain_id", postgresql.UUID(as_uuid=True)),
)

actors_table = sa.table(
    "actors",
    sa.column("actor_id", postgresql.UUID(as_uuid=True)),
)


def upgrade() -> None:
    op.create_table(
        "data_domains",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            nullable=False,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("key", name="uq_data_domains_key"),
    )

    op.create_table(
        "data_domain_access",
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
            "data_domain_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("data_domains.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("effect", sa.Text(), nullable=False, server_default=sa.text("'allow'")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("actor_id", "data_domain_id", name="uq_data_domain_access_actor_domain"),
        sa.CheckConstraint("effect = 'allow'", name="ck_data_domain_access_effect"),
    )
    op.create_index(
        "ix_data_domain_access_domain",
        "data_domain_access",
        ["data_domain_id"],
    )

    op.add_column(
        "chat_files",
        sa.Column(
            "data_domain_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("data_domains.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )

    conn = op.get_bind()
    now = datetime.now(timezone.utc)
    domain_ids: dict[str, uuid.UUID] = {}
    for key, description in DATA_DOMAIN_SEEDS:
        domain_id = uuid.uuid4()
        domain_ids[key] = domain_id
        conn.execute(
            sa.insert(data_domains_table).values(
                id=domain_id,
                key=key,
                description=description,
                created_at=now,
            )
        )
    generic_id = domain_ids.get("generic")
    if generic_id:
        conn.execute(
            sa.update(chat_files_table)
            .where(chat_files_table.c.data_domain_id.is_(None))
            .values(data_domain_id=generic_id)
        )
        actor_rows = conn.execute(sa.select(actors_table.c.actor_id)).all()
        for (actor_id,) in actor_rows:
            if not actor_id:
                continue
            conn.execute(
                sa.insert(data_domain_access_table).values(
                    id=uuid.uuid4(),
                    actor_id=actor_id,
                    data_domain_id=generic_id,
                    effect="allow",
                    created_at=now,
                )
            )


def downgrade() -> None:
    op.drop_column("chat_files", "data_domain_id")
    op.drop_index("ix_data_domain_access_domain", table_name="data_domain_access")
    op.drop_table("data_domain_access")
    op.drop_table("data_domains")
