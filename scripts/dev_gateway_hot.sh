#!/usr/bin/env bash

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="${ROOT_DIR}/infra/compose/docker-compose.yml"
ENV_FILE="${ROOT_DIR}/infra/compose/.env"

if [[ -f "${ENV_FILE}" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "${ENV_FILE}"
    set +a
fi

POSTGRES_USER="${POSTGRES_USER:-svarok}"
POSTGRES_PASSWORD="${POSTGRES_PASSWORD:-svarok}"
POSTGRES_DB="${POSTGRES_DB:-svarok}"
POSTGRES_PORT="${POSTGRES_PORT:-5432}"
GATEWAY_PORT="${GATEWAY_PORT:-8000}"
SVAROK_PORT="${SVAROK_PORT:-8081}"

export DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:${POSTGRES_PORT}/${POSTGRES_DB}}"
export ADMIN_TOKEN="${ADMIN_TOKEN:-dev-admin}"
export SVAROK_URL="${SVAROK_URL:-http://localhost:${SVAROK_PORT}}"

echo "▶️  Ensuring dependent services are up (postgres, leshiy, worker, svarok)..."
docker compose -f "${COMPOSE_FILE}" up -d postgres leshiy worker svarok >/dev/null

echo "⏹  Stopping compose gateway (freeing port ${GATEWAY_PORT})..."
docker compose -f "${COMPOSE_FILE}" stop gateway >/dev/null || true

echo "🚀  Starting gateway with uvicorn reload on http://localhost:${GATEWAY_PORT}"
cd "${ROOT_DIR}"
exec uvicorn services.gateway.api:app --host 0.0.0.0 --port "${GATEWAY_PORT}" --reload
