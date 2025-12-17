#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

import requests
import sqlalchemy as sa

if sys.version_info < (3, 11):
    raise SystemExit("chat_agent_debug requires Python 3.11+")

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.gateway import api as gateway_api
from services.gateway import models as gateway_models


DEFAULT_PERSONAS = (
    {
        "key": "generic",
        "label": "Обычный ассистент",
        "description": "Базовый режим без специализации.",
        "system_prompt": (
            "Ты — нейтральный ассистент Svarog. "
            "Отвечай кратко и по делу, уточняй контекст при необходимости и избегай домыслов."
        ),
    },
    {
        "key": "accounting_assistant",
        "label": "Ассистент по бухгалтерии",
        "description": "Помогает с бухгалтерскими вопросами и документооборотом.",
        "system_prompt": (
            "Ты помогаешь разбираться в бухгалтерии и финансовых операциях. "
            "Говори на понятном языке, опирайся на нормативы и предупреждай о рисках несоблюдения."
        ),
    },
    {
        "key": "hr_assistant",
        "label": "Ассистент по HR",
        "description": "Помогает с кадровыми вопросами, приказами и отпусками.",
        "system_prompt": (
            "Ты — HR-ассистент компании. Держи строгий корпоративный тон, следуй регламентам кадрового документооборота "
            "и пошагово описывай оформление приказов, отпусков, штатных единиц и onboarding. "
            "Напоминай о конфиденциальности персональных данных и предупреждай, если запрос выходит за рамки утверждённых процедур."
        ),
    },
    {
        "key": "security_analyst",
        "label": "Ассистент по безопасности",
        "description": "Фокус на расследованиях и анализе инцидентов.",
        "system_prompt": (
            "Ты помогаешь с анализом инцидентов и логов безопасности. "
            "В ответах выделяй риски, гипотезы и рекомендуй дальнейшие шаги расследования."
        ),
    },
)

REQUEST_TIMEOUT = int(os.getenv("CHAT_DEBUG_TIMEOUT", "15"))
DEFAULT_BASE_URL = os.getenv("CHAT_DEBUG_BASE_URL", "http://localhost:8000")


def _print_json(label: str, payload: Any) -> None:
    print(f"\n== {label} ==")
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def ensure_persona_catalog(session: gateway_api.Session) -> None:
    engine = session.get_bind()
    gateway_models.chat_personas.create(bind=engine, checkfirst=True)
    gateway_models.persona_access.create(bind=engine, checkfirst=True)
    count = session.execute(
        sa.select(sa.func.count()).select_from(gateway_models.chat_personas)
    ).scalar_one()
    if count:
        return
    session.execute(sa.insert(gateway_models.chat_personas), list(DEFAULT_PERSONAS))
    session.commit()
    print("Seeded default personas")


def ensure_user(
    session: gateway_api.Session,
    *,
    username: str,
    password: str,
    display_name: str,
) -> tuple[str, str]:
    row = (
        session.execute(
            sa.select(gateway_models.users.c.id, gateway_models.users.c.actor_id).where(
                gateway_models.users.c.username == username
            )
        )
        .mappings()
        .first()
    )
    if row:
        return str(row["id"]), str(row["actor_id"])
    actor_id = gateway_api.uuid.uuid4()
    user_id = gateway_api.uuid.uuid4()
    session.execute(
        sa.insert(gateway_models.actors).values(
            actor_id=actor_id,
            actor_type="human",
            display_name=display_name,
        )
    )
    session.execute(
        sa.insert(gateway_models.users).values(
            id=user_id,
            username=username,
            password_hash=gateway_api.hash_password(password),
            actor_id=actor_id,
        )
    )
    gateway_api._ensure_default_domain_binding(session, actor_id)
    session.commit()
    print(f"Created user {username} ({user_id})")
    return str(user_id), str(actor_id)


def ensure_persona_access(
    session: gateway_api.Session,
    *,
    actor_id: str,
    persona_keys: list[str] | None,
) -> None:
    if not persona_keys:
        return
    actor_uuid = gateway_api.uuid.UUID(actor_id)
    for key in persona_keys:
        sanitized = gateway_api._sanitize_persona_key(key)
        exists = (
            session.execute(
                sa.select(gateway_models.persona_access.c.id).where(
                    gateway_models.persona_access.c.actor_id == actor_uuid,
                    gateway_models.persona_access.c.persona_key == sanitized,
                )
            )
            .scalars()
            .first()
        )
        if exists:
            continue
        session.execute(
            sa.insert(gateway_models.persona_access).values(
                actor_id=actor_uuid,
                persona_key=sanitized,
                effect="allow",
            )
        )
        print(f"Granted persona {sanitized} to actor {actor_id}")
    session.commit()


def request_json(method: str, url: str, **kwargs) -> dict:
    response = requests.request(method, url, timeout=REQUEST_TIMEOUT, **kwargs)
    try:
        payload = response.json()
    except ValueError:
        response.raise_for_status()
        raise
    if not response.ok:
        raise RuntimeError(f"{method} {url} -> {response.status_code}: {payload}")
    return payload


def authenticate(base_url: str, username: str, password: str) -> str:
    payload = request_json(
        "POST",
        f"{base_url}/auth/login",
        headers={"Content-Type": "application/json"},
        json={"username": username, "password": password},
    )
    token = payload.get("access_token")
    if not token:
        raise RuntimeError("access_token missing in login response")
    return token


def create_session(base_url: str, token: str, title: str, persona_key: str | None) -> dict:
    body = {"title": title}
    if persona_key:
        body["persona_key"] = persona_key
    payload = request_json(
        "POST",
        f"{base_url}/chat/sessions",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json=body,
    )
    return payload["session"]


def upload_file(base_url: str, token: str, path: Path, session_id: str | None) -> dict:
    files = {"file": (path.name, path.read_bytes())}
    data = {"data_domain_key": "generic"}
    if session_id:
        data["session_id"] = session_id
    payload = request_json(
        "POST",
        f"{base_url}/chat/upload",
        headers={"Authorization": f"Bearer {token}"},
        files=files,
        data=data,
    )
    return payload


def send_message(
    base_url: str,
    token: str,
    session_id: str,
    message: str,
    attachments: list[str],
) -> dict:
    body = {
        "session_id": session_id,
        "message": message,
        "attachment_ids": attachments,
    }
    payload = request_json(
        "POST",
        f"{base_url}/chat/send",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json=body,
    )
    return payload


def fetch_history(base_url: str, token: str, session_id: str) -> dict:
    payload = request_json(
        "GET",
        f"{base_url}/chat/history",
        headers={"Authorization": f"Bearer {token}"},
        params={"session_id": session_id},
    )
    return payload


def fetch_profile(base_url: str, token: str) -> dict:
    return request_json(
        "GET",
        f"{base_url}/chat/profile",
        headers={"Authorization": f"Bearer {token}"},
    )


def list_sessions(base_url: str, token: str) -> list[dict]:
    payload = request_json(
        "GET",
        f"{base_url}/chat/sessions",
        headers={"Authorization": f"Bearer {token}"},
    )
    return payload.get("sessions", [])


def fetch_chat_audit(
    base_url: str,
    admin_token: str,
    *,
    actor_id: str | None,
    session_id: str | None,
    persona_key: str | None,
    limit: int,
) -> dict:
    params: dict[str, Any] = {"limit": str(limit)}
    if actor_id:
        params["actor_id"] = actor_id
    if session_id:
        params["chat_session_id"] = session_id
    if persona_key:
        params["persona_key"] = persona_key
    return request_json(
        "GET",
        f"{base_url}/admin/chat-audit",
        headers={"X-Admin-Token": admin_token},
        params=params,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Chat agent debug helper")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--username", default="chat_cli")
    parser.add_argument("--password", default="secret123")
    parser.add_argument("--display-name", default="CLI Agent")
    parser.add_argument("--persona", default=None, help="Desired persona key (optional)")
    parser.add_argument("--session-title", default="CLI debug session")
    parser.add_argument("--message", default="Привет, проверь файл")
    parser.add_argument("--file", type=Path, default=None, help="Path to attachment (defaults to temp file)")
    parser.add_argument("--persona-access", nargs="*", default=None, help="Persona keys to allow for actor")
    parser.add_argument("--skip-chat-flow", action="store_true", help="Only authenticate and dump metadata (no send)")
    parser.add_argument("--dump-profile", action="store_true", help="Fetch /chat/profile after login")
    parser.add_argument("--dump-sessions", action="store_true", help="Fetch /chat/sessions before and after flow")
    parser.add_argument(
        "--dump-history",
        action="store_true",
        help="Fetch /chat/history even when chat flow is skipped (requires --session-id)",
    )
    parser.add_argument("--session-id", default=None, help="Existing session ID for history-only requests")
    parser.add_argument("--admin-token", default=os.getenv("SVAROK_ADMIN_TOKEN"), help="Token for /admin/chat-audit")
    parser.add_argument("--dump-audit", action="store_true", help="Fetch /admin/chat-audit when admin token provided")
    parser.add_argument("--audit-actor-id", default=None)
    parser.add_argument("--audit-session-id", default=None)
    parser.add_argument("--audit-persona-key", default=None)
    parser.add_argument("--audit-limit", type=int, default=20)
    args = parser.parse_args()

    session = gateway_api.SessionLocal()
    try:
        ensure_persona_catalog(session)
        user_id, actor_id = ensure_user(
            session,
            username=args.username,
            password=args.password,
            display_name=args.display_name,
        )
        ensure_persona_access(session, actor_id=actor_id, persona_keys=args.persona_access)
    finally:
        session.close()

    token = authenticate(args.base_url, args.username, args.password)
    if args.dump_profile:
        profile = fetch_profile(args.base_url, token)
        _print_json("Profile", profile)
    if args.dump_sessions:
        sessions_before = list_sessions(args.base_url, token)
        _print_json("Sessions (before)", sessions_before)

    session_id = args.session_id
    created_session: dict | None = None
    if not args.skip_chat_flow:
        created_session = create_session(args.base_url, token, args.session_title, args.persona)
        session_id = created_session["id"]
        _print_json("Session", created_session)

    if not session_id:
        print("No session ID available. Provide --session-id or run full chat flow.", file=sys.stderr)
        return 1

    upload_payload: dict | None = None
    send_payload: dict | None = None

    if not args.skip_chat_flow:
        attachment_path = args.file
        temp_file = None
        if attachment_path is None:
            tmp = tempfile.NamedTemporaryFile(prefix="chat-debug-", suffix=".txt", delete=False)
            tmp.write(f"Debug attachment for {args.username}\n".encode("utf-8"))
            tmp.flush()
            tmp.close()
            attachment_path = Path(tmp.name)
            temp_file = attachment_path
        upload_payload = upload_file(args.base_url, token, attachment_path, session_id)
        _print_json("Upload response", upload_payload)

        file_id = upload_payload.get("file_id") if upload_payload else None
        send_payload = send_message(
            args.base_url,
            token,
            session_id,
            args.message,
            [file_id] if file_id else [],
        )
        _print_json("Send response", send_payload)

        history = fetch_history(args.base_url, token, session_id)
        _print_json("History", history)

        if temp_file:
            temp_file.unlink(missing_ok=True)

    elif args.dump_history:
        history = fetch_history(args.base_url, token, session_id)
        _print_json("History", history)

    if args.dump_sessions:
        sessions_after = list_sessions(args.base_url, token)
        _print_json("Sessions (after)", sessions_after)

    if args.dump_audit:
        token_value = args.admin_token
        if not token_value:
            print("Cannot fetch /admin/chat-audit without --admin-token or SVAROK_ADMIN_TOKEN", file=sys.stderr)
        else:
            audit_payload = fetch_chat_audit(
                args.base_url,
                token_value,
                actor_id=args.audit_actor_id,
                session_id=args.audit_session_id or session_id,
                persona_key=args.audit_persona_key,
                limit=args.audit_limit,
            )
            _print_json("Admin chat audit", audit_payload)

    trace_id = send_payload.get("trace_id") if send_payload else None
    print("\nDone.", f"Trace ID: {trace_id}" if trace_id else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
