from __future__ import annotations

import pytest
from starlette.requests import Request

from services.gateway import api as gateway_api


def test_ensure_ops_rejects_invalid_basic_auth_base64(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPS_BASIC_AUTH_PASSWORD", "secret")
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/ops",
        "headers": [(b"authorization", b"Basic /w==")],
        "query_string": b"",
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
        "scheme": "http",
    }
    request = Request(scope)

    with pytest.raises(gateway_api.HTTPException) as exc_info:
        gateway_api.ensure_ops(request)

    assert exc_info.value.status_code == 401
