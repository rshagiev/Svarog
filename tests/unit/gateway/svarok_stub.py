from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass
class StubResponse:
    status_code: int = 200
    payload: dict[str, Any] | None = None
    text: str = ""
    content: bytes | None = None
    headers: dict[str, str] | None = None

    def __post_init__(self) -> None:
        if self.content is None and self.payload is not None:
            body = json.dumps(self.payload)
            self.content = body.encode("utf-8")
            if not self.text:
                self.text = body

    def json(self) -> dict[str, Any]:
        if self.payload is None:
            return {}
        return self.payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("GET", "http://svarok/ops")
            raise httpx.HTTPStatusError(
                "stub error",
                request=request,
                response=httpx.Response(
                    status_code=self.status_code,
                    request=request,
                    text=self.text,
                ),
            )


class SvarokStubFactory:
    def __init__(self) -> None:
        self.queue: list[tuple[str, str, dict[str, Any] | None, dict[str, str] | None, Any, StubResponse]] = []
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str] | None, Any]] = []

    def enqueue(
        self,
        method: str,
        path: str,
        response: StubResponse,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        payload: Any = None,
    ) -> None:
        self.queue.append((method.upper(), path, params, headers, payload, response))

    def make_client(self, *args: Any, **kwargs: Any) -> "_SvarokStubClient":
        return _SvarokStubClient(self)

    def consume(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None,
        headers: dict[str, str] | None,
        payload: Any = None,
    ) -> StubResponse:
        if not self.queue:
            raise AssertionError("Unexpected call to Svarok stub")
        expected_method, expected_path, expected_params, expected_headers, expected_payload, response = self.queue.pop(0)
        assert (expected_method, expected_path) == (method, path)
        if expected_params is not None:
            assert params == expected_params
        if expected_headers is not None:
            assert headers == expected_headers
        if expected_payload is not None:
            assert payload == expected_payload
        self.calls.append((method, path, params, headers, payload))
        return response


class _SvarokStubClient:
    def __init__(self, factory: SvarokStubFactory) -> None:
        self._factory = factory

    async def __aenter__(self) -> "_SvarokStubClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> StubResponse:
        return self._factory.consume("GET", path, params, headers=headers)

    async def post(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> StubResponse:
        return self._factory.consume("POST", path, params, headers=headers, payload=json)
