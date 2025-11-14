from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Sequence

import sqlalchemy as sa
from sqlalchemy import exc as sa_exc
from sqlalchemy.orm import Session

from services.gateway import models
from services.lib import get_logger


@dataclass(frozen=True)
class PersonaRecord:
    key: str
    label: str
    description: str | None
    system_prompt: str
    input_policy_key: str | None
    output_policy_key: str | None
    file_policy_key: str | None

    def preview(self, limit: int = 120) -> str:
        text = (self.system_prompt or "").strip()
        if not text:
            return ""
        if len(text) <= limit:
            return text
        return f"{text[:limit].rstrip()}..."


_FALLBACK_PERSONA = PersonaRecord(
    key="generic",
    label="Ассистент",
    description="Fallback persona",
    system_prompt="Ты — нейтральный ассистент. Отвечай кратко и уточняй детали, если вход неполный.",
    input_policy_key=None,
    output_policy_key=None,
    file_policy_key=None,
)

logger = get_logger("persona_store")


class PersonaStore:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        default_key: str = "generic",
        cache_ttl_seconds: int = 30,
    ) -> None:
        self._session_factory = session_factory
        self._default_key = default_key
        self._cache_ttl = max(cache_ttl_seconds, 1)
        self._lock = threading.Lock()
        self._cached_at = 0.0
        self._personas: list[PersonaRecord] = []
        self._by_key: dict[str, PersonaRecord] = {}

    def list_personas(self, *, session: Session | None = None) -> list[PersonaRecord]:
        personas = self._ensure_cache(session=session)
        return list(personas)

    def get(self, key: str | None, *, session: Session | None = None) -> PersonaRecord | None:
        if not key:
            return self.default(session=session)
        sanitized = key.strip()
        if not sanitized:
            return self.default(session=session)
        personas = self._ensure_cache(session=session)
        persona = self._by_key.get(sanitized)
        if persona:
            return persona
        if sanitized == self._default_key:
            return self.default(session=session)
        return None

    def default(self, *, session: Session | None = None) -> PersonaRecord:
        personas = self._ensure_cache(session=session)
        if not personas:
            return _FALLBACK_PERSONA
        persona = self._by_key.get(self._default_key)
        if persona:
            return persona
        return personas[0]

    def invalidate(self) -> None:
        with self._lock:
            self._cached_at = 0.0
            self._personas = []
            self._by_key = {}

    def set_session_factory(self, session_factory: Callable[[], Session]) -> None:
        with self._lock:
            self._session_factory = session_factory
            self._cached_at = 0.0
            self._personas = []
            self._by_key = {}

    def _ensure_cache(self, *, session: Session | None) -> Sequence[PersonaRecord]:
        now = time.monotonic()
        with self._lock:
            if self._personas and (now - self._cached_at) < self._cache_ttl:
                return self._personas
            personas = self._load_personas(session=session)
            self._personas = personas
            self._by_key = {persona.key: persona for persona in personas}
            self._cached_at = now
            return self._personas

    def _load_personas(self, *, session: Session | None) -> list[PersonaRecord]:
        external_session = session is not None
        db_session = session or self._session_factory()
        try:
            rows = (
                db_session.execute(
                    sa.select(
                        models.chat_personas.c.key,
                        models.chat_personas.c.label,
                        models.chat_personas.c.description,
                        models.chat_personas.c.system_prompt,
                        models.chat_personas.c.input_policy_key,
                        models.chat_personas.c.output_policy_key,
                        models.chat_personas.c.file_policy_key,
                    ).order_by(models.chat_personas.c.key.asc())
                )
                .mappings()
                .all()
            )
        except sa_exc.SQLAlchemyError as exc:
            logger.warning("persona_query_failed", error=str(exc))
            return [_FALLBACK_PERSONA]
        finally:
            if not external_session:
                db_session.close()
        personas: list[PersonaRecord] = [
            PersonaRecord(
                key=row.get("key"),
                label=row.get("label"),
                description=row.get("description"),
                system_prompt=row.get("system_prompt") or "",
                input_policy_key=row.get("input_policy_key"),
                output_policy_key=row.get("output_policy_key"),
                file_policy_key=row.get("file_policy_key"),
            )
            for row in rows
        ]
        if not personas:
            personas = [_FALLBACK_PERSONA]
        return personas
