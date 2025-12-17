#!/usr/bin/env bash
set -euo pipefail

GATEWAY_URL=${GATEWAY_URL:-http://localhost:8000}
ADMIN_TOKEN=${SVAROK_ADMIN_TOKEN:-${ADMIN_TOKEN:-dev-admin-token}}
DATA_DOMAIN=${VET_SMOKE_DATA_DOMAIN:-generic}
POLL_INTERVAL=${VET_SMOKE_POLL_INTERVAL:-2}
TIMEOUT=${VET_SMOKE_TIMEOUT:-45}
SMOKE_NAME=${VET_SMOKE_USERNAME:-vet-smoke-$(date +%s)-$RANDOM}
SMOKE_PASSWORD=${VET_SMOKE_PASSWORD:-$(python3 - <<'PY'
import secrets
import string
alphabet = string.ascii_lowercase + string.digits
print(''.join(secrets.choice(alphabet) for _ in range(18)))
PY
)}
SMOKE_NOTE="vet worker smoke $(date -Iseconds)"
TMP_DIR=$(mktemp -d)
FILE_PATH=${TMP_DIR}/vet-smoke.txt
MAX_ATTEMPTS=$(( TIMEOUT / POLL_INTERVAL ))
TOOL_TOKEN=${VET_SMOKE_TOOL_TOKEN:-${TOOL_INTERNAL_TOKEN:-${SVAROK_TOOL_INTERNAL_TOKEN:-${SVAROK_TOOL_TOKEN:-dev-internal}}}}
CHAOS_MODE=${VET_SMOKE_CHAOS:-0}
CHAOS_PERSONA=${VET_SMOKE_PERSONA_KEY:-generic}

command -v jq >/dev/null 2>&1 || { echo "jq is required" >&2; exit 1; }
trap 'rm -rf "${TMP_DIR}"' EXIT

created_actor=""
created_user=""
access_token=""

api_post() {
    local path=$1
    shift
    curl -sSf -X POST "${GATEWAY_URL}${path}" "$@"
}

api_delete() {
    local path=$1
    curl -sS -X DELETE -H "X-Admin-Token: ${ADMIN_TOKEN}" "${GATEWAY_URL}${path}" >/dev/null 2>&1 || true
}

cleanup() {
    if [[ -n "${created_user}" ]]; then
        api_delete "/admin/users/${created_user}"
    fi
    if [[ -n "${created_actor}" ]]; then
        api_delete "/admin/actors/${created_actor}"
    fi
}

trap cleanup EXIT

if [[ -z "${ADMIN_TOKEN}" ]]; then
    echo "SVAROK_ADMIN_TOKEN/ADMIN_TOKEN is required" >&2
    exit 1
fi

echo "[vet-smoke] creating temporary actor ${SMOKE_NAME}" >&2
actor_resp=$(api_post "/admin/actors" \
    -H "X-Admin-Token: ${ADMIN_TOKEN}" \
    -H "Content-Type: application/json" \
    -d "{\"display_name\":\"${SMOKE_NAME}\",\"actor_type\":\"human\"}")
created_actor=$(echo "${actor_resp}" | jq -r '.actor.actor_id')

if [[ -z "${created_actor}" || "${created_actor}" == "null" ]]; then
    echo "Failed to create actor" >&2
    exit 1
fi

echo "[vet-smoke] creating temporary user ${SMOKE_NAME}" >&2
user_resp=$(api_post "/admin/users" \
    -H "X-Admin-Token: ${ADMIN_TOKEN}" \
    -H "Content-Type: application/json" \
    -d "{\"username\":\"${SMOKE_NAME}\",\"password\":\"${SMOKE_PASSWORD}\",\"actor_id\":\"${created_actor}\"}")
created_user=$(echo "${user_resp}" | jq -r '.user.id')

if [[ -z "${created_user}" || "${created_user}" == "null" ]]; then
    echo "Failed to create user" >&2
    exit 1
fi

echo "[vet-smoke] logging in as ${SMOKE_NAME}" >&2
login_resp=$(curl -sSf -X POST "${GATEWAY_URL}/auth/login" \
    -H "Content-Type: application/json" \
    -d "{\"username\":\"${SMOKE_NAME}\",\"password\":\"${SMOKE_PASSWORD}\"}")
access_token=$(echo "${login_resp}" | jq -r '.access_token')

if [[ -z "${access_token}" || "${access_token}" == "null" ]]; then
    echo "Failed to obtain access token" >&2
    exit 1
fi

echo "[vet-smoke] preparing attachment" >&2
echo "${SMOKE_NOTE}" > "${FILE_PATH}"

echo "[vet-smoke] uploading file" >&2
upload_resp=$(curl -sSf -X POST "${GATEWAY_URL}/chat/upload" \
    -H "Authorization: Bearer ${access_token}" \
    -F "file=@${FILE_PATH}" \
    -F "data_domain_key=${DATA_DOMAIN}")
file_id=$(echo "${upload_resp}" | jq -r '.file_id')
vet_trace=$(echo "${upload_resp}" | jq -r '.file.vet_trace_id')

if [[ -z "${file_id}" || "${file_id}" == "null" ]]; then
    echo "Upload failed" >&2
    exit 1
fi

echo "[vet-smoke] waiting for vetting (trace ${vet_trace:-n/a})" >&2
vet_status=""
vet_reason=""
vet_trace_final="${vet_trace:-}"
if (( MAX_ATTEMPTS < 1 )); then MAX_ATTEMPTS=1; fi
for (( attempt=1; attempt<=MAX_ATTEMPTS; attempt++ )); do
    history=$(curl -sSf -H "Authorization: Bearer ${access_token}" "${GATEWAY_URL}/chat/history?limit=1")
    vet_status=$(echo "${history}" | jq -r --arg ID "${file_id}" '.files[] | select(.file_id==$ID) | .vet_status // empty')
    vet_reason=$(echo "${history}" | jq -r --arg ID "${file_id}" '.files[] | select(.file_id==$ID) | .vet_reason // empty')
    trace_candidate=$(echo "${history}" | jq -r --arg ID "${file_id}" '.files[] | select(.file_id==$ID) | .vet_trace_id // empty')
    if [[ -n "${trace_candidate}" && "${trace_candidate}" != "null" ]]; then
        vet_trace_final=${trace_candidate}
    fi
    if [[ -n "${vet_status}" && "${vet_status}" != "uploaded" ]]; then
        break
    fi
    sleep "${POLL_INTERVAL}"
done

if [[ "${vet_status}" != "vetted_ok" ]]; then
    echo "[vet-smoke] vetting failed: status=${vet_status:-unknown} reason=${vet_reason:-n/a}" >&2
    exit 1
fi

if [[ -n "${TOOL_TOKEN}" ]]; then
    load_resp=$(curl -sSf -X POST "${GATEWAY_URL}/internal/tools/chat-file/load" \
        -H "X-Service-Token: ${TOOL_TOKEN}" \
        -H "Content-Type: application/json" \
        -d "{\"file_id\":\"${file_id}\",\"include_content\":true}")
    stored_path=$(echo "${load_resp}" | jq -r '.stored_path // empty')
    if [[ -z "${stored_path}" ]]; then
        echo "[vet-smoke] missing stored_path in tool response" >&2
        exit 1
    fi
    if [[ "${stored_path}" != *"/vetted/"* ]]; then
        echo "[vet-smoke] stored_path not in vetted folder: ${stored_path}" >&2
        exit 1
    fi
    echo "[vet-smoke] stored_path=${stored_path}" >&2
    if [[ "${CHAOS_MODE}" == "1" ]]; then
        echo "[vet-smoke] chaos mode: re-running vet to ensure idempotent move" >&2
        content_b64=$(echo "${load_resp}" | jq -r '.content_b64 // empty')
        if [[ -z "${content_b64}" ]]; then
            echo "[vet-smoke] chaos mode requires include_content; got empty payload" >&2
            exit 1
        fi
        original_name=$(echo "${load_resp}" | jq -r '.original_name // empty')
        mime_type=$(echo "${load_resp}" | jq -r '.mime_type // empty')
        size_bytes=$(echo "${load_resp}" | jq '.size_bytes // 0')
        vet_payload=$(jq -n \
            --arg file_id "${file_id}" \
            --arg content "${content_b64}" \
            --arg persona "${CHAOS_PERSONA}" \
            --arg name "${original_name}" \
            --arg mime "${mime_type}" \
            --argjson size "${size_bytes}" \
            '{
                file_id: $file_id,
                content_b64: $content,
                persona_key: ($persona // null)
            }
            + (if ($name | length) > 0 then {original_name: $name} else {} end)
            + (if ($mime | length) > 0 then {mime_type: $mime} else {} end)
            + (if $size > 0 then {size_bytes: $size} else {} end)')
        vet_resp=$(curl -sSf -X POST "${GATEWAY_URL}/internal/tools/chat-file/vet" \
            -H "X-Service-Token: ${TOOL_TOKEN}" \
            -H "Content-Type: application/json" \
            -d "${vet_payload}")
        vet_ok=$(echo "${vet_resp}" | jq -r '.ok // empty')
        if [[ "${vet_ok}" != "true" ]]; then
            echo "[vet-smoke] chaos vet rerun failed: ${vet_resp}" >&2
            exit 1
        fi
        post_history=$(curl -sSf -H "Authorization: Bearer ${access_token}" "${GATEWAY_URL}/chat/history?limit=1")
        post_status=$(echo "${post_history}" | jq -r --arg ID "${file_id}" '.files[] | select(.file_id==$ID) | .vet_status // empty')
        post_path=$(echo "${post_history}" | jq -r --arg ID "${file_id}" '.files[] | select(.file_id==$ID) | .stored_path // empty')
        if [[ "${post_status}" != "vetted_ok" ]]; then
            echo "[vet-smoke] chaos rerun broke vet status: ${post_status}" >&2
            exit 1
        fi
        if [[ -n "${post_path}" && "${post_path}" != *"/vetted/"* ]]; then
            echo "[vet-smoke] chaos rerun produced unexpected stored_path: ${post_path}" >&2
            exit 1
        fi
        echo "[vet-smoke] chaos vet rerun preserved vetted path" >&2
    fi
else
    echo "[vet-smoke] TOOL token not provided; skipping stored_path check" >&2
fi

echo "[vet-smoke] sending chat message with attachment" >&2
message_payload=$(jq -n --arg msg "${SMOKE_NOTE}" --arg file "${file_id}" '{message:$msg, attachment_ids:[$file]}')
send_resp=$(curl -sSf -X POST "${GATEWAY_URL}/chat/send" \
    -H "Authorization: Bearer ${access_token}" \
    -H "Content-Type: application/json" \
    -d "${message_payload}")
send_ok=$(echo "${send_resp}" | jq -r '.ok // empty')
send_trace=$(echo "${send_resp}" | jq -r '.trace_id // empty')

if [[ "${send_ok}" != "true" ]]; then
    echo "[vet-smoke] chat send failed: $(echo "${send_resp}" | jq -c '.reason // .error // .message // "unknown"')" >&2
    exit 1
fi

echo "[vet-smoke] success" >&2
echo "file_id=${file_id}"
echo "vet_status=${vet_status}"
echo "vet_trace_id=${vet_trace_final:-n/a}"
echo "chat_trace_id=${send_trace:-n/a}"
