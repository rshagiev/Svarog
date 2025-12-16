from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

_repo_root = Path(__file__).resolve().parents[2]
load_dotenv(_repo_root / ".env", override=False)
load_dotenv(_repo_root / ".env.local", override=False)

DEFAULT_DB_URL = "postgresql+psycopg://svarok:svarok@localhost:5432/svarok"


@lru_cache(maxsize=1)
def _engine(url: str | None = None) -> Engine:
    database_url = url or os.getenv("DATABASE_URL", DEFAULT_DB_URL)
    return create_engine(database_url, pool_pre_ping=True, future=True)


def get_sessionmaker(url: str | None = None) -> sessionmaker[Session]:
    engine = _engine(url)
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        future=True,
    )
