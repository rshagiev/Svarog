from __future__ import annotations

import pytest

from services.gateway import api as gateway_api
from .svarok_stub import SvarokStubFactory


@pytest.fixture
def svarok_stub(monkeypatch: pytest.MonkeyPatch) -> SvarokStubFactory:
    factory = SvarokStubFactory()
    monkeypatch.setattr(gateway_api.httpx, "AsyncClient", factory.make_client)
    return factory
