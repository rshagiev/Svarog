# Deployment guide

## Цель
Показать, как развернуть compose-стек (PG + сервисы) и применить миграции/seed.

## Как
Опишем файл `infra/compose/docker-compose.yml`, команды `make dev-up`, `make migrate`, `make demo-jobs`, `make stop`, `scripts/pg_switch`. Укажем, как передавать ENV.

## Результат
Инженер может поднять staging/prod окружение, понять, какие сервисы нужны (`gateway`, `leshiy`, `worker`, `svarok`) и как поддерживать `jobs`/`audit`.

### Сценарий развертывания
1. Подготовьте `.env` (или secrets) с `DATABASE_URL`, `POSTGRES_*`, `ADMIN_TOKEN` (Svarok ops), `SVAROK_ADMIN_TOKEN` (Gateway `/admin/*`), `TOOLGATE_TOKEN`, `TOOL_INTERNAL_TOKEN`, `MAX_PENDING_*`. Для Ops UI в браузере задайте `OPS_BASIC_AUTH_PASSWORD`.
2. `make dev-up` — запускает compose (`infra/compose/docker-compose.yml`) с переменными из `infra/compose/.env`. В проде команды аналогичны (например, systemd service с `docker compose up`).
3. `make alembic-up` / `make migrate` — накатывает миграции (`alembic upgrade head`).
4. `scripts/pg_switch.sh start|stop` управляет локальной PG при тестах.
5. `make demo-jobs` или `scripts/demo_jobs_seed.py` создают демо-сценарий (`failed` job) для проверки requeue и heartbeat.
6. Убедитесь, что `worker` получает `HEARTBEAT_SECONDS`/`LEASE_SECONDS` из ENV и пишет `lease_touched`/`job_failed_poison`.

### Проверка
- `curl http://localhost:${GATEWAY_PORT:-8000}/status` + `curl http://localhost:${GATEWAY_PORT:-8000}/health`.
- Ops UI: `http://localhost:${GATEWAY_PORT:-8000}/ops` (BasicAuth) или вызовы Gateway Admin API с `X-Admin-Token: $SVAROK_ADMIN_TOKEN`.
- В `infra/compose/docker-compose.yml` Svarok порт наружу по умолчанию не публикуется; для локальной отладки можно добавить `infra/compose/docker-compose.dev.yml`.
- `psql`: `SELECT * FROM jobs WHERE status IN ('pending', 'leased')`.
