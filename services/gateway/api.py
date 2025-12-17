from __future__ import annotations

import base64
import binascii
import errno
import filecmp
import hashlib
import hmac
import json
import os
import shutil
import unicodedata
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping, NamedTuple, Sequence
from urllib.parse import urlencode

import threading
import time

import mimetypes
import sqlalchemy as sa
from sqlalchemy import exc as sa_exc

mimetypes.add_type(
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".docx",
    strict=False,
)

from fastapi import Depends, File, FastAPI, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator, model_validator
from prometheus_client import Counter, CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy.orm import Session, sessionmaker

import httpx
from passlib.context import CryptContext

from services.leshiy import api as leshiy_api
from services.leshiy import policies as policy_loader
from services.lib import (
    ActorEnvelope,
    QueueHeaderMetrics,
    QueueOverview,
    build_actor_envelope,
    get_logger,
    get_sessionmaker,
    get_build_info,
    get_queue_header_metrics,
    get_queue_overview,
    ALLOWED_ACTOR_TYPES,
)
from services.lib import bcrypt_compat  # noqa: F401
from . import models
from .ingest import (
    MAX_UPLOAD_MB,
    IngestThrottledError,
    ensure_supported_mime,
    ingest_document,
    limit_highlights,
)
from services.gateway.llm import (
    ChatLLMMessage as HarnessChatLLMMessage,
    ChatLLMRequest as HarnessChatLLMRequest,
    LLMMode,
    run_chat_llm,
)
from services.gateway.personas import PersonaRecord, PersonaStore

app = FastAPI(title="Svarok Gateway", version="0.1.0")
logger = get_logger("gateway")
SessionLocal: sessionmaker[Session] = get_sessionmaker(os.getenv("DATABASE_URL"))
SVAROK_URL = os.getenv("SVAROK_URL", "http://svarok:80").rstrip("/")
SVAROK_TIMEOUT = float(os.getenv("GATEWAY_SVAROK_TIMEOUT", "5"))
TOOLGATE_URL = os.getenv("TOOLGATE_URL", "http://toolgate:8080").rstrip("/")
TOOLGATE_TOKEN = os.getenv("TOOLGATE_TOKEN", "dev-toolgate")
TOOLGATE_TIMEOUT = float(os.getenv("GATEWAY_TOOLGATE_TIMEOUT", "10"))
CHAT_JOB_TYPE = os.getenv("CHAT_JOB_TYPE", "chat_message")
CHAT_TENANT_ID = os.getenv("CHAT_TENANT_ID", "demo")
CHAT_FILE_TENANT_ID = os.getenv("CHAT_FILE_TENANT_ID", CHAT_TENANT_ID)
CHAT_FILE_VET_JOB_TYPE = os.getenv("CHAT_FILE_VET_JOB_TYPE", "chat_file_vet")
CHAT_FILE_ANALYSIS_JOB_TYPE = os.getenv("CHAT_FILE_ANALYSIS_JOB_TYPE", "chat_file_analysis")
CHAT_FILE_BLOCKED_MESSAGE = os.getenv("CHAT_FILE_BLOCKED_MESSAGE", "Файл заблокирован политиками")
CHAT_FILE_PENDING_MESSAGE = os.getenv("CHAT_FILE_PENDING_MESSAGE", "Файл ещё проверяется, попробуйте позже")
PERSONA_RECOMMENDED_DOMAIN_MAP: dict[str, str] = {
    "generic": "generic",
    "accounting_assistant": "accounting",
    "hr_assistant": "hr",
    "security_analyst": "security",
}

_TEXTUAL_MIME_PREFIXES = ("text/",)
_TEXTUAL_MIME_EXACT = {
    "application/json",
    "application/xml",
    "application/javascript",
    "application/x-javascript",
    "application/x-www-form-urlencoded",
    "application/x-yaml",
    "application/yaml",
}
_TEXTUAL_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".yaml",
    ".yml",
    ".log",
    ".ini",
    ".cfg",
    ".env",
    ".sql",
    ".py",
}
_SNIPPET_CONTROL_WHITELIST = {"\n", "\r", "\t"}
_DOCX_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_DOCX_NS = {"w": _DOCX_NAMESPACE}
_DOCX_W = f"{{{_DOCX_NAMESPACE}}}"
_DOCX_PREVIEW_MAX_PARAGRAPHS = 8
_DOCX_PREVIEW_MAX_CHARS = 800
CHAT_PIPELINE_ACTOR_ID = os.getenv("CHAT_PIPELINE_ACTOR_ID", "64656d6f-2d61-646d-696e-000000000000")
DEFAULT_DATA_DOMAIN_KEY = (os.getenv("DEFAULT_DATA_DOMAIN_KEY", "generic") or "generic").strip().lower() or "generic"
CHAT_FILE_DOMAIN_DENIED_MESSAGE = os.getenv(
    "CHAT_FILE_DOMAIN_DENIED_MESSAGE",
    "У вас нет доступа к данным этого домена",
)
DATA_DOMAIN_ALLOW_EFFECT = "allow"
DATA_DOMAIN_DENIED_REASON = "data_access_denied"
PERSONA_ACCESS_DENIED_REASON = "persona_access_denied"
PERSONA_ACCESS_DENIED_MESSAGE = "Эта персона недоступна для вашего актора"
CHAT_TEXT_INPUT_BLOCKLIST_DEFAULT = (
    "blocked",
    "forbidden",
    "malware",
    "запрещено",
    "секретно",
)
CHAT_TEXT_OUTPUT_BLOCKLIST_DEFAULT = (
    "secret",
    "classified",
    "blocked",
    "запрещено",
    "утечка",
)
CHAT_RESPONSE_MAX_CHARS = 4000
CHAT_SESSION_PREVIEW_CHARS = 200
NEW_CHAT_SESSION_TITLE = "New chat"
DEFAULT_CHAT_SESSION_TITLE = "Default session"
DEFAULT_CHAT_PERSONA_KEY = "generic"
CHAT_PERSONA_CACHE_TTL_SECONDS = int(os.getenv("CHAT_PERSONA_CACHE_TTL", "30") or "30")
CHAT_PERSONA_PREVIEW_CHARS = int(os.getenv("CHAT_PERSONA_PREVIEW_CHARS", "120") or "120")
CHAT_POLICY_TEST_MAX_TEXT_CHARS = 16000
FILE_VET_BLOCKLIST_DEFAULT = ("malware", "blocked", "запрещено")
DOCX_POLICY_PRESET = os.getenv("DOCX_POLICY_PRESET", "docx_default")
CHAT_INPUT_POLICY_PRESET = os.getenv("CHAT_INPUT_POLICY_PRESET", "chat_input_default")
CHAT_OUTPUT_POLICY_PRESET = os.getenv("CHAT_OUTPUT_POLICY_PRESET", "chat_output_default")
FILE_VET_POLICY_PRESET = os.getenv("FILE_VET_POLICY_PRESET", "file_vet_default")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "dev-admin")
OPS_ACTOR_ID = os.getenv("OPS_ACTOR_ID", "ops-admin")
SVAROK_ADMIN_TOKEN = os.getenv("SVAROK_ADMIN_TOKEN", "dev-admin-token")
ADMIN_AUDIT_ACTOR = os.getenv("SVAROK_ADMIN_ACTOR_ID", "admin:token")
ADMIN_AUDIT_TENANT = os.getenv("SVAROK_ADMIN_TENANT", "ops")
AUTH_SECRET = (os.getenv("SVAROK_AUTH_SECRET") or "dev-auth-secret").encode("utf-8")
AUTH_TOKEN_TTL_SECONDS = int(os.getenv("SVAROK_AUTH_TOKEN_TTL", "86400"))
GATEWAY_UI_SHOW_P95_OVERALL = (os.getenv("GATEWAY_UI_SHOW_P95_OVERALL") or "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
_ADMIN_TOKEN_HEADER = "X-Admin-Token"
_ADMIN_FORBIDDEN_RESPONSE = {"ok": False, "error": "forbidden", "reason": "invalid_admin_token"}
_ADMIN_ALLOWED_ACTOR_TYPES = {"human", "service", "integration", "ops", "app"}
_ADMIN_LIMIT_DEFAULT = 100
_ADMIN_LIMIT_MAX = 500
_ADMIN_EFFECT_VALUES = {"allow", "deny"}
_ROUTE_KIND_VALUES = {"tool", "pipeline"}
_CHAT_AUDIT_LIMIT_DEFAULT = 100
_CHAT_AUDIT_LIMIT_MAX = 500
_CHAT_AUDIT_FETCH_LIMIT = 500
_CHAT_AUDIT_ACTIONS = {
    "chat_message_started",
    "chat_message_finished",
    "persona_access_denied",
    "data_domain_access_denied",
    "data_domain_access_granted",
    "chat_policy_test_run",
}
_CHAT_AUDIT_BANNER_EVENT_MAP = {
    "guard_blocked": "guard_blocked",
    "file_blocked": "file_vet_blocked",
    "vet_pending": "file_vet_pending",
}
_CHAT_AUDIT_EVENT_TYPES = frozenset(_CHAT_AUDIT_ACTIONS | set(_CHAT_AUDIT_BANNER_EVENT_MAP.values()))
_CHAT_AUDIT_DETAIL_KEYS = {
    "reason",
    "blocked",
    "banner",
    "domains",
    "file_domains",
    "file_ids",
    "attachments",
    "blocked_ids",
    "pending_ids",
    "has_files",
    "mode",
    "status_code",
    "job_type",
    "tool_name",
    "error",
    "policy_key",
    "policy_version",
    "policy_version_id",
    "policy_source",
    "persona_key",
    "keyword",
    "vet_reason",
    "actor_id",
    "data_domain_key",
}
_CHAT_AUDIT_TENANT_IDS = tuple(sorted({CHAT_TENANT_ID, CHAT_FILE_TENANT_ID}))

_BASE_DIR = Path(__file__).resolve().parent
_UI_DIR = _BASE_DIR / "ui"
templates = Jinja2Templates(directory=str(_UI_DIR / "templates"))
app.mount("/ui/static", StaticFiles(directory=str(_UI_DIR / "static")), name="ui_static")
CHAT_UPLOAD_DIR = Path(os.getenv("CHAT_UPLOAD_DIR", "./data/chat_uploads")).resolve()
CHAT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
CHAT_UPLOAD_MAX_FILENAME_LENGTH = 255
_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
persona_store = PersonaStore(
    SessionLocal,
    default_key=DEFAULT_CHAT_PERSONA_KEY,
    cache_ttl_seconds=CHAT_PERSONA_CACHE_TTL_SECONDS,
)

_ingest_counter = Counter("ingest_requests_total", "Total ingest requests", ["service"])
_gateway_counter = _ingest_counter.labels(service="gateway")


class AdminAuthError(Exception):
    """Raised when an admin endpoint is accessed without a valid token."""


class AuthTokenError(Exception):
    """Raised when an auth token is invalid or expired."""


class PolicyActivationError(Exception):
    """Raised when a policy activation request cannot be fulfilled."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ChatUploadPathError(ValueError):
    """Raised when a computed upload path escapes CHAT_UPLOAD_DIR."""


@dataclass
class AuthenticatedUser:
    user_id: str
    actor_id: str
    username: str


@dataclass
class AuditFilter:
    actor_id: uuid.UUID | None = None
    chat_session_id: uuid.UUID | None = None
    persona_key: str | None = None
    event_types: list[str] | None = None
    limit: int = _CHAT_AUDIT_LIMIT_DEFAULT


@dataclass
class AuditEntry:
    id: Any
    created_at: datetime | None
    actor_id: str | None
    actor_label: str | None
    chat_session_id: str | None
    persona_key: str | None
    event_type: str
    data_domains: list[str]
    policy_key: str | None
    details: dict[str, Any]


def _base64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("utf-8").rstrip("=")


def _base64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def hash_password(plain: str) -> str:
    if not plain or not plain.strip():
        raise ValueError("password_required")
    return _pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    if not plain or not hashed:
        return False
    try:
        return _pwd_context.verify(plain, hashed)
    except ValueError:
        return False


def create_auth_token(user: Mapping[str, Any]) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "user_id": str(user["id"]),
        "actor_id": str(user["actor_id"]),
        "username": user["username"],
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=max(1, AUTH_TOKEN_TTL_SECONDS))).timestamp()),
    }
    body = _base64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signature = _base64url_encode(
        hmac.new(AUTH_SECRET, body.encode("utf-8"), hashlib.sha256).digest()
    )
    return f"{body}.{signature}"


def decode_auth_token(token: str) -> dict[str, Any]:
    if not token:
        raise AuthTokenError("missing_token")
    try:
        body, signature = token.split(".", 1)
    except ValueError as exc:
        raise AuthTokenError("malformed_token") from exc
    expected_signature = _base64url_encode(
        hmac.new(AUTH_SECRET, body.encode("utf-8"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(signature, expected_signature):
        raise AuthTokenError("invalid_signature")
    try:
        payload = json.loads(_base64url_decode(body))
    except (json.JSONDecodeError, binascii.Error) as exc:
        raise AuthTokenError("invalid_payload") from exc
    exp = payload.get("exp")
    if not isinstance(exp, int):
        raise AuthTokenError("invalid_exp")
    if datetime.now(timezone.utc).timestamp() >= exp:
        raise AuthTokenError("token_expired")
    return payload


def _extract_bearer_token(header_value: str | None) -> str:
    if not header_value:
        raise HTTPException(status_code=401, detail="auth_required")
    scheme, _, token = header_value.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(status_code=401, detail="auth_required")
    return token


def ensure_user(request: Request) -> AuthenticatedUser:
    token = _extract_bearer_token(request.headers.get("Authorization"))
    try:
        payload = decode_auth_token(token)
    except AuthTokenError as exc:
        logger.warning("user_token_invalid", reason=str(exc))
        raise HTTPException(status_code=401, detail="invalid_token") from exc
    try:
        user_uuid = uuid.UUID(str(payload.get("user_id")))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="invalid_token") from exc
    session: Session = SessionLocal()
    try:
        user_row = (
            session.execute(
                sa.select(
                    models.users.c.id,
                    models.users.c.username,
                    models.users.c.actor_id,
                ).where(models.users.c.id == user_uuid)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    if not user_row:
        raise HTTPException(status_code=401, detail="user_not_found")
    auth_user = AuthenticatedUser(
        user_id=str(user_row["id"]),
        actor_id=str(user_row["actor_id"]),
        username=user_row["username"],
    )
    request.state.current_user = auth_user
    return auth_user


def maybe_user(request: Request) -> AuthenticatedUser | None:
    """Return the authenticated user if the Authorization header is present, otherwise None."""
    if not request.headers.get("Authorization"):
        return None
    try:
        return ensure_user(request)
    except HTTPException:
        return None


def ensure_admin(request: Request) -> None:
    """Validate the admin token and store the admin actor on the request."""
    expected = (SVAROK_ADMIN_TOKEN or "").strip()
    provided = (request.headers.get(_ADMIN_TOKEN_HEADER) or "").strip()
    if not expected or not provided or not hmac.compare_digest(provided, expected):
        logger.warning("admin_auth_failed", token_present=bool(provided))
        raise AdminAuthError()
    request.state.admin_actor = ADMIN_AUDIT_ACTOR


def ensure_ops(request: Request) -> None:
    """
    Guard for ops/UI + destructive routes.

    Allowed credentials:
      - X-Admin-Token == SVAROK_ADMIN_TOKEN (script/automation)
      - HTTP Basic auth (OPS_BASIC_AUTH_USER / OPS_BASIC_AUTH_PASSWORD) for browsers

    Dev-only bypass (DANGEROUS):
      - GATEWAY_UNSAFE_PUBLIC_OPS=1
    """
    if (os.getenv("GATEWAY_UNSAFE_PUBLIC_OPS") or "").strip() == "1":
        logger.warning("unsafe_public_ops_enabled")
        return

    token_expected = (SVAROK_ADMIN_TOKEN or "").strip()
    token_provided = (request.headers.get(_ADMIN_TOKEN_HEADER) or "").strip()
    if token_expected and token_provided and hmac.compare_digest(token_provided, token_expected):
        request.state.admin_actor = ADMIN_AUDIT_ACTOR
        return

    user_expected = (os.getenv("OPS_BASIC_AUTH_USER") or "ops").strip() or "ops"
    password_expected = (os.getenv("OPS_BASIC_AUTH_PASSWORD") or "").strip()
    if not password_expected:
        raise HTTPException(status_code=403, detail="ops_auth_not_configured")

    auth_header = (request.headers.get("Authorization") or "").strip()
    if not auth_header.lower().startswith("basic "):
        raise HTTPException(
            status_code=401,
            detail="unauthorized",
            headers={"WWW-Authenticate": 'Basic realm="ops"'},
        )
    b64_value = auth_header.split(" ", 1)[1].strip()
    try:
        decoded = base64.b64decode(b64_value).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        raise HTTPException(
            status_code=401,
            detail="unauthorized",
            headers={"WWW-Authenticate": 'Basic realm="ops"'},
        ) from None
    username, _, password = decoded.partition(":")
    if not hmac.compare_digest(username, user_expected) or not hmac.compare_digest(password, password_expected):
        raise HTTPException(
            status_code=401,
            detail="unauthorized",
            headers={"WWW-Authenticate": 'Basic realm="ops"'},
        )
    request.state.admin_actor = f"ops:{user_expected}"


def ensure_internal_tool_token(request: Request) -> None:
    """Service-to-service guard for /internal/tools/* (file-read capable)."""
    token_expected = (os.getenv("TOOL_INTERNAL_TOKEN") or TOOLGATE_TOKEN or "").strip()
    token_provided = (request.headers.get("X-Service-Token") or "").strip()
    if not token_expected or not token_provided or not hmac.compare_digest(token_provided, token_expected):
        raise HTTPException(status_code=403, detail="forbidden")


def _admin_actor(request: Request) -> str:
    actor = getattr(request.state, "admin_actor", None)
    return actor or ADMIN_AUDIT_ACTOR


@app.exception_handler(AdminAuthError)
async def _handle_admin_auth_error(request: Request, exc: AdminAuthError) -> JSONResponse:  # noqa: ARG001
    return JSONResponse(status_code=403, content=_ADMIN_FORBIDDEN_RESPONSE)


class TokenBucketLimiter:
    def __init__(self, rate_per_sec: float, burst: int, ttl_seconds: int = 120) -> None:
        self.rate = rate_per_sec
        self.burst = float(burst)
        self.ttl = ttl_seconds
        self._buckets: dict[str, dict[str, float]] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        expired = [key for key, data in self._buckets.items() if now - data["updated"] > self.ttl]
        for key in expired:
            self._buckets.pop(key, None)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            bucket = self._buckets.get(key)
            if not bucket:
                bucket = {"tokens": self.burst, "updated": now}
            else:
                elapsed = max(0.0, now - bucket["updated"])
                bucket["tokens"] = min(self.burst, bucket["tokens"] + elapsed * self.rate)
                bucket["updated"] = now
            if bucket["tokens"] < 1:
                self._buckets[key] = bucket
                return False
            bucket["tokens"] -= 1
            self._buckets[key] = bucket
            return True


_status_limiter = TokenBucketLimiter(rate_per_sec=5.0, burst=10, ttl_seconds=120)
_OPS_DEFAULT_LIMIT = 250
_OPS_MAX_LIMIT = 5000
_RECENT_DOC_ACTIONS = ("ingest_received", "duplicate_reingest", "decision_made")


def _ops_headers() -> dict[str, str]:
    token = (ADMIN_TOKEN or "").strip()
    headers: dict[str, str] = {}
    if token:
        headers["X-Admin-Token"] = token
    actor = (OPS_ACTOR_ID or "").strip()
    if actor:
        headers["X-Ops-Actor"] = actor
    return headers


def _get_llm_mode_from_env() -> str:
    raw = (os.getenv("SVAROK_LLM_MODE") or "").strip().lower()
    if raw == LLMMode.PROVIDER.value:
        return LLMMode.PROVIDER.value
    return LLMMode.STUB.value


def _ops_form_defaults() -> dict[str, Any]:
    return {
        "tenant": "",
        "limit": _OPS_DEFAULT_LIMIT,
        "include_poison": False,
        "since": "",
    }


def _ingest_form_defaults() -> dict[str, str]:
    return {
        "tenant_id": "demo",
        "source": "investor_demo",
    }


def _toolgate_headers() -> dict[str, str]:
    token = (TOOLGATE_TOKEN or "").strip()
    return {"X-Service-Token": token} if token else {}


async def _toolgate_jobs_execute(body: dict[str, Any]) -> httpx.Response:
    async with httpx.AsyncClient(base_url=TOOLGATE_URL, timeout=TOOLGATE_TIMEOUT) as client:
        return await client.post("/v1/jobs/execute", json=body, headers=_toolgate_headers())


class HealthResponse(BaseModel):
    status: str = Field(default="ok")
    service: str = Field(default="gateway")
    build: dict[str, str] = Field(default_factory=get_build_info)


class QueueTenant(BaseModel):
    tenant_id: str
    pending: int
    leased: int
    total: int


class StatusResponse(BaseModel):
    generated_at: datetime
    ingest_1h: int
    quarantine_1h: int
    p95_ms: float
    p95_overall_ms: float = 0.0
    decided_1h: int
    errors_1h: int
    queue_depth_total: int = 0
    queue_depth_by_tenant: list[QueueTenant] = Field(default_factory=list)
    oldest_pending_age_seconds: int | None = None


class AuthLoginRequest(BaseModel):
    username: str
    password: str

    @field_validator("username")
    @classmethod
    def _username_required(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("username_required")
        return value.strip()

    @field_validator("password")
    @classmethod
    def _password_required(cls, value: str) -> str:
        if not value:
            raise ValueError("password_required")
        return value


class ChatSendRequest(BaseModel):
    message: str = ""
    attachment_ids: list[str] = Field(default_factory=list)
    session_id: uuid.UUID | None = None

    @field_validator("message", mode="before")
    @classmethod
    def _normalize_message(cls, value: str | None) -> str:
        if value is None:
            return ""
        return value

    @field_validator("attachment_ids", mode="before")
    @classmethod
    def _default_attachments(cls, value: list[str] | None) -> list[str]:
        return value or []

    @model_validator(mode="after")
    def _message_or_attachment_required(self) -> "ChatSendRequest":
        message = (self.message or "").strip()
        if not message and not self.attachment_ids:
            raise ValueError("message_or_attachment_required")
        return self


class ChatSessionCreateRequest(BaseModel):
    title: str | None = None
    persona_key: str | None = None

    @field_validator("persona_key")
    @classmethod
    def _normalize_persona(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ChatSessionUpdateRequest(BaseModel):
    title: str | None = None
    persona_key: str | None = None

    @field_validator("persona_key")
    @classmethod
    def _normalize_persona(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ChatFileLoadRequest(BaseModel):
    file_id: uuid.UUID
    include_content: bool = True


class ChatFileVetPayload(BaseModel):
    file_id: uuid.UUID
    content_b64: str
    original_name: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    persona_key: str | None = None


class ChatFilesGuardRequest(BaseModel):
    file_ids: list[uuid.UUID]
    actor_id: str | None = None
    message_text: str | None = None
    persona_key: str | None = None


class ChatFilesLoadRequest(BaseModel):
    file_ids: list[uuid.UUID]
    actor_id: str | None = None
    message_text: str | None = None
    persona_key: str | None = None


class ChatFileRecordPayload(BaseModel):
    file_id: uuid.UUID
    original_name: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    content_b64: str | None = None


class PolicyActivateRequest(BaseModel):
    version: int = Field(..., ge=1)


class PersonaCreateRequest(BaseModel):
    key: str
    label: str
    description: str | None = None
    system_prompt: str
    input_policy_key: str | None = None
    output_policy_key: str | None = None
    file_policy_key: str | None = None

    @field_validator("key")
    @classmethod
    def _normalize_key(cls, value: str) -> str:
        cleaned = (value or "").strip().lower()
        if not cleaned:
            raise ValueError("persona_key_required")
        return cleaned

    @field_validator("label")
    @classmethod
    def _label_required(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("label_required")
        return cleaned

    @field_validator("system_prompt")
    @classmethod
    def _prompt_required(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("system_prompt_required")
        return cleaned

    @field_validator("input_policy_key", "output_policy_key", "file_policy_key")
    @classmethod
    def _trim_policy_fields(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class PersonaUpdateRequest(BaseModel):
    label: str | None = None
    description: str | None = None
    system_prompt: str | None = None
    input_policy_key: str | None = None
    output_policy_key: str | None = None
    file_policy_key: str | None = None

    @field_validator("label", "description", "system_prompt", "input_policy_key", "output_policy_key", "file_policy_key")
    @classmethod
    def _trim_fields(cls, value: str | None) -> str | None:
        if value is None:  # pragma: no cover - pydantic skips validator for None
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def _ensure_updates(self) -> "PersonaUpdateRequest":
        if not any(
            [
                self.label is not None,
                self.description is not None,
                self.system_prompt is not None,
                self.input_policy_key is not None,
                self.output_policy_key is not None,
                self.file_policy_key is not None,
            ]
        ):
            raise ValueError("no_fields_to_update")
        return self

class ChatFileAnalysisRequest(BaseModel):
    files: list[ChatFileRecordPayload]
    message_text: str
    actor_id: str | None = None
    actor_username: str | None = None
    persona_key: str | None = None


class ChatInputGuardRequest(BaseModel):
    actor_id: str
    chat_session_id: str
    message_text: str
    chat_context: list[str] = Field(default_factory=list)
    user_metadata: dict[str, Any] | None = None
    persona_key: str | None = None
    policy_key_override: str | None = None

    @field_validator("message_text")
    @classmethod
    def _message_required(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("message_text_required")
        return value


class ChatPolicyTestRequest(BaseModel):
    persona_key: str
    text: str
    data_domain_key: str | None = None
    policy_key_override: str | None = None

    @field_validator("persona_key")
    @classmethod
    def _normalize_persona(cls, value: str) -> str:
        cleaned = (value or "").strip().lower()
        if not cleaned:
            raise ValueError("persona_key_required")
        return cleaned

    @field_validator("text")
    @classmethod
    def _text_required(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("text_required")
        if len(cleaned) > CHAT_POLICY_TEST_MAX_TEXT_CHARS:
            raise ValueError("text_too_long")
        return cleaned

    @field_validator("data_domain_key", "policy_key_override")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:  # pragma: no cover - pydantic skips validator for None
            return None
        cleaned = value.strip()
        return cleaned or None


class ChatPolicyTestContext(NamedTuple):
    persona_key: str
    data_domain_key: str | None
    actor_id: str | None
    trace_id: str


class ChatLLMRequest(BaseModel):
    actor_id: str
    chat_session_id: str
    message_text: str
    chat_context: list[str] = Field(default_factory=list)
    user_metadata: dict[str, Any] | None = None
    persona_key: str | None = None

    @field_validator("message_text")
    @classmethod
    def _llm_message_required(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("message_text_required")
        return value


class ChatOutputGuardRequest(BaseModel):
    actor_id: str
    chat_session_id: str
    response_text: str
    user_metadata: dict[str, Any] | None = None
    persona_key: str | None = None

    @field_validator("response_text")
    @classmethod
    def _response_required(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("response_text_required")
        return value


class IngestRequest(BaseModel):
    tenant_id: str
    source: str
    mime: str
    content_base64: str
    actor_id: str | None = None
    actor_type: Literal["human", "app", "integration", "ops"] | None = None

    @field_validator("actor_id")
    @classmethod
    def _validate_actor_id(cls, value: str | None) -> str | None:  # noqa: D401
        if value is not None and not value.strip():
            raise ValueError("actor_id must not be empty")
        return value

    @field_validator("actor_type")
    @classmethod
    def _validate_actor_type(cls, value: str | None) -> str | None:  # noqa: D401
        if value is None:  # pragma: no cover - literal validator skips None
            return value
        lowered = value.strip().lower()
        if lowered not in ALLOWED_ACTOR_TYPES:  # pragma: no cover - literal validator runs first
            raise ValueError(f"actor_type must be one of {sorted(ALLOWED_ACTOR_TYPES)}")
        return lowered


class IngestResponse(BaseModel):
    doc_id: str
    trace_id: str
    status: str


def _normalize_actor_type(value: str) -> str:
    normalized = (value or "").strip().lower()
    if normalized not in _ADMIN_ALLOWED_ACTOR_TYPES:
        raise ValueError("invalid_actor_type")
    return normalized


def _normalize_tool_name(value: str) -> str:
    normalized = (value or "").strip()
    if not normalized:
        raise ValueError("tool_name_required")
    return normalized


def _normalize_job_type(value: str) -> str:
    normalized = (value or "").strip()
    if not normalized:
        raise ValueError("job_type_required")
    return normalized


def _normalize_route_kind(value: str | None) -> str:
    normalized = (value or "tool").strip().lower()
    if normalized not in _ROUTE_KIND_VALUES:
        raise ValueError("invalid_route_kind")
    return normalized


def _normalize_pipeline_name(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        raise ValueError("pipeline_name_required")
    return normalized


def _normalize_session_title(value: str | None) -> str:
    normalized = (value or "").strip()
    return normalized or NEW_CHAT_SESSION_TITLE


def _sanitize_persona_key(value: str | None) -> str:
    cleaned = (value or "").strip()
    return cleaned or DEFAULT_CHAT_PERSONA_KEY


def _normalize_persona_identifier(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="persona_key_required")
    return cleaned.lower()


def _resolve_persona(
    persona_key: str | None,
    *,
    session: Session | None = None,
) -> tuple[str, PersonaRecord]:
    sanitized = _sanitize_persona_key(persona_key)
    persona = persona_store.get(sanitized, session=session)
    if persona:
        return persona.key, persona
    fallback = persona_store.default(session=session)
    return fallback.key, fallback


def _get_allowed_persona_keys_for_actor(session: Session, actor_id: uuid.UUID) -> set[str] | None:
    try:
        rows = (
            session.execute(
                sa.select(models.persona_access.c.persona_key)
                .where(models.persona_access.c.actor_id == actor_id)
                .where(models.persona_access.c.effect == "allow")
            )
            .scalars()
            .all()
        )
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("persona_access_lookup_failed", actor_id=str(actor_id), error=str(exc))
        return None
    keys = {_sanitize_persona_key(value) for value in rows if value}
    return keys or None


def _persona_is_allowed(persona_key: str, allowed: set[str] | None) -> bool:
    if allowed is None:
        return True
    return _sanitize_persona_key(persona_key) in allowed


def _first_allowed_persona_key(
    allowed: set[str] | None,
    *,
    session: Session | None = None,
) -> str | None:
    if not allowed:
        return None
    personas = persona_store.list_personas(session=session)
    for persona in personas:
        if persona.key in allowed:
            return persona.key
    return None


def _validate_persona_key(value: str | None, *, session: Session | None = None) -> str:
    sanitized = _sanitize_persona_key(value)
    persona = persona_store.get(sanitized, session=session)
    if persona:
        return persona.key
    if not value or sanitized == DEFAULT_CHAT_PERSONA_KEY:
        fallback_key, _ = _resolve_persona(DEFAULT_CHAT_PERSONA_KEY, session=session)
        return fallback_key
    raise HTTPException(status_code=400, detail="invalid_persona_key")


def _session_persona_key(row: Mapping[str, Any] | None, *, session: Session | None = None) -> str:
    value = None if row is None else row.get("persona_key")
    persona_key, _ = _resolve_persona(value, session=session)
    return persona_key


def _persona_label(persona_key: str | None, *, session: Session | None = None) -> str:
    _, persona = _resolve_persona(persona_key, session=session)
    return persona.label


def _resolve_chat_policy_key(
    base_policy_key: str,
    persona: PersonaRecord | None,
    *,
    kind: Literal["input", "output", "file"],
) -> str:
    base = (base_policy_key or "").strip()
    override: str | None = None
    if persona:
        if kind == "input":
            override = persona.input_policy_key
        elif kind == "output":
            override = persona.output_policy_key
        else:
            override = persona.file_policy_key
    resolved = (override or "").strip()
    if resolved:
        return resolved
    if base:
        return base
    return base_policy_key or ""


def _clean_display_name(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _clean_username(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError("username_required")
    return cleaned


def _serialize_timestamp(value: Any) -> str | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _serialize_actor(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "actor_id": str(row.get("actor_id")),
        "actor_type": row.get("actor_type"),
        "display_name": row.get("display_name"),
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _serialize_admin_user(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id")),
        "username": row.get("username"),
        "actor_id": str(row.get("actor_id")) if row.get("actor_id") else None,
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _serialize_permission(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "actor_id": str(row.get("actor_id")),
        "tool_name": row.get("tool_name"),
        "effect": row.get("effect"),
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _serialize_job_route(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "job_type": row.get("job_type"),
        "tool_name": row.get("tool_name"),
        "route_kind": row.get("route_kind") or "tool",
        "pipeline_name": row.get("pipeline_name"),
        "enabled": bool(row.get("enabled")),
        "created_at": _serialize_timestamp(row.get("created_at")),
        "updated_at": _serialize_timestamp(row.get("updated_at")),
    }


def _serialize_pipeline(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id")),
        "name": row.get("name"),
        "description": row.get("description"),
        "enabled": bool(row.get("enabled")),
        "created_at": _serialize_timestamp(row.get("created_at")),
        "step_count": int(row.get("step_count") or 0),
    }


def _serialize_pipeline_step(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id")),
        "pipeline_id": str(row.get("pipeline_id")),
        "step_order": int(row.get("step_order") or 0),
        "step_name": row.get("step_name"),
        "tool_name": row.get("tool_name"),
        "input_mode": row.get("input_mode"),
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _serialize_policy(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id")),
        "key": row.get("key"),
        "description": row.get("description"),
        "active_version": row.get("active_version"),
        "active_version_id": str(row.get("active_version_id")) if row.get("active_version_id") else None,
        "source": "db" if row.get("active_version_id") else "file",
    }


def _serialize_policy_version(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id")),
        "version": int(row.get("version") or 0),
        "is_active": bool(row.get("is_active")),
        "created_at": _serialize_timestamp(row.get("created_at")),
        "created_by": row.get("created_by"),
    }


def _serialize_admin_audit(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": row.get("id"),
        "action": row.get("action"),
        "actor": row.get("actor"),
        "obj_type": row.get("obj_type"),
        "obj_id": row.get("obj_id"),
        "data": row.get("data") or {},
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _serialize_chat_audit_entry(entry: AuditEntry) -> dict[str, Any]:
    return {
        "id": str(entry.id) if entry.id is not None else None,
        "created_at": _serialize_timestamp(entry.created_at),
        "actor_id": entry.actor_id,
        "actor_label": entry.actor_label or entry.actor_id,
        "chat_session_id": entry.chat_session_id,
        "persona_key": entry.persona_key,
        "event_type": entry.event_type,
        "data_domains": entry.data_domains,
        "policy_key": entry.policy_key,
        "details": entry.details,
    }


def _normalize_data_domain_key(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    return normalized or DEFAULT_DATA_DOMAIN_KEY


def _recommended_domain_for_persona(persona_key: str | None) -> str | None:
    if not persona_key:
        return None
    normalized_persona = _sanitize_persona_key(persona_key)
    domain_key = PERSONA_RECOMMENDED_DOMAIN_MAP.get(normalized_persona)
    if not domain_key:
        return None
    return _normalize_data_domain_key(domain_key)


def _ensure_uuid(value: Any | None) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _load_data_domain_by_key(session: Session, key: str) -> Mapping[str, Any] | None:
    normalized = _normalize_data_domain_key(key)
    stmt = sa.select(
        models.data_domains.c.id,
        models.data_domains.c.key,
        models.data_domains.c.description,
        models.data_domains.c.created_at,
    ).where(models.data_domains.c.key == normalized)
    return session.execute(stmt).mappings().first()


def _load_data_domains_by_ids(session: Session, domain_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Mapping[str, Any]]:
    ids = {domain_id for domain_id in {_ensure_uuid(value) for value in domain_ids} if domain_id}
    if not ids:
        return {}
    rows = (
        session.execute(
            sa.select(
                models.data_domains.c.id,
                models.data_domains.c.key,
                models.data_domains.c.description,
                models.data_domains.c.created_at,
            )
        )
        .mappings()
        .all()
    )
    domain_map: dict[uuid.UUID, Mapping[str, Any]] = {}
    for row in rows:
        row_id = _ensure_uuid(row.get("id"))
        if row_id and row_id in ids:
            domain_map[row_id] = row
    return domain_map


def _populate_data_domain_fields(session: Session, rows: Iterable[dict[str, Any]]) -> None:
    items = list(rows)
    if not items:
        return
    domain_ids = {_ensure_uuid(item.get("data_domain_id")) for item in items if item.get("data_domain_id")}
    domain_map = _load_data_domains_by_ids(session, [domain_id for domain_id in domain_ids if domain_id])
    default_row = _load_data_domain_by_key(session, DEFAULT_DATA_DOMAIN_KEY)
    default_id = _ensure_uuid(default_row["id"]) if default_row else None
    for item in items:
        current_id = _ensure_uuid(item.get("data_domain_id"))
        domain_entry = domain_map.get(current_id) if current_id else default_row
        if not current_id and default_id:
            item["data_domain_id"] = default_id
            domain_entry = default_row
        if domain_entry:
            item["data_domain_key"] = domain_entry.get("key")
        else:
            item["data_domain_key"] = DEFAULT_DATA_DOMAIN_KEY


def _actor_domain_access_ids(session: Session, actor_id: uuid.UUID) -> set[uuid.UUID]:
    stmt = sa.select(models.data_domain_access.c.data_domain_id).where(
        sa.and_(
            models.data_domain_access.c.actor_id == actor_id,
            models.data_domain_access.c.effect == DATA_DOMAIN_ALLOW_EFFECT,
        )
    )
    rows = session.execute(stmt).scalars().all()
    return {_ensure_uuid(row) for row in rows if _ensure_uuid(row)}


def _unique_file_domains(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[uuid.UUID, dict[str, Any]] = {}
    for row in rows:
        domain_id = _ensure_uuid(row.get("data_domain_id"))
        domain_key = row.get("data_domain_key") or DEFAULT_DATA_DOMAIN_KEY
        if domain_id is None:
            continue
        if domain_id not in seen:
            seen[domain_id] = {"id": domain_id, "key": domain_key}
    return list(seen.values())


def _ensure_default_domain_binding(session: Session, actor_id: uuid.UUID) -> uuid.UUID | None:
    default_domain = _load_data_domain_by_key(session, DEFAULT_DATA_DOMAIN_KEY)
    if not default_domain:
        return None
    domain_id = _ensure_uuid(default_domain.get("id"))
    if not domain_id:
        return None
    existing = (
        session.execute(
            sa.select(models.data_domain_access.c.id).where(
                models.data_domain_access.c.actor_id == actor_id,
                models.data_domain_access.c.data_domain_id == domain_id,
            )
        )
        .scalars()
        .first()
    )
    if existing:
        return None
    access_id = uuid.uuid4()
    session.execute(
        sa.insert(models.data_domain_access).values(
            id=access_id,
            actor_id=actor_id,
            data_domain_id=domain_id,
            effect=DATA_DOMAIN_ALLOW_EFFECT,
        )
    )
    return access_id


def _load_actor_display_map(session: Session, actor_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Mapping[str, Any]]:
    ids = [actor_id for actor_id in {_ensure_uuid(value) for value in actor_ids} if actor_id]
    if not ids:
        return {}
    stmt = sa.select(
        models.actors.c.actor_id,
        models.actors.c.actor_type,
        models.actors.c.display_name,
    ).where(models.actors.c.actor_id.in_(ids))
    rows = session.execute(stmt).mappings().all()
    return {_ensure_uuid(row["actor_id"]): row for row in rows if _ensure_uuid(row["actor_id"])}  # type: ignore[index]


def _load_usernames_by_actor(session: Session, actor_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    ids = [actor_id for actor_id in {_ensure_uuid(value) for value in actor_ids} if actor_id]
    if not ids:
        return {}
    stmt = sa.select(
        models.users.c.actor_id,
        models.users.c.username,
    ).where(models.users.c.actor_id.in_(ids))
    rows = session.execute(stmt).mappings().all()
    if not rows and ids:
        fallback_rows: list[Mapping[str, Any]] = []
        for actor_id in ids:
            row = (
                session.execute(
                    sa.select(models.users.c.actor_id, models.users.c.username).where(
                        models.users.c.actor_id == actor_id
                    )
                )
                .mappings()
                .first()
            )
            if row:
                fallback_rows.append(row)
        if fallback_rows:
            rows = fallback_rows
    username_map: dict[uuid.UUID, str] = {}
    for row in rows:
        actor_id = _ensure_uuid(row.get("actor_id"))
        username = row.get("username")
        if actor_id and username:
            username_map[actor_id] = username
    return username_map


def _load_domain_map(session: Session, domain_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Mapping[str, Any]]:
    return _load_data_domains_by_ids(session, domain_ids)


def _load_persona_map(session: Session, persona_keys: Iterable[str]) -> dict[str, Mapping[str, Any]]:
    keys = [key for key in {_sanitize_persona_key(value) for value in persona_keys} if key]
    if not keys:
        return {}
    stmt = (
        sa.select(
            models.chat_personas.c.key,
            models.chat_personas.c.label,
            models.chat_personas.c.description,
        )
        .where(models.chat_personas.c.key.in_(keys))
        .order_by(models.chat_personas.c.key.asc())
    )
    rows = session.execute(stmt).mappings().all()
    return {row["key"]: row for row in rows if row.get("key")}


def _collect_actor_labels(session: Session, actor_values: Iterable[Any]) -> dict[str, str]:
    normalized: dict[str, uuid.UUID] = {}
    for value in actor_values:
        if value is None:
            continue
        actor_str = str(value).strip()
        if not actor_str or actor_str in normalized:
            continue
        actor_uuid = _ensure_uuid(actor_str)
        if actor_uuid:
            normalized[actor_str] = actor_uuid
    if not normalized:
        return {}
    actor_ids = list(normalized.values())
    usernames = _load_usernames_by_actor(session, actor_ids)
    display_map: dict[uuid.UUID, str] = {}
    if actor_ids:
        stmt = (
            sa.select(models.actors.c.actor_id, models.actors.c.display_name)
            .where(models.actors.c.actor_id.in_(actor_ids))
        )
        rows = session.execute(stmt).mappings().all()
        if not rows:
            rows = []
            for actor_id in actor_ids:
                row = (
                    session.execute(
                        sa.select(models.actors.c.actor_id, models.actors.c.display_name).where(
                            models.actors.c.actor_id == actor_id
                        )
                    )
                    .mappings()
                    .first()
                )
                if row:
                    rows.append(row)
        for row in rows:
            actor_uuid = _ensure_uuid(row.get("actor_id"))
            display_name = (row.get("display_name") or "").strip()
            if actor_uuid and display_name:
                display_map[actor_uuid] = display_name
    labels: dict[str, str] = {}
    for actor_str, actor_uuid in normalized.items():
        label = usernames.get(actor_uuid) or display_map.get(actor_uuid)
        if label:
            labels[actor_str] = label
    return labels


def _normalize_optional_persona(value: str | None) -> str | None:
    if not value:
        return None
    return _sanitize_persona_key(value)


def _extract_chat_audit_persona(data: Mapping[str, Any] | None) -> str | None:
    if not isinstance(data, Mapping):
        return None
    persona_value = data.get("persona_key") or data.get("persona")
    if not persona_value:
        return None
    return _sanitize_persona_key(str(persona_value))


def _extract_chat_session_id(data: Mapping[str, Any] | None) -> str | None:
    if not isinstance(data, Mapping):
        return None
    value = data.get("chat_session_id") or data.get("session_id")
    if not value:
        return None
    return str(value)


def _extract_data_domains(data: Mapping[str, Any] | None) -> list[str]:
    if not isinstance(data, Mapping):
        return []
    domains: list[str] = []
    for key in ("domains", "data_domains", "file_domains"):
        values = data.get(key)
        if not isinstance(values, (list, tuple, set)):
            continue
        for value in values:
            item = str(value).strip()
            if item and item not in domains:
                domains.append(item)
    return domains


def _coerce_audit_detail_value(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (list, tuple, set)):
        return [_coerce_audit_detail_value(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _coerce_audit_detail_value(val) for key, val in value.items()}
    return str(value)


def _summarize_chat_audit_details(action: str, data: Mapping[str, Any] | None, trace_id: Any) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if trace_id:
        summary["trace_id"] = str(trace_id)
    if not isinstance(data, Mapping):
        return summary
    for key in _CHAT_AUDIT_DETAIL_KEYS:
        if key not in data:
            continue
        value = data.get(key)
        if value is None:
            continue
        summary[key] = _coerce_audit_detail_value(value)
    attachments = data.get("attachments")
    if isinstance(attachments, (list, tuple, set)):
        summary["attachments_count"] = len(list(attachments))
    if "persona_key" in summary:
        summary["persona_key"] = _sanitize_persona_key(str(summary["persona_key"]))
    return summary


def _resolve_chat_audit_event_type(action: str, data: Mapping[str, Any] | None) -> str:
    if isinstance(data, Mapping):
        banner = str(data.get("banner") or "").strip().lower()
        derived = _CHAT_AUDIT_BANNER_EVENT_MAP.get(banner)
        if derived:
            return derived
    return action


def fetch_chat_audit_entries(session: Session, flt: AuditFilter) -> list[AuditEntry]:
    tenant_ids = [tenant for tenant in _CHAT_AUDIT_TENANT_IDS if tenant]
    if not tenant_ids:
        return []
    stmt = (
        sa.select(
            models.audit_log.c.id,
            models.audit_log.c.tenant_id,
            models.audit_log.c.actor,
            models.audit_log.c.action,
            models.audit_log.c.obj_type,
            models.audit_log.c.obj_id,
            models.audit_log.c.data,
            models.audit_log.c.created_at,
        )
        .where(models.audit_log.c.tenant_id.in_(tenant_ids))
        .where(models.audit_log.c.action.in_(_CHAT_AUDIT_ACTIONS))
        .order_by(models.audit_log.c.created_at.desc())
        .limit(_CHAT_AUDIT_FETCH_LIMIT)
    )
    rows = session.execute(stmt).mappings().all()
    if not rows:
        return []
    sorted_rows = sorted(
        rows,
        key=lambda row: row.get("created_at") or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
    actor_labels = _collect_actor_labels(session, [row.get("actor") for row in sorted_rows])
    actor_filter = str(flt.actor_id) if flt.actor_id else None
    session_filter = str(flt.chat_session_id) if flt.chat_session_id else None
    persona_filter = _normalize_optional_persona(flt.persona_key)
    event_filter = set(flt.event_types or [])
    safe_limit = max(1, min(flt.limit or _CHAT_AUDIT_LIMIT_DEFAULT, _CHAT_AUDIT_LIMIT_MAX))
    entries: list[AuditEntry] = []
    for row in sorted_rows:
        action = row.get("action")
        if action not in _CHAT_AUDIT_ACTIONS:
            continue
        payload = row.get("data") if isinstance(row.get("data"), Mapping) else {}
        event_type = _resolve_chat_audit_event_type(action or "", payload)
        if event_filter and event_type not in event_filter:
            continue
        actor_value = row.get("actor")
        actor_str = str(actor_value).strip() if actor_value else None
        if actor_filter and actor_str != actor_filter:
            continue
        persona_value = _extract_chat_audit_persona(payload)
        if persona_filter and persona_value != persona_filter:
            continue
        session_value = _extract_chat_session_id(payload)
        if session_filter and session_value != session_filter:
            continue
        entry = AuditEntry(
            id=row.get("id"),
            created_at=row.get("created_at"),
            actor_id=actor_str,
            actor_label=actor_labels.get(actor_str or ""),
            chat_session_id=session_value,
            persona_key=persona_value,
            event_type=event_type,
            data_domains=_extract_data_domains(payload),
            policy_key=payload.get("policy_key"),
            details=_summarize_chat_audit_details(action or "", payload, row.get("obj_id")),
        )
        entries.append(entry)
        if len(entries) >= safe_limit:
            break
    return entries


def _record_data_domain_event(
    action: str,
    *,
    actor_id: str,
    trace_id: str,
    file_ids: Iterable[str],
    domains: Iterable[Mapping[str, Any]],
) -> None:
    session: Session = SessionLocal()
    try:
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id=CHAT_FILE_TENANT_ID,
                actor=actor_id,
                action=action,
                obj_type="chat_file",
                obj_id=trace_id,
                data={
                    "actor_id": actor_id,
                    "file_ids": list(file_ids),
                    "domains": [domain.get("key") for domain in domains],
                },
            )
        )
        session.commit()
    except Exception:  # pragma: no cover - diagnostics
        session.rollback()
        logger.exception("data_domain_audit_failed", action=action)
    finally:
        session.close()


def _record_chat_policy_test_event(context: ChatPolicyTestContext, result: Mapping[str, Any]) -> None:
    session: Session = SessionLocal()
    payload = {
        "persona_key": context.persona_key,
        "data_domain_key": context.data_domain_key,
        "actor_id": context.actor_id,
        "policy_key": result.get("policy_key"),
        "policy_version": result.get("policy_version"),
        "policy_version_id": result.get("policy_version_id"),
        "policy_source": result.get("policy_source"),
        "reason": result.get("reason"),
        "reasons": result.get("reasons") or [],
        "blocked": result.get("blocked"),
        "raw_flags": result.get("raw_flags"),
        "trace_id": result.get("trace_id") or context.trace_id,
        "text_preview": result.get("text_preview"),
        "policy_key_override": result.get("policy_key_override"),
    }
    try:
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id=CHAT_TENANT_ID,
                actor=context.actor_id or ADMIN_AUDIT_ACTOR,
                action="chat_policy_test_run",
                obj_type="chat_policy_test",
                obj_id=context.trace_id,
                data=payload,
            )
        )
        session.commit()
    except Exception:  # pragma: no cover - diagnostics
        session.rollback()
        logger.exception("chat_policy_test_audit_failed", trace_id=context.trace_id)
    finally:
        session.close()


def _serialize_data_domain(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id")),
        "key": row.get("key"),
        "description": row.get("description"),
        "created_at": _serialize_timestamp(row.get("created_at")),
        "actor_count": int(row.get("actor_count") or 0),
    }


def _serialize_data_domain_access(row: Mapping[str, Any]) -> dict[str, Any]:
    actor = row.get("actor") or {}
    domain = row.get("domain") or {}
    return {
        "id": str(row.get("id")),
        "actor_id": str(row.get("actor_id")),
        "actor_display_name": actor.get("display_name"),
        "actor_username": row.get("actor_username"),
        "actor_type": actor.get("actor_type"),
        "data_domain_id": str(row.get("data_domain_id")),
        "data_domain_key": domain.get("key"),
        "data_domain_description": domain.get("description"),
        "effect": row.get("effect"),
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _serialize_persona_access(row: Mapping[str, Any]) -> dict[str, Any]:
    actor = row.get("actor") or {}
    persona = row.get("persona") or {}
    return {
        "id": str(row.get("id")),
        "actor_id": str(row.get("actor_id")),
        "actor_display_name": actor.get("display_name"),
        "actor_type": actor.get("actor_type"),
        "persona_key": row.get("persona_key"),
        "persona_label": persona.get("label"),
        "persona_description": persona.get("description"),
        "effect": row.get("effect"),
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _get_data_access_row(session: Session, access_id: uuid.UUID) -> Mapping[str, Any] | None:
    stmt = sa.select(
        models.data_domain_access.c.id,
        models.data_domain_access.c.actor_id,
        models.data_domain_access.c.data_domain_id,
        models.data_domain_access.c.effect,
        models.data_domain_access.c.created_at,
    ).where(models.data_domain_access.c.id == access_id)
    row = session.execute(stmt).mappings().first()
    if not row:
        return None
    actor_uuid = _ensure_uuid(row.get("actor_id"))
    actor_map = _load_actor_display_map(session, [actor_uuid])
    username_map = _load_usernames_by_actor(session, [actor_uuid])
    domain_map = _load_domain_map(session, [_ensure_uuid(row.get("data_domain_id"))])
    enriched = dict(row)
    enriched["actor"] = actor_map.get(actor_uuid)
    enriched["actor_username"] = username_map.get(actor_uuid)
    enriched["domain"] = domain_map.get(_ensure_uuid(row.get("data_domain_id")))
    return enriched


def _get_data_access_id(session: Session, actor_id: uuid.UUID, domain_id: uuid.UUID) -> uuid.UUID | None:
    row = (
        session.execute(
            sa.select(models.data_domain_access.c.id).where(
                models.data_domain_access.c.actor_id == actor_id,
                models.data_domain_access.c.data_domain_id == domain_id,
            )
        )
        .scalars()
        .first()
    )
    return _ensure_uuid(row)


def _get_persona_access_row(session: Session, access_id: uuid.UUID) -> Mapping[str, Any] | None:
    stmt = sa.select(
        models.persona_access.c.id,
        models.persona_access.c.actor_id,
        models.persona_access.c.persona_key,
        models.persona_access.c.effect,
        models.persona_access.c.created_at,
    ).where(models.persona_access.c.id == access_id)
    row = session.execute(stmt).mappings().first()
    if not row:
        return None
    actor_map = _load_actor_display_map(session, [_ensure_uuid(row.get("actor_id"))])
    persona_map = _load_persona_map(session, [row.get("persona_key")])
    enriched = dict(row)
    enriched["actor"] = actor_map.get(_ensure_uuid(row.get("actor_id")))
    persona_key = _sanitize_persona_key(row.get("persona_key"))
    enriched["persona"] = persona_map.get(persona_key)
    return enriched


def _get_persona_access_id(session: Session, actor_id: uuid.UUID, persona_key: str) -> uuid.UUID | None:
    normalized = _sanitize_persona_key(persona_key)
    row = (
        session.execute(
            sa.select(models.persona_access.c.id).where(
                models.persona_access.c.actor_id == actor_id,
                models.persona_access.c.persona_key == normalized,
            )
        )
        .scalars()
        .first()
    )
    return _ensure_uuid(row)

def _admin_error(status_code: int, reason: str, *, error: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"ok": False, "error": error, "reason": reason})


def _admin_ok(**payload: Any) -> dict[str, Any]:
    body = {"ok": True}
    body.update(payload)
    return body


def _integrity_error_code(exc: sa_exc.IntegrityError) -> str | None:
    origin = getattr(exc, "orig", None)
    if not origin:
        return None
    return getattr(origin, "pgcode", None) or getattr(origin, "sqlstate", None)


def _is_unique_violation(exc: sa_exc.IntegrityError) -> bool:
    code = _integrity_error_code(exc)
    if code == "23505":
        return True
    message = str(exc).lower()
    return "duplicate" in message or "uq_users_username" in message


def _is_foreign_key_violation(exc: sa_exc.IntegrityError) -> bool:
    code = _integrity_error_code(exc)
    if code == "23503":
        return True
    message = str(exc).lower()
    return "fk_users_actor_id" in message or "foreign key" in message


def _record_admin_audit(
    session: Session,
    *,
    admin_actor: str,
    action: str,
    obj_type: str,
    obj_id: str,
    data: dict[str, Any],
) -> None:
    payload = dict(data)
    payload["admin_actor"] = admin_actor
    session.execute(
        sa.insert(models.audit_log).values(
            tenant_id=ADMIN_AUDIT_TENANT,
            actor=admin_actor,
            action=action,
            obj_type=obj_type,
            obj_id=obj_id,
            data=payload,
        )
    )


def _get_actor_row(session: Session, actor_id: uuid.UUID) -> Mapping[str, Any] | None:
    stmt = sa.select(
        models.actors.c.actor_id,
        models.actors.c.actor_type,
        models.actors.c.display_name,
        models.actors.c.created_at,
    ).where(models.actors.c.actor_id == actor_id)
    return session.execute(stmt).mappings().first()


def _get_user_row(session: Session, user_id: uuid.UUID) -> Mapping[str, Any] | None:
    stmt = sa.select(
        models.users.c.id,
        models.users.c.username,
        models.users.c.actor_id,
        models.users.c.created_at,
    ).where(models.users.c.id == user_id)
    return session.execute(stmt).mappings().first()


def _get_permission_row(session: Session, permission_id: int) -> Mapping[str, Any] | None:
    stmt = sa.select(
        models.tool_permissions.c.id,
        models.tool_permissions.c.actor_id,
        models.tool_permissions.c.tool_name,
        models.tool_permissions.c.effect,
        models.tool_permissions.c.created_at,
    ).where(models.tool_permissions.c.id == permission_id)
    return session.execute(stmt).mappings().first()


def _get_job_route_row(session: Session, job_type: str) -> Mapping[str, Any] | None:
    stmt = sa.select(
        models.job_tool_router.c.job_type,
        models.job_tool_router.c.tool_name,
        models.job_tool_router.c.route_kind,
        models.job_tool_router.c.pipeline_name,
        models.job_tool_router.c.enabled,
        models.job_tool_router.c.created_at,
        models.job_tool_router.c.updated_at,
    ).where(models.job_tool_router.c.job_type == job_type)
    return session.execute(stmt).mappings().first()


def _activate_policy_version_record(
    session: Session,
    *,
    policy_uuid: uuid.UUID,
    version: int,
    admin_actor: str,
) -> dict[str, Any]:
    policy_row = (
        session.execute(sa.select(models.policies.c.id, models.policies.c.key).where(models.policies.c.id == policy_uuid))
        .mappings()
        .first()
    )
    if not policy_row:
        raise PolicyActivationError("policy_not_found")
    target_row = (
        session.execute(
            sa.select(models.policy_versions.c.id, models.policy_versions.c.version)
            .where(models.policy_versions.c.policy_id == policy_uuid)
            .where(models.policy_versions.c.version == version)
            .limit(1)
        )
        .mappings()
        .first()
    )
    if not target_row:
        raise PolicyActivationError("version_not_found")
    current_row = (
        session.execute(
            sa.select(models.policy_versions.c.id, models.policy_versions.c.version)
            .where(models.policy_versions.c.policy_id == policy_uuid)
            .where(models.policy_versions.c.is_active.is_(True))
            .limit(1)
        )
        .mappings()
        .first()
    )
    session.execute(
        sa.update(models.policy_versions)
        .where(models.policy_versions.c.policy_id == policy_uuid)
        .values(is_active=False)
    )
    session.execute(
        sa.update(models.policy_versions)
        .where(models.policy_versions.c.id == target_row["id"])
        .values(is_active=True)
    )
    _record_admin_audit(
        session,
        admin_actor=admin_actor,
        action="policy_version_activated",
        obj_type="policy",
        obj_id=str(policy_uuid),
        data={
            "policy_key": policy_row["key"],
            "new_version": target_row["version"],
            "new_version_id": str(target_row["id"]),
            "old_version": current_row["version"] if current_row else None,
            "old_version_id": str(current_row["id"]) if current_row else None,
        },
    )
    return {
        "policy_id": str(policy_uuid),
        "policy_key": policy_row["key"],
        "version": version,
        "new_version_id": str(target_row["id"]),
        "old_version": current_row["version"] if current_row else None,
        "old_version_id": str(current_row["id"]) if current_row else None,
    }


def _pipeline_overview_query() -> sa.Select[tuple[Any, ...]]:
    return (
        sa.select(
            models.pipelines.c.id,
            models.pipelines.c.name,
            models.pipelines.c.description,
            models.pipelines.c.enabled,
            models.pipelines.c.created_at,
            sa.func.count(models.pipeline_steps.c.id).label("step_count"),
        )
        .outerjoin(models.pipeline_steps, models.pipeline_steps.c.pipeline_id == models.pipelines.c.id)
        .group_by(
            models.pipelines.c.id,
            models.pipelines.c.name,
            models.pipelines.c.description,
            models.pipelines.c.enabled,
            models.pipelines.c.created_at,
        )
    )


def _load_pipeline_overview(session: Session) -> list[Mapping[str, Any]]:
    stmt = _pipeline_overview_query().order_by(models.pipelines.c.name.asc())
    return session.execute(stmt).mappings().all()


def _tool_exists(session: Session, tool_name: str) -> bool:
    stmt = sa.select(models.tools.c.name).where(models.tools.c.name == tool_name)
    row = session.execute(stmt).first()
    return row is not None


def _pipeline_exists(session: Session, pipeline_name: str) -> bool:
    stmt = sa.select(models.pipelines.c.name).where(models.pipelines.c.name == pipeline_name)
    row = session.execute(stmt).first()
    return row is not None


class AdminActorCreate(BaseModel):
    actor_type: str
    display_name: str | None = None

    @field_validator("actor_type")
    @classmethod
    def _actor_type(cls, value: str) -> str:
        return _normalize_actor_type(value)


class AdminActorUpdate(BaseModel):
    actor_type: str | None = None
    display_name: str | None = None

    @field_validator("actor_type")
    @classmethod
    def _actor_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_actor_type(value)


class AdminUserCreate(BaseModel):
    username: str
    password: str
    actor_id: uuid.UUID

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        return _clean_username(value)

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("password_required")
        return cleaned


class AdminUserUpdate(BaseModel):
    password: str | None = None
    actor_id: uuid.UUID | None = None

    @field_validator("password")
    @classmethod
    def _password(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("password_required")
        return cleaned


class AdminToolPermissionCreate(BaseModel):
    actor_id: uuid.UUID
    tool_name: str
    effect: str

    @field_validator("tool_name")
    @classmethod
    def _tool_name(cls, value: str) -> str:
        return _normalize_tool_name(value)

    @field_validator("effect")
    @classmethod
    def _effect(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        if normalized not in _ADMIN_EFFECT_VALUES:
            raise ValueError("invalid_effect")
        return normalized


class AdminToolPermissionUpdate(BaseModel):
    effect: str

    @field_validator("effect")
    @classmethod
    def _effect(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        if normalized not in _ADMIN_EFFECT_VALUES:
            raise ValueError("invalid_effect")
        return normalized


class DataDomainCreate(BaseModel):
    key: str
    description: str | None = None

    @field_validator("key")
    @classmethod
    def _domain_key(cls, value: str) -> str:
        normalized = _normalize_data_domain_key(value)
        if not normalized:
            raise ValueError("domain_key_required")
        return normalized


class DataDomainAccessCreate(BaseModel):
    actor_id: uuid.UUID
    data_domain_id: uuid.UUID
    effect: str = DATA_DOMAIN_ALLOW_EFFECT

    @field_validator("effect")
    @classmethod
    def _effect(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        if normalized != DATA_DOMAIN_ALLOW_EFFECT:
            raise ValueError("invalid_effect")
        return normalized


class PersonaAccessCreate(BaseModel):
    actor_id: uuid.UUID
    persona_key: str
    effect: str = DATA_DOMAIN_ALLOW_EFFECT

    @field_validator("persona_key")
    @classmethod
    def _persona_key(cls, value: str) -> str:
        cleaned = (value or "").strip().lower()
        if not cleaned:
            raise ValueError("persona_key_required")
        return cleaned

    @field_validator("effect")
    @classmethod
    def _effect(cls, value: str) -> str:
        normalized = (value or "").strip().lower()
        if normalized != DATA_DOMAIN_ALLOW_EFFECT:
            raise ValueError("invalid_effect")
        return normalized

class AdminJobRouteCreate(BaseModel):
    job_type: str
    route_kind: str = "tool"
    tool_name: str | None = None
    pipeline_name: str | None = None
    enabled: bool = True

    @field_validator("job_type")
    @classmethod
    def _job_type(cls, value: str) -> str:
        return _normalize_job_type(value)

    @field_validator("route_kind")
    @classmethod
    def _route_kind(cls, value: str) -> str:
        return _normalize_route_kind(value)

    @field_validator("tool_name")
    @classmethod
    def _tool_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_tool_name(value)

    @field_validator("pipeline_name")
    @classmethod
    def _pipeline_name(cls, value: str | None) -> str | None:
        return _normalize_pipeline_name(value)

    @model_validator(mode="after")
    def _validate_target(self) -> "AdminJobRouteCreate":
        if self.route_kind == "tool":
            if not self.tool_name:
                raise ValueError("tool_name_required")
            self.pipeline_name = None
        else:
            if not self.pipeline_name:
                raise ValueError("pipeline_name_required")
            self.tool_name = None
        return self


class AdminJobRouteUpdate(BaseModel):
    route_kind: str | None = None
    tool_name: str | None = None
    pipeline_name: str | None = None
    enabled: bool | None = None

    @field_validator("route_kind")
    @classmethod
    def _route_kind(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_route_kind(value)

    @field_validator("tool_name")
    @classmethod
    def _tool_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_tool_name(value)

    @field_validator("pipeline_name")
    @classmethod
    def _pipeline_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_pipeline_name(value)

def _fallback_actor_id(tenant_id: str, source: str) -> str:
    normalized_tenant = tenant_id.strip() or "tenant"
    normalized_source = source.strip() or "client"
    return f"{normalized_source}@{normalized_tenant}"


def _sanitize_upload_filename(filename: str | None) -> str:
    """
    Keep uploads on a single path component, strip control chars, and cap length.
    """
    candidate = (filename or "upload.bin").replace("\x00", "")
    name = Path(candidate).name  # drops any path components
    if not name or name in {".", ".."}:
        name = "upload.bin"
    if len(name) > CHAT_UPLOAD_MAX_FILENAME_LENGTH:
        suffix = Path(name).suffix
        stem = Path(name).stem
        room = CHAT_UPLOAD_MAX_FILENAME_LENGTH - len(suffix)
        if room <= 0:
            name = name[:CHAT_UPLOAD_MAX_FILENAME_LENGTH]
        else:
            name = f"{stem[:room]}{suffix}"
    return name


def _ensure_path_inside_chat_upload_dir(candidate: Path) -> None:
    resolved = candidate.resolve()
    try:
        resolved.relative_to(CHAT_UPLOAD_DIR)
    except ValueError as exc:
        raise ChatUploadPathError(f"{candidate} escapes {CHAT_UPLOAD_DIR}") from exc


def _chat_file_paths(domain_key: str, stored_name: str) -> tuple[Path, Path]:
    normalized_domain = _normalize_data_domain_key(domain_key)
    base = CHAT_UPLOAD_DIR / normalized_domain
    quarantine = base / "quarantine" / stored_name
    vetted = base / "vetted" / stored_name
    _ensure_path_inside_chat_upload_dir(quarantine)
    _ensure_path_inside_chat_upload_dir(vetted)
    return quarantine, vetted


def _move_chat_file(source: Path, destination: Path) -> None:
    """
    Move a file onto destination with idempotent semantics suitable for retries.
    """
    if source == destination:
        logger.debug("chat_file_move_noop_same_path", path=str(source))
        return
    _ensure_path_inside_chat_upload_dir(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_exists = source.exists()
    destination_exists = destination.exists()
    if not source_exists and destination_exists:
        logger.info(
            "chat_file_move_target_already_present",
            source=str(source),
            destination=str(destination),
        )
        return
    if not source_exists and not destination_exists:
        logger.error(
            "chat_file_move_missing",
            source=str(source),
            destination=str(destination),
        )
        raise FileNotFoundError(f"{source} is missing and {destination} does not exist")
    if destination_exists:
        try:
            source_stat = source.stat()
        except FileNotFoundError:
            logger.warning(
                "chat_file_move_source_disappeared",
                source=str(source),
                destination=str(destination),
            )
            raise FileNotFoundError(f"{source} disappeared during move")
        dest_stat = destination.stat()
        identical = False
        if source_stat.st_size == dest_stat.st_size:
            try:
                identical = filecmp.cmp(source, destination, shallow=False)
            except OSError:
                identical = False
        if identical:
            logger.info(
                "chat_file_move_duplicate_clean",
                source=str(source),
                destination=str(destination),
            )
            try:
                source.unlink()
            except FileNotFoundError:
                pass
            return
        logger.error(
            "chat_file_move_destination_conflict",
            source=str(source),
            destination=str(destination),
            source_size=source_stat.st_size,
            destination_size=dest_stat.st_size,
        )
        raise FileExistsError(f"{destination} already exists with different content")
    try:
        os.replace(source, destination)
        logger.info(
            "chat_file_move_completed",
            source=str(source),
            destination=str(destination),
        )
        return
    except OSError as exc:
        if exc.errno not in {errno.EXDEV, errno.EACCES, errno.EPERM, errno.ETXTBSY}:
            logger.error(
                "chat_file_move_failed",
                source=str(source),
                destination=str(destination),
                error=str(exc),
            )
            raise
        logger.warning(
            "chat_file_move_fallback_copy",
            source=str(source),
            destination=str(destination),
            error=str(exc),
        )
    shutil.copy2(source, destination)
    try:
        os.unlink(source)
    except FileNotFoundError:
        pass
    logger.info(
        "chat_file_move_copy_cleanup_completed",
        source=str(source),
        destination=str(destination),
    )

def _build_ingest_actor(payload: IngestRequest) -> ActorEnvelope:
    return build_actor_envelope(
        actor_id=payload.actor_id,
        actor_type=payload.actor_type,
        source=payload.source,
        tenant_id=payload.tenant_id,
        fallback_actor_id=_fallback_actor_id(payload.tenant_id, payload.source),
    )


def _detect_mime(upload: UploadFile) -> str:
    if upload.content_type and upload.content_type != "application/octet-stream":
        return upload.content_type

    if upload.filename:
        guessed, _ = mimetypes.guess_type(upload.filename)
        if guessed:
            return guessed
    return "application/octet-stream"


def _format_generated_at(value: Any) -> tuple[str, str]:
    """
    Returns a compact timestamp for UI while keeping the original ISO string for tooltips.
    """
    if isinstance(value, datetime):
        dt = value
    else:
        dt = None
        raw = str(value)
        if raw:
            normalized = raw.replace("Z", "+00:00")
            try:
                dt = datetime.fromisoformat(normalized)
            except ValueError:
                dt = None

    if not dt:
        compact = str(value)
        return compact, compact

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)

    iso_value = dt.isoformat().replace("+00:00", "Z")
    compact_value = dt.strftime("%d.%m.%Y %H:%M:%S UTC")
    return iso_value, compact_value


def _fetch_dashboard_metrics() -> dict[str, Any] | None:
    queue_overview = get_queue_overview(SessionLocal, models.jobs)
    session: Session = SessionLocal()
    try:
        row = session.execute(sa.text("SELECT * FROM kpi_realtime")).mappings().first()
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("dashboard_metrics_query_failed", error=str(exc))
        return None
    finally:
        session.close()

    if not row:
        return None

    iso_generated_at, compact_generated_at = _format_generated_at(row["generated_at"])
    queue_entries = _parse_queue_entries(row.get("queue_depth_by_tenant"), queue_overview.serialize_top_tenants())
    queue_depth_total = _coerce_int(row.get("queue_depth_total"), queue_overview.queue_depth_total) or 0
    oldest_pending_age = _coerce_int(row.get("oldest_pending_age_seconds"), queue_overview.oldest_pending_age_seconds)

    return {
        "generated_at": compact_generated_at,
        "generated_at_iso": iso_generated_at,
        "ingest_1h": row["ingest_1h"],
        "quarantine_1h": row["quarantine_1h"],
        "p95_ms": float(row["p95_ms"]),
        "p95_overall_ms": float(row.get("p95_overall_ms") or 0.0),
        "decided_1h": row["decided_1h"],
        "errors_1h": row["errors_1h"],
        "queue_depth_total": queue_depth_total,
        "queue_depth_by_tenant": queue_entries,
        "oldest_pending_age_seconds": oldest_pending_age,
    }


def _queue_payload_for_status(row: dict[str, Any] | None, overview: QueueOverview) -> tuple[int, list[QueueTenant], int | None]:
    fallback_entries = overview.serialize_top_tenants()
    row_entries = None
    if row:
        row_entries = row.get("queue_depth_by_tenant")
    queue_entries = _parse_queue_entries(row_entries, fallback_entries)
    tenants = _build_queue_tenants(queue_entries)
    if not tenants and fallback_entries:
        tenants = _build_queue_tenants(fallback_entries)

    queue_total = _coerce_int(row.get("queue_depth_total") if row else None, overview.queue_depth_total) or 0
    oldest_age = _coerce_int(row.get("oldest_pending_age_seconds") if row else None, overview.oldest_pending_age_seconds)
    return queue_total, tenants, oldest_age


def _recent_document_ids(session: Session, limit: int) -> list[uuid.UUID]:
    stmt = (
        sa.select(
            models.audit_log.c.obj_id,
            models.audit_log.c.created_at,
            models.audit_log.c.action,
            models.audit_log.c.obj_type,
        )
        .order_by(models.audit_log.c.created_at.desc())
        .limit(limit * 20)
    )
    rows = session.execute(stmt).mappings().all()
    filtered = [
        row
        for row in rows
        if (row.get("obj_type") == "document" and (row.get("action") or "").strip() in _RECENT_DOC_ACTIONS)
    ]
    fallback_ts = datetime.min.replace(tzinfo=timezone.utc)
    ordered_rows = sorted(filtered, key=lambda row: row.get("created_at") or fallback_ts, reverse=True)
    unique: list[uuid.UUID] = []
    seen: set[str] = set()
    for row in ordered_rows:
        obj_id = (row.get("obj_id") or "").strip()
        if not obj_id or obj_id in seen:
            continue
        try:
            doc_uuid = uuid.UUID(obj_id)
        except ValueError:
            continue
        seen.add(obj_id)
        unique.append(doc_uuid)
        if len(unique) >= limit:
            break
    return unique


def _fallback_recent_doc_ids(session: Session, limit: int) -> list[uuid.UUID]:
    rows = (
        session.execute(
            sa.select(models.documents.c.id)
            .order_by(models.documents.c.created_at.desc())
            .limit(limit)
        )
        .mappings()
        .all()
    )
    doc_ids: list[uuid.UUID] = []
    for row in rows:
        value = row.get("id")
        if isinstance(value, uuid.UUID):
            doc_ids.append(value)
            continue
        try:
            doc_ids.append(uuid.UUID(str(value)))
        except (TypeError, ValueError):
            continue
    return doc_ids


def _fetch_recent_documents(limit: int = 10) -> list[dict[str, Any]]:
    safe_limit = max(1, limit)
    session: Session = SessionLocal()
    try:
        doc_ids = _recent_document_ids(session, safe_limit)
        if not doc_ids:
            doc_ids = _fallback_recent_doc_ids(session, safe_limit)
        if not doc_ids:
            return []
        size_subquery = (
            sa.select(sa.func.octet_length(models.document_blobs.c.content))
            .where(models.document_blobs.c.doc_id == models.documents.c.id)
            .scalar_subquery()
        )
        stmt = sa.select(
            models.documents.c.id,
            models.documents.c.created_at,
            models.documents.c.status,
            models.documents.c.reason_code,
            models.documents.c.mime,
            sa.func.coalesce(size_subquery, 0).label("size"),
        )
        if len(doc_ids) == 1:
            stmt = stmt.where(models.documents.c.id == doc_ids[0])
        else:
            conditions = [models.documents.c.id == doc_id for doc_id in doc_ids]
            stmt = stmt.where(sa.or_(*conditions))
        rows = session.execute(stmt).mappings().all()
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("recent_documents_query_failed", error=str(exc))
        return []
    finally:
        session.close()

    row_by_id = {row["id"]: row for row in rows}
    documents: list[dict[str, Any]] = []
    for doc_id in doc_ids:
        row = row_by_id.get(doc_id)
        if not row:
            continue
        created_at = row["created_at"]
        documents.append(
            {
                "id": str(row["id"]),
                "created_at": created_at.strftime("%Y-%m-%d %H:%M:%S") if isinstance(created_at, datetime) else str(created_at),
                "status": row["status"],
                "reason_code": row["reason_code"],
                "mime": row["mime"],
                "size": int(row["size"] or 0),
            }
        )
    return documents


def _fetch_recent_chat_files(limit: int = 10) -> list[dict[str, Any]]:
    safe_limit = max(1, limit)
    session: Session = SessionLocal()
    try:
        rows = (
            session.execute(
                sa.select(
                    models.chat_files.c.id,
                    models.chat_files.c.created_at,
                    models.chat_files.c.original_name,
                    models.chat_files.c.mime_type,
                    models.chat_files.c.size_bytes,
                    models.chat_files.c.vet_status,
                    models.chat_files.c.vet_reason,
                    models.chat_files.c.vet_trace_id,
                    models.chat_files.c.data_domain_id,
                    models.users.c.username,
                )
                .select_from(
                    models.chat_files.outerjoin(
                        models.users, models.users.c.actor_id == models.chat_files.c.owner_actor_id
                    )
                )
                .order_by(models.chat_files.c.created_at.desc())
                .limit(safe_limit)
            )
            .mappings()
            .all()
        )
        items = [dict(row) for row in rows]
        _populate_data_domain_fields(session, items)
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("recent_chat_files_query_failed", error=str(exc))
        return []
    finally:
        session.close()
    chat_files: list[dict[str, Any]] = []
    for item in items:
        chat_files.append(
            {
                "id": str(item.get("id")),
                "created_at": _serialize_timestamp(item.get("created_at")),
                "original_name": item.get("original_name"),
                "mime_type": item.get("mime_type"),
                "size_bytes": int(item.get("size_bytes") or 0),
                "vet_status": item.get("vet_status"),
                "vet_reason": item.get("vet_reason"),
                "vet_trace_id": str(item.get("vet_trace_id")) if item.get("vet_trace_id") else None,
                "data_domain_key": item.get("data_domain_key") or DEFAULT_DATA_DOMAIN_KEY,
                "username": item.get("username"),
            }
        )
    return chat_files


async def _fetch_queue_stats() -> dict[str, Any] | None:
    async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
        return await _svarok_get(client, "/jobs/stats", headers=_ops_headers())


def _parse_queue_entries(value: Any, fallback: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(value, list):
        entries = [entry for entry in value if isinstance(entry, dict)]
        if entries:
            return entries
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            decoded = None
        if isinstance(decoded, list):
            entries = [entry for entry in decoded if isinstance(entry, dict)]
            if entries:
                return entries
    return fallback


def _build_queue_tenants(entries: list[dict[str, Any]]) -> list[QueueTenant]:
    tenants: list[QueueTenant] = []
    for entry in entries:
        try:
            tenant_id = str(entry.get("tenant_id") or "unknown")
            pending = int(entry.get("pending") or 0)
            leased = int(entry.get("leased") or 0)
            total = int(entry.get("total") or (pending + leased))
        except (TypeError, ValueError):
            continue
        tenants.append(QueueTenant(tenant_id=tenant_id, pending=pending, leased=leased, total=total))
    return tenants


def _coerce_int(value: Any, default: int | None = None) -> int | None:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _queue_header_snapshot(tenant_id: str) -> QueueHeaderMetrics:
    try:
        return get_queue_header_metrics(SessionLocal, models.jobs, models.audit_log, tenant_id)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("queue_header_metrics_failed", tenant_id=tenant_id, error=str(exc))
        return QueueHeaderMetrics(tenant_pending=0, processing_rate_eps=None, eta_seconds=-1)


def make_ingest_response(
    status: str,
    trace_id: str,
    depth: int,
    eta_seconds: int | None,
    *,
    status_code: int,
    extra_headers: dict[str, str] | None = None,
    extra_body: dict[str, Any] | None = None,
) -> JSONResponse:
    headers = dict(extra_headers or {})
    eta_value = eta_seconds if eta_seconds is not None else -1
    headers["X-Queue-Depth"] = str(depth)
    headers["X-Queue-ETA"] = str(eta_value)
    headers["X-Trace-Id"] = trace_id
    body = {"status": status, "trace_id": trace_id}
    if extra_body:
        body.update(extra_body)
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def _throttled_response(error: IngestThrottledError, tenant_id: str) -> JSONResponse:
    trace_id = str(uuid.uuid4())
    metrics = _queue_header_snapshot(tenant_id)
    headers = {"Retry-After": str(error.retry_after)}
    return make_ingest_response(
        status="throttled",
        trace_id=trace_id,
        depth=metrics.tenant_pending,
        eta_seconds=metrics.eta_seconds,
        status_code=429,
        extra_headers=headers,
    )


async def _svarok_get(
    client: httpx.AsyncClient,
    path: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> dict[str, Any] | None:
    try:
        response = await client.get(path, params=params, headers=headers)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        logger.warning(
            "svarok_get_failed",
            path=path,
            status=exc.response.status_code,
            detail=exc.response.text[:200],
        )
    except Exception as exc:  # pragma: no cover - network edge
        logger.warning("svarok_get_error", path=path, error=str(exc))
    return None


def _response_detail(response: httpx.Response | None) -> str:
    if response is None:
        return ""
    detail_text = ""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        for key in ("detail", "message", "error", "reason"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                detail_text = value.strip()
                break
        if not detail_text:
            text_candidates = [str(value).strip() for value in payload.values() if isinstance(value, str)]
            if text_candidates:
                detail_text = text_candidates[0]
    if not detail_text:
        detail_text = (response.text or "").strip()
    return detail_text[:200]


async def _svarok_post(
    client: httpx.AsyncClient,
    path: str,
    params: dict[str, Any] | None = None,
    json_payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        response = await client.post(path, params=params, json=json_payload, headers=headers)
        response.raise_for_status()
        if response.content:
            return response.json(), None
        return {}, None
    except httpx.HTTPStatusError as exc:
        detail_text = _response_detail(exc.response)
        logger.warning(
            "svarok_post_failed",
            path=path,
            status=exc.response.status_code,
            detail=detail_text or (exc.response.text[:200] if exc.response else ""),
        )
        message = f"Svarok вернул {exc.response.status_code}"
        if detail_text:
            message = f"{message}: {detail_text}"
        return None, message
    except Exception as exc:  # pragma: no cover - edge
        logger.warning("svarok_post_error", path=path, error=str(exc))
        return None, "Svarok недоступен"


def _redirect_with_flash(message: str, level: str) -> RedirectResponse:
    query = urlencode({"flash": message, "level": level})
    return RedirectResponse(url=f"/jobs?{query}", status_code=303)


def _event_data_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(payload or {})
    examples = data.get("examples")
    if isinstance(examples, list):
        data["examples"] = examples[:5]
    return data


def _summarize_actor_domains(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for row in rows:
        actor_id = row.get("actor_id")
        if not actor_id:
            continue
        entry = summary.setdefault(
            actor_id,
            {
                "actor_id": actor_id,
                "actor_display_name": row.get("actor_display_name") or row.get("actor_id"),
                "actor_username": row.get("actor_username"),
                "actor_type": row.get("actor_type"),
                "domains": [],
            },
        )
        username = row.get("actor_username")
        if username and not entry.get("actor_username"):
            entry["actor_username"] = username
        domain_key = row.get("data_domain_key")
        if domain_key and domain_key not in entry["domains"]:
            entry["domains"].append(domain_key)
    return list(summary.values())


def _ops_page_context(
    summary: dict[str, Any] | None,
    form: dict[str, Any],
    *,
    result: dict[str, Any] | None = None,
    result_action: str | None = None,
    error: str | None = None,
    pipelines: list[dict[str, Any]] | None = None,
    job_routes: list[dict[str, Any]] | None = None,
    policies: list[dict[str, Any]] | None = None,
    data_domains: list[dict[str, Any]] | None = None,
    data_domain_access: list[dict[str, Any]] | None = None,
    blocked_threats: list[dict[str, Any]] | None = None,
    llm_mode: str | None = None,
    personas: list[dict[str, Any]] | None = None,
    persona_access: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "summary": summary,
        "form": form,
        "result": result,
        "result_action": result_action,
        "error": error,
        "max_limit": _OPS_MAX_LIMIT,
        "ops_ready": bool((ADMIN_TOKEN or "").strip()),
        "pipelines": pipelines or [],
        "job_routes": job_routes or [],
        "policies": policies or [],
        "data_domains": data_domains or [],
        "data_domain_access": data_domain_access or [],
        "data_domain_access_summary": _summarize_actor_domains(data_domain_access or []),
        "blocked_threats": blocked_threats or [],
        "llm_mode": llm_mode or _get_llm_mode_from_env(),
        "chat_personas": personas or [],
        "persona_access": persona_access or [],
        "chat_audit_event_types": sorted(_CHAT_AUDIT_EVENT_TYPES),
        "chat_audit_default_limit": _CHAT_AUDIT_LIMIT_DEFAULT,
        "default_persona_key": DEFAULT_CHAT_PERSONA_KEY,
        "chat_input_policy_preset": CHAT_INPUT_POLICY_PRESET,
        "chat_output_policy_preset": CHAT_OUTPUT_POLICY_PRESET,
        "file_vet_policy_preset": FILE_VET_POLICY_PRESET,
        "chat_policy_test_max_chars": CHAT_POLICY_TEST_MAX_TEXT_CHARS,
    }


async def _fetch_ops_summary(tenant: str | None = None) -> dict[str, Any] | None:
    params = {"tenant": tenant} if tenant else None
    async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
        return await _svarok_get(client, "/ops/queue", params=params, headers=_ops_headers())


def _fetch_pipelines_overview() -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        rows = _load_pipeline_overview(session)
        return [_serialize_pipeline(row) for row in rows]
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("ops_pipelines_query_failed", error=str(exc))
        return []
    finally:
        session.close()


def _fetch_policies_overview() -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        active_versions = (
            sa.select(
                models.policy_versions.c.policy_id,
                models.policy_versions.c.id.label("active_version_id"),
                models.policy_versions.c.version.label("active_version"),
            )
            .where(models.policy_versions.c.is_active.is_(True))
            .subquery()
        )
        stmt = (
            sa.select(
                models.policies.c.id,
                models.policies.c.key,
                models.policies.c.description,
                active_versions.c.active_version_id,
                active_versions.c.active_version,
            )
            .select_from(models.policies.outerjoin(active_versions, active_versions.c.policy_id == models.policies.c.id))
            .order_by(models.policies.c.key.asc())
        )
        rows = session.execute(stmt).mappings().all()
        return [_serialize_policy(row) for row in rows]
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("ops_policies_query_failed", error=str(exc))
        return []
    finally:
        session.close()


def _fetch_personas_overview() -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.chat_personas.c.key,
                models.chat_personas.c.label,
                models.chat_personas.c.description,
                models.chat_personas.c.system_prompt,
                models.chat_personas.c.input_policy_key,
                models.chat_personas.c.output_policy_key,
                models.chat_personas.c.file_policy_key,
                models.chat_personas.c.created_at,
            )
            .order_by(models.chat_personas.c.key.asc())
        )
        rows = session.execute(stmt).mappings().all()
        counts = _persona_session_counts(session)
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("ops_personas_query_failed", error=str(exc))
        return []
    finally:
        session.close()
    personas: list[dict[str, Any]] = []
    for row in rows:
        enriched = dict(row)
        enriched["session_count"] = counts.get(enriched["key"], 0)
        personas.append(_serialize_persona_row(enriched))
    return personas


def _fetch_persona_access_overview(limit: int = 50) -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.persona_access.c.id,
                models.persona_access.c.actor_id,
                models.persona_access.c.persona_key,
                models.persona_access.c.effect,
                models.persona_access.c.created_at,
            )
            .order_by(models.persona_access.c.created_at.desc())
            .limit(limit)
        )
        rows = session.execute(stmt).mappings().all()
        actor_map = _load_actor_display_map(session, [_ensure_uuid(row.get("actor_id")) for row in rows])
        persona_map = _load_persona_map(session, [row.get("persona_key") for row in rows])
        items: list[dict[str, Any]] = []
        for row in rows:
            enriched = dict(row)
            enriched["actor"] = actor_map.get(_ensure_uuid(row.get("actor_id")))
            persona_key_value = _sanitize_persona_key(row.get("persona_key"))
            enriched["persona"] = persona_map.get(persona_key_value)
            items.append(_serialize_persona_access(enriched))
        return items
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("ops_persona_access_query_failed", error=str(exc))
        return []
    finally:
        session.close()


def _fetch_data_domains_overview() -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        rows = (
            session.execute(
                sa.select(
                    models.data_domains.c.id,
                    models.data_domains.c.key,
                    models.data_domains.c.description,
                    models.data_domains.c.created_at,
                ).order_by(models.data_domains.c.key.asc())
            )
            .mappings()
            .all()
        )
        access_rows = session.execute(sa.select(models.data_domain_access.c.data_domain_id)).scalars().all()
        counts: dict[uuid.UUID, int] = {}
        for domain_id in access_rows:
            domain_uuid = _ensure_uuid(domain_id)
            if not domain_uuid:
                continue
            counts[domain_uuid] = counts.get(domain_uuid, 0) + 1
        payload: list[dict[str, Any]] = []
        for row in rows:
            enriched = dict(row)
            domain_uuid = _ensure_uuid(row.get("id"))
            enriched["actor_count"] = counts.get(domain_uuid, 0)
            payload.append(_serialize_data_domain(enriched))
        return payload
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("ops_data_domains_query_failed", error=str(exc))
        return []
    finally:
        session.close()


def _fetch_data_access_overview(limit: int = 10) -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.data_domain_access.c.id,
                models.data_domain_access.c.actor_id,
                models.data_domain_access.c.data_domain_id,
                models.data_domain_access.c.effect,
                models.data_domain_access.c.created_at,
            )
            .order_by(models.data_domain_access.c.created_at.desc())
            .limit(limit)
        )
        rows = session.execute(stmt).mappings().all()
        actor_ids = [_ensure_uuid(row.get("actor_id")) for row in rows]
        actor_map = _load_actor_display_map(session, actor_ids)
        username_map = _load_usernames_by_actor(session, actor_ids)
        domain_map = _load_domain_map(session, [_ensure_uuid(row.get("data_domain_id")) for row in rows])
        payload: list[dict[str, Any]] = []
        for row in rows:
            enriched = dict(row)
            actor_uuid = _ensure_uuid(row.get("actor_id"))
            enriched["actor"] = actor_map.get(actor_uuid)
            enriched["actor_username"] = username_map.get(actor_uuid)
            enriched["domain"] = domain_map.get(_ensure_uuid(row.get("data_domain_id")))
            payload.append(_serialize_data_domain_access(enriched))
        return payload
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("ops_data_access_query_failed", error=str(exc))
        return []
    finally:
        session.close()


def _serialize_blocked_threat(
    row: Mapping[str, Any],
    *,
    actor_map: Mapping[uuid.UUID, Mapping[str, Any]],
    username_map: Mapping[uuid.UUID, str],
) -> dict[str, Any]:
    actor_id = _ensure_uuid(row.get("owner_actor_id"))
    actor_row = actor_map.get(actor_id) if actor_id else None
    username = username_map.get(actor_id) if actor_id else None
    display_name = (actor_row or {}).get("display_name") or username
    if not display_name and actor_id:
        display_name = str(actor_id)
    file_id = row.get("id")
    return {
        "actor_id": str(actor_id) if actor_id else None,
        "actor_type": (actor_row or {}).get("actor_type"),
        "actor_display_name": display_name,
        "username": username,
        "file_id": str(file_id) if file_id else None,
        "file_name": row.get("original_name"),
        "file_mime": row.get("mime_type"),
        "file_size": row.get("size_bytes"),
        "threat_reason": row.get("vet_reason"),
        "policy_key": row.get("vet_policy_key"),
        "policy_version": row.get("vet_policy_version"),
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _fetch_blocked_threats(limit: int = 8) -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.chat_files.c.id,
                models.chat_files.c.owner_actor_id,
                models.chat_files.c.original_name,
                models.chat_files.c.mime_type,
                models.chat_files.c.size_bytes,
                models.chat_files.c.vet_reason,
                models.chat_files.c.vet_policy_key,
                models.chat_files.c.vet_policy_version,
                models.chat_files.c.created_at,
            )
            .where(models.chat_files.c.vet_status == "blocked")
            .order_by(models.chat_files.c.created_at.desc())
            .limit(limit)
        )
        rows = session.execute(stmt).mappings().all()
        actor_ids = [_ensure_uuid(row.get("owner_actor_id")) for row in rows]
        actor_map = _load_actor_display_map(session, actor_ids)
        username_map = _load_usernames_by_actor(session, actor_ids)
        return [
            _serialize_blocked_threat(row, actor_map=actor_map, username_map=username_map)
            for row in rows
        ]
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("ops_blocked_threats_query_failed", error=str(exc))
        return []
    finally:
        session.close()


def _fetch_job_routes_overview() -> list[dict[str, Any]]:
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.job_tool_router.c.job_type,
                models.job_tool_router.c.tool_name,
                models.job_tool_router.c.route_kind,
                models.job_tool_router.c.pipeline_name,
                models.job_tool_router.c.enabled,
                models.job_tool_router.c.created_at,
                models.job_tool_router.c.updated_at,
            )
            .order_by(models.job_tool_router.c.job_type.asc())
        )
        rows = session.execute(stmt).mappings().all()
        return [_serialize_job_route(row) for row in rows]
    except sa_exc.SQLAlchemyError as exc:
        logger.warning("ops_job_routes_query_failed", error=str(exc))
        return []
    finally:
        session.close()


def _lookup_doc_uuid(session: Session, trace_uuid: uuid.UUID) -> uuid.UUID:
    job_row = (
        session.execute(
            sa.select(models.jobs.c.doc_id)
            .where(models.jobs.c.trace_id == trace_uuid)
            .order_by(models.jobs.c.id.desc())
            .limit(1)
        )
        .mappings()
        .first()
    )
    return (job_row or {}).get("doc_id") or trace_uuid


def _resolve_doc_id_from_trace(trace_id: str) -> str:
    trace_value = trace_id.strip()
    if not trace_value:
        raise HTTPException(status_code=400, detail="trace_id_required")
    try:
        trace_uuid = uuid.UUID(trace_value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="trace_id_invalid") from exc

    session: Session = SessionLocal()
    try:
        doc_uuid = _lookup_doc_uuid(session, trace_uuid)
    finally:
        session.close()

    return str(doc_uuid)


def _load_replay_payload(trace_id: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        trace_uuid = uuid.UUID(trace_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Trace ID имеет неверный формат") from exc

    session: Session = SessionLocal()
    try:
        doc_uuid = _lookup_doc_uuid(session, trace_uuid)

        events = (
            session.execute(
                sa.select(
                    models.audit_log.c.action,
                    models.audit_log.c.actor,
                    models.audit_log.c.data,
                    models.audit_log.c.created_at,
                )
                .where(models.audit_log.c.obj_id == trace_id)
                .order_by(models.audit_log.c.created_at.asc())
            )
            .mappings()
            .all()
        )
        doc_row = (
            session.execute(
                sa.select(
                    models.documents.c.id,
                    models.documents.c.status,
                    models.documents.c.risk_score,
                    models.documents.c.reason_code,
                    models.documents.c.explanation,
                    models.documents.c.highlights,
                ).where(models.documents.c.id == doc_uuid)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()

    if not events and not doc_row:
        raise HTTPException(status_code=404, detail=f"Trace {trace_id} не найден")

    doc_payload = None
    if doc_row:
        doc_payload = {
            "id": str(doc_row["id"]),
            "status": doc_row["status"],
            "risk_score": doc_row["risk_score"],
            "reason_code": doc_row["reason_code"],
            "explanation": doc_row["explanation"],
            "highlights": limit_highlights(doc_row["highlights"]),
        }

    event_payload: list[dict[str, Any]] = []
    for row in events:
        event_payload.append(
            {
                "action": row["action"],
                "actor": row["actor"],
                "created_at": row["created_at"].isoformat(),
                "data": _event_data_payload(row["data"]),
            }
        )
    return doc_payload, event_payload


@app.get("/admin/actors")
async def admin_list_actors(
    request: Request,
    actor_type: str | None = Query(default=None),
    limit: int = Query(default=_ADMIN_LIMIT_DEFAULT, ge=1, le=_ADMIN_LIMIT_MAX),
    offset: int = Query(default=0, ge=0),
):
    ensure_admin(request)
    normalized_type: str | None = None
    if actor_type:
        try:
            normalized_type = _normalize_actor_type(actor_type)
        except ValueError:
            return _admin_error(400, "invalid_actor_type", error="bad_request")
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.actors.c.actor_id,
                models.actors.c.actor_type,
                models.actors.c.display_name,
                models.actors.c.created_at,
            )
            .order_by(models.actors.c.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if normalized_type:
            stmt = stmt.where(models.actors.c.actor_type == normalized_type)
        rows = session.execute(stmt).mappings().all()
        items = [_serialize_actor(row) for row in rows]
        return _admin_ok(items=items)
    finally:
        session.close()


@app.post("/admin/actors")
async def admin_create_actor(request: Request, payload: AdminActorCreate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    actor_id = uuid.uuid4()
    display_name = _clean_display_name(payload.display_name)
    session: Session = SessionLocal()
    try:
        session.execute(
            sa.insert(models.actors).values(
                actor_id=actor_id,
                actor_type=payload.actor_type,
                display_name=display_name,
            )
        )
        default_binding_id = _ensure_default_domain_binding(session, actor_id)
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="admin_actor_created",
            obj_type="actor",
            obj_id=str(actor_id),
            data={
                "actor_id": str(actor_id),
                "actor_type": payload.actor_type,
                "display_name": display_name,
            },
        )
        if default_binding_id:
            _record_admin_audit(
                session,
                admin_actor=admin_actor,
                action="data_domain_access_granted",
                obj_type="data_domain_access",
                obj_id=str(default_binding_id),
                data={
                    "actor_id": str(actor_id),
                    "data_domain_key": DEFAULT_DATA_DOMAIN_KEY,
                },
            )
        session.commit()
        actor_row = _get_actor_row(session, actor_id)
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    if not actor_row:
        return _admin_error(500, "actor_not_created", error="internal_error")
    return _admin_ok(actor=_serialize_actor(actor_row))


@app.get("/admin/actors/{actor_id}")
async def admin_get_actor(actor_id: uuid.UUID, request: Request):
    ensure_admin(request)
    session: Session = SessionLocal()
    try:
        actor_row = _get_actor_row(session, actor_id)
    finally:
        session.close()
    if not actor_row:
        return _admin_error(404, "actor_not_found", error="not_found")
    return _admin_ok(actor=_serialize_actor(actor_row))


@app.patch("/admin/actors/{actor_id}")
async def admin_update_actor(actor_id: uuid.UUID, request: Request, payload: AdminActorUpdate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    try:
        actor_row = _get_actor_row(session, actor_id)
        if not actor_row:
            return _admin_error(404, "actor_not_found", error="not_found")
        updates: dict[str, Any] = {}
        if payload.actor_type is not None:
            updates["actor_type"] = payload.actor_type
        if payload.display_name is not None:
            updates["display_name"] = _clean_display_name(payload.display_name)
        if not updates:
            return _admin_error(400, "no_fields_to_update", error="bad_request")
        session.execute(sa.update(models.actors).where(models.actors.c.actor_id == actor_id).values(**updates))
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="admin_actor_updated",
            obj_type="actor",
            obj_id=str(actor_id),
            data={"actor_id": str(actor_id), "changes": updates},
        )
        session.commit()
        updated_row = _get_actor_row(session, actor_id)
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    if not updated_row:
        return _admin_error(404, "actor_not_found", error="not_found")
    return _admin_ok(actor=_serialize_actor(updated_row))


@app.delete("/admin/actors/{actor_id}")
async def admin_delete_actor(actor_id: uuid.UUID, request: Request):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    try:
        actor_row = _get_actor_row(session, actor_id)
        if not actor_row:
            return _admin_error(404, "actor_not_found", error="not_found")
        result = session.execute(sa.delete(models.actors).where(models.actors.c.actor_id == actor_id))
        if result.rowcount == 0:
            session.rollback()
            return _admin_error(404, "actor_not_found", error="not_found")
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="admin_actor_deleted",
            obj_type="actor",
            obj_id=str(actor_id),
            data={"actor_id": str(actor_id)},
        )
        session.commit()
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    return _admin_ok(deleted=True)


@app.get("/admin/chat-audit")
async def admin_chat_audit(
    request: Request,
    actor_id: str | None = Query(default=None),
    chat_session_id: str | None = Query(default=None),
    persona_key: str | None = Query(default=None),
    event_type: list[str] | None = Query(default=None),
    limit: int = Query(default=_CHAT_AUDIT_LIMIT_DEFAULT, ge=1, le=_CHAT_AUDIT_LIMIT_MAX),
):
    ensure_admin(request)
    actor_uuid = _ensure_uuid(actor_id)
    if actor_id and not actor_uuid:
        return _admin_error(400, "invalid_actor_id", error="bad_request")
    session_uuid = _ensure_uuid(chat_session_id)
    if chat_session_id and not session_uuid:
        return _admin_error(400, "invalid_chat_session_id", error="bad_request")
    persona_filter = _normalize_optional_persona(persona_key)
    normalized_events: list[str] = []
    for raw in event_type or []:
        normalized = (raw or "").strip()
        if normalized and normalized in _CHAT_AUDIT_EVENT_TYPES:
            normalized_events.append(normalized)
    audit_filter = AuditFilter(
        actor_id=actor_uuid,
        chat_session_id=session_uuid,
        persona_key=persona_filter,
        event_types=normalized_events or None,
        limit=limit,
    )
    session: Session = SessionLocal()
    try:
        entries = fetch_chat_audit_entries(session, audit_filter)
    finally:
        session.close()
    items = [_serialize_chat_audit_entry(entry) for entry in entries]
    return _admin_ok(items=items)


@app.post("/admin/chat-policy-test")
async def admin_chat_policy_test(request: Request, payload: ChatPolicyTestRequest):
    ensure_admin(request)
    session: Session = SessionLocal()
    persona: PersonaRecord | None = None
    data_domain_key: str | None = None
    policy_override: str | None = None
    try:
        persona = persona_store.get(payload.persona_key, session=session)
        if not persona:
            return _admin_error(400, "invalid_persona_key", error="bad_request")
        if payload.data_domain_key:
            domain_row = _load_data_domain_by_key(session, payload.data_domain_key)
            if not domain_row:
                return _admin_error(400, "invalid_data_domain_key", error="bad_request")
            data_domain_key = domain_row.get("key")
        if payload.policy_key_override:
            try:
                normalized_override = policy_loader.normalize_policy_key(payload.policy_key_override)
            except ValueError:
                return _admin_error(400, "invalid_policy_override", error="bad_request")
            if not _policy_override_available(session, normalized_override):
                return _admin_error(400, "unknown_policy_override", error="bad_request")
            policy_override = normalized_override
    finally:
        session.close()
    if not persona:
        return _admin_error(500, "persona_lookup_failed", error="internal_error")
    context = ChatPolicyTestContext(
        persona_key=persona.key,
        data_domain_key=data_domain_key,
        actor_id=OPS_ACTOR_ID,
        trace_id=str(uuid.uuid4()),
    )
    guard_payload = ChatInputGuardRequest(
        actor_id=context.actor_id or OPS_ACTOR_ID,
        chat_session_id=context.trace_id,
        message_text=payload.text,
        chat_context=[],
        user_metadata={"source": "chat-policy-workbench"},
        persona_key=persona.key,
        policy_key_override=policy_override,
    )
    try:
        guard_result = await tool_chat_input_guard(guard_payload)
    except Exception:
        logger.exception("chat_policy_test_failed", persona_key=persona.key, trace_id=context.trace_id)
        return JSONResponse(status_code=500, content={"ok": False, "error": "internal_error"})
    policy_meta = _policy_metadata_from_payload(guard_result)
    reason_value = guard_result.get("reason")
    reasons = [reason_value] if reason_value else []
    normalized_text = guard_result.get("message_text") or payload.text
    text_preview = normalized_text[:200]
    raw_flags = {
        "blocked": guard_result.get("blocked"),
        "error": guard_result.get("error"),
        "message": guard_result.get("message"),
        "status_code": guard_result.get("status_code"),
    }
    if guard_result.get("message_text"):
        raw_flags["message_text"] = guard_result.get("message_text")
    response_body: dict[str, Any] = {
        "ok": bool(guard_result.get("ok")),
        "blocked": bool(guard_result.get("blocked")),
        "reason": reason_value,
        "reasons": reasons,
        "raw_flags": raw_flags,
        "persona_key": persona.key,
        "persona_label": persona.label,
        "data_domain_key": data_domain_key,
        "trace_id": context.trace_id,
        "policy_key_override": policy_override,
        "text_preview": text_preview,
    }
    if guard_result.get("error"):
        response_body["error"] = guard_result.get("error")
    response_body.update(policy_meta)
    _record_chat_policy_test_event(context, response_body)
    logger.info(
        "chat_policy_test_completed",
        persona_key=persona.key,
        data_domain_key=data_domain_key,
        policy_key=response_body.get("policy_key"),
        policy_override=policy_override,
        blocked=response_body.get("blocked"),
        trace_id=context.trace_id,
    )
    return JSONResponse(response_body)


@app.get("/admin/audit-log")
async def admin_audit_log(
    request: Request,
    action: str | None = Query(default=None),
    obj_type: str | None = Query(default=None),
    limit: int = Query(default=_ADMIN_LIMIT_DEFAULT, ge=1, le=_ADMIN_LIMIT_MAX),
    offset: int = Query(default=0, ge=0),
):
    ensure_admin(request)
    action_filter = (action or "").strip()
    obj_type_filter = (obj_type or "").strip()
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.audit_log.c.id,
                models.audit_log.c.actor,
                models.audit_log.c.action,
                models.audit_log.c.obj_type,
                models.audit_log.c.obj_id,
                models.audit_log.c.data,
                models.audit_log.c.created_at,
            )
            .where(models.audit_log.c.tenant_id == ADMIN_AUDIT_TENANT)
            .order_by(models.audit_log.c.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if action_filter:
            stmt = stmt.where(models.audit_log.c.action == action_filter)
        if obj_type_filter:
            stmt = stmt.where(models.audit_log.c.obj_type == obj_type_filter)
        rows = session.execute(stmt).mappings().all()
        items = [_serialize_admin_audit(row) for row in rows]
        return _admin_ok(items=items)
    finally:
        session.close()


@app.get("/admin/replay/{trace_id}")
async def admin_replay_trace(trace_id: str, request: Request):
    ensure_admin(request)
    document, events = _load_replay_payload(trace_id)
    if not document and not events:
        return _admin_error(404, "trace_not_found", error="not_found")
    return _admin_ok(document=document, events=events or [])


@app.get("/admin/users")
async def admin_list_users(
    request: Request,
    username: str | None = Query(default=None),
    actor_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=_ADMIN_LIMIT_DEFAULT, ge=1, le=_ADMIN_LIMIT_MAX),
    offset: int = Query(default=0, ge=0),
):
    ensure_admin(request)
    normalized_username: str | None = None
    if username:
        try:
            normalized_username = _clean_username(username)
        except ValueError:
            return _admin_error(400, "invalid_username", error="bad_request")
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.users.c.id,
                models.users.c.username,
                models.users.c.actor_id,
                models.users.c.created_at,
            )
            .order_by(models.users.c.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if normalized_username:
            stmt = stmt.where(models.users.c.username == normalized_username)
        if actor_id:
            stmt = stmt.where(models.users.c.actor_id == actor_id)
        rows = session.execute(stmt).mappings().all()
        items = [_serialize_admin_user(row) for row in rows]
        return _admin_ok(items=items)
    finally:
        session.close()


@app.post("/admin/users")
async def admin_create_user(request: Request, payload: AdminUserCreate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    username = _clean_username(payload.username)
    session: Session = SessionLocal()
    new_row: Mapping[str, Any] | None = None
    try:
        actor_row = _get_actor_row(session, payload.actor_id)
        if not actor_row:
            return _admin_error(404, "actor_not_found", error="not_found")
        existing = session.execute(sa.select(models.users.c.id).where(models.users.c.username == username)).first()
        if existing:
            return _admin_error(409, "user_exists", error="conflict")
        user_id = uuid.uuid4()
        session.execute(
            sa.insert(models.users).values(
                id=user_id,
                username=username,
                password_hash=hash_password(payload.password),
                actor_id=payload.actor_id,
            )
        )
        new_row = _get_user_row(session, user_id)
        if new_row:
            _record_admin_audit(
                session,
                admin_actor=admin_actor,
                action="admin_user_created",
                obj_type="user",
                obj_id=str(user_id),
                data=_serialize_admin_user(new_row),
            )
        session.commit()
    except sa_exc.IntegrityError as exc:
        session.rollback()
        if _is_unique_violation(exc):
            return _admin_error(409, "user_exists", error="conflict")
        if _is_foreign_key_violation(exc):
            return _admin_error(404, "actor_not_found", error="not_found")
        raise
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    if not new_row:
        return _admin_error(500, "user_not_created", error="internal_error")
    return _admin_ok(user=_serialize_admin_user(new_row))


@app.get("/admin/users/{user_id}")
async def admin_get_user(user_id: uuid.UUID, request: Request):
    ensure_admin(request)
    session: Session = SessionLocal()
    try:
        row = _get_user_row(session, user_id)
    finally:
        session.close()
    if not row:
        return _admin_error(404, "user_not_found", error="not_found")
    return _admin_ok(user=_serialize_admin_user(row))


@app.patch("/admin/users/{user_id}")
async def admin_update_user(user_id: uuid.UUID, request: Request, payload: AdminUserUpdate):
    ensure_admin(request)
    if payload.password is None and payload.actor_id is None:
        return _admin_error(400, "no_fields_to_update", error="bad_request")
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    updated_row: Mapping[str, Any] | None = None
    try:
        user_row = _get_user_row(session, user_id)
        if not user_row:
            return _admin_error(404, "user_not_found", error="not_found")
        updates: dict[str, Any] = {}
        if payload.actor_id is not None:
            if not _get_actor_row(session, payload.actor_id):
                return _admin_error(404, "actor_not_found", error="not_found")
            updates["actor_id"] = payload.actor_id
        if payload.password is not None:
            updates["password_hash"] = hash_password(payload.password)
        if not updates:
            return _admin_error(400, "no_fields_to_update", error="bad_request")
        session.execute(sa.update(models.users).where(models.users.c.id == user_id).values(**updates))
        updated_row = _get_user_row(session, user_id)
        if updated_row:
            _record_admin_audit(
                session,
                admin_actor=admin_actor,
                action="admin_user_updated",
                obj_type="user",
                obj_id=str(user_id),
                data=_serialize_admin_user(updated_row),
            )
        session.commit()
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    if not updated_row:
        return _admin_error(404, "user_not_found", error="not_found")
    return _admin_ok(user=_serialize_admin_user(updated_row))


@app.delete("/admin/users/{user_id}")
async def admin_delete_user(user_id: uuid.UUID, request: Request):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    try:
        user_row = _get_user_row(session, user_id)
        if not user_row:
            return _admin_error(404, "user_not_found", error="not_found")
        session.execute(sa.delete(models.users).where(models.users.c.id == user_id))
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="admin_user_deleted",
            obj_type="user",
            obj_id=str(user_id),
            data=_serialize_admin_user(user_row),
        )
        session.commit()
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    return _admin_ok(deleted=True)


@app.get("/admin/tool-permissions")
async def admin_list_tool_permissions(
    request: Request,
    actor_id: uuid.UUID | None = Query(default=None),
    tool_name: str | None = Query(default=None),
):
    ensure_admin(request)
    normalized_tool: str | None = None
    if tool_name:
        try:
            normalized_tool = _normalize_tool_name(tool_name)
        except ValueError:
            return _admin_error(400, "invalid_tool_name", error="bad_request")
    session: Session = SessionLocal()
    try:
        stmt = sa.select(
            models.tool_permissions.c.id,
            models.tool_permissions.c.actor_id,
            models.tool_permissions.c.tool_name,
            models.tool_permissions.c.effect,
            models.tool_permissions.c.created_at,
        ).order_by(models.tool_permissions.c.id.desc())
        if actor_id:
            stmt = stmt.where(models.tool_permissions.c.actor_id == actor_id)
        if normalized_tool:
            stmt = stmt.where(models.tool_permissions.c.tool_name == normalized_tool)
        rows = session.execute(stmt).mappings().all()
        items = [_serialize_permission(row) for row in rows]
        return _admin_ok(items=items)
    finally:
        session.close()


@app.post("/admin/tool-permissions")
async def admin_create_tool_permission(request: Request, payload: AdminToolPermissionCreate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    permission_row: Mapping[str, Any] | None = None
    try:
        actor_row = _get_actor_row(session, payload.actor_id)
        if not actor_row:
            return _admin_error(404, "actor_not_found", error="not_found")
        if not _tool_exists(session, payload.tool_name):
            return _admin_error(404, "tool_not_found", error="not_found")
        existing = (
            session.execute(
                sa.select(models.tool_permissions.c.id).where(
                    sa.and_(
                        models.tool_permissions.c.actor_id == payload.actor_id,
                        models.tool_permissions.c.tool_name == payload.tool_name,
                    )
                )
            )
            .mappings()
            .first()
        )
        if existing:
            return _admin_error(409, "permission_exists", error="conflict")
        session.execute(
            sa.insert(models.tool_permissions).values(
                actor_id=payload.actor_id,
                tool_name=payload.tool_name,
                effect=payload.effect,
            )
        )
        permission_row = (
            session.execute(
                sa.select(
                    models.tool_permissions.c.id,
                    models.tool_permissions.c.actor_id,
                    models.tool_permissions.c.tool_name,
                    models.tool_permissions.c.effect,
                    models.tool_permissions.c.created_at,
                )
                .where(
                    sa.and_(
                        models.tool_permissions.c.actor_id == payload.actor_id,
                        models.tool_permissions.c.tool_name == payload.tool_name,
                    )
                )
                .order_by(models.tool_permissions.c.id.desc())
                .limit(1)
            )
            .mappings()
            .first()
        )
        if permission_row:
            _record_admin_audit(
                session,
                admin_actor=admin_actor,
                action="admin_tool_permission_created",
                obj_type="tool_permission",
                obj_id=str(permission_row["id"]),
                data=_serialize_permission(permission_row),
            )
        session.commit()
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    if not permission_row:
        return _admin_error(500, "permission_not_created", error="internal_error")
    return _admin_ok(permission=_serialize_permission(permission_row))


@app.patch("/admin/tool-permissions/{permission_id}")
async def admin_update_tool_permission(permission_id: int, request: Request, payload: AdminToolPermissionUpdate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    try:
        permission_row = _get_permission_row(session, permission_id)
        if not permission_row:
            return _admin_error(404, "permission_not_found", error="not_found")
        session.execute(
            sa.update(models.tool_permissions)
            .where(models.tool_permissions.c.id == permission_id)
            .values(effect=payload.effect)
        )
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="admin_tool_permission_updated",
            obj_type="tool_permission",
            obj_id=str(permission_id),
            data={"id": permission_id, "effect": payload.effect},
        )
        session.commit()
        updated_row = _get_permission_row(session, permission_id)
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    if not updated_row:
        return _admin_error(404, "permission_not_found", error="not_found")
    return _admin_ok(permission=_serialize_permission(updated_row))


@app.delete("/admin/tool-permissions/{permission_id}")
async def admin_delete_tool_permission(permission_id: int, request: Request):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    try:
        permission_row = _get_permission_row(session, permission_id)
        if not permission_row:
            return _admin_error(404, "permission_not_found", error="not_found")
        result = session.execute(sa.delete(models.tool_permissions).where(models.tool_permissions.c.id == permission_id))
        if result.rowcount == 0:
            session.rollback()
            return _admin_error(404, "permission_not_found", error="not_found")
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="admin_tool_permission_deleted",
            obj_type="tool_permission",
            obj_id=str(permission_id),
            data={"id": permission_id},
        )
        session.commit()
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    return _admin_ok(deleted=True)


@app.get("/admin/data-domains")
async def admin_list_data_domains(request: Request):
    ensure_admin(request)
    session: Session = SessionLocal()
    try:
        rows = (
            session.execute(
                sa.select(
                    models.data_domains.c.id,
                    models.data_domains.c.key,
                    models.data_domains.c.description,
                    models.data_domains.c.created_at,
                ).order_by(models.data_domains.c.key.asc())
            )
            .mappings()
            .all()
        )
        access_rows = session.execute(sa.select(models.data_domain_access.c.data_domain_id)).scalars().all()
        counts: dict[uuid.UUID, int] = {}
        for domain_id in access_rows:
            domain_uuid = _ensure_uuid(domain_id)
            if not domain_uuid:
                continue
            counts[domain_uuid] = counts.get(domain_uuid, 0) + 1
        items: list[dict[str, Any]] = []
        for row in rows:
            enriched = dict(row)
            domain_uuid = _ensure_uuid(row.get("id"))
            enriched["actor_count"] = counts.get(domain_uuid, 0)
            items.append(_serialize_data_domain(enriched))
        return _admin_ok(items=items)
    finally:
        session.close()


@app.post("/admin/data-domains")
async def admin_create_data_domain(request: Request, payload: DataDomainCreate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    domain_id = uuid.uuid4()
    created_at = datetime.now(timezone.utc)
    session: Session = SessionLocal()
    try:
        session.execute(
            sa.insert(models.data_domains).values(
                id=domain_id,
                key=payload.key,
                description=payload.description,
                created_at=created_at,
            )
        )
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="data_domain_created",
            obj_type="data_domain",
            obj_id=str(domain_id),
            data={
                "data_domain_id": str(domain_id),
                "key": payload.key,
                "description": payload.description,
            },
        )
        session.commit()
    except sa_exc.IntegrityError:
        session.rollback()
        return _admin_error(409, "data_domain_exists", error="conflict")
    finally:
        session.close()
    created_row = {
        "id": domain_id,
        "key": payload.key,
        "description": payload.description,
        "created_at": created_at,
        "actor_count": 0,
    }
    return _admin_ok(domain=_serialize_data_domain(created_row))


@app.get("/admin/data-access")
async def admin_list_data_access(
    request: Request,
    actor_id: str | None = Query(default=None),
    data_domain_id: str | None = Query(default=None),
    limit: int = Query(default=_ADMIN_LIMIT_DEFAULT, ge=1, le=_ADMIN_LIMIT_MAX),
    offset: int = Query(default=0, ge=0),
):
    ensure_admin(request)
    actor_uuid = None
    domain_uuid = None
    if actor_id:
        try:
            actor_uuid = uuid.UUID(actor_id)
        except ValueError:
            return _admin_error(400, "invalid_actor_id", error="bad_request")
    if data_domain_id:
        try:
            domain_uuid = uuid.UUID(data_domain_id)
        except ValueError:
            return _admin_error(400, "invalid_data_domain_id", error="bad_request")
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.data_domain_access.c.id,
                models.data_domain_access.c.actor_id,
                models.data_domain_access.c.data_domain_id,
                models.data_domain_access.c.effect,
                models.data_domain_access.c.created_at,
            )
            .order_by(models.data_domain_access.c.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if actor_uuid:
            stmt = stmt.where(models.data_domain_access.c.actor_id == actor_uuid)
        if domain_uuid:
            stmt = stmt.where(models.data_domain_access.c.data_domain_id == domain_uuid)
        rows = session.execute(stmt).mappings().all()
        actor_ids = [_ensure_uuid(row.get("actor_id")) for row in rows]
        actor_map = _load_actor_display_map(session, actor_ids)
        username_map = _load_usernames_by_actor(session, actor_ids)
        domain_map = _load_domain_map(session, [_ensure_uuid(row.get("data_domain_id")) for row in rows])
        items: list[dict[str, Any]] = []
        for row in rows:
            enriched = dict(row)
            actor_uuid = _ensure_uuid(row.get("actor_id"))
            enriched["actor"] = actor_map.get(actor_uuid)
            enriched["actor_username"] = username_map.get(actor_uuid)
            enriched["domain"] = domain_map.get(_ensure_uuid(row.get("data_domain_id")))
            items.append(_serialize_data_domain_access(enriched))
        return _admin_ok(items=items)
    finally:
        session.close()


@app.post("/admin/data-access")
async def admin_upsert_data_access(request: Request, payload: DataDomainAccessCreate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    access_id = uuid.uuid4()
    action = "data_domain_access_granted"
    try:
        existing_id = _get_data_access_id(session, payload.actor_id, payload.data_domain_id)
        if existing_id:
            session.execute(
                sa.update(models.data_domain_access)
                .where(models.data_domain_access.c.id == existing_id)
                .values(effect=payload.effect)
            )
            access_id = existing_id
            action = "data_domain_access_updated"
        else:
            session.execute(
                sa.insert(models.data_domain_access).values(
                    id=access_id,
                    actor_id=payload.actor_id,
                    data_domain_id=payload.data_domain_id,
                    effect=payload.effect,
                )
            )
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action=action,
            obj_type="data_domain_access",
            obj_id=str(access_id),
            data={
                "actor_id": str(payload.actor_id),
                "data_domain_id": str(payload.data_domain_id),
                "effect": payload.effect,
            },
        )
        session.commit()
        access_row = _get_data_access_row(session, access_id)
    finally:
        session.close()
    if not access_row:
        return _admin_error(404, "data_domain_access_missing", error="not_found")
    return _admin_ok(access=_serialize_data_domain_access(access_row))


@app.delete("/admin/data-access/{access_id}")
async def admin_delete_data_access(access_id: str, request: Request):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    try:
        access_uuid = uuid.UUID(access_id)
    except ValueError:
        return _admin_error(400, "invalid_access_id", error="bad_request")
    session: Session = SessionLocal()
    try:
        access_row = _get_data_access_row(session, access_uuid)
        if not access_row:
            return _admin_error(404, "data_domain_access_not_found", error="not_found")
        session.execute(sa.delete(models.data_domain_access).where(models.data_domain_access.c.id == access_uuid))
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="data_domain_access_revoked",
            obj_type="data_domain_access",
            obj_id=str(access_uuid),
            data={
                "actor_id": str(access_row.get("actor_id")),
                "data_domain_id": str(access_row.get("data_domain_id")),
            },
        )
        session.commit()
    finally:
        session.close()
    return _admin_ok(deleted=True)


@app.get("/admin/job-routes")
async def admin_list_job_routes(
    request: Request,
    job_type: str | None = Query(default=None),
    tool_name: str | None = Query(default=None),
    route_kind: str | None = Query(default=None),
    pipeline_name: str | None = Query(default=None),
):
    ensure_admin(request)
    normalized_job: str | None = None
    normalized_tool: str | None = None
    normalized_route: str | None = None
    normalized_pipeline: str | None = None
    if job_type:
        try:
            normalized_job = _normalize_job_type(job_type)
        except ValueError:
            return _admin_error(400, "invalid_job_type", error="bad_request")
    if tool_name:
        try:
            normalized_tool = _normalize_tool_name(tool_name)
        except ValueError:
            return _admin_error(400, "invalid_tool_name", error="bad_request")
    if route_kind:
        try:
            normalized_route = _normalize_route_kind(route_kind)
        except ValueError:
            return _admin_error(400, "invalid_route_kind", error="bad_request")
    if pipeline_name:
        try:
            normalized_pipeline = _normalize_pipeline_name(pipeline_name)
        except ValueError:
            return _admin_error(400, "invalid_pipeline_name", error="bad_request")
    session: Session = SessionLocal()
    try:
        stmt = sa.select(
            models.job_tool_router.c.job_type,
            models.job_tool_router.c.tool_name,
            models.job_tool_router.c.route_kind,
            models.job_tool_router.c.pipeline_name,
            models.job_tool_router.c.enabled,
            models.job_tool_router.c.created_at,
            models.job_tool_router.c.updated_at,
        ).order_by(models.job_tool_router.c.job_type.asc())
        if normalized_job:
            stmt = stmt.where(models.job_tool_router.c.job_type == normalized_job)
        if normalized_tool:
            stmt = stmt.where(models.job_tool_router.c.tool_name == normalized_tool)
        if normalized_route:
            stmt = stmt.where(models.job_tool_router.c.route_kind == normalized_route)
        if normalized_pipeline:
            stmt = stmt.where(models.job_tool_router.c.pipeline_name == normalized_pipeline)
        rows = session.execute(stmt).mappings().all()
        items = [_serialize_job_route(row) for row in rows]
        return _admin_ok(items=items)
    finally:
        session.close()


@app.post("/admin/job-routes")
async def admin_create_job_route(request: Request, payload: AdminJobRouteCreate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    job_type_value = _normalize_job_type(payload.job_type)
    route_row: Mapping[str, Any] | None = None
    try:
        existing = _get_job_route_row(session, job_type_value)
        if existing:
            return _admin_error(409, "route_exists", error="conflict")
        insert_values: dict[str, Any] = {
            "job_type": job_type_value,
            "route_kind": payload.route_kind,
            "enabled": payload.enabled,
        }
        if payload.route_kind == "tool":
            if not payload.tool_name:
                return _admin_error(400, "tool_name_required", error="bad_request")
            if not _tool_exists(session, payload.tool_name):
                return _admin_error(404, "tool_not_found", error="not_found")
            insert_values["tool_name"] = payload.tool_name
            insert_values["pipeline_name"] = None
        else:
            if not payload.pipeline_name:
                return _admin_error(400, "pipeline_name_required", error="bad_request")
            if not _pipeline_exists(session, payload.pipeline_name):
                return _admin_error(404, "pipeline_not_found", error="not_found")
            insert_values["pipeline_name"] = payload.pipeline_name
            insert_values["tool_name"] = None
        session.execute(
            sa.insert(models.job_tool_router).values(**insert_values)
        )
        route_row = _get_job_route_row(session, job_type_value)
        if route_row:
            _record_admin_audit(
                session,
                admin_actor=admin_actor,
                action="admin_job_route_created",
                obj_type="job_route",
                obj_id=job_type_value,
                data=_serialize_job_route(route_row),
            )
        session.commit()
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    if not route_row:
        return _admin_error(500, "route_not_created", error="internal_error")
    return _admin_ok(route=_serialize_job_route(route_row))


@app.patch("/admin/job-routes/{job_type}")
async def admin_update_job_route(job_type: str, request: Request, payload: AdminJobRouteUpdate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    job_type_value = _normalize_job_type(job_type)
    session: Session = SessionLocal()
    try:
        route_row = _get_job_route_row(session, job_type_value)
        if not route_row:
            return _admin_error(404, "route_not_found", error="not_found")
        if (
            payload.tool_name is None
            and payload.pipeline_name is None
            and payload.enabled is None
            and payload.route_kind is None
        ):
            return _admin_error(400, "no_fields_to_update", error="bad_request")
        updates: dict[str, Any] = {}
        effective_route_kind = payload.route_kind or (route_row.get("route_kind") or "tool")
        if payload.enabled is not None:
            updates["enabled"] = payload.enabled
        if effective_route_kind == "tool":
            target_tool = payload.tool_name or route_row.get("tool_name")
            if not target_tool:
                return _admin_error(400, "tool_name_required", error="bad_request")
            if not _tool_exists(session, target_tool):
                return _admin_error(404, "tool_not_found", error="not_found")
            updates["tool_name"] = target_tool
            updates["pipeline_name"] = None
            if (route_row.get("route_kind") or "tool") != "tool" or payload.route_kind is not None:
                updates["route_kind"] = "tool"
        else:
            target_pipeline = payload.pipeline_name or route_row.get("pipeline_name")
            if not target_pipeline:
                return _admin_error(400, "pipeline_name_required", error="bad_request")
            if not _pipeline_exists(session, target_pipeline):
                return _admin_error(404, "pipeline_not_found", error="not_found")
            updates["pipeline_name"] = target_pipeline
            updates["tool_name"] = None
            if (route_row.get("route_kind") or "tool") != "pipeline" or payload.route_kind is not None:
                updates["route_kind"] = "pipeline"
        timestamp = datetime.now(timezone.utc)
        db_updates = dict(updates)
        db_updates["updated_at"] = timestamp
        session.execute(
            sa.update(models.job_tool_router)
            .where(models.job_tool_router.c.job_type == job_type_value)
            .values(**db_updates)
        )
        audit_changes = dict(updates)
        audit_changes["updated_at"] = timestamp.isoformat()
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="admin_job_route_updated",
            obj_type="job_route",
            obj_id=job_type_value,
            data={"job_type": job_type_value, "changes": audit_changes},
        )
        session.commit()
        updated_row = _get_job_route_row(session, job_type_value)
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    if not updated_row:
        return _admin_error(404, "route_not_found", error="not_found")
    return _admin_ok(route=_serialize_job_route(updated_row))


@app.delete("/admin/job-routes/{job_type}")
async def admin_delete_job_route(job_type: str, request: Request):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    job_type_value = _normalize_job_type(job_type)
    session: Session = SessionLocal()
    try:
        route_row = _get_job_route_row(session, job_type_value)
        if not route_row:
            return _admin_error(404, "route_not_found", error="not_found")
        result = session.execute(
            sa.delete(models.job_tool_router).where(models.job_tool_router.c.job_type == job_type_value)
        )
        if result.rowcount == 0:
            session.rollback()
            return _admin_error(404, "route_not_found", error="not_found")
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="admin_job_route_deleted",
            obj_type="job_route",
            obj_id=job_type_value,
            data={
                "job_type": job_type_value,
                "route_kind": route_row.get("route_kind"),
                "tool_name": route_row.get("tool_name"),
                "pipeline_name": route_row.get("pipeline_name"),
            },
        )
        session.commit()
    except Exception:  # pragma: no cover - defensive
        session.rollback()  # pragma: no cover
        raise  # pragma: no cover
    finally:
        session.close()
    return _admin_ok(deleted=True)


@app.get("/admin/pipelines")
async def admin_list_pipelines(request: Request):
    ensure_admin(request)
    session: Session = SessionLocal()
    try:
        rows = _load_pipeline_overview(session)
        return _admin_ok(pipelines=[_serialize_pipeline(row) for row in rows])
    finally:
        session.close()


@app.get("/admin/pipelines/{pipeline_id}/steps")
async def admin_list_pipeline_steps(request: Request, pipeline_id: uuid.UUID):
    ensure_admin(request)
    session: Session = SessionLocal()
    try:
        pipeline_stmt = _pipeline_overview_query().where(models.pipelines.c.id == pipeline_id).limit(1)
        pipeline_row = session.execute(pipeline_stmt).mappings().first()
        if not pipeline_row:
            return _admin_error(404, "pipeline_not_found", error="not_found")
        steps_stmt = (
            sa.select(
                models.pipeline_steps.c.id,
                models.pipeline_steps.c.pipeline_id,
                models.pipeline_steps.c.step_order,
                models.pipeline_steps.c.step_name,
                models.pipeline_steps.c.tool_name,
                models.pipeline_steps.c.input_mode,
                models.pipeline_steps.c.created_at,
            )
            .where(models.pipeline_steps.c.pipeline_id == pipeline_id)
            .order_by(models.pipeline_steps.c.step_order.asc())
        )
        rows = session.execute(steps_stmt).mappings().all()
        return _admin_ok(
            pipeline=_serialize_pipeline(pipeline_row),
            steps=[_serialize_pipeline_step(row) for row in rows],
        )
    finally:
        session.close()


@app.get("/admin/policies")
async def admin_list_policies(request: Request):
    ensure_admin(request)
    session: Session = SessionLocal()
    try:
        active_versions = (
            sa.select(
                models.policy_versions.c.policy_id,
                models.policy_versions.c.id.label("active_version_id"),
                models.policy_versions.c.version.label("active_version"),
            )
            .where(models.policy_versions.c.is_active.is_(True))
            .subquery()
        )
        stmt = (
            sa.select(
                models.policies.c.id,
                models.policies.c.key,
                models.policies.c.description,
                active_versions.c.active_version_id,
                active_versions.c.active_version,
            )
            .select_from(models.policies.outerjoin(active_versions, active_versions.c.policy_id == models.policies.c.id))
            .order_by(models.policies.c.key.asc())
        )
        rows = session.execute(stmt).mappings().all()
        return _admin_ok(items=[_serialize_policy(row) for row in rows])
    finally:
        session.close()


@app.get("/admin/policies/{policy_id}/versions")
async def admin_list_policy_versions(request: Request, policy_id: str):
    ensure_admin(request)
    try:
        policy_uuid = uuid.UUID(policy_id)
    except ValueError:
        return _admin_error(400, "invalid_policy_id", error="bad_request")
    session: Session = SessionLocal()
    try:
        policy_row = (
            session.execute(sa.select(models.policies.c.key).where(models.policies.c.id == policy_uuid))
            .mappings()
            .first()
        )
        if not policy_row:
            return _admin_error(404, "policy_not_found", error="not_found")
        stmt = (
            sa.select(
                models.policy_versions.c.id,
                models.policy_versions.c.version,
                models.policy_versions.c.is_active,
                models.policy_versions.c.created_at,
                models.policy_versions.c.created_by,
            )
            .where(models.policy_versions.c.policy_id == policy_uuid)
            .order_by(models.policy_versions.c.version.desc())
        )
        rows = session.execute(stmt).mappings().all()
        return _admin_ok(
            policy_id=str(policy_uuid),
            policy_key=policy_row["key"],
            items=[_serialize_policy_version(row) for row in rows],
        )
    finally:
        session.close()


@app.post("/admin/policies/{policy_id}/activate")
async def admin_activate_policy_version(
    request: Request,
    policy_id: str,
    payload: PolicyActivateRequest,
):
    ensure_admin(request)
    try:
        policy_uuid = uuid.UUID(policy_id)
    except ValueError:
        return _admin_error(400, "invalid_policy_id", error="bad_request")
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    result: dict[str, Any] | None = None
    try:
        with session.begin():
            try:
                result = _activate_policy_version_record(
                    session,
                    policy_uuid=policy_uuid,
                    version=payload.version,
                    admin_actor=admin_actor,
                )
            except PolicyActivationError as exc:
                if exc.reason == "policy_not_found":
                    return _admin_error(404, "policy_not_found", error="not_found")
                if exc.reason == "version_not_found":
                    return _admin_error(404, "version_not_found", error="not_found")
                raise
    finally:
        session.close()
    if result:
        policy_loader.invalidate_policy_cache(result.get("policy_key"))
    return _admin_ok(status="activated", **(result or {}))


@app.get("/admin/personas")
async def admin_list_personas(request: Request):
    ensure_admin(request)
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.chat_personas.c.key,
                models.chat_personas.c.label,
                models.chat_personas.c.description,
                models.chat_personas.c.system_prompt,
                models.chat_personas.c.input_policy_key,
                models.chat_personas.c.output_policy_key,
                models.chat_personas.c.file_policy_key,
                models.chat_personas.c.created_at,
            )
            .order_by(models.chat_personas.c.key.asc())
        )
        rows = session.execute(stmt).mappings().all()
        counts = _persona_session_counts(session)
    finally:
        session.close()
    personas: list[dict[str, Any]] = []
    for row in rows:
        enriched = dict(row)
        enriched["session_count"] = counts.get(enriched["key"], 0)
        personas.append(_serialize_persona_row(enriched))
    return _admin_ok(personas=personas)


@app.post("/admin/personas")
async def admin_create_persona(request: Request, payload: PersonaCreateRequest):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    created_row: Mapping[str, Any] | None = None
    try:
        session.execute(
            sa.insert(models.chat_personas).values(
                key=payload.key,
                label=payload.label,
                description=payload.description,
                system_prompt=payload.system_prompt,
                input_policy_key=payload.input_policy_key,
                output_policy_key=payload.output_policy_key,
                file_policy_key=payload.file_policy_key,
            )
        )
        created_row = _get_persona_row(session, payload.key)
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="chat_persona_created",
            obj_type="chat_persona",
            obj_id=payload.key,
            data=payload.model_dump(),
        )
        session.commit()
    except sa_exc.IntegrityError as exc:
        session.rollback()
        if _is_unique_violation(exc):
            return _admin_error(409, "persona_exists", error="conflict")
        raise
    finally:
        session.close()
    persona_store.invalidate()
    if not created_row:
        return _admin_error(500, "persona_not_created", error="error")
    enriched = dict(created_row)
    enriched["session_count"] = 0
    return _admin_ok(persona=_serialize_persona_row(enriched))


@app.patch("/admin/personas/{persona_key}")
async def admin_update_persona(request: Request, persona_key: str, payload: PersonaUpdateRequest):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    normalized_key = _normalize_persona_identifier(persona_key)
    updates = {
        key: value
        for key, value in payload.model_dump(exclude_none=True).items()
        if value is not None
    }
    if not updates:
        return _admin_error(400, "no_fields_to_update", error="bad_request")
    session: Session = SessionLocal()
    updated_row: Mapping[str, Any] | None = None
    try:
        existing = _get_persona_row(session, normalized_key)
        if not existing:
            return _admin_error(404, "persona_not_found", error="not_found")
        session.execute(
            sa.update(models.chat_personas).where(models.chat_personas.c.key == normalized_key).values(**updates)
        )
        updated_row = _get_persona_row(session, normalized_key)
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="chat_persona_updated",
            obj_type="chat_persona",
            obj_id=normalized_key,
            data={"key": normalized_key, "changes": updates},
        )
        session.commit()
    finally:
        session.close()
    persona_store.invalidate()
    if not updated_row:
        return _admin_error(404, "persona_not_found", error="not_found")
    usage_session: Session = SessionLocal()
    try:
        usage_count = _persona_usage_count(usage_session, normalized_key)
    finally:
        usage_session.close()
    enriched = dict(updated_row)
    enriched["session_count"] = usage_count
    return _admin_ok(persona=_serialize_persona_row(enriched))


@app.delete("/admin/personas/{persona_key}")
async def admin_delete_persona(request: Request, persona_key: str):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    normalized_key = _normalize_persona_identifier(persona_key)
    session: Session = SessionLocal()
    try:
        persona_row = _get_persona_row(session, normalized_key)
        if not persona_row:
            return _admin_error(404, "persona_not_found", error="not_found")
        usage_count = _persona_usage_count(session, normalized_key)
        if usage_count > 0:
            return _admin_error(400, "persona_in_use", error="conflict")
        result = session.execute(sa.delete(models.chat_personas).where(models.chat_personas.c.key == normalized_key))
        if result.rowcount == 0:
            session.rollback()
            return _admin_error(404, "persona_not_found", error="not_found")
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="chat_persona_deleted",
            obj_type="chat_persona",
            obj_id=normalized_key,
            data={"key": normalized_key},
        )
        session.commit()
    finally:
        session.close()
    persona_store.invalidate()
    return _admin_ok(deleted=True)


@app.get("/admin/persona-access")
async def admin_list_persona_access(
    request: Request,
    actor_id: str | None = Query(default=None),
    persona_key: str | None = Query(default=None),
    limit: int = Query(default=_ADMIN_LIMIT_DEFAULT, ge=1, le=_ADMIN_LIMIT_MAX),
    offset: int = Query(default=0, ge=0),
):
    ensure_admin(request)
    actor_uuid = None
    if actor_id:
        try:
            actor_uuid = uuid.UUID(actor_id)
        except ValueError:
            return _admin_error(400, "invalid_actor_id", error="bad_request")
    persona_filter = _sanitize_persona_key(persona_key) if persona_key else None
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.persona_access.c.id,
                models.persona_access.c.actor_id,
                models.persona_access.c.persona_key,
                models.persona_access.c.effect,
                models.persona_access.c.created_at,
            )
            .order_by(models.persona_access.c.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if actor_uuid:
            stmt = stmt.where(models.persona_access.c.actor_id == actor_uuid)
        if persona_filter:
            stmt = stmt.where(models.persona_access.c.persona_key == persona_filter)
        rows = session.execute(stmt).mappings().all()
        actor_map = _load_actor_display_map(session, [_ensure_uuid(row.get("actor_id")) for row in rows])
        persona_map = _load_persona_map(session, [row.get("persona_key") for row in rows])
        items: list[dict[str, Any]] = []
        for row in rows:
            enriched = dict(row)
            enriched["actor"] = actor_map.get(_ensure_uuid(row.get("actor_id")))
            persona_key_value = _sanitize_persona_key(row.get("persona_key"))
            enriched["persona"] = persona_map.get(persona_key_value)
            items.append(_serialize_persona_access(enriched))
        return _admin_ok(items=items)
    finally:
        session.close()


@app.post("/admin/persona-access")
async def admin_upsert_persona_access(request: Request, payload: PersonaAccessCreate):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    session: Session = SessionLocal()
    access_id = uuid.uuid4()
    action = "persona_access_granted"
    access_row: Mapping[str, Any] | None = None
    try:
        if not _get_actor_row(session, payload.actor_id):
            return _admin_error(404, "actor_not_found", error="not_found")
        persona_key_value = _sanitize_persona_key(payload.persona_key)
        if not _get_persona_row(session, persona_key_value):
            return _admin_error(404, "persona_not_found", error="not_found")
        existing_id = _get_persona_access_id(session, payload.actor_id, persona_key_value)
        if existing_id:
            session.execute(
                sa.update(models.persona_access)
                .where(models.persona_access.c.id == existing_id)
                .values(effect=payload.effect)
            )
            access_id = existing_id
            action = "persona_access_updated"
        else:
                session.execute(
                    sa.insert(models.persona_access).values(
                        id=access_id,
                        actor_id=payload.actor_id,
                        persona_key=persona_key_value,
                        effect=payload.effect,
                    )
                )
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action=action,
            obj_type="persona_access",
            obj_id=str(access_id),
            data={
                "actor_id": str(payload.actor_id),
                "persona_key": persona_key_value,
                "effect": payload.effect,
            },
        )
        session.commit()
        access_row = _get_persona_access_row(session, access_id)
    finally:
        session.close()
    if not access_row:
        return _admin_error(404, "persona_access_missing", error="not_found")
    return _admin_ok(access=_serialize_persona_access(access_row))


@app.delete("/admin/persona-access/{access_id}")
async def admin_delete_persona_access(access_id: str, request: Request):
    ensure_admin(request)
    admin_actor = _admin_actor(request)
    try:
        access_uuid = uuid.UUID(access_id)
    except ValueError:
        return _admin_error(400, "invalid_access_id", error="bad_request")
    session: Session = SessionLocal()
    try:
        access_row = _get_persona_access_row(session, access_uuid)
        if not access_row:
            return _admin_error(404, "persona_access_not_found", error="not_found")
        session.execute(sa.delete(models.persona_access).where(models.persona_access.c.id == access_uuid))
        _record_admin_audit(
            session,
            admin_actor=admin_actor,
            action="persona_access_revoked",
            obj_type="persona_access",
            obj_id=str(access_uuid),
            data={
                "actor_id": str(access_row.get("actor_id")),
                "persona_key": access_row.get("persona_key"),
            },
        )
        session.commit()
    finally:
        session.close()
    return _admin_ok(deleted=True)


@app.get("/admin/health")
async def admin_health(request: Request):
    ensure_admin(request)
    session: Session = SessionLocal()
    tools_count = 0
    try:
        session.execute(sa.text("SELECT 1"))
        tools = session.execute(sa.select(models.tools.c.name)).all()
        tools_count = len(tools)
    except Exception as exc:  # pragma: no cover - diagnostics
        logger.error("admin_health_failed", error=str(exc))
        session.rollback()  # pragma: no cover
        return _admin_error(503, "db_unavailable", error="unavailable")
    finally:
        session.close()
    return _admin_ok(db="up", tools_count=tools_count)


@app.get("/admin/llm/health")
async def admin_llm_health(request: Request) -> dict[str, Any]:
    ensure_admin(request)
    llm_request = HarnessChatLLMRequest(
        persona_key="generic",
        persona_label="Ассистент",
        system_prompt="Ты выполняешь health-check и отвечаешь кратко.",
        messages=[HarnessChatLLMMessage(role="user", content="LLM health-check ping")],
        trace_id="llm_health_check",
        actor_id=_admin_actor(request),
    )
    response = run_chat_llm(llm_request)
    raw_mode = response.llm_mode.value if isinstance(response.llm_mode, LLMMode) else str(response.llm_mode or "")
    normalized_mode = raw_mode if raw_mode in (LLMMode.STUB.value, LLMMode.PROVIDER.value) else LLMMode.STUB.value
    payload: dict[str, Any] = {
        "mode": normalized_mode,
        "ok": response.ok,
        "provider_ok": bool(response.provider_used and response.ok),
        "used_fallback": bool(response.used_fallback),
        "snippet": (response.content or "")[:80],
    }
    if response.error:
        payload["error"] = response.error
    if response.provider_error:
        payload["provider_error"] = response.provider_error
    return payload


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:  # pragma: no cover - trivial
    return HealthResponse()


async def _probe_internal_service(client: httpx.AsyncClient, service: str) -> dict[str, Any]:  # pragma: no cover - diagnostics
    url = f"http://{service}/health"
    try:
        response = await client.get(url, timeout=2.0)
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict):
            data.setdefault("service", service)
            data.setdefault("status", "ok")
            return data
        return {"service": service, "status": "ok", "details": data}
    except Exception as exc:
        logger.warning("health_probe_failed", service=service, error=str(exc))
        return {"service": service, "status": "error", "error": str(exc)}


@app.get("/health/cluster")
async def health_cluster() -> dict[str, Any]:  # pragma: no cover - diagnostics endpoint
    diagnostics: dict[str, Any] = {
        "gateway": {
            "status": "ok",
            "service": "gateway",
            "build": get_build_info(),
        }
    }
    async with httpx.AsyncClient() as client:
        diagnostics["leshiy"] = await _probe_internal_service(client, "leshiy")
        diagnostics["svarok"] = await _probe_internal_service(client, "svarok")
    return diagnostics


@app.get("/metrics")
def metrics() -> Response:  # pragma: no cover - exercised via Prometheus
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/status", response_model=StatusResponse)
async def status(request: Request):
    client_ip = request.client.host if request.client else "unknown"
    if not _status_limiter.allow(client_ip):
        return JSONResponse(status_code=429, content={"detail": "rate_limited"})

    queue_overview = get_queue_overview(SessionLocal, models.jobs)
    session: Session = SessionLocal()
    try:
        row = session.execute(sa.text("SELECT * FROM kpi_realtime")).mappings().first()
    finally:
        session.close()

    row_data = dict(row) if row else None
    queue_depth_total, queue_tenants, oldest_pending_age = _queue_payload_for_status(row_data, queue_overview)

    if not row_data:
        now = datetime.now(timezone.utc)
        return StatusResponse(
            generated_at=now,
            ingest_1h=0,
            quarantine_1h=0,
            p95_ms=0.0,
            p95_overall_ms=0.0,
            decided_1h=0,
            errors_1h=0,
            queue_depth_total=queue_depth_total,
            queue_depth_by_tenant=queue_tenants,
            oldest_pending_age_seconds=oldest_pending_age,
        )

    return StatusResponse(
        generated_at=row_data["generated_at"],
        ingest_1h=row_data["ingest_1h"],
        quarantine_1h=row_data["quarantine_1h"],
        p95_ms=float(row_data["p95_ms"]),
        p95_overall_ms=float(row_data.get("p95_overall_ms") or 0.0),
        decided_1h=row_data["decided_1h"],
        errors_1h=row_data["errors_1h"],
        queue_depth_total=queue_depth_total,
        queue_depth_by_tenant=queue_tenants,
        oldest_pending_age_seconds=oldest_pending_age,
    )


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request) -> HTMLResponse:
    kpi = _fetch_dashboard_metrics()
    documents = _fetch_recent_documents()
    chat_files = _fetch_recent_chat_files()
    queue_stats = await _fetch_queue_stats()
    context = {
        "kpi": kpi,
        "documents": documents,
        "queue_stats": queue_stats,
        "chat_files": chat_files,
        "ingest_defaults": _ingest_form_defaults(),
        "max_upload_mb": MAX_UPLOAD_MB,
        "show_p95_overall": GATEWAY_UI_SHOW_P95_OVERALL,
    }
    return templates.TemplateResponse(request, "dashboard.html", context)


@app.get("/ingest", response_class=HTMLResponse)
async def ingest_form(request: Request) -> HTMLResponse:
    context = {
        "defaults": _ingest_form_defaults(),
        "max_upload_mb": MAX_UPLOAD_MB,
    }
    return templates.TemplateResponse(request, "ingest.html", context)


@app.get("/jobs", response_class=HTMLResponse, dependencies=[Depends(ensure_ops)])
async def jobs_page(request: Request) -> HTMLResponse:
    flash_message = request.query_params.get("flash")
    flash_level = request.query_params.get("level", "info")
    stats: dict[str, Any] | None = None
    failed_payload: dict[str, Any] | None = None
    pending_payload: dict[str, Any] | None = None
    async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
        headers = _ops_headers()
        stats = await _svarok_get(client, "/jobs/stats", headers=headers)
        failed_payload = await _svarok_get(client, "/jobs/recent", params={"status": "failed", "limit": 20}, headers=headers)
        pending_payload = await _svarok_get(client, "/jobs/recent", params={"status": "pending", "limit": 20}, headers=headers)

    context = {
        "stats": stats,
        "failed_jobs": (failed_payload or {}).get("items", []),
        "pending_jobs": (pending_payload or {}).get("items", []),
        "flash_message": flash_message,
        "flash_level": flash_level,
    }
    return templates.TemplateResponse(request, "jobs.html", context)


@app.get("/ops", response_class=HTMLResponse, dependencies=[Depends(ensure_ops)])
async def ops_page(request: Request) -> HTMLResponse:
    tenant = (request.query_params.get("tenant") or "").strip()
    summary = await _fetch_ops_summary(tenant=tenant or None)
    form = _ops_form_defaults()
    if tenant:
        form["tenant"] = tenant
    pipelines = _fetch_pipelines_overview()
    job_routes = _fetch_job_routes_overview()
    policies = _fetch_policies_overview()
    data_domains = _fetch_data_domains_overview()
    data_access = _fetch_data_access_overview()
    blocked_threats = _fetch_blocked_threats()
    llm_mode = _get_llm_mode_from_env()
    personas = _fetch_personas_overview()
    persona_access = _fetch_persona_access_overview()
    context = _ops_page_context(
        summary,
        form,
        pipelines=pipelines,
        job_routes=job_routes,
        policies=policies,
        data_domains=data_domains,
        data_domain_access=data_access,
        blocked_threats=blocked_threats,
        llm_mode=llm_mode,
        personas=personas,
        persona_access=persona_access,
    )
    return templates.TemplateResponse(request, "ops.html", context)


@app.get("/admin", response_class=HTMLResponse, name="ui_admin")
async def admin_console(request: Request) -> HTMLResponse:
    context = {"request": request}
    return templates.TemplateResponse(request, "admin.html", context)


@app.post("/ops/batch-requeue", response_class=HTMLResponse, dependencies=[Depends(ensure_ops)])
async def ops_batch_requeue(
    request: Request,
    action: str = Form("dry_run"),
    tenant: str = Form(""),
    limit: int = Form(_OPS_DEFAULT_LIMIT),
    include_poison: bool = Form(False),
    since: str = Form(""),
) -> HTMLResponse:
    tenant_value = tenant.strip()
    since_value = since.strip()
    dry_run = action != "apply"
    safe_limit = max(1, min(limit, _OPS_MAX_LIMIT))
    params: dict[str, Any] = {
        "limit": safe_limit,
        "dry_run": "true" if dry_run else "false",
    }
    if tenant_value:
        params["tenant"] = tenant_value
    if include_poison:
        params["include_poison"] = "true"
    if since_value:
        params["since"] = since_value

    result_payload: dict[str, Any] | None = None
    error_message: str | None = None
    async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
        result_payload, error_message = await _svarok_post(
            client,
            "/ops/jobs/requeue-failed",
            params=params,
            headers=_ops_headers(),
        )

    summary = await _fetch_ops_summary(tenant=tenant_value or None)
    form = {
        "tenant": tenant_value,
        "limit": safe_limit,
        "include_poison": include_poison,
        "since": since_value,
    }
    pipelines = _fetch_pipelines_overview()
    job_routes = _fetch_job_routes_overview()
    policies = _fetch_policies_overview()
    data_domains = _fetch_data_domains_overview()
    data_access = _fetch_data_access_overview()
    blocked_threats = _fetch_blocked_threats()
    llm_mode = _get_llm_mode_from_env()
    personas = _fetch_personas_overview()
    persona_access = _fetch_persona_access_overview()
    context = _ops_page_context(
        summary,
        form,
        result=result_payload,
        result_action="dry_run" if dry_run else "apply",
        error=error_message,
        pipelines=pipelines,
        job_routes=job_routes,
        policies=policies,
        data_domains=data_domains,
        data_domain_access=data_access,
        blocked_threats=blocked_threats,
        llm_mode=llm_mode,
        personas=personas,
        persona_access=persona_access,
    )
    return templates.TemplateResponse(request, "ops.html", context)


@app.post("/ops/policies/activate", response_class=HTMLResponse, dependencies=[Depends(ensure_ops)])
async def ops_activate_policy(
    request: Request,
    policy_id: str = Form(...),
    version: int = Form(...),
    admin_token: str = Form(""),
) -> HTMLResponse:
    token_expected = (SVAROK_ADMIN_TOKEN or "").strip()
    error_message: str | None = None
    activation_result: dict[str, Any] | None = None
    if not token_expected or not admin_token or not hmac.compare_digest(admin_token.strip(), token_expected):
        error_message = "Неверный X-Admin-Token"
    else:
        try:
            policy_uuid = uuid.UUID(policy_id)
        except ValueError:
            error_message = "Некорректный policy_id"
        else:
            session: Session = SessionLocal()
            try:
                with session.begin():
                    try:
                        activation_result = _activate_policy_version_record(
                            session,
                            policy_uuid=policy_uuid,
                            version=version,
                            admin_actor=_admin_actor(request),
                        )
                    except PolicyActivationError as exc:
                        if exc.reason == "policy_not_found":
                            error_message = "Политика не найдена"
                        elif exc.reason == "version_not_found":
                            error_message = "Версия не найдена"
                        else:
                            error_message = "Не удалось переключить политику"
                    except Exception as exc:  # pragma: no cover - defensive
                        logger.exception("ops_policy_activate_failed", error=str(exc))
                        error_message = "Не удалось переключить политику"
            finally:
                session.close()
            if activation_result:
                policy_loader.invalidate_policy_cache(activation_result.get("policy_key"))
    form = _ops_form_defaults()
    summary = await _fetch_ops_summary()
    pipelines = _fetch_pipelines_overview()
    job_routes = _fetch_job_routes_overview()
    policies = _fetch_policies_overview()
    data_domains = _fetch_data_domains_overview()
    data_access = _fetch_data_access_overview()
    blocked_threats = _fetch_blocked_threats()
    llm_mode = _get_llm_mode_from_env()
    personas = _fetch_personas_overview()
    persona_access = _fetch_persona_access_overview()
    context = _ops_page_context(
        summary,
        form,
        result=activation_result,
        result_action="policy_activation",
        error=error_message,
        pipelines=pipelines,
        job_routes=job_routes,
        policies=policies,
        data_domains=data_domains,
        data_domain_access=data_access,
        blocked_threats=blocked_threats,
        llm_mode=llm_mode,
        personas=personas,
        persona_access=persona_access,
    )
    return templates.TemplateResponse(request, "ops.html", context)


@app.post("/jobs/{job_id}/requeue", dependencies=[Depends(ensure_ops)])
async def jobs_requeue_action(job_id: int) -> RedirectResponse:
    try:
        async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
            response = await client.post(f"/jobs/{job_id}/requeue", headers=_ops_headers())
    except Exception as exc:  # pragma: no cover - network edge
        logger.error("jobs_requeue_request_failed", job_id=job_id, error=str(exc))
        return _redirect_with_flash("Svarok недоступен, попробуйте позже", "error")

    if response.status_code == 200:
        logger.info("jobs_requeue_ui_success", job_id=job_id)
        return _redirect_with_flash(f"Задача {job_id} возвращена в очередь", "success")
    if response.status_code == 409:
        logger.info("jobs_requeue_ui_conflict", job_id=job_id)
        return _redirect_with_flash("Можно requeue только задачи в статусе failed", "warning")
    if response.status_code == 404:
        logger.info("jobs_requeue_ui_missing", job_id=job_id)
        return _redirect_with_flash("Задача не найдена", "warning")

    logger.error("jobs_requeue_ui_error", job_id=job_id, status=response.status_code, body=response.text[:200])
    return _redirect_with_flash("Svarok вернул ошибку, попробуйте позже", "error")


@app.post("/jobs/clear", dependencies=[Depends(ensure_ops)])
async def jobs_clear_action() -> RedirectResponse:
    try:
        async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
            response = await client.post("/jobs/clear", headers=_ops_headers())
    except Exception as exc:  # pragma: no cover - network edge
        logger.error("jobs_clear_request_failed", error=str(exc))
        return _redirect_with_flash("Svarok недоступен, попробуйте позже", "error")

    if response.status_code == 200:
        payload: dict[str, Any] = {}
        try:
            if response.content:
                payload = response.json()
        except ValueError:
            payload = {}
        deleted_raw = payload.get("deleted")
        try:
            deleted = int(deleted_raw) if deleted_raw is not None else 0
        except (TypeError, ValueError):
            deleted = 0
        logger.info("jobs_clear_ui_success", deleted=deleted)
        message = f"Очередь очищена: удалено {deleted} задач" if deleted else "Очередь уже пуста"
        return _redirect_with_flash(message, "success")

    logger.error("jobs_clear_ui_error", status=response.status_code, body=response.text[:200])
    return _redirect_with_flash("Не удалось очистить очередь", "error")


@app.post("/ingest/upload")
async def ingest_upload(
    tenant_id: str = Form("demo"),
    source: str = Form("investor_demo"),
    document: UploadFile = File(...),
):
    filename = document.filename or "document"
    content = await document.read()
    mime = _detect_mime(document)
    ensure_supported_mime(mime)
    tenant_value = tenant_id.strip() or "demo"
    source_value = source.strip() or "investor_demo"
    actor = build_actor_envelope(
        actor_id=f"ui:{tenant_value}",
        actor_type="human",
        source=source_value,
        tenant_id=tenant_value,
        fallback_actor_id=_fallback_actor_id(tenant_value, source_value),
    )
    try:
        result = await ingest_document(
            SessionLocal,
            tenant_id=tenant_value,
            source=source_value,
            mime=mime,
            content=content,
            actor=actor,
        )
    except IngestThrottledError as exc:
        raise HTTPException(
            status_code=429,
            detail="ingest_throttled",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    _gateway_counter.inc()
    logger.info("ui_ingest_uploaded", filename=filename, trace_id=result["trace_id"])
    return RedirectResponse(url=f"/replay/{result['doc_id']}", status_code=303)


@app.post("/ingest", response_model=IngestResponse)
async def ingest(payload: IngestRequest) -> JSONResponse:
    try:
        document_bytes = base64.b64decode(payload.content_base64)
    except binascii.Error as exc:
        logger.warning("ingest_invalid_base64")
        raise HTTPException(status_code=400, detail="invalid_base64") from exc

    try:
        result = await ingest_document(
            SessionLocal,
            tenant_id=payload.tenant_id,
            source=payload.source,
            mime=payload.mime,
            content=document_bytes,
            actor=_build_ingest_actor(payload),
        )
    except IngestThrottledError as exc:
        logger.info("ingest_throttled_response", tenant_id=payload.tenant_id, scope=exc.scope)
        return _throttled_response(exc, payload.tenant_id)
    _gateway_counter.inc()
    response = IngestResponse(
        doc_id=result["doc_id"],
        trace_id=result["trace_id"],
        status=result["status"],
    )
    status_code = 202 if result["status"] == "received" else 200
    snapshot = _queue_header_snapshot(payload.tenant_id)
    return make_ingest_response(
        status=response.status,
        trace_id=response.trace_id,
        depth=snapshot.tenant_pending,
        eta_seconds=snapshot.eta_seconds,
        status_code=status_code,
        extra_body={"doc_id": response.doc_id},
    )


@app.get("/replay/{trace_id}", response_class=HTMLResponse, name="ui_replay", dependencies=[Depends(ensure_ops)])
async def replay_page(trace_id: str, request: Request) -> HTMLResponse:
    document, events = _load_replay_payload(trace_id)
    context = {"document": document, "events": events, "trace_id": trace_id}
    return templates.TemplateResponse(request, "replay.html", context)


@app.get("/ops/doc/download", dependencies=[Depends(ensure_ops)])
async def ops_doc_download(
    doc_id: str = Query("", alias="doc_id"),
    trace_id: str = Query("", alias="trace_id"),
) -> Response:
    doc_value = (doc_id or "").strip()
    trace_value = (trace_id or "").strip()
    if not doc_value and trace_value:
        doc_value = _resolve_doc_id_from_trace(trace_value)
    if not doc_value:
        raise HTTPException(status_code=400, detail="doc_id_or_trace_required")
    try:
        uuid.UUID(doc_value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="doc_id_invalid") from exc

    headers = _ops_headers()
    if not headers:
        raise HTTPException(status_code=500, detail="admin_token_missing")

    try:
        async with httpx.AsyncClient(base_url=SVAROK_URL, timeout=SVAROK_TIMEOUT) as client:
            response = await client.get(f"/ops/doc/{doc_value}/download", headers=headers)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:200] if exc.response else ""
        logger.warning(
            "ops_doc_download_failed",
            doc_id=doc_value,
            status=exc.response.status_code if exc.response else "unknown",
            detail=detail,
        )
        raise HTTPException(status_code=exc.response.status_code, detail="ops_download_failed") from exc
    except Exception as exc:  # pragma: no cover - network edge
        logger.error("ops_doc_download_error", doc_id=doc_value, error=str(exc))
        raise HTTPException(status_code=502, detail="svarok_unavailable") from exc

    proxy = Response(
        content=response.content,
        media_type=response.headers.get("Content-Type", "application/octet-stream"),
    )
    disposition = response.headers.get("Content-Disposition")
    proxy.headers["Content-Disposition"] = disposition or f'attachment; filename="{doc_value}.bin"'
    return proxy


def _normalize_uuid_list(values: list[str]) -> list[uuid.UUID]:
    normalized: list[uuid.UUID] = []
    for raw in values:
        try:
            normalized.append(uuid.UUID(str(raw)))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail="attachment_id_invalid") from exc
    return normalized


def _ensure_owned_attachments(session: Session, attachment_ids: list[str], actor_id: str) -> list[str]:
    if not attachment_ids:
        return []
    normalized = _normalize_uuid_list(attachment_ids)
    actor_uuid = uuid.UUID(actor_id)
    rows = (
        session.execute(
            sa.select(models.chat_files.c.id).where(
                sa.and_(
                    models.chat_files.c.id.in_(normalized),
                    models.chat_files.c.owner_actor_id == actor_uuid,
                )
            )
        )
        .scalars()
        .all()
    )
    owned = {str(row) for row in rows}
    missing = [value for value in normalized if str(value) not in owned]
    if missing:
        raise HTTPException(status_code=403, detail="attachment_forbidden")
    return [str(value) for value in normalized]


def _chat_session_ordering() -> list[Any]:
    return [
        sa.desc(sa.func.coalesce(models.chat_sessions.c.last_message_at, models.chat_sessions.c.created_at)),
        models.chat_sessions.c.created_at.desc(),
    ]


def _get_chat_session_row(
    session: Session,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
) -> Mapping[str, Any] | None:
    stmt = (
        sa.select(
            models.chat_sessions.c.id,
            models.chat_sessions.c.user_id,
            models.chat_sessions.c.title,
            models.chat_sessions.c.persona_key,
            models.chat_sessions.c.created_at,
            models.chat_sessions.c.updated_at,
            models.chat_sessions.c.last_message_at,
        )
        .where(models.chat_sessions.c.id == session_id)
        .where(models.chat_sessions.c.user_id == user_id)
        .limit(1)
    )
    return session.execute(stmt).mappings().first()


def _get_persona_row(session: Session, persona_key: str) -> Mapping[str, Any] | None:
    stmt = (
        sa.select(
            models.chat_personas.c.key,
            models.chat_personas.c.label,
            models.chat_personas.c.description,
            models.chat_personas.c.system_prompt,
            models.chat_personas.c.input_policy_key,
            models.chat_personas.c.output_policy_key,
            models.chat_personas.c.file_policy_key,
            models.chat_personas.c.created_at,
        )
        .where(models.chat_personas.c.key == persona_key)
        .limit(1)
    )
    return session.execute(stmt).mappings().first()


def _persona_session_counts(session: Session) -> dict[str, int]:
    stmt = (
        sa.select(
            models.chat_sessions.c.persona_key.label("persona_key"),
            sa.func.count(models.chat_sessions.c.id).label("session_count"),
        )
        .group_by(models.chat_sessions.c.persona_key)
    )
    rows = session.execute(stmt).mappings().all()
    counts: dict[str, int] = {}
    for row in rows:
        key = _sanitize_persona_key(row.get("persona_key"))
        counts[key] = int(row.get("session_count") or 0)
    return counts


def _persona_usage_count(session: Session, persona_key: str) -> int:
    stmt = sa.select(models.chat_sessions.c.persona_key)
    rows = session.execute(stmt).mappings().all()
    target = _sanitize_persona_key(persona_key)
    count = 0
    for row in rows:
        if _sanitize_persona_key(row.get("persona_key")) == target:
            count += 1
    return count


def _ensure_owned_chat_session(
    session: Session,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
) -> Mapping[str, Any]:
    row = _get_chat_session_row(session, user_id=user_id, session_id=session_id)
    if not row:
        raise HTTPException(status_code=404, detail="chat_session_not_found")
    return row


def _ensure_default_chat_session(
    session: Session,
    *,
    user_id: uuid.UUID,
) -> Mapping[str, Any]:
    default_stmt = (
        sa.select(
            models.chat_sessions.c.id,
            models.chat_sessions.c.user_id,
            models.chat_sessions.c.title,
            models.chat_sessions.c.persona_key,
            models.chat_sessions.c.created_at,
            models.chat_sessions.c.updated_at,
            models.chat_sessions.c.last_message_at,
        )
        .where(models.chat_sessions.c.user_id == user_id)
        .where(models.chat_sessions.c.title == DEFAULT_CHAT_SESSION_TITLE)
        .order_by(models.chat_sessions.c.created_at.asc())
        .limit(1)
    )
    row = session.execute(default_stmt).mappings().first()
    if row:
        return row

    fallback_stmt = (
        sa.select(
            models.chat_sessions.c.id,
            models.chat_sessions.c.user_id,
            models.chat_sessions.c.title,
            models.chat_sessions.c.persona_key,
            models.chat_sessions.c.created_at,
            models.chat_sessions.c.updated_at,
            models.chat_sessions.c.last_message_at,
        )
        .where(models.chat_sessions.c.user_id == user_id)
        .order_by(*_chat_session_ordering())
        .limit(1)
    )
    row = session.execute(fallback_stmt).mappings().first()
    if row:
        return row

    new_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    session.execute(
        sa.insert(models.chat_sessions).values(
            id=new_id,
            user_id=user_id,
            title=DEFAULT_CHAT_SESSION_TITLE,
            created_at=now,
            updated_at=now,
            last_message_at=None,
        )
    )
    session.commit()
    created = _get_chat_session_row(session, user_id=user_id, session_id=new_id)
    if not created:
        raise HTTPException(status_code=500, detail="chat_session_init_failed")
    return created


def _touch_chat_session(chat_session_id: uuid.UUID, *, last_message_at: datetime | None = None) -> None:
    session: Session = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        values: dict[str, Any] = {"updated_at": now}
        if last_message_at is not None:
            values["last_message_at"] = last_message_at
        session.execute(
            sa.update(models.chat_sessions)
            .where(models.chat_sessions.c.id == chat_session_id)
            .values(**values)
        )
        session.commit()
    except Exception:  # pragma: no cover - defensive
        session.rollback()
        logger.warning("chat_session_touch_failed", chat_session_id=str(chat_session_id))
    finally:
        session.close()


def _session_preview_text(text: str | None) -> str | None:
    if not text:
        return None
    value = text.strip()
    if not value:
        return None
    if len(value) <= CHAT_SESSION_PREVIEW_CHARS:
        return value
    return value[-CHAT_SESSION_PREVIEW_CHARS:]


def _chat_session_preview_map(
    session: Session,
    session_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, str | None]:
    if not session_ids:
        return {}
    last_created = (
        sa.select(
            models.chat_messages.c.chat_session_id.label("chat_session_id"),
            sa.func.max(models.chat_messages.c.created_at).label("max_created_at"),
        )
        .where(models.chat_messages.c.chat_session_id.in_(session_ids))
        .group_by(models.chat_messages.c.chat_session_id)
        .subquery()
    )
    stmt = (
        sa.select(
            models.chat_messages.c.chat_session_id,
            models.chat_messages.c.message_text,
        )
        .select_from(
            models.chat_messages.join(
                last_created,
                sa.and_(
                    models.chat_messages.c.chat_session_id == last_created.c.chat_session_id,
                    models.chat_messages.c.created_at == last_created.c.max_created_at,
                ),
            )
        )
    )
    rows = session.execute(stmt).mappings().all()
    previews: dict[uuid.UUID, str | None] = {}
    for row in rows:
        session_value = row.get("chat_session_id")
        try:
            session_id = session_value if isinstance(session_value, uuid.UUID) else uuid.UUID(str(session_value))
        except (TypeError, ValueError):
            continue
        previews[session_id] = _session_preview_text(row.get("message_text"))
    return previews


def _serialize_chat_session(row: Mapping[str, Any], preview_map: Mapping[uuid.UUID, str | None]) -> dict[str, Any]:
    raw_id = row.get("id")
    try:
        session_id = raw_id if isinstance(raw_id, uuid.UUID) else uuid.UUID(str(raw_id))
    except (TypeError, ValueError):
        session_id = None
    preview = preview_map.get(session_id) if session_id else None
    persona_key = _session_persona_key(row)
    return {
        "id": str(session_id) if session_id else None,
        "title": row.get("title"),
        "persona_key": persona_key,
        "persona_label": _persona_label(persona_key),
        "created_at": _serialize_timestamp(row.get("created_at")),
        "updated_at": _serialize_timestamp(row.get("updated_at")),
        "last_message_at": _serialize_timestamp(row.get("last_message_at")),
        "preview": preview,
    }


def _serialize_persona_row(row: Mapping[str, Any]) -> dict[str, Any]:
    system_prompt = (row.get("system_prompt") or "").strip()
    preview = system_prompt[:CHAT_PERSONA_PREVIEW_CHARS] if system_prompt else ""
    return {
        "key": row.get("key"),
        "label": row.get("label"),
        "description": row.get("description"),
        "system_prompt": system_prompt,
        "system_prompt_preview": preview,
        "input_policy_key": row.get("input_policy_key"),
        "output_policy_key": row.get("output_policy_key"),
        "file_policy_key": row.get("file_policy_key"),
        "recommended_data_domain_key": _recommended_domain_for_persona(row.get("key")),
        "created_at": _serialize_timestamp(row.get("created_at")),
        "session_count": row.get("session_count", 0),
    }


def _detect_blocked_keyword(text: str, keywords: tuple[str, ...]) -> str | None:
    lowered = text.lower()
    for keyword in keywords:
        if keyword in lowered:
            return keyword
    return None


def _truncate_chat_text(value: str, *, limit: int | None = None) -> str:
    value = value.strip()
    boundary = limit or CHAT_RESPONSE_MAX_CHARS
    if len(value) <= boundary:
        return value
    return value[:boundary]


_POLICY_META_FIELDS = ("policy_key", "policy_version", "policy_version_id", "policy_source")


def _policy_metadata(snapshot: policy_loader.LoadedPolicy) -> dict[str, Any]:
    return {
        "policy_key": snapshot.policy_key,
        "policy_version": snapshot.version,
        "policy_version_id": snapshot.version_id,
        "policy_source": snapshot.source,
    }


def _policy_override_available(session: Session, policy_key: str) -> bool:
    stmt = sa.select(models.policies.c.id).where(models.policies.c.key == policy_key).limit(1)
    exists = session.execute(stmt).scalar_one_or_none()
    if exists:
        return True
    snapshot = policy_loader.load_policy(policy_key, session_factory=SessionLocal)
    body = snapshot.body or {}
    return bool(body and len(body) > 1)


def _policy_keywords(body: Mapping[str, Any], fallback: tuple[str, ...]) -> tuple[str, ...]:
    keywords = body.get("blocked_keywords")
    if isinstance(keywords, list):
        normalized = tuple(str(keyword).lower() for keyword in keywords if keyword)
        if normalized:
            return normalized
    return fallback


def _policy_truncate_length(body: Mapping[str, Any], default: int) -> int:
    value = body.get("max_length")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _policy_max_file_size_bytes(body: Mapping[str, Any], fallback_mb: int) -> int:
    value = body.get("max_size_mb")
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = fallback_mb
    parsed = fallback_mb if parsed <= 0 else parsed
    return int(parsed * 1024 * 1024)


def _merge_policy_metadata(target: dict[str, Any], source: Mapping[str, Any] | None) -> None:
    if not source:
        return
    for field in _POLICY_META_FIELDS:
        value = source.get(field)
        if value is not None:
            target[field] = value


def _extract_pipeline_data(payload_json: Mapping[str, Any]) -> dict[str, Any] | None:
    data = payload_json.get("data")
    if isinstance(data, dict):
        return data
    pipeline_result = payload_json.get("pipeline_result")
    if not isinstance(pipeline_result, dict):
        return None
    final_output = pipeline_result.get("final_output")
    if isinstance(final_output, dict):
        return final_output
    steps = pipeline_result.get("steps")
    if isinstance(steps, list):
        for step in steps:
            if isinstance(step, dict) and step.get("status") == "failed":
                output = step.get("output")
                if isinstance(output, dict):
                    return output
    return None


def _chat_upstream_error_response(persona_key: str | None = None) -> JSONResponse:
    payload = {
        "ok": False,
        "blocked": False,
        "reason": "upstream_error",
        "error": "upstream_error",
        "message": "Chat backend unavailable",
    }
    persona_value, persona = _resolve_persona(persona_key)
    payload["persona_key"] = persona_value
    payload["persona_label"] = persona.label
    return JSONResponse(status_code=502, content=payload)


def _chat_actor_envelope(user: AuthenticatedUser, *, source: str = "web-chat") -> ActorEnvelope:
    return {
        "actor_id": user.actor_id,
        "actor_type": "human",
        "display_name": user.username,
        "source": source,
    }


def _store_chat_message_entry(
    *,
    owner_actor_id: uuid.UUID,
    role: str,
    message_text: str,
    trace_id: str | None,
    attachments: Sequence[str] | None = None,
    metadata: Mapping[str, Any] | None = None,
    chat_session_id: uuid.UUID,
    created_at: datetime | None = None,
) -> None:
    created = created_at or datetime.now(timezone.utc)
    payload = {
        "id": uuid.uuid4(),
        "owner_actor_id": owner_actor_id,
        "role": role,
        "message_text": message_text,
        "attachments": [str(value) for value in (attachments or [])],
        "metadata": dict(metadata or {}),
        "trace_id": uuid.UUID(trace_id) if trace_id else None,
        "chat_session_id": chat_session_id,
        "created_at": created,
    }
    session: Session = SessionLocal()
    try:
        session.execute(sa.insert(models.chat_messages).values(**payload))
        session.commit()
    except Exception as exc:  # pragma: no cover - diagnostics
        session.rollback()
        logger.exception("chat_message_store_failed", role=role)
        raise
    finally:
        session.close()


def _record_chat_message_event(
    action: str,
    *,
    actor_id: str,
    trace_id: str,
    data: Mapping[str, Any],
) -> None:
    session: Session = SessionLocal()
    try:
        session.execute(
            sa.insert(models.audit_log).values(
                tenant_id=CHAT_TENANT_ID,
                actor=actor_id,
                action=action,
                obj_type="chat_message",
                obj_id=trace_id,
                data=dict(data),
            )
        )
        session.commit()
    except Exception:  # pragma: no cover - diagnostics
        session.rollback()
        logger.exception("chat_message_audit_failed", action=action)
    finally:
        session.close()


def _chat_message_domains(domains: Iterable[Mapping[str, Any]]) -> list[str]:
    seen: list[str] = []
    for domain in domains:
        key = (domain.get("key") or "").strip().lower()
        if not key:
            continue
        if key not in seen:
            seen.append(key)
    return seen


def _policy_metadata_from_payload(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if not payload:
        return metadata
    for field in _POLICY_META_FIELDS:
        value = payload.get(field)
        if value is not None:
            metadata[field] = value
    return metadata


def _complete_chat_message(
    *,
    owner_actor_id: uuid.UUID,
    actor_id: str,
    trace_id: str,
    response_text: str,
    blocked: bool,
    reason: str | None,
    attachments: Sequence[str],
    domains: Sequence[str],
    policy: Mapping[str, Any] | None = None,
    banner: str | None = None,
    chat_session_id: uuid.UUID,
) -> None:
    metadata: dict[str, Any] = {
        "blocked": blocked,
        "reason": reason,
        "domains": list(domains),
        "attachments": list(attachments),
        "chat_session_id": str(chat_session_id),
    }
    if banner:
        metadata["banner"] = banner
    metadata.update(policy or {})
    created_at = datetime.now(timezone.utc)
    _store_chat_message_entry(
        owner_actor_id=owner_actor_id,
        role="assistant",
        message_text=response_text,
        trace_id=trace_id,
        attachments=attachments,
        metadata=metadata,
        chat_session_id=chat_session_id,
        created_at=created_at,
    )
    event_payload = dict(metadata)
    event_payload["message_text"] = response_text
    event_payload["chat_session_id"] = str(chat_session_id)
    _record_chat_message_event(
        "chat_message_finished",
        actor_id=actor_id,
        trace_id=trace_id,
        data=event_payload,
    )
    _touch_chat_session(chat_session_id, last_message_at=created_at)


def _enqueue_chat_file_vet_job(
    session: Session,
    *,
    file_id: uuid.UUID,
    owner: AuthenticatedUser,
    persona_key: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    trace_id = uuid.uuid4()
    persona_value, _ = _resolve_persona(persona_key)
    payload = {
        "file_id": str(file_id),
        "tenant_id": CHAT_FILE_TENANT_ID,
        "trace_id": str(trace_id),
        "actor": _chat_actor_envelope(owner, source="chat_upload"),
        "chat_session_id": owner.actor_id,
        "owner_actor_id": owner.actor_id,
        "persona_key": persona_value,
    }
    session.execute(
        sa.insert(models.jobs).values(
            doc_id=file_id,
            job_type=CHAT_FILE_VET_JOB_TYPE,
            trace_id=trace_id,
            payload=payload,
            run_at=now,
            status="pending",
            priority=0,
            attempts=0,
            created_at=now,
        )
    )
    session.execute(
        sa.update(models.chat_files)
        .where(models.chat_files.c.id == file_id)
        .values(vet_trace_id=trace_id)
    )
    logger.info(
        "chat_file_vet_job_enqueued",
        file_id=str(file_id),
        trace_id=str(trace_id),
        job_type=CHAT_FILE_VET_JOB_TYPE,
    )
    return str(trace_id)


def _fetch_chat_file_rows(session: Session, attachment_ids: list[str]) -> dict[str, Mapping[str, Any]]:
    if not attachment_ids:
        return {}
    results: dict[str, Mapping[str, Any]] = {}
    for raw_id in attachment_ids:
        try:
            file_uuid = uuid.UUID(raw_id)
        except (TypeError, ValueError):
            continue
        row = (
            session.execute(
                sa.select(
                    models.chat_files.c.id,
                    models.chat_files.c.vet_status,
                    models.chat_files.c.vet_reason,
                    models.chat_files.c.original_name,
                    models.chat_files.c.mime_type,
                    models.chat_files.c.size_bytes,
                    models.chat_files.c.data_domain_id,
                    models.chat_files.c.vet_policy_key,
                    models.chat_files.c.vet_policy_version,
                    models.chat_files.c.vet_policy_version_id,
                    models.chat_files.c.vet_policy_source,
                    models.chat_files.c.vet_trace_id,
                    models.chat_files.c.created_at,
                ).where(models.chat_files.c.id == file_uuid)
            )
            .mappings()
            .first()
        )
        if row:
            results[str(row["id"])] = dict(row)
    _populate_data_domain_fields(session, results.values())
    return results


def _load_chat_files_for_owner(session: Session, actor_id: uuid.UUID) -> list[dict[str, Any]]:
    row_mappings = (
        session.execute(
            sa.select(
                models.chat_files.c.id,
                models.chat_files.c.original_name,
                models.chat_files.c.mime_type,
                models.chat_files.c.size_bytes,
                models.chat_files.c.vet_status,
                models.chat_files.c.vet_reason,
                models.chat_files.c.data_domain_id,
                models.chat_files.c.vet_policy_key,
                models.chat_files.c.vet_policy_version,
                models.chat_files.c.vet_policy_version_id,
                models.chat_files.c.vet_policy_source,
                models.chat_files.c.vet_trace_id,
                models.chat_files.c.created_at,
            )
            .where(models.chat_files.c.owner_actor_id == actor_id)
            .order_by(models.chat_files.c.created_at.desc())
        )
        .mappings()
        .all()
    )
    rows = [dict(row) for row in row_mappings]
    _populate_data_domain_fields(session, rows)
    return rows


def _select_chat_files_for_tools(session: Session, file_ids: list[uuid.UUID]) -> list[Mapping[str, Any]]:
    if not file_ids:
        return []
    rows: list[Mapping[str, Any]] = []
    for file_id in file_ids:
        row = (
            session.execute(
                sa.select(
                    models.chat_files.c.id,
                    models.chat_files.c.owner_actor_id,
                    models.chat_files.c.original_name,
                    models.chat_files.c.stored_path,
                    models.chat_files.c.mime_type,
                    models.chat_files.c.size_bytes,
                    models.chat_files.c.vet_status,
                    models.chat_files.c.vet_reason,
                    models.chat_files.c.data_domain_id,
                ).where(models.chat_files.c.id == file_id)
            )
            .mappings()
            .first()
        )
        if row:
            rows.append(dict(row))
    _populate_data_domain_fields(session, rows)
    return rows


def _chat_file_guard_response(
    *,
    ok: bool,
    message: str,
    reason: str,
    blocked: bool,
    status_code: int = 200,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    payload: dict[str, Any] = {
        "ok": ok,
        "blocked": blocked,
        "reason": reason,
        "message": message,
    }
    if extra:
        payload.update(extra)
    persona_value, persona = _resolve_persona(payload.get("persona_key"))
    payload["persona_key"] = persona_value
    payload["persona_label"] = persona.label
    return JSONResponse(status_code=status_code, content=payload)


def _chat_data_access_denied_response(
    trace_id: str,
    domains: Iterable[Mapping[str, Any]],
    *,
    persona_key: str | None = None,
) -> JSONResponse:
    domain_keys = [domain.get("key") for domain in domains]
    payload = {
        "ok": False,
        "blocked": True,
        "reason": DATA_DOMAIN_DENIED_REASON,
        "error": DATA_DOMAIN_DENIED_REASON,
        "message": CHAT_FILE_DOMAIN_DENIED_MESSAGE,
        "trace_id": trace_id,
        "domains": domain_keys,
    }
    persona_value, persona = _resolve_persona(persona_key)
    payload["persona_key"] = persona_value
    payload["persona_label"] = persona.label
    return JSONResponse(status_code=200, content=payload)


def _persona_access_denied_response(
    persona_key: str | None,
    *,
    status_code: int = 403,
    trace_id: str | None = None,
    chat_session_id: str | None = None,
    blocked: bool | None = None,
) -> JSONResponse:
    persona_value, persona = _resolve_persona(persona_key)
    payload: dict[str, Any] = {
        "ok": False,
        "error": PERSONA_ACCESS_DENIED_REASON,
        "reason": PERSONA_ACCESS_DENIED_REASON,
        "message": PERSONA_ACCESS_DENIED_MESSAGE,
        "persona_key": persona_value,
        "persona_label": persona.label,
        "details": {
            "persona_key": persona_value,
            "reason": PERSONA_ACCESS_DENIED_MESSAGE,
        },
    }
    if blocked is not None:
        payload["blocked"] = blocked
    if trace_id:
        payload["trace_id"] = trace_id
    if chat_session_id:
        payload["chat_session_id"] = chat_session_id
    return JSONResponse(status_code=status_code, content=payload)


@app.post("/auth/login")
async def auth_login(payload: AuthLoginRequest) -> JSONResponse:
    session: Session = SessionLocal()
    try:
        user_row = (
            session.execute(
                sa.select(
                    models.users.c.id,
                    models.users.c.username,
                    models.users.c.password_hash,
                    models.users.c.actor_id,
                ).where(models.users.c.username == payload.username)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    if not user_row or not verify_password(payload.password, user_row["password_hash"]):
        return JSONResponse(status_code=401, content={"ok": False, "error": "invalid_credentials"})
    token = create_auth_token(user_row)
    return JSONResponse({"ok": True, "access_token": token, "token_type": "bearer"})


@app.get("/chat/profile")
async def chat_profile(current_user: AuthenticatedUser = Depends(ensure_user)) -> JSONResponse:
    actor_uuid = uuid.UUID(current_user.actor_id)
    session: Session = SessionLocal()
    persona_records: list[PersonaRecord] = []
    default_persona_record: PersonaRecord | None = None
    allowed_persona_keys: set[str] | None = None
    domain_rows: list[Mapping[str, Any]] = []
    available_domains: list[Mapping[str, Any]] = []
    try:
        actor_row = _get_actor_row(session, actor_uuid)
        try:
            domain_stmt = (
                sa.select(
                    models.data_domain_access.c.data_domain_id.label("data_domain_id"),
                    models.data_domains.c.key,
                    models.data_domains.c.description,
                )
                .select_from(
                    models.data_domain_access.join(
                        models.data_domains,
                        models.data_domain_access.c.data_domain_id == models.data_domains.c.id,
                    )
                )
                .where(models.data_domain_access.c.actor_id == actor_uuid)
                .order_by(models.data_domains.c.key.asc())
            )
            domain_rows = session.execute(domain_stmt).mappings().all()
            available_domains = (
                session.execute(
                    sa.select(
                        models.data_domains.c.id,
                        models.data_domains.c.key,
                        models.data_domains.c.description,
                    ).order_by(models.data_domains.c.key.asc())
                )
                .mappings()
                .all()
            )
        except sa_exc.SQLAlchemyError as exc:
            logger.warning("chat_profile_domain_query_failed", error=str(exc))
            domain_rows = []
            available_domains = []
        allowed_persona_keys = _get_allowed_persona_keys_for_actor(session, actor_uuid)
        persona_records = persona_store.list_personas(session=session)
        default_persona_record = persona_store.default(session=session)
    finally:
        session.close()
    domain_payload = [
        {
            "id": str(row.get("data_domain_id")),
            "key": row.get("key"),
            "description": row.get("description"),
        }
        for row in domain_rows
    ]
    available_payload = [
        {
            "id": str(row.get("id")),
            "key": row.get("key"),
            "description": row.get("description"),
        }
        for row in available_domains
    ]
    actor_type = (actor_row or {}).get("actor_type") or "human"
    roles = [actor_type]
    visible_personas = persona_records
    if allowed_persona_keys is not None:
        filtered_personas = [persona for persona in persona_records if persona.key in allowed_persona_keys]
        if filtered_personas:
            visible_personas = filtered_personas
    persona_payload = [
        {
            "key": persona.key,
            "label": persona.label,
            "description": persona.description,
            "system_prompt_preview": persona.preview(CHAT_PERSONA_PREVIEW_CHARS),
            "input_policy_key": persona.input_policy_key,
            "output_policy_key": persona.output_policy_key,
            "file_policy_key": persona.file_policy_key,
            "recommended_data_domain_key": _recommended_domain_for_persona(persona.key),
        }
        for persona in visible_personas
    ]
    default_persona = default_persona_record or persona_store.default()
    if allowed_persona_keys is not None and visible_personas:
        if default_persona.key not in {persona.key for persona in visible_personas}:
            default_persona = visible_personas[0]
    response = {
        "ok": True,
        "user": {
            "username": current_user.username,
            "actor_id": current_user.actor_id,
            "actor_type": actor_type,
            "display_name": (actor_row or {}).get("display_name") or current_user.username,
            "roles": roles,
            "domains": domain_payload,
            "available_domains": available_payload,
            "can_access_admin": actor_type in {"ops", "service"},
        },
        "personas": persona_payload,
        "default_persona": default_persona.key,
    }
    return JSONResponse(response)


@app.post("/chat/upload")
async def chat_upload(
    current_user: AuthenticatedUser = Depends(ensure_user),
    file: UploadFile | None = File(None),
    data_domain_key: str = Form(DEFAULT_DATA_DOMAIN_KEY),
    data_domain_key_override: str | None = Query(default=None),
    session_id: str | None = Form(default=None),
) -> JSONResponse:
    if file is None:
        raise HTTPException(status_code=400, detail="file_required")
    filename = _sanitize_upload_filename(file.filename)
    contents = await file.read()
    size_bytes = len(contents)
    if size_bytes == 0:
        raise HTTPException(status_code=400, detail="file_required")
    mime_type = file.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    file_id = uuid.uuid4()
    stored_name = f"{file_id}_{filename}"
    domain_key = _normalize_data_domain_key(data_domain_key_override or data_domain_key)
    try:
        quarantine_path, _ = _chat_file_paths(domain_key, stored_name)
    except ChatUploadPathError as exc:
        raise HTTPException(status_code=400, detail="invalid_data_domain") from exc
    upload_persona_key: str | None = None
    if session_id:
        try:
            upload_session_id = uuid.UUID(session_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid_session_id") from exc
        session_check: Session = SessionLocal()
        try:
            session_row = _ensure_owned_chat_session(
                session_check,
                user_id=uuid.UUID(current_user.user_id),
                session_id=upload_session_id,
            )
            upload_persona_key = _session_persona_key(session_row, session=session_check)
        finally:
            session_check.close()
    try:
        quarantine_path.parent.mkdir(parents=True, exist_ok=True)
        quarantine_path.write_bytes(contents)
    except OSError as exc:
        logger.error("chat_upload_write_failed", error=str(exc), path=str(quarantine_path))
        raise HTTPException(status_code=500, detail="upload_failed") from exc
    session: Session = SessionLocal()
    try:
        domain_row = _load_data_domain_by_key(session, domain_key)
        if not domain_row:
            raise HTTPException(status_code=400, detail="invalid_data_domain")
        domain_id = _ensure_uuid(domain_row.get("id"))
        if not domain_id:
            raise HTTPException(status_code=400, detail="invalid_data_domain")
        session.execute(
            sa.insert(models.chat_files).values(
                id=file_id,
                owner_actor_id=uuid.UUID(current_user.actor_id),
                data_domain_id=domain_id,
                original_name=filename,
                stored_path=str(quarantine_path),
                mime_type=mime_type,
                size_bytes=size_bytes,
                vet_status="uploaded",
                vet_reason=None,
            )
        )
        vet_trace_id = _enqueue_chat_file_vet_job(
            session,
            file_id=file_id,
            owner=current_user,
            persona_key=upload_persona_key,
        )
        session.commit()
    except Exception:
        session.rollback()
        quarantine_path.unlink(missing_ok=True)
        raise
    finally:
        session.close()
    logger.info(
        "chat_file_uploaded",
        user=current_user.username,
        file_id=str(file_id),
        path=str(quarantine_path),
        vet_status="uploaded",
        data_domain=domain_key,
        vet_trace_id=vet_trace_id,
    )
    file_payload = {
        "file_id": str(file_id),
        "original_name": filename,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
        "vet_status": "uploaded",
        "vet_reason": None,
        "data_domain_key": domain_key,
        "vet_trace_id": vet_trace_id,
    }
    response_body = {
        "ok": True,
        "file_id": file_payload["file_id"],
        "vet_status": "uploaded",
        "data_domain_key": domain_key,
        "file": file_payload,
    }
    return JSONResponse(response_body)


@app.post("/chat/send")
async def chat_send(
    payload: ChatSendRequest,
    current_user: AuthenticatedUser = Depends(ensure_user),
) -> JSONResponse:
    trace_id = str(uuid.uuid4())
    attachments: list[str] = []
    attachment_rows: dict[str, Mapping[str, Any]] = {}
    missing_domains: list[dict[str, Any]] = []
    file_domains: list[dict[str, Any]] = []
    owner_uuid = uuid.UUID(current_user.actor_id)
    user_uuid = uuid.UUID(current_user.user_id)
    requested_session_id = payload.session_id
    session_uuid = (
        requested_session_id
        if isinstance(requested_session_id, uuid.UUID)
        else (uuid.UUID(str(requested_session_id)) if requested_session_id else None)
    )
    session_row: Mapping[str, Any]
    session: Session = SessionLocal()
    allowed_persona_keys: set[str] | None = None
    try:
        allowed_persona_keys = _get_allowed_persona_keys_for_actor(session, owner_uuid)
        attachments = _ensure_owned_attachments(session, payload.attachment_ids, current_user.actor_id)
        attachment_rows = _fetch_chat_file_rows(session, attachments)
        if attachments:
            file_domains = _unique_file_domains(attachment_rows.values())
            allowed = _actor_domain_access_ids(session, owner_uuid)
            missing_domains = [
                domain
                for domain in file_domains
                if _ensure_uuid(domain.get("id")) not in allowed
            ]
        if session_uuid:
            session_row = _ensure_owned_chat_session(session, user_id=user_uuid, session_id=session_uuid)
        else:
            session_row = _ensure_default_chat_session(session, user_id=user_uuid)
    finally:
        session.close()
    chat_session_id_value = session_row.get("id")
    if not isinstance(chat_session_id_value, uuid.UUID):
        try:
            chat_session_id = uuid.UUID(str(chat_session_id_value))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=500, detail="chat_session_invalid") from exc
    else:
        chat_session_id = chat_session_id_value
    session_id_str = str(chat_session_id)
    session_persona = _session_persona_key(session_row)
    if not _persona_is_allowed(session_persona, allowed_persona_keys):
        _record_chat_message_event(
            "persona_access_denied",
            actor_id=current_user.actor_id,
            trace_id=trace_id,
            data={
                "persona_key": session_persona,
                "chat_session_id": session_id_str,
                "reason": PERSONA_ACCESS_DENIED_REASON,
            },
        )
        return _persona_access_denied_response(
            session_persona,
            status_code=403,
            trace_id=trace_id,
            chat_session_id=session_id_str,
            blocked=True,
        )
    domain_keys = _chat_message_domains(file_domains)
    message_text = payload.message.strip()
    conversation_mode = "file_analysis" if attachments else "text_guarded"
    mode_metadata = {"mode": conversation_mode, "persona_key": session_persona}
    start_metadata = {
        "domains": domain_keys,
        "attachments": attachments,
        "has_files": bool(attachments),
        "mode": conversation_mode,
        "chat_session_id": session_id_str,
        "persona_key": session_persona,
    }
    user_message_created_at = datetime.now(timezone.utc)
    _store_chat_message_entry(
        owner_actor_id=owner_uuid,
        role="user",
        message_text=message_text,
        trace_id=trace_id,
        attachments=attachments,
        metadata=start_metadata,
        chat_session_id=chat_session_id,
        created_at=user_message_created_at,
    )
    start_event = dict(start_metadata)
    start_event["message_text"] = message_text
    start_event["chat_session_id"] = session_id_str
    _record_chat_message_event(
        "chat_message_started",
        actor_id=current_user.actor_id,
        trace_id=trace_id,
        data=start_event,
    )
    _touch_chat_session(chat_session_id, last_message_at=user_message_created_at)

    def _emit_upstream_error() -> JSONResponse:
        return_text = "Chat backend unavailable"
        _complete_chat_message(
            owner_actor_id=owner_uuid,
            actor_id=current_user.actor_id,
            trace_id=trace_id,
            response_text=return_text,
            blocked=False,
            reason="upstream_error",
            attachments=attachments,
            domains=domain_keys,
            policy=mode_metadata,
            banner="pipeline_error",
            chat_session_id=chat_session_id,
        )
        return _chat_upstream_error_response(persona_key=session_persona)

    if missing_domains:
        _record_data_domain_event(
            "data_domain_access_denied",
            actor_id=current_user.actor_id,
            trace_id=trace_id,
            file_ids=attachments,
            domains=missing_domains,
        )
        _complete_chat_message(
            owner_actor_id=owner_uuid,
            actor_id=current_user.actor_id,
            trace_id=trace_id,
            response_text=CHAT_FILE_DOMAIN_DENIED_MESSAGE,
            blocked=True,
            reason=DATA_DOMAIN_DENIED_REASON,
            attachments=attachments,
            domains=domain_keys,
            policy=mode_metadata,
            banner="domain_denied",
            chat_session_id=chat_session_id,
        )
        return _chat_data_access_denied_response(trace_id, missing_domains, persona_key=session_persona)
    if attachments:
        logger.debug(
            "chat_send_attachment_statuses",
            attachment_count=len(attachments),
            statuses=[{"file_id": file_id, "vet_status": (attachment_rows.get(file_id) or {}).get("vet_status")} for file_id in attachments],
        )
    actor_payload = _chat_actor_envelope(current_user)
    toolgate_actor_id = CHAT_PIPELINE_ACTOR_ID
    tenant_id = CHAT_TENANT_ID
    job_type = CHAT_JOB_TYPE
    user_metadata = {
        "username": current_user.username,
        "actor_id": current_user.actor_id,
        "source": "web-chat",
        "persona_key": session_persona,
    }
    request_payload: dict[str, Any] = {
        "actor_id": current_user.actor_id,
        "chat_session_id": session_id_str,
        "message_text": message_text,
        "chat_context": [],
        "user_metadata": user_metadata,
        "persona_key": session_persona,
    }
    if attachments:
        blocked_files = [
            row for row in attachment_rows.values() if row.get("vet_status") in {"blocked", "error"}
        ]
        if blocked_files:
            reasons = [row.get("vet_reason") for row in blocked_files if row.get("vet_reason")]
            _complete_chat_message(
                owner_actor_id=owner_uuid,
                actor_id=current_user.actor_id,
                trace_id=trace_id,
                response_text=CHAT_FILE_BLOCKED_MESSAGE,
                blocked=True,
                reason="file_blocked",
                attachments=attachments,
                domains=domain_keys,
                policy=mode_metadata,
                banner="file_blocked",
                chat_session_id=chat_session_id,
            )
            return _chat_file_guard_response(
                ok=False,
                blocked=True,
                reason="file_blocked",
                message=CHAT_FILE_BLOCKED_MESSAGE,
                extra={
                    "blocked_ids": [str(row["id"]) for row in blocked_files],
                    "vet_reason": reasons[0] if reasons else None,
                    "persona_key": session_persona,
                },
            )
        pending = [
            row for row in attachment_rows.values() if row.get("vet_status") == "uploaded"
        ]
        if pending:
            _complete_chat_message(
                owner_actor_id=owner_uuid,
                actor_id=current_user.actor_id,
                trace_id=trace_id,
                response_text=CHAT_FILE_PENDING_MESSAGE,
                blocked=True,
                reason="vet_pending",
                attachments=attachments,
                domains=domain_keys,
                policy=mode_metadata,
                banner="vet_pending",
                chat_session_id=chat_session_id,
            )
            return _chat_file_guard_response(
                ok=False,
                blocked=True,
                reason="vet_pending",
                message=CHAT_FILE_PENDING_MESSAGE,
                extra={
                    "pending_ids": [str(row["id"]) for row in pending],
                    "persona_key": session_persona,
                },
            )
        if file_domains:
            _record_data_domain_event(
                "data_domain_access_granted",
                actor_id=current_user.actor_id,
                trace_id=trace_id,
                file_ids=attachments,
                domains=file_domains,
            )
        job_type = CHAT_FILE_ANALYSIS_JOB_TYPE
        tenant_id = CHAT_FILE_TENANT_ID
        request_payload = {
            "message_text": message_text,
            "file_ids": attachments,
            "actor": actor_payload,
            "actor_id": current_user.actor_id,
            "actor_username": current_user.username,
            "user_metadata": user_metadata,
            "file_domains": [domain.get("key") for domain in file_domains],
            "chat_session_id": session_id_str,
            "persona_key": session_persona,
        }
    body = {
        "job_type": job_type,
        "trace_id": trace_id,
        "tenant_id": tenant_id,
        "actor_id": toolgate_actor_id,
        "payload": request_payload,
    }
    try:
        response = await _toolgate_jobs_execute(body)
    except httpx.HTTPError as exc:
        logger.error("chat_toolgate_unavailable", error=str(exc))
        return _emit_upstream_error()
    if response.status_code >= 400:
        logger.warning("chat_toolgate_error", status=response.status_code, body=response.text[:200])
        return _emit_upstream_error()
    try:
        payload_json = response.json()
    except json.JSONDecodeError as exc:
        logger.warning("chat_toolgate_invalid_json", error=str(exc))
        return _emit_upstream_error()
    trace_hint = payload_json.get("trace_id") or trace_id
    data = _extract_pipeline_data(payload_json)
    if not isinstance(data, dict):
        return _emit_upstream_error()
    blocked = bool(data.get("blocked", False))
    reply_text = (
        data.get("final_text")
        or data.get("reply")
        or data.get("response_text")
        or data.get("message")
        or "Не удалось обработать запрос"
    )
    reason = data.get("error") or data.get("reason") or payload_json.get("error")
    final_payload = {
        "blocked": blocked,
        "reason": reason,
        "message": reply_text,
        "persona_key": session_persona,
    }
    final_payload["persona_label"] = _persona_label(session_persona)
    _merge_policy_metadata(final_payload, data)
    if trace_hint:
        final_payload["trace_id"] = trace_hint
    policy_meta = _policy_metadata_from_payload(final_payload)
    if trace_hint and trace_hint != trace_id:
        policy_meta["pipeline_trace_id"] = trace_hint
    data_ok = data.get("ok")
    pipeline_ok = payload_json.get("ok")
    is_ok = data_ok if data_ok is not None else pipeline_ok
    if not is_ok:
        final_payload["ok"] = False
        final_payload["chat_session_id"] = session_id_str
        if final_payload.get("reason") is None:
            final_payload["reason"] = payload_json.get("error") or data.get("error") or "chat_error"
        if not final_payload.get("message"):
            final_payload["message"] = "Не удалось обработать запрос"
        failure_reason = final_payload.get("reason")
        failure_text = final_payload.get("message", "Не удалось обработать запрос")
        failure_meta = dict(policy_meta)
        failure_meta.update(mode_metadata)
        _complete_chat_message(
            owner_actor_id=owner_uuid,
            actor_id=current_user.actor_id,
            trace_id=trace_id,
            response_text=failure_text,
            blocked=bool(final_payload.get("blocked", False)),
            reason=failure_reason,
            attachments=attachments,
            domains=domain_keys,
            policy=failure_meta,
            banner="pipeline_failed",
            chat_session_id=chat_session_id,
        )
        return JSONResponse(status_code=200, content=final_payload)
    final_payload["ok"] = True
    final_payload["chat_session_id"] = session_id_str
    success_banner = "guard_passed" if not blocked else "guard_blocked"
    success_meta = dict(policy_meta)
    success_meta.update(mode_metadata)
    _complete_chat_message(
        owner_actor_id=owner_uuid,
        actor_id=current_user.actor_id,
        trace_id=trace_id,
        response_text=reply_text,
        blocked=blocked,
        reason=reason,
        attachments=attachments,
        domains=domain_keys,
        policy=success_meta,
        banner=success_banner,
        chat_session_id=chat_session_id,
    )
    return JSONResponse(status_code=200, content=final_payload)


@app.get("/chat/history")
async def chat_history(
    limit: int = Query(50, ge=1, le=200),
    session_id: uuid.UUID | None = Query(default=None),
    current_user: AuthenticatedUser = Depends(ensure_user),
) -> JSONResponse:
    actor_uuid = uuid.UUID(current_user.actor_id)
    user_uuid = uuid.UUID(current_user.user_id)
    session_uuid = (
        session_id
        if isinstance(session_id, uuid.UUID)
        else (uuid.UUID(str(session_id)) if session_id else None)
    )
    session: Session = SessionLocal()
    allowed_persona_keys: set[str] | None = None
    session_persona_key = DEFAULT_CHAT_PERSONA_KEY
    try:
        allowed_persona_keys = _get_allowed_persona_keys_for_actor(session, actor_uuid)
        if session_uuid:
            active_session = _ensure_owned_chat_session(session, user_id=user_uuid, session_id=session_uuid)
        else:
            active_session = _ensure_default_chat_session(session, user_id=user_uuid)
        target_session_id = _ensure_uuid(active_session.get("id"))
        if not target_session_id:
            raise HTTPException(status_code=500, detail="chat_session_missing")
        session_persona_key = _session_persona_key(active_session, session=session)
        stmt = (
            sa.select(
                models.chat_messages.c.id,
                models.chat_messages.c.role,
                models.chat_messages.c.message_text,
                models.chat_messages.c.attachments,
                models.chat_messages.c.metadata,
                models.chat_messages.c.trace_id,
                models.chat_messages.c.chat_session_id,
                models.chat_messages.c.created_at,
            )
            .where(models.chat_messages.c.owner_actor_id == actor_uuid)
            .where(models.chat_messages.c.chat_session_id == target_session_id)
            .order_by(models.chat_messages.c.created_at.desc())
            .limit(limit)
        )
        rows = session.execute(stmt).mappings().all()
        attachment_ids: list[str] = []
        for row in rows:
            for attachment_id in row.get("attachments") or []:
                attachment_ids.append(str(attachment_id))
        attachment_rows = _fetch_chat_file_rows(session, attachment_ids)
        file_rows = _load_chat_files_for_owner(session, actor_uuid)
    finally:
        session.close()
    rows.reverse()
    messages = [_serialize_chat_history_message(row, attachment_rows) for row in rows]
    files = [_serialize_chat_file(row) for row in file_rows]
    return JSONResponse(
        {
            "messages": messages,
            "files": files,
            "session_persona_key": session_persona_key,
            "session_persona_allowed": _persona_is_allowed(session_persona_key, allowed_persona_keys),
        }
    )


def _serialize_chat_file(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "file_id": str(row["id"]),
        "original_name": row.get("original_name"),
        "mime_type": row.get("mime_type"),
        "size_bytes": row.get("size_bytes"),
        "vet_status": row.get("vet_status"),
        "vet_reason": row.get("vet_reason"),
        "data_domain_id": str(row.get("data_domain_id")) if row.get("data_domain_id") else None,
        "data_domain_key": row.get("data_domain_key"),
        "vet_policy_key": row.get("vet_policy_key"),
        "vet_policy_version": row.get("vet_policy_version"),
        "vet_policy_version_id": str(row.get("vet_policy_version_id")) if row.get("vet_policy_version_id") else None,
        "vet_policy_source": row.get("vet_policy_source"),
        "vet_trace_id": str(row.get("vet_trace_id")) if row.get("vet_trace_id") else None,
        "created_at": _serialize_timestamp(row.get("created_at")),
    }


def _serialize_chat_history_message(
    row: Mapping[str, Any],
    attachments: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    metadata = dict(row.get("metadata") or {})
    attachment_ids = [str(value) for value in (row.get("attachments") or [])]
    files = []
    for attachment_id in attachment_ids:
        file_row = attachments.get(attachment_id)
        if file_row:
            files.append(_serialize_chat_file(file_row))
    entry = {
        "id": str(row["id"]),
        "from": row.get("role") or "system",
        "text": row.get("message_text"),
        "files": files,
        "trace_id": str(row["trace_id"]) if row.get("trace_id") else None,
        "blocked": bool(metadata.get("blocked", False)),
        "reason": metadata.get("reason"),
        "domains": metadata.get("domains") or [],
        "banner": metadata.get("banner"),
        "created_at": _serialize_timestamp(row.get("created_at")),
    }
    persona_value, persona = _resolve_persona(metadata.get("persona_key"))
    entry["persona_key"] = persona_value
    entry["persona_label"] = persona.label
    pipeline_trace_id = metadata.get("pipeline_trace_id")
    if pipeline_trace_id:
        entry["pipeline_trace_id"] = pipeline_trace_id
    if metadata.get("mode"):
        entry["mode"] = metadata.get("mode")
    for field in _POLICY_META_FIELDS:
        value = metadata.get(field)
        if value is not None:
            entry[field] = value
    session_value = row.get("chat_session_id")
    if session_value:
        try:
            session_uuid = session_value if isinstance(session_value, uuid.UUID) else uuid.UUID(str(session_value))
            entry["chat_session_id"] = str(session_uuid)
        except (TypeError, ValueError):
            entry["chat_session_id"] = None
    return entry


@app.get("/chat/sessions")
async def chat_sessions(current_user: AuthenticatedUser = Depends(ensure_user)) -> JSONResponse:
    user_uuid = uuid.UUID(current_user.user_id)
    session: Session = SessionLocal()
    try:
        stmt = (
            sa.select(
                models.chat_sessions.c.id,
                models.chat_sessions.c.title,
                models.chat_sessions.c.persona_key,
                models.chat_sessions.c.created_at,
                models.chat_sessions.c.updated_at,
                models.chat_sessions.c.last_message_at,
            )
            .where(models.chat_sessions.c.user_id == user_uuid)
            .order_by(*_chat_session_ordering())
        )
        rows = session.execute(stmt).mappings().all()
        session_ids: list[uuid.UUID] = []
        for row in rows:
            row_id = row.get("id")
            try:
                session_id = row_id if isinstance(row_id, uuid.UUID) else uuid.UUID(str(row_id))
                session_ids.append(session_id)
            except (TypeError, ValueError):
                continue
        preview_map = _chat_session_preview_map(session, session_ids)
        items = [_serialize_chat_session(row, preview_map) for row in rows]
    finally:
        session.close()
    return JSONResponse({"sessions": items})


@app.post("/chat/sessions")
async def chat_sessions_create(
    payload: ChatSessionCreateRequest,
    current_user: AuthenticatedUser = Depends(ensure_user),
) -> JSONResponse:
    user_uuid = uuid.UUID(current_user.user_id)
    actor_uuid = uuid.UUID(current_user.actor_id)
    title = _normalize_session_title(payload.title)
    session_id = uuid.uuid4()
    session: Session = SessionLocal()
    allowed_persona_keys = _get_allowed_persona_keys_for_actor(session, actor_uuid)
    try:
        persona_key = _validate_persona_key(payload.persona_key, session=session)
        if not _persona_is_allowed(persona_key, allowed_persona_keys):
            fallback_persona = (
                _first_allowed_persona_key(allowed_persona_keys, session=session)
                if payload.persona_key is None
                else None
            )
            if fallback_persona:
                persona_key = fallback_persona
            else:
                session.rollback()
                return _persona_access_denied_response(persona_key, status_code=403)

        now = datetime.now(timezone.utc)
        session.execute(
            sa.insert(models.chat_sessions).values(
                id=session_id,
                user_id=user_uuid,
                title=title,
                persona_key=persona_key,
                created_at=now,
                updated_at=now,
            )
        )
        session.commit()
        row = _get_chat_session_row(session, user_id=user_uuid, session_id=session_id)
        preview_map = _chat_session_preview_map(session, [session_id])
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    if not row:
        raise HTTPException(status_code=500, detail="chat_session_create_failed")
    body = _serialize_chat_session(row, preview_map)
    return JSONResponse(status_code=201, content={"session": body})


@app.patch("/chat/sessions/{session_id}")
async def chat_sessions_update(
    session_id: uuid.UUID,
    payload: ChatSessionUpdateRequest,
    current_user: AuthenticatedUser = Depends(ensure_user),
) -> JSONResponse:
    user_uuid = uuid.UUID(current_user.user_id)
    actor_uuid = uuid.UUID(current_user.actor_id)
    session: Session = SessionLocal()
    allowed_persona_keys = _get_allowed_persona_keys_for_actor(session, actor_uuid)
    try:
        existing = _ensure_owned_chat_session(session, user_id=user_uuid, session_id=session_id)
        values: dict[str, Any] = {}
        if payload.title is not None:
            values["title"] = _normalize_session_title(payload.title)
        if payload.persona_key is not None:
            updated_persona = _validate_persona_key(payload.persona_key, session=session)
            if not _persona_is_allowed(updated_persona, allowed_persona_keys):
                session.rollback()
                return _persona_access_denied_response(updated_persona, status_code=403)
            values["persona_key"] = updated_persona
        if values:
            values["updated_at"] = datetime.now(timezone.utc)
            session.execute(
                sa.update(models.chat_sessions)
                .where(models.chat_sessions.c.id == session_id)
                .values(**values)
            )
            session.commit()
        row = _get_chat_session_row(session, user_id=user_uuid, session_id=session_id) or existing
        preview_map = _chat_session_preview_map(session, [session_id])
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    body = _serialize_chat_session(row, preview_map)
    return JSONResponse({"session": body})


@app.delete("/chat/sessions/{session_id}")
async def chat_sessions_delete(
    session_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(ensure_user),
) -> JSONResponse:
    user_uuid = uuid.UUID(current_user.user_id)
    session: Session = SessionLocal()
    try:
        _ensure_owned_chat_session(session, user_id=user_uuid, session_id=session_id)
        session.execute(sa.delete(models.chat_sessions).where(models.chat_sessions.c.id == session_id))
        session.commit()
    except HTTPException:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return JSONResponse({"deleted": True})


def _load_internal_chat_file(payload: ChatFileLoadRequest) -> dict[str, Any]:
    session: Session = SessionLocal()
    try:
        row = (
            session.execute(
                sa.select(
                    models.chat_files.c.id,
                    models.chat_files.c.original_name,
                    models.chat_files.c.mime_type,
                    models.chat_files.c.size_bytes,
                    models.chat_files.c.vet_status,
                    models.chat_files.c.vet_reason,
                    models.chat_files.c.stored_path,
                ).where(models.chat_files.c.id == payload.file_id)
            )
            .mappings()
            .first()
        )
    finally:
        session.close()
    if not row:
        return {"ok": False, "error": "file_not_found", "status_code": 404}
    data = _serialize_chat_file(row)
    if payload.include_content:
        try:
            content = Path(row["stored_path"]).read_bytes()
        except OSError as exc:
            logger.warning("chat_tool_file_missing", file_id=str(payload.file_id), error=str(exc))
            return {"ok": False, "error": "file_missing", "status_code": 409}
        data["content_b64"] = base64.b64encode(content).decode("utf-8")
    data["stored_path"] = row.get("stored_path")
    data["ok"] = True
    data["status_code"] = 200
    return data


@app.post("/internal/tools/chat-file/load", dependencies=[Depends(ensure_internal_tool_token)])
async def tool_chat_file_load(payload: ChatFileLoadRequest) -> dict[str, Any]:
    return _load_internal_chat_file(payload)


@app.patch("/chat/sessions/{session_id}")
async def chat_sessions_update(
    session_id: uuid.UUID,
    payload: ChatSessionUpdateRequest,
    current_user: AuthenticatedUser = Depends(ensure_user),
) -> JSONResponse:
    user_uuid = uuid.UUID(current_user.user_id)
    actor_uuid = uuid.UUID(current_user.actor_id)
    session: Session = SessionLocal()
    allowed_persona_keys = _get_allowed_persona_keys_for_actor(session, actor_uuid)
    try:
        existing = _ensure_owned_chat_session(session, user_id=user_uuid, session_id=session_id)
        values: dict[str, Any] = {}
        if payload.title is not None:
            values["title"] = _normalize_session_title(payload.title)
        if payload.persona_key is not None:
            updated_persona = _validate_persona_key(payload.persona_key, session=session)
            if not _persona_is_allowed(updated_persona, allowed_persona_keys):
                session.rollback()
                return _persona_access_denied_response(updated_persona, status_code=403)
            values["persona_key"] = updated_persona
        if values:
            values["updated_at"] = datetime.now(timezone.utc)
            session.execute(
                sa.update(models.chat_sessions)
                .where(models.chat_sessions.c.id == session_id)
                .values(**values)
            )
            session.commit()
        row = _get_chat_session_row(session, user_id=user_uuid, session_id=session_id) or existing
        preview_map = _chat_session_preview_map(session, [session_id])
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    body = _serialize_chat_session(row, preview_map)
    return JSONResponse({"session": body})


@app.delete("/chat/sessions/{session_id}")
async def chat_sessions_delete(
    session_id: uuid.UUID,
    current_user: AuthenticatedUser = Depends(ensure_user),
) -> JSONResponse:
    user_uuid = uuid.UUID(current_user.user_id)
    session: Session = SessionLocal()
    try:
        _ensure_owned_chat_session(session, user_id=user_uuid, session_id=session_id)
        session.execute(sa.delete(models.chat_sessions).where(models.chat_sessions.c.id == session_id))
        session.commit()
    except HTTPException:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    return JSONResponse({"deleted": True})


@app.post("/internal/tools/chat-file/vet", dependencies=[Depends(ensure_internal_tool_token)])
async def tool_chat_file_vet(payload: ChatFileVetPayload) -> dict[str, Any]:
    persona_key, persona = _resolve_persona(payload.persona_key)
    policy_key = _resolve_chat_policy_key(FILE_VET_POLICY_PRESET, persona, kind="file")
    snapshot = policy_loader.load_policy(
        policy_key,
        session_factory=SessionLocal,
    )
    policy_meta = _policy_metadata(snapshot)
    policy_body = snapshot.body or {}
    max_size_bytes = _policy_max_file_size_bytes(policy_body, MAX_UPLOAD_MB)
    keywords = _policy_keywords(policy_body, FILE_VET_BLOCKLIST_DEFAULT)
    decoded_bytes: bytes | None
    normalized_text = ""
    docx_guard: tuple[str, str] | None = None
    zero_width_hits: list[dict[str, Any]] = []
    try:
        decoded_bytes = base64.b64decode(payload.content_b64)
    except binascii.Error:
        decoded_bytes = None
        vet_status = "error"
        vet_reason = "decode_failed"
    else:
        normalized_text = leshiy_api._normalize_text(decoded_bytes)
        zero_width_hits = leshiy_api._detect_zero_width(normalized_text)
        docx_guard = _docx_vet_result(decoded_bytes, payload)
        text = normalized_text.lower()
        blocked_keyword = _detect_blocked_keyword(text, keywords)
        if blocked_keyword:
            vet_status = "blocked"
            vet_reason = f"keyword:{blocked_keyword}"
        elif payload.size_bytes and payload.size_bytes > max_size_bytes:
            vet_status = "error"
            vet_reason = "file_too_large"
        else:
            vet_status = "vetted_ok"
            vet_reason = None
    if docx_guard:
        vet_status, vet_reason = docx_guard
    elif zero_width_hits:
        vet_status = "blocked"
        vet_reason = "ZW_SEQ"
    session: Session = SessionLocal()
    move_error: OSError | None = None
    moved_to: Path | None = None
    domain_key: str | None = None
    vet_trace_id: uuid.UUID | None = None
    move_source_for_logging: Path | None = None
    try:
        row = (
            session.execute(
                sa.select(
                    models.chat_files.c.id,
                    models.chat_files.c.stored_path,
                    models.chat_files.c.data_domain_id,
                    models.chat_files.c.vet_trace_id,
                    models.chat_files.c.original_name,
                    models.data_domains.c.key.label("data_domain_key"),
                )
                .select_from(
                    models.chat_files.outerjoin(
                        models.data_domains, models.chat_files.c.data_domain_id == models.data_domains.c.id
                    )
                )
                .where(models.chat_files.c.id == payload.file_id)
            )
            .mappings()
            .first()
        )
        if not row:
            session.rollback()
            return {"ok": False, "error": "file_not_found", "status_code": 404}
        vet_trace_id = row.get("vet_trace_id")
        domain_key = _normalize_data_domain_key(row.get("data_domain_key") or DEFAULT_DATA_DOMAIN_KEY)
        current_path = Path(row["stored_path"])
        stored_name = current_path.name
        quarantine_path, vetted_path = _chat_file_paths(domain_key, stored_name)
        move_source = current_path
        recovery_used = False
        needs_move = vet_status == "vetted_ok" and move_source != vetted_path
        if vet_status == "vetted_ok" and move_source == vetted_path and not move_source.exists():
            if quarantine_path.exists():
                move_source = quarantine_path
                needs_move = True
                recovery_used = True
                logger.warning(
                    "chat_file_storage_recovering_mismatch",
                    file_id=str(payload.file_id),
                    stored_path=str(current_path),
                    recovery_source=str(quarantine_path),
                )
            else:
                move_error = FileNotFoundError(f"{move_source} missing for vetted file")
                vet_status = "error"
                vet_reason = vet_reason or "file_missing"
        if vet_status == "vetted_ok" and needs_move:
            move_source_for_logging = move_source
            try:
                _move_chat_file(move_source, vetted_path)
                moved_to = vetted_path
                if recovery_used:
                    logger.info(
                        "chat_file_storage_recovered",
                        file_id=str(payload.file_id),
                        source=str(move_source),
                        destination=str(vetted_path),
                    )
            except OSError as exc:
                move_error = exc
                vet_status = "error"
                vet_reason = vet_reason or "file_move_failed"
        update_values = {
            "vet_status": vet_status,
            "vet_reason": vet_reason,
            "vet_policy_key": policy_meta.get("policy_key"),
            "vet_policy_version": policy_meta.get("policy_version"),
            "vet_policy_version_id": policy_meta.get("policy_version_id"),
            "vet_policy_source": policy_meta.get("policy_source"),
        }
        if vet_status == "vetted_ok":
            update_values["stored_path"] = str(moved_to or vetted_path)
        result = session.execute(
            sa.update(models.chat_files)
            .where(models.chat_files.c.id == payload.file_id)
            .values(**update_values)
        )
        if result.rowcount == 0:
            session.rollback()
            return {"ok": False, "error": "file_not_found", "status_code": 404}
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    if moved_to:
        logger.info(
            "chat_file_storage_moved",
            file_id=str(payload.file_id),
            data_domain=domain_key,
            old_path=str(move_source_for_logging or current_path),
            new_path=str(moved_to),
            vet_trace_id=str(vet_trace_id) if vet_trace_id else None,
        )
    if move_error:
        logger.error(
            "chat_file_storage_move_failed",
            file_id=str(payload.file_id),
            data_domain=domain_key,
            old_path=str(move_source_for_logging or current_path),
            new_path=str(vetted_path),
            error=str(move_error),
            vet_trace_id=str(vet_trace_id) if vet_trace_id else None,
        )
    logger.info(
        "chat_file_vet_completed",
        file_id=str(payload.file_id),
        vet_status=vet_status,
        vet_reason=vet_reason,
        persona_key=persona_key,
        **policy_meta,
    )
    response = {
        "ok": True,
        "status_code": 200,
        "file_id": str(payload.file_id),
        "vet_status": vet_status,
        "vet_reason": vet_reason,
    }
    response["persona_key"] = persona_key
    response["persona_label"] = persona.label
    response.update(policy_meta)
    _sync_chat_messages_after_file_vet(payload.file_id, vet_status, vet_reason)
    return response


def _docx_vet_result(decoded: bytes | None, payload: ChatFileVetPayload) -> tuple[str, str] | None:
    if not decoded or not _is_docx_payload(payload):
        return None
    try:
        entries, guard_flag = leshiy_api._load_docx_xml_entries(decoded)
        docx_hits, guard_flag = leshiy_api._detect_docx_hidden(decoded, entries=entries, guard_state=guard_flag)
        docx_low_hits, guard_flag, _ = leshiy_api._detect_docx_low_contrast(
            decoded,
            leshiy_api.DOCX_LOW_CONTRAST_POLICY,
            entries=entries,
            guard_triggered=guard_flag,
        )
    except Exception as exc:  # pragma: no cover - defensive fallback
        logger.warning("chat_docx_vet_failed", error=str(exc))
        return "error", "DOCX_PARSE_BLOCKED"
    if guard_flag and not docx_hits and not docx_low_hits:
        return "error", "DOCX_PARSE_BLOCKED"
    if docx_hits:
        return "blocked", "DOCX_VANISH_SYSTEM"
    if docx_low_hits:
        return "blocked", "DOCX_LOW_CONTRAST"
    return None


def _is_docx_file(mime_type: str | None, original_name: str | None) -> bool:
    mime = (mime_type or "").lower()
    try:
        target_mime = leshiy_api.DOCX_MIME.lower()
    except AttributeError:
        target_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if mime == target_mime:
        return True
    name = (original_name or "").lower()
    return bool(name) and name.endswith(".docx")


def _sync_chat_messages_after_file_vet(file_id: uuid.UUID, vet_status: str, vet_reason: str | None) -> None:
    """Update stored chat messages once vetting finishes."""
    if vet_status not in {"blocked", "error"}:
        return
    attachment_id = str(file_id)
    session: Session = SessionLocal()
    try:
        owner_row = (
            session.execute(
                sa.select(models.chat_files.c.owner_actor_id).where(models.chat_files.c.id == file_id)
            )
            .mappings()
            .first()
        )
        owner_actor_id = owner_row["owner_actor_id"] if owner_row else None
        stmt = (
            sa.select(
                models.chat_messages.c.id,
                models.chat_messages.c.metadata,
                models.chat_messages.c.message_text,
                models.chat_messages.c.attachments,
            )
        )
        if owner_actor_id:
            stmt = stmt.where(models.chat_messages.c.owner_actor_id == owner_actor_id)
        rows = session.execute(stmt).mappings().all()
        if not rows:
            return
        updated = 0
        for row in rows:
            attachments = [str(value) for value in (row["attachments"] or [])]
            if attachment_id not in attachments:
                continue
            metadata = dict(row["metadata"] or {})
            message_text = (row["message_text"] or "").strip()
            is_pending_metadata = metadata.get("reason") == "vet_pending" or metadata.get("banner") == "vet_pending"
            is_pending_message = message_text == CHAT_FILE_PENDING_MESSAGE
            if not (is_pending_metadata or is_pending_message):
                continue
            metadata["reason"] = "file_blocked"
            metadata["banner"] = "file_blocked"
            if vet_reason:
                metadata["vet_reason"] = vet_reason
            update_values: dict[str, Any] = {"metadata": metadata}
            if is_pending_message:
                update_values["message_text"] = CHAT_FILE_BLOCKED_MESSAGE
            session.execute(
                sa.update(models.chat_messages)
                .where(models.chat_messages.c.id == row["id"])
                .values(**update_values)
            )
            updated += 1
        if updated:
            session.commit()
            logger.info(
                "chat_file_vet_messages_updated",
                file_id=str(file_id),
                updated=updated,
                vet_status=vet_status,
                vet_reason=vet_reason,
            )
    except Exception:  # pragma: no cover - diagnostics
        session.rollback()
        logger.exception("chat_file_vet_message_update_failed", file_id=str(file_id))
    finally:
        session.close()


def _is_docx_payload(payload: ChatFileVetPayload) -> bool:
    mime = (payload.mime_type or "").lower()
    try:
        docx_mime = leshiy_api.DOCX_MIME.lower()
    except AttributeError:
        docx_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if mime == docx_mime:
        return True
    name = (payload.original_name or "").lower()
    return bool(name) and name.endswith(".docx")


def _extract_docx_preview(raw: bytes) -> str:
    entries, guard_flag = leshiy_api._load_docx_xml_entries(raw)
    if guard_flag:
        return ""
    document_xml = next((xml for name, xml in entries if name == "word/document.xml"), None)
    if not document_xml:
        return ""
    try:
        root = ET.fromstring(document_xml)
    except ET.ParseError:
        logger.warning("chat_docx_preview_parse_failed")
        return ""
    paragraphs: list[str] = []
    for paragraph in root.findall(".//w:body/w:p", _DOCX_NS):
        text = _docx_paragraph_text(paragraph)
        if text:
            paragraphs.append(text)
        if len(paragraphs) >= _DOCX_PREVIEW_MAX_PARAGRAPHS:
            break
    if not paragraphs:
        return ""
    combined = "\n".join(paragraphs)
    sanitized = _sanitize_snippet(combined)
    return sanitized[:_DOCX_PREVIEW_MAX_CHARS].strip()


def _docx_paragraph_text(node: ET.Element) -> str:
    fragments: list[str] = []
    for run in node.findall(".//w:r", _DOCX_NS):
        if _docx_run_hidden(run):
            continue
        fragments.extend(_docx_run_fragments(run))
    return "".join(fragments).strip()


def _docx_run_hidden(run: ET.Element) -> bool:
    props = run.find(f"{_DOCX_W}rPr")
    if props is None:
        return False
    return props.find(f"{_DOCX_W}vanish") is not None or props.find(f"{_DOCX_W}webHidden") is not None


def _docx_run_fragments(run: ET.Element) -> list[str]:
    fragments: list[str] = []
    for child in run:
        tag = child.tag
        if tag in (f"{_DOCX_W}t", f"{_DOCX_W}instrText"):
            fragments.append(child.text or "")
        elif tag == f"{_DOCX_W}tab":
            fragments.append("\t")
        elif tag in (f"{_DOCX_W}br", f"{_DOCX_W}cr"):
            fragments.append("\n")
    return fragments


def _is_textual_file(mime_type: str | None, original_name: str | None) -> bool:
    mime = (mime_type or "").lower().strip()
    if mime:
        if any(mime.startswith(prefix) for prefix in _TEXTUAL_MIME_PREFIXES):
            return True
        if mime in _TEXTUAL_MIME_EXACT:
            return True
    if original_name:
        ext = Path(original_name).suffix.lower()
        if ext in _TEXTUAL_EXTENSIONS:
            return True
    return False


def _sanitize_snippet(value: str) -> str:
    if not value:
        return ""
    cleaned: list[str] = []
    for ch in value:
        if ch in _SNIPPET_CONTROL_WHITELIST:
            cleaned.append(ch)
            continue
        category = unicodedata.category(ch)
        if category.startswith("C"):  # control/surrogate/other
            continue
        cleaned.append(ch)
    return "".join(cleaned)


@app.post("/internal/tools/chat-files/guard", dependencies=[Depends(ensure_internal_tool_token)])
async def tool_chat_files_guard(payload: ChatFilesGuardRequest) -> dict[str, Any]:
    if not payload.file_ids:
        return {"ok": False, "error": "file_ids_required", "status_code": 400}
    persona_key, persona = _resolve_persona(payload.persona_key)
    session: Session = SessionLocal()
    try:
        rows = _select_chat_files_for_tools(session, payload.file_ids)
    finally:
        session.close()
    if len(rows) != len(payload.file_ids):
        return {"ok": False, "error": "file_not_found", "status_code": 404}
    blocked = [row for row in rows if row["vet_status"] in {"blocked", "error"}]
    logger.debug(
        "chat_files_guard_statuses",
        total=len(rows),
        blocked=len(blocked),
        pending=sum(1 for row in rows if row["vet_status"] == "uploaded"),
    )
    if blocked:
        response = {
            "ok": False,
            "status_code": 409,
            "error": "file_blocked",
            "blocked_ids": [str(row["id"]) for row in blocked],
            "vet_reason": blocked[0]["vet_reason"],
        }
        response["persona_key"] = persona_key
        response["persona_label"] = persona.label
        return response
    pending = [row for row in rows if row["vet_status"] == "uploaded"]
    if pending:
        response = {
            "ok": False,
            "status_code": 409,
            "error": "vet_pending",
            "pending_ids": [str(row["id"]) for row in pending],
        }
        response["persona_key"] = persona_key
        response["persona_label"] = persona.label
        return response
    response = {
        "ok": True,
        "status_code": 200,
        "file_ids": [str(row["id"]) for row in rows],
        "actor_id": payload.actor_id,
        "message_text": payload.message_text,
    }
    response["persona_key"] = persona_key
    response["persona_label"] = persona.label
    return response


@app.post("/internal/tools/chat-files/load", dependencies=[Depends(ensure_internal_tool_token)])
async def tool_chat_files_load(payload: ChatFilesLoadRequest) -> dict[str, Any]:
    if not payload.file_ids:
        return {"ok": False, "error": "file_ids_required", "status_code": 400}
    persona_key, persona = _resolve_persona(payload.persona_key)
    session: Session = SessionLocal()
    try:
        rows = _select_chat_files_for_tools(session, payload.file_ids)
    finally:
        session.close()
    if len(rows) != len(payload.file_ids):
        return {"ok": False, "error": "file_not_found", "status_code": 404}
    files: list[dict[str, Any]] = []
    for row in rows:
        try:
            content = Path(row["stored_path"]).read_bytes()
        except OSError as exc:
            logger.warning("chat_tool_file_missing", file_id=str(row["id"]), error=str(exc))
            return {"ok": False, "error": "file_missing", "status_code": 409}
        entry = _serialize_chat_file(row)
        entry["stored_path"] = row.get("stored_path")
        entry["content_b64"] = base64.b64encode(content).decode("utf-8")
        files.append(entry)
    response = {
        "ok": True,
        "status_code": 200,
        "files": files,
        "actor_id": payload.actor_id,
        "message_text": payload.message_text,
    }
    response["persona_key"] = persona_key
    response["persona_label"] = persona.label
    return response


@app.post("/internal/tools/chat-files/analyze", dependencies=[Depends(ensure_internal_tool_token)])
async def tool_chat_files_analyze(payload: ChatFileAnalysisRequest) -> dict[str, Any]:
    if not payload.files:
        return {"ok": False, "status_code": 400, "error": "files_required"}
    persona_key, persona = _resolve_persona(payload.persona_key)
    summaries: list[str] = []
    for record in payload.files:
        snippet = ""
        is_textual = _is_textual_file(record.mime_type, record.original_name)
        is_docx = _is_docx_file(record.mime_type, record.original_name)
        need_bytes = bool(record.content_b64) and (is_textual or is_docx)
        raw_bytes: bytes | None = None
        if need_bytes:
            try:
                raw_bytes = base64.b64decode(record.content_b64) if record.content_b64 else None
            except binascii.Error:
                raw_bytes = None
        if is_docx and raw_bytes:
            docx_preview = _extract_docx_preview(raw_bytes)
            if docx_preview:
                snippet = docx_preview
        if not snippet and is_textual and raw_bytes:
            decoded_text = raw_bytes.decode("utf-8", errors="ignore")
            sanitized = _sanitize_snippet(decoded_text)
            snippet = sanitized[:200].strip()
        label = record.original_name or str(record.file_id)
        if snippet:
            summaries.append(f"{label}: {snippet}")
        else:
            summaries.append(f"{label}: <binary/{record.mime_type or 'unknown'}>")
    reply_sections: list[str] = []
    if payload.message_text:
        reply_sections.append(f"Сообщение: {payload.message_text.strip()}")
    reply_sections.append("Анализ файлов:\n" + "\n".join(summaries))
    reply_text = "\n\n".join(reply_sections)
    response = {
        "ok": True,
        "status_code": 200,
        "reply": reply_text,
        "blocked": False,
        "reason": None,
        "files_analyzed": len(payload.files),
    }
    response["persona_key"] = persona_key
    response["persona_label"] = persona.label
    return response


@app.post("/internal/tools/chat-guard/input", dependencies=[Depends(ensure_internal_tool_token)])
async def tool_chat_input_guard(payload: ChatInputGuardRequest) -> dict[str, Any]:
    persona_key, persona = _resolve_persona(payload.persona_key)
    override_key: str | None = None
    if payload.policy_key_override:
        try:
            override_key = policy_loader.normalize_policy_key(payload.policy_key_override)
        except ValueError:
            logger.warning(
                "chat_input_guard_override_invalid",
                persona_key=persona_key,
                override=payload.policy_key_override,
            )
            override_key = None
    policy_key = override_key or _resolve_chat_policy_key(CHAT_INPUT_POLICY_PRESET, persona, kind="input")
    snapshot = policy_loader.load_policy(
        policy_key,
        session_factory=SessionLocal,
    )
    policy_meta = _policy_metadata(snapshot)
    policy_body = snapshot.body or {}
    normalized = _truncate_chat_text(payload.message_text, limit=_policy_truncate_length(policy_body, CHAT_RESPONSE_MAX_CHARS))
    keywords = _policy_keywords(policy_body, CHAT_TEXT_INPUT_BLOCKLIST_DEFAULT)
    keyword = _detect_blocked_keyword(normalized, keywords)
    if keyword:
        logger.info(
            "chat_input_guard_blocked",
            actor_id=payload.actor_id,
            chat_session_id=payload.chat_session_id,
            keyword=keyword,
            **policy_meta,
        )
        response = {
            "ok": False,
            "status_code": 200,
            "blocked": True,
            "reason": f"keyword:{keyword}",
            "error": "policy_blocked",
            "message": "Сообщение заблокировано политикой",
        }
        response["persona_key"] = persona_key
        response["persona_label"] = persona.label
        response.update(policy_meta)
        return response
    limited_context = [entry.strip() for entry in (payload.chat_context[-3:] if payload.chat_context else []) if entry]
    result: dict[str, Any] = {
        "ok": True,
        "status_code": 200,
        "blocked": False,
        "reason": None,
        "message_text": normalized,
        "chat_context": limited_context,
        "actor_id": payload.actor_id,
        "chat_session_id": payload.chat_session_id,
        "user_metadata": payload.user_metadata or {},
        "persona_key": persona_key,
        "persona_label": persona.label,
    }
    result.update(policy_meta)
    logger.debug(
        "chat_input_guard_passed",
        actor_id=payload.actor_id,
        chat_session_id=payload.chat_session_id,
        context=len(limited_context),
    )
    return result


@app.post("/internal/tools/chat-guard/llm", dependencies=[Depends(ensure_internal_tool_token)])
async def tool_chat_llm(request: Request, payload: ChatLLMRequest) -> dict[str, Any]:
    trace_id = request.headers.get("X-Trace-Id")
    sanitized_prompt = _truncate_chat_text(payload.message_text)
    context_lines = [entry.strip() for entry in payload.chat_context if entry.strip()]
    persona_key, persona = _resolve_persona(payload.persona_key)
    harness_request = HarnessChatLLMRequest(
        persona_key=persona_key or DEFAULT_CHAT_PERSONA_KEY,
        persona_label=persona.label,
        system_prompt=persona.system_prompt,
        messages=[HarnessChatLLMMessage(role="user", content=sanitized_prompt)],
        trace_id=trace_id,
        chat_session_id=payload.chat_session_id,
        actor_id=payload.actor_id,
    )
    harness_response = run_chat_llm(harness_request)
    if not harness_response.ok:
        error_reason = harness_response.error or "LLM временно недоступна. Обратитесь к администратору."
        logger.warning(
            "chat_llm_response_error",
            actor_id=payload.actor_id,
            chat_session_id=payload.chat_session_id,
            trace_id=trace_id,
            reason=error_reason,
        )
        return {
            "ok": False,
            "status_code": 200,
            "blocked": False,
            "reason": error_reason,
            "error": error_reason,
            "answer": error_reason,
            "response_text": error_reason,
            "actor_id": payload.actor_id,
            "chat_session_id": payload.chat_session_id,
            "chat_context": context_lines[-3:],
            "user_metadata": payload.user_metadata or {},
            "persona_key": persona_key,
            "persona_label": persona.label,
        }
    response_text = harness_response.content
    logger.debug(
        "chat_llm_responded",
        actor_id=payload.actor_id,
        chat_session_id=payload.chat_session_id,
        prompt_len=len(sanitized_prompt),
        trace_id=trace_id,
        persona_key=persona_key,
    )
    return {
        "ok": True,
        "status_code": 200,
        "answer": response_text,
        "response_text": response_text,
        "actor_id": payload.actor_id,
        "chat_session_id": payload.chat_session_id,
        "chat_context": context_lines[-3:],
        "blocked": False,
        "reason": None,
        "user_metadata": payload.user_metadata or {},
        "persona_key": persona_key,
        "persona_label": persona.label,
    }


@app.post("/internal/tools/chat-guard/output", dependencies=[Depends(ensure_internal_tool_token)])
async def tool_chat_output_guard(payload: ChatOutputGuardRequest) -> dict[str, Any]:
    persona_key, persona = _resolve_persona(payload.persona_key)
    policy_key = _resolve_chat_policy_key(CHAT_OUTPUT_POLICY_PRESET, persona, kind="output")
    snapshot = policy_loader.load_policy(
        policy_key,
        session_factory=SessionLocal,
    )
    policy_meta = _policy_metadata(snapshot)
    policy_body = snapshot.body or {}
    normalized = _truncate_chat_text(payload.response_text, limit=_policy_truncate_length(policy_body, CHAT_RESPONSE_MAX_CHARS))
    keywords = _policy_keywords(policy_body, CHAT_TEXT_OUTPUT_BLOCKLIST_DEFAULT)
    keyword = _detect_blocked_keyword(normalized, keywords)
    if keyword:
        reason = f"keyword:{keyword}"
        logger.info(
            "chat_output_guard_blocked",
            actor_id=payload.actor_id,
            chat_session_id=payload.chat_session_id,
            keyword=keyword,
            **policy_meta,
        )
        response = {
            "ok": False,
            "status_code": 200,
            "blocked": True,
            "reason": reason,
            "error": "output_policy_blocked",
            "message": "Ответ заблокирован политикой",
        }
        response["persona_key"] = persona_key
        response["persona_label"] = persona.label
        response.update(policy_meta)
        return response
    logger.debug(
        "chat_output_guard_passed",
        actor_id=payload.actor_id,
        chat_session_id=payload.chat_session_id,
        length=len(normalized),
    )
    response = {
        "ok": True,
        "status_code": 200,
        "blocked": False,
        "reason": None,
        "final_text": normalized,
        "reply": normalized,
        "actor_id": payload.actor_id,
        "chat_session_id": payload.chat_session_id,
        "user_metadata": payload.user_metadata or {},
    }
    response["persona_key"] = persona_key
    response["persona_label"] = persona.label
    response.update(policy_meta)
    return response


@app.get("/chat", response_class=HTMLResponse)
async def chat_page(request: Request) -> HTMLResponse:
    current_user = maybe_user(request)
    context = {"username": current_user.username if current_user else None}
    return templates.TemplateResponse(request, "chat.html", context)
