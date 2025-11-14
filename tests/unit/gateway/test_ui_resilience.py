from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import exc as sa_exc

from services.gateway import api as gateway_api
from services.gateway.personas import PersonaStore


class BoomSession:
    def execute(self, *args: Any, **kwargs: Any) -> Any:
        raise sa_exc.SQLAlchemyError("boom")

    def close(self) -> None:
        pass


def _failing_session_factory() -> BoomSession:
    return BoomSession()


def test_fetch_pipelines_overview_handles_db_errors(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gateway_api, "SessionLocal", _failing_session_factory)
    assert gateway_api._fetch_pipelines_overview() == []


def test_fetch_recent_documents_handles_db_errors(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gateway_api, "SessionLocal", _failing_session_factory)
    assert gateway_api._fetch_recent_documents() == []


def test_fetch_data_domains_overview_handles_db_errors(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(gateway_api, "SessionLocal", _failing_session_factory)
    assert gateway_api._fetch_data_domains_overview() == []


def test_persona_store_returns_fallback_when_db_unavailable():
    store = PersonaStore(_failing_session_factory)
    personas = store.list_personas()
    assert personas
    assert personas[0].key == "generic"
    assert store.default().key == "generic"
