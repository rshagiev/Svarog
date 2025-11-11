from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import MetaData, engine_from_config, pool
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")

config = context.config
try:
    has_section = bool(config.get_section(config.config_ini_section))
except Exception:
    has_section = False
if not has_section:
    config.config_ini_section = "alembic"

if config.config_file_name:
    fileConfig(config.config_file_name)

target_metadata = MetaData()

def get_url() -> str:
    url = os.getenv("DATABASE_URL")
    return url or "postgresql+psycopg://svarok:svarok@localhost:5432/svarok"

section = config.get_section(config.config_ini_section) or {}
section["sqlalchemy.url"] = get_url()


def run_migrations_offline() -> None:
    context.configure(url=get_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        section, prefix="sqlalchemy.", poolclass=pool.NullPool, future=True
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
