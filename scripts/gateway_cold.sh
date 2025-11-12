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

echo "⛔️  Killing local uvicorn if running..."
pkill -f "uvicorn services.gateway.api:app" >/dev/null 2>&1 || true

echo "▶️  Bringing the gateway container back up..."
docker compose -f "${COMPOSE_FILE}" up -d gateway >/dev/null

echo "✅  Gateway container running; visit http://localhost:${GATEWAY_PORT:-8000}"
