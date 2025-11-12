from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from services.gateway import api as gateway_api


@dataclass
class _StubResponse:
    status_code: int = 200
    payload: dict[str, Any] | None = None
    text: str = ""

    def json(self) -> dict[str, Any]:  # noqa: D401
        return self.payload or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "http://svarok/jobs")
            raise httpx.HTTPStatusError(
                "stub error",
                request=request,
                response=httpx.Response(status_code=self.status_code, request=request, text=self.text),
            )


class _StubSvarokFactory:
    def __init__(self) -> None:
        self.queue: list[tuple[str, str, dict[str, Any] | None, _StubResponse]] = []
        self.calls: list[tuple[str, str, dict[str, Any] | None, Any]] = []

    def enqueue(self, method: str, path: str, response: _StubResponse, params: dict[str, Any] | None = None) -> None:
        self.queue.append((method, path, params, response))

    def make_client(self, *args: Any, **kwargs: Any) -> "_StubSvarokClient":  # noqa: D401
        return _StubSvarokClient(self)

    def consume(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None,
        payload: Any = None,
    ) -> _StubResponse:
        if not self.queue:
            raise AssertionError("Unexpected call to svarok stub")
        expected_method, expected_path, expected_params, response = self.queue.pop(0)
        assert (expected_method, expected_path) == (method, path)
        if expected_params is not None:
            assert params == expected_params
        self.calls.append((method, path, params, payload))
        return response


class _StubSvarokClient:
    def __init__(self, factory: _StubSvarokFactory) -> None:
        self._factory = factory

    async def __aenter__(self) -> "_StubSvarokClient":  # noqa: D401
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: D401
        return None

    async def get(self, path: str, params: dict[str, Any] | None = None) -> _StubResponse:
        return self._factory.consume("GET", path, params)

    async def post(self, path: str, json: Any = None) -> _StubResponse:  # noqa: D401
        return self._factory.consume("POST", path, None, json)


@pytest.fixture
def svarok_stub(monkeypatch: pytest.MonkeyPatch) -> _StubSvarokFactory:
    factory = _StubSvarokFactory()
    monkeypatch.setattr(gateway_api.httpx, "AsyncClient", factory.make_client)
    return factory


@pytest.mark.asyncio
async def test_jobs_page_renders_with_stats(gateway_client, svarok_stub: _StubSvarokFactory):
    svarok_stub.enqueue(
        "GET",
        "/jobs/stats",
        _StubResponse(payload={"queued": 2, "leased": 1, "failed": 3, "pending_oldest_age_sec": 42}),
    )
    svarok_stub.enqueue(
        "GET",
        "/jobs/recent",
        _StubResponse(payload={"items": [{"id": 10, "doc_id": "doc-a", "job_type": "leshiy_vet", "status": "failed", "attempts": 2, "run_at": "2024-01-01T00:00:00Z", "fail_reason": "boom"}]}),
        params={"status": "failed", "limit": 20},
    )
    svarok_stub.enqueue(
        "GET",
        "/jobs/recent",
        _StubResponse(payload={"items": [{"id": 8, "doc_id": "doc-b", "job_type": "leshiy_vet", "status": "pending", "attempts": 0, "run_at": "2024-01-01T00:00:00Z", "fail_reason": None}]}),
        params={"status": "pending", "limit": 20},
    )

    response = await gateway_client.get("/jobs")

    assert response.status_code == 200
    assert "Failed (последние 20)" in response.text
    assert "doc-a" in response.text
    assert "Queued" in response.text


@pytest.mark.asyncio
async def test_jobs_requeue_redirects_and_calls_core(gateway_client, svarok_stub: _StubSvarokFactory):
    svarok_stub.enqueue("POST", "/jobs/55/requeue", _StubResponse(status_code=200, payload={"status": "pending", "id": 55}))

    response = await gateway_client.post("/jobs/55/requeue")

    assert response.status_code == 303
    assert response.headers["location"].startswith("/jobs")
    assert any(call[0] == "POST" and call[1] == "/jobs/55/requeue" for call in svarok_stub.calls)
