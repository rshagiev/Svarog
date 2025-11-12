# Local development guide

## Цель
Объяснить, как подставить `.env`, поднять контейнеры и прогонять сервисы/миграции/демо-сценарии.

## Как
Перечисляем команды: `cp .env.sample`, `make install`, `make dev-up`, `make alembic-up`, `make db-sanity`, `make demo-jobs`, `make stop`, `scripts/demo_gui.py`.

## Результат
Разработчик получает работоспособный стек, метрики, очередь и runbook для triage.

### Шаги
1. `cp .env.sample .env` — установите `DATABASE_URL`, `ADMIN_TOKEN`, `SVAROK_URL`, другие ENV (см. `.env.sample`).
2. `make install` — `pip install -e .[dev]`.
3. `scripts/pg_switch.sh init-local` (если ещё не инициализирован).
4. `make dev-up` — docker compose (`infra/compose/docker-compose.yml`) поднимает PG 16, gateway, worker, leshiy, svarok.
5. `make alembic-up` — накатывает миграции.
6. `make db-sanity` — `scripts/pg_switch.sh sanity` проверяет состояние БД.
7. `make star` — старт тестового стека (включает `scripts/pg_switch.sh start`, `make dev-up`, `make alembic-up`).
8. `make stop` — останавливает compose и `scripts/pg_switch.sh stop`.
9. `make demo-jobs` — автоматический сценарий: поднимает стек и создаёт `failed` job для requeue.
10. `python scripts/demo_gui.py` / `python scripts/demo_cli.py` → генерация cURL; `make dashboard-reload` обновляет UI.

### Проверка
- `curl http://localhost:8000/status`.
- `curl -H "X-Admin-Token: dev-admin" http://localhost:8080/ops/queue`.
- `curl http://localhost:8002/replay/<trace_id>` после загрузки.
