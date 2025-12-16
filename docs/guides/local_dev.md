# Local development guide

## Цель
Объяснить, как подставить `.env`, поднять контейнеры и прогонять сервисы/миграции/демо-сценарии.

## Как
Перечисляем команды: `cp .env.sample`, `make install`, `make dev-up`, `make alembic-up`, `make db-sanity`, `make demo-jobs`, `make stop`, `scripts/demo_gui.py`.

## Результат
Разработчик получает работоспособный стек, метрики, очередь и runbook для triage.

### Шаги
1. `cp .env.sample .env` — установите `DATABASE_URL`, `ADMIN_TOKEN`, `SVAROK_ADMIN_TOKEN`, `TOOLGATE_TOKEN`, `TOOL_INTERNAL_TOKEN`. Для Ops UI в браузере задайте `OPS_BASIC_AUTH_PASSWORD` (см. `.env.sample`).
2. `make install` — `pip install -e .[dev]`.
3. `scripts/pg_switch.sh init-local` (если ещё не инициализирован).
4. `make dev-up` — docker compose (`infra/compose/docker-compose.yml`) поднимает PG 16, gateway, worker, leshiy, svarok (Svarok порт наружу по умолчанию не публикуется).
   - Если нужно дергать Svarok напрямую с хоста: `docker compose -f infra/compose/docker-compose.yml -f infra/compose/docker-compose.dev.yml up --build` (публикует Svarok на localhost).
5. `make alembic-up` — накатывает миграции.
6. `make db-sanity` — `scripts/pg_switch.sh sanity` проверяет состояние БД.
7. `make star` — старт тестового стека (включает `scripts/pg_switch.sh start`, `make dev-up`, `make alembic-up`).
8. `make stop` — останавливает compose и `scripts/pg_switch.sh stop`.
9. `make demo-jobs` — автоматический сценарий: поднимает стек и создаёт `failed` job для requeue.
10. `python scripts/demo_gui.py` / `python scripts/demo_cli.py` → генерация cURL; `make dashboard-reload` обновляет UI.

### Проверка
- `curl http://localhost:${GATEWAY_PORT:-8000}/status`.
- Ops UI: откройте `http://localhost:${GATEWAY_PORT:-8000}/ops` (BasicAuth: `OPS_BASIC_AUTH_USER/OPS_BASIC_AUTH_PASSWORD`).
- Replay (JSON): `curl -H "X-Admin-Token: $SVAROK_ADMIN_TOKEN" http://localhost:${GATEWAY_PORT:-8000}/admin/replay/<trace_id>`.
- Если подняли `docker-compose.dev.yml`: `curl -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:${SVAROK_PORT:-8081}/replay/<trace_id>`.
