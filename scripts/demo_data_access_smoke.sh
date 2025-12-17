#!/usr/bin/env bash
set -euo pipefail

BASE_URL=${SVAROK_BASE_URL:-http://localhost:8000}
ADMIN_TOKEN=${SVAROK_ADMIN_TOKEN:-dev-admin-token}
DOMAIN_KEYS_INPUT=${SVAROK_DATA_DOMAIN_KEYS:-${SVAROK_DATA_DOMAIN_KEY:-accounting,security}}
SMOKE_USERNAME=${SVAROK_SMOKE_USERNAME:-demo-data-access}
SMOKE_PASSWORD=${SVAROK_SMOKE_PASSWORD:-DemoAccess!123}
TOOL_TOKEN=${SVAROK_TOOL_TOKEN:-${SVAROK_TOOL_INTERNAL_TOKEN:-${TOOL_INTERNAL_TOKEN:-${TOOLGATE_TOKEN:-dev-toolgate}}}}
UPLOAD_DIR=${SVAROK_CHAT_UPLOAD_DIR:-${CHAT_UPLOAD_DIR:-./data/chat_uploads}}

python3 - "$BASE_URL" "$ADMIN_TOKEN" "$DOMAIN_KEYS_INPUT" "$SMOKE_USERNAME" "$SMOKE_PASSWORD" "$TOOL_TOKEN" "$UPLOAD_DIR" <<'PY'
import base64
import io
import json
import sys
import time
import uuid
import urllib.error
import urllib.request
from pathlib import Path

BASE_URL = sys.argv[1].rstrip("/")
ADMIN_TOKEN = sys.argv[2]
DOMAIN_KEYS_RAW = sys.argv[3]
USERNAME_BASE = sys.argv[4].strip()
PASSWORD = sys.argv[5]
DATA_DENIED_REASON = "data_access_denied"
TOOL_TOKEN = sys.argv[6].strip()
UPLOAD_DIR = Path(sys.argv[7]).expanduser()
VET_WAIT_ATTEMPTS = 12
VET_WAIT_DELAY_SECONDS = 1.0


def _parse_domain_keys(raw_value: str) -> list[str]:
    values = [chunk.strip().lower() for chunk in (raw_value or "").split(",")]
    parsed = [value for value in values if value]
    return parsed or ["accounting"]


DOMAIN_KEYS = _parse_domain_keys(DOMAIN_KEYS_RAW)


def full_url(path: str) -> str:
    if not path.startswith("/"):
        path = "/" + path
    return f"{BASE_URL}{path}"


def http_json(method: str, path: str, *, headers=None, data: bytes | None = None) -> dict:
    req = urllib.request.Request(full_url(path), method=method)
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    if data is not None:
        req.data = data
    try:
        with urllib.request.urlopen(req) as resp:
            body = resp.read()
            if not body:
                return {}
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as exc:  # pragma: no cover - script diagnostics
        payload = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} failed: {exc.code} {payload.strip()}") from exc


def admin_json(method: str, path: str, payload: dict | None = None) -> dict:
    headers = {"X-Admin-Token": ADMIN_TOKEN, "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return http_json(method, path, headers=headers, data=data)


def user_json(method: str, path: str, *, token: str, payload: dict | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    return http_json(method, path, headers=headers, data=data)


def user_upload(token: str, domain_key: str) -> dict:
    boundary = f"----SvarogUpload{uuid.uuid4().hex}"
    buffer = io.BytesIO()

    def write(text: str | bytes) -> None:
        if isinstance(text, bytes):
            buffer.write(text)
        else:
            buffer.write(text.encode("utf-8"))

    write(f"--{boundary}\r\n")
    write('Content-Disposition: form-data; name="data_domain_key"\r\n\r\n')
    write(domain_key)
    write("\r\n")
    write(f"--{boundary}\r\n")
    write('Content-Disposition: form-data; name="file"; filename="demo.txt"\r\n')
    write("Content-Type: text/plain\r\n\r\n")
    write("demo data access smoke test\n")
    write("\r\n")
    write(f"--{boundary}--\r\n")
    data = buffer.getvalue()
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Accept": "application/json",
    }
    return http_json("POST", "/chat/upload", headers=headers, data=data)


def ensure(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def summarize_send(result: dict, expected_reason: str | None, label: str) -> str:
    reason = result.get("reason")
    trace_id = result.get("trace_id") or "<missing>"
    if expected_reason is None:
        ensure(reason != DATA_DENIED_REASON, f"{label}: expected non {DATA_DENIED_REASON}, got {reason}")
    else:
        ensure(reason == expected_reason, f"{label}: expected {expected_reason}, got {reason}")
    return str(trace_id)


def verify_replay(trace_id: str, expected_action: str) -> None:
    payload = admin_json("GET", f"/admin/replay/{trace_id}")
    actions = [event.get("action") for event in payload.get("events", [])]
    ensure(
        expected_action in actions,
        f"trace {trace_id} missing event {expected_action}; got {actions}",
    )


def _uploaded_file_path(file_id: str, filename: str | None, domain_key: str) -> Path:
    safe_name = Path(filename or "upload.bin").name or "upload.bin"
    domain_key_normalized = (domain_key or "generic").strip().lower() or "generic"
    new_layout = (UPLOAD_DIR / domain_key_normalized / "quarantine" / f"{file_id}_{safe_name}").resolve()
    flat_layout = (UPLOAD_DIR / f"{file_id}_{safe_name}").resolve()
    return new_layout if new_layout.exists() else flat_layout


def _current_file_status(token: str, file_id: str) -> str | None:
    history = user_json("GET", "/chat/history", token=token)
    for entry in history.get("files", []):
        if entry.get("file_id") == file_id:
            return entry.get("vet_status")
    return None


def _wait_for_file_status(token: str, file_id: str, attempts: int) -> str | None:
    status: str | None = None
    for _ in range(attempts):
        status = _current_file_status(token, file_id)
        if status and status != "uploaded":
            return status
        time.sleep(VET_WAIT_DELAY_SECONDS)
    return status


def _force_internal_file_vet(file_id: str, file_meta: dict) -> str:
    if not TOOL_TOKEN:
        raise RuntimeError("TOOL token missing; cannot trigger internal file vet")
    file_name = file_meta.get("original_name") or "upload.bin"
    domain_key = file_meta.get("data_domain_key") or "generic"
    mime_type = file_meta.get("mime_type") or "application/octet-stream"
    size_bytes = int(file_meta.get("size_bytes") or 0)
    target_path = _uploaded_file_path(file_id, file_name, domain_key)
    try:
        contents = target_path.read_bytes()
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"Uploaded file not found at {target_path}. Set CHAT_UPLOAD_DIR/SVAROK_CHAT_UPLOAD_DIR to match gateway."
        ) from exc
    if size_bytes <= 0:
        size_bytes = len(contents)
    payload = {
        "file_id": file_id,
        "content_b64": base64.b64encode(contents).decode("ascii"),
        "original_name": Path(file_name).name,
        "mime_type": mime_type,
        "size_bytes": size_bytes,
    }
    headers = {
        "X-Service-Token": TOOL_TOKEN,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    result = http_json("POST", "/internal/tools/chat-file/vet", headers=headers, data=json.dumps(payload).encode("utf-8"))
    ensure(result.get("ok"), f"Internal file vet failed: {result}")
    return result.get("vet_status") or "unknown"


def ensure_file_vetted(token: str, file_id: str, file_meta: dict) -> str | None:
    status = _wait_for_file_status(token, file_id, attempts=4)
    if status and status != "uploaded":
        return status
    if not TOOL_TOKEN:
        print(f"WARN: file {file_id} vet status remains {status or 'unknown'}; TOOL token missing, continuing.")
        return status
    forced_status = _force_internal_file_vet(file_id, file_meta)
    print(f"Triggered internal file vet for {file_id} (status={forced_status}).")
    final_status = _wait_for_file_status(token, file_id, attempts=VET_WAIT_ATTEMPTS)
    ensure(final_status and final_status != "uploaded", f"file {file_id} vet status stuck at {final_status}")
    return final_status


def cleanup_context(context: dict[str, str | None]) -> None:
    binding_id = context.get("binding_id")
    if binding_id:
        try:
            admin_json("DELETE", f"/admin/data-access/{binding_id}")
        except Exception as exc:  # pragma: no cover - cleanup diagnostics
            print(f"WARN: failed to delete binding {binding_id}: {exc}", file=sys.stderr)
    user_id = context.get("user_id")
    if user_id:
        try:
            admin_json("DELETE", f"/admin/users/{user_id}")
        except Exception as exc:  # pragma: no cover
            print(f"WARN: failed to delete user {user_id}: {exc}", file=sys.stderr)
    actor_id = context.get("actor_id")
    if actor_id:
        try:
            admin_json("DELETE", f"/admin/actors/{actor_id}")
        except Exception as exc:  # pragma: no cover
            print(f"WARN: failed to delete actor {actor_id}: {exc}", file=sys.stderr)


def run_cycle(domain_key: str) -> None:
    context: dict[str, str | None] = {"actor_id": None, "user_id": None, "binding_id": None}
    print(f"=== Data access smoke: domain '{domain_key}' ===")
    try:
        domain_rows = admin_json("GET", "/admin/data-domains").get("items", [])
        domain_row = next((row for row in domain_rows if (row.get("key") or "").lower() == domain_key), None)
        ensure(domain_row is not None, f"Domain '{domain_key}' not found. Create it via /admin/data-domains first.")
        domain_id = domain_row["id"]
        print(f"Target domain: {domain_row['key']} ({domain_id})")

        actor_display = f"demo-actor-{domain_key}-{uuid.uuid4().hex[:6]}"
        actor_payload = admin_json(
            "POST",
            "/admin/actors",
            {"actor_type": "human", "display_name": actor_display},
        )["actor"]
        context["actor_id"] = actor_payload["actor_id"]
        print(f"Created actor {actor_display} → {context['actor_id']}")

        unique_username = f"{USERNAME_BASE}{domain_key[:4]}{uuid.uuid4().hex[:4]}"
        user_payload = admin_json(
            "POST",
            "/admin/users",
            {"username": unique_username, "password": PASSWORD, "actor_id": context["actor_id"]},
        )["user"]
        context["user_id"] = user_payload["id"]
        print(f"Created user {unique_username} (id={context['user_id']})")

        login = http_json(
            "POST",
            "/auth/login",
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            data=json.dumps({"username": unique_username, "password": PASSWORD}).encode("utf-8"),
        )
        ensure(login.get("ok"), f"Login failed: {login}")
        token = login["access_token"]
        print("Authenticated new user")

        upload = user_upload(token, domain_key)
        file_id = upload.get("file_id")
        file_meta = upload.get("file") or {}
        ensure(file_id, f"Upload failed: {upload}")
        print(f"Uploaded file {file_id} with domain {domain_key}")

        deny_result = user_json(
            "POST",
            "/chat/send",
            token=token,
            payload={"message": "demo", "attachment_ids": [file_id]},
        )
        deny_trace = summarize_send(deny_result, DATA_DENIED_REASON, "deny step")
        print(f"Denied as expected (trace {deny_trace})")
        verify_replay(deny_trace, "data_domain_access_denied")
        vet_status = ensure_file_vetted(token, file_id, file_meta)
        if vet_status:
            print(f"File {file_id} vet status ready: {vet_status}")

        access_payload = admin_json(
            "POST",
            "/admin/data-access",
            {"actor_id": context["actor_id"], "data_domain_id": domain_id, "effect": "allow"},
        )["access"]
        context["binding_id"] = access_payload["id"]
        print(f"Granted binding {context['binding_id']}")

        allow_result = user_json(
            "POST",
            "/chat/send",
            token=token,
            payload={"message": "demo after grant", "attachment_ids": [file_id]},
        )
        allow_trace = summarize_send(allow_result, None, "allow step")
        print(f"No domain block after grant (trace {allow_trace})")
        verify_replay(allow_trace, "data_domain_access_granted")

        admin_json("DELETE", f"/admin/data-access/{context['binding_id']}")
        print(f"Binding {context['binding_id']} revoked")
        context["binding_id"] = None

        revoke_result = user_json(
            "POST",
            "/chat/send",
            token=token,
            payload={"message": "demo after revoke", "attachment_ids": [file_id]},
        )
        revoke_trace = summarize_send(revoke_result, DATA_DENIED_REASON, "revoke step")
        print(f"Denied again after revoke (trace {revoke_trace})")
        verify_replay(revoke_trace, "data_domain_access_denied")

        print(f"Domain '{domain_key}' smoke test completed successfully.")
    finally:
        cleanup_context(context)


def main() -> None:
    print("=== Data access smoke ===")
    print(f"Base URL: {BASE_URL}")
    total = len(DOMAIN_KEYS)
    for index, domain_key in enumerate(DOMAIN_KEYS, start=1):
        print(f"-- Cycle {index}/{total} for domain '{domain_key}' --")
        run_cycle(domain_key)
    print("All requested domain cycles completed successfully.")


if __name__ == "__main__":
    main()
PY
