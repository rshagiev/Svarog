#!/usr/bin/env bash
set -euo pipefail

COMPOSE_ENV=${COMPOSE_ENV:-infra/compose/.env}
COMPOSE_FILE=${COMPOSE_FILE:-infra/compose/docker-compose.yml}

docker compose --env-file "$COMPOSE_ENV" -f "$COMPOSE_FILE" up -d "$@"
