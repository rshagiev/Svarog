#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${ROOT_DIR}/infra/compose/docker-compose.yml"
COMPOSE_ENV_FILE="${ROOT_DIR}/infra/compose/.env"
COMPOSE_ENV_FILE_LOCAL="${ROOT_DIR}/infra/compose/.env.local"
HOST_ENV_FILE="${ROOT_DIR}/.env"
HOST_ENV_FILE_LOCAL="${ROOT_DIR}/.env.local"

if [[ -f "${COMPOSE_ENV_FILE}" ]]; then
	set -a
	# shellcheck disable=SC1090
	source "${COMPOSE_ENV_FILE}"
	set +a
fi

if [[ -f "${COMPOSE_ENV_FILE_LOCAL}" ]]; then
	set -a
	# shellcheck disable=SC1090
	source "${COMPOSE_ENV_FILE_LOCAL}"
	set +a
fi

if [[ -f "${HOST_ENV_FILE}" ]]; then
	set -a
	# shellcheck disable=SC1090
	source "${HOST_ENV_FILE}"
	set +a
fi

if [[ -f "${HOST_ENV_FILE_LOCAL}" ]]; then
	set -a
	# shellcheck disable=SC1090
	source "${HOST_ENV_FILE_LOCAL}"
	set +a
fi

POSTGRES_USER="${POSTGRES_USER:-svarok}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-svarok}"
POSTGRES_DB="${POSTGRES_DB:-svarok}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"
GATEWAY_PORT="${GATEWAY_PORT:-8000}"
SVAROK_PORT="${SVAROK_PORT:-8081}"
TOOLGATE_PORT="${TOOLGATE_PORT:-8082}"

export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:${POSTGRES_PORT}/${POSTGRES_DB}}"
export ADMIN_TOKEN="${ADMIN_TOKEN:-dev-admin}"
export SVAROK_URL="${SVAROK_URL:-http://localhost:${SVAROK_PORT}}"
export TOOLGATE_URL="${TOOLGATE_URL:-http://localhost:${TOOLGATE_PORT}}"

export GIT_SHA="${GIT_SHA:-$(git -C "${ROOT_DIR}" rev-parse HEAD 2>/dev/null || true)}"
export BUILD_TIME="${BUILD_TIME:-$(date -u +"%Y-%m-%dT%H:%M:%SZ")}"

PYTHON_BIN="${PYTHON:-python3.11}"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
    echo "Python interpreter ${PYTHON_BIN} not found. Set PYTHON to a valid binary." >&2
    exit 1
fi

llm_preflight() {
	if [[ "${SVAROK_LLM_MODE:-stub}" != "provider" ]]; then
		return 0
	fi

	local api_url host scheme port
	api_url="${SVAROK_LLM_API_URL:-https://api.openai.com/v1/chat/completions}"
	read -r host scheme port < <(
		SVAROK_LLM_API_URL="${api_url}" "${PYTHON_BIN}" - <<'PY'
from urllib.parse import urlparse
import os

url = os.environ.get("SVAROK_LLM_API_URL") or "https://api.openai.com/v1/chat/completions"
p = urlparse(url)
host = p.hostname or ""
scheme = p.scheme or "http"
port = p.port or (443 if scheme == "https" else 80)
print(host, scheme, port)
PY
	)

	case "${host}" in
		localhost|127.0.0.1|host.docker.internal) ;;
		*) return 0 ;;
	esac

	if "${PYTHON_BIN}" - <<PY >/dev/null 2>&1; then
import socket
socket.create_connection(("${host}", int("${port}")), timeout=1.0).close()
PY
		return 0
	fi

	cat >&2 <<EOF
⚠️  LLM provider is unreachable at ${api_url} (SVAROK_LLM_MODE=provider).
    This typically means your local provider isn't running.

    If you're using Ollama:
      - Install: brew install ollama
      - Start:   ollama serve
      - Pull:    ollama pull ${SVAROK_LLM_MODEL:-llama3.2}

    If the gateway runs in Docker, use:
      SVAROK_LLM_API_URL=http://host.docker.internal:11434/v1/chat/completions
EOF
}

llm_preflight
HOT_GATEWAY_HOST="${HOT_GATEWAY_HOST:-host.docker.internal}"

ensure_docker() {
	if docker info >/dev/null 2>&1; then
		return 0
	fi

	echo "❌ Docker daemon is not reachable." >&2

	if command -v colima >/dev/null 2>&1; then
		local profile socket_path
		profile="${COLIMA_PROFILE:-default}"
		socket_path="${HOME}/.colima/${profile}/docker.sock"

		echo "→ Trying to start Colima profile \"${profile}\"..." >&2
		colima --profile "${profile}" start
		export DOCKER_HOST="${DOCKER_HOST:-unix://${socket_path}}"

		if docker info >/dev/null 2>&1; then
			return 0
		fi
	fi

	cat >&2 <<'EOF'
Fix:
  - Start Docker Desktop, or
  - If you use Colima: `colima start` (optionally `COLIMA_PROFILE=...`)
EOF
	exit 1
}

ensure_docker

echo "▶️  Ensuring dependent services are up (postgres, leshiy, toolgate, worker, svarok)..."
docker compose -f "${COMPOSE_FILE}" up -d postgres leshiy toolgate worker svarok >/dev/null

echo "🔧  Pointing tool endpoints at http://${HOT_GATEWAY_HOST}:${GATEWAY_PORT}"
"${PYTHON_BIN}" "${ROOT_DIR}/scripts/update_gateway_tool_endpoints.py" --mode hot --host "${HOT_GATEWAY_HOST}" --port "${GATEWAY_PORT}"

echo "⏹  Stopping compose gateway (freeing port ${GATEWAY_PORT})..."
docker compose -f "${COMPOSE_FILE}" stop gateway >/dev/null || true

echo "🚀  Starting gateway with uvicorn reload on http://localhost:${GATEWAY_PORT}"
cd "${ROOT_DIR}"
exec "${PYTHON_BIN}" -m uvicorn services.gateway.api:app --host 0.0.0.0 --port "${GATEWAY_PORT}" --reload
