#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${ROOT_DIR}/infra/compose/docker-compose.yml"
ENV_FILE="${ROOT_DIR}/infra/compose/.env"
ENV_FILE_LOCAL="${ROOT_DIR}/infra/compose/.env.local"
HOST_ENV_FILE="${ROOT_DIR}/.env"
HOST_ENV_FILE_LOCAL="${ROOT_DIR}/.env.local"

if [[ -f "${ENV_FILE}" ]]; then
	set -a
	# shellcheck disable=SC1090
	source "${ENV_FILE}"
	set +a
fi

if [[ -f "${ENV_FILE_LOCAL}" ]]; then
	set -a
	# shellcheck disable=SC1090
	source "${ENV_FILE_LOCAL}"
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
export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:${POSTGRES_PORT}/${POSTGRES_DB}}"

export GIT_SHA="${GIT_SHA:-$(git -C "${ROOT_DIR}" rev-parse HEAD 2>/dev/null || true)}"
export BUILD_TIME="${BUILD_TIME:-$(date -u +"%Y-%m-%dT%H:%M:%SZ")}"

PYTHON_BIN="${PYTHON:-python3.11}"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
    echo "Python interpreter ${PYTHON_BIN} not found. Set PYTHON to a valid binary." >&2
    exit 1
fi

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

echo "⛔️  Killing local uvicorn if running..."
pkill -f "uvicorn services.gateway.api:app" >/dev/null 2>&1 || true

echo "▶️  Bringing the gateway container back up..."
docker compose -f "${COMPOSE_FILE}" up -d gateway >/dev/null

echo "🔧  Pointing tool endpoints back to http://gateway"
"${PYTHON_BIN}" "${ROOT_DIR}/scripts/update_gateway_tool_endpoints.py" --mode cold

echo "✅  Gateway container running; visit http://localhost:${GATEWAY_PORT:-8000}"
