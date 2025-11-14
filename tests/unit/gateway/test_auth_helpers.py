from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from services.gateway import api as gateway_api


class DummyRequest:
    def __init__(self, headers: dict[str, str] | None = None) -> None:
        self.headers = headers or {}
        self.state = SimpleNamespace()


def test_maybe_user_without_header_returns_none():
    request = DummyRequest()

    assert gateway_api.maybe_user(request) is None


def test_maybe_user_swallows_http_exception(monkeypatch: pytest.MonkeyPatch):
    request = DummyRequest(headers={"Authorization": "Bearer token"})

    def fake_ensure_user(req):
        raise HTTPException(status_code=401, detail="invalid")

    monkeypatch.setattr(gateway_api, "ensure_user", fake_ensure_user)

    assert gateway_api.maybe_user(request) is None
