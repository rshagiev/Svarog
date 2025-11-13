from __future__ import annotations

from datetime import datetime, timedelta
import json
import hashlib
import hmac
import uuid

import pytest
from pydantic import ValidationError

from services.gateway import api as gateway_api


@pytest.mark.asyncio
async def test_auth_login_success(gateway_client, user_factory):
    user = user_factory(username="alice", password="wonderland")

    response = await gateway_client.post(
        "/auth/login",
        json={"username": user["username"], "password": user["password"]},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["token_type"] == "bearer"
    assert payload["access_token"]


@pytest.mark.asyncio
async def test_auth_login_wrong_password(gateway_client, user_factory):
    user = user_factory(username="bob", password="correct")

    response = await gateway_client.post(
        "/auth/login",
        json={"username": user["username"], "password": "incorrect"},
    )

    assert response.status_code == 401
    assert response.json() == {"ok": False, "error": "invalid_credentials"}


@pytest.mark.asyncio
async def test_auth_login_unknown_user(gateway_client):
    response = await gateway_client.post(
        "/auth/login",
        json={"username": "ghost", "password": "none"},
    )

    assert response.status_code == 401
    assert response.json() == {"ok": False, "error": "invalid_credentials"}


@pytest.mark.asyncio
async def test_auth_token_allows_protected_route(gateway_client, user_factory):
    user = user_factory(username="charlie", password="pass123")
    login = await gateway_client.post(
        "/auth/login",
        json={"username": user["username"], "password": user["password"]},
    )
    token = login.json()["access_token"]

    response = await gateway_client.get("/chat", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert "textarea" in response.text


def test_hash_password_rejects_blank():
    with pytest.raises(ValueError):
        gateway_api.hash_password("   ")


def test_auth_login_request_validates_username():
    with pytest.raises(ValidationError):
        gateway_api.AuthLoginRequest(username="", password="x")


def test_auth_login_request_validates_password():
    with pytest.raises(ValidationError):
        gateway_api.AuthLoginRequest(username="user", password="")


def test_verify_password_empty_inputs_return_false():
    assert gateway_api.verify_password("", "hash") is False
    hashed = gateway_api.hash_password("secret")
    assert gateway_api.verify_password("secret", hashed) is True


def test_verify_password_invalid_hash_returns_false():
    assert gateway_api.verify_password("secret", "not-a-hash") is False


def test_decode_auth_token_missing_token():
    with pytest.raises(gateway_api.AuthTokenError):
        gateway_api.decode_auth_token("")


def test_decode_auth_token_invalid_signature():
    user_row = {"id": uuid.uuid4(), "actor_id": uuid.uuid4(), "username": "eve"}
    token = gateway_api.create_auth_token(user_row)
    bad_token = token + "tamper"
    with pytest.raises(gateway_api.AuthTokenError):
        gateway_api.decode_auth_token(bad_token)


def test_decode_auth_token_malformed_token():
    with pytest.raises(gateway_api.AuthTokenError):
        gateway_api.decode_auth_token("no-dot-token")


def test_decode_auth_token_invalid_payload():
    body = gateway_api._base64url_encode(b"{")
    signature = gateway_api._base64url_encode(
        hmac.new(gateway_api.AUTH_SECRET, body.encode("utf-8"), hashlib.sha256).digest()
    )
    token = f"{body}.{signature}"
    with pytest.raises(gateway_api.AuthTokenError):
        gateway_api.decode_auth_token(token)


def test_decode_auth_token_expired(monkeypatch: pytest.MonkeyPatch):
    user_row = {"id": uuid.uuid4(), "actor_id": uuid.uuid4(), "username": "trent"}
    token = gateway_api.create_auth_token(user_row)
    real_datetime = gateway_api.datetime

    class FutureDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return real_datetime.now(tz) + timedelta(days=2)

    monkeypatch.setattr(gateway_api, "datetime", FutureDatetime)
    with pytest.raises(gateway_api.AuthTokenError):
        gateway_api.decode_auth_token(token)


def test_decode_auth_token_invalid_exp():
    payload = {
        "user_id": str(uuid.uuid4()),
        "actor_id": str(uuid.uuid4()),
        "username": "invalid-exp",
        "iat": int(datetime.now().timestamp()),
        "exp": "never",
    }
    token = _signed_token(payload)
    with pytest.raises(gateway_api.AuthTokenError):
        gateway_api.decode_auth_token(token)


def test_extract_bearer_token_validation():
    with pytest.raises(gateway_api.HTTPException):
        gateway_api._extract_bearer_token(None)
    with pytest.raises(gateway_api.HTTPException):
        gateway_api._extract_bearer_token("Token abc")


def test_token_bucket_prune_removes_expired():
    limiter = gateway_api.TokenBucketLimiter(rate_per_sec=1.0, burst=1, ttl_seconds=0)
    limiter._buckets["demo"] = {"tokens": 0, "updated": 0.0}
    limiter._prune(now=1.0)
    assert "demo" not in limiter._buckets


def test_token_bucket_allow_limits():
    limiter = gateway_api.TokenBucketLimiter(rate_per_sec=0.0, burst=1, ttl_seconds=10)
    assert limiter.allow("demo")
    assert not limiter.allow("demo")


def test_ingest_request_rejects_blank_actor_id():
    with pytest.raises(ValidationError):
        gateway_api.IngestRequest(
            tenant_id="demo",
            source="api",
            mime="text/plain",
            content_base64="SGVsbG8=",
            actor_id=" ",
        )


def test_ingest_request_requires_known_actor_type():
    with pytest.raises(ValidationError):
        gateway_api.IngestRequest(
            tenant_id="demo",
            source="api",
            mime="text/plain",
            content_base64="SGVsbG8=",
            actor_type="robot",
        )


def _signed_token(payload: dict[str, object]) -> str:
    body = gateway_api._base64url_encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signature = gateway_api._base64url_encode(
        hmac.new(gateway_api.AUTH_SECRET, body.encode("utf-8"), hashlib.sha256).digest()
    )
    return f"{body}.{signature}"
