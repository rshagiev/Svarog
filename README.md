# Сварок (G1)

PG-first монорепозиторий Сварок. Мини-стек: Python 3.11, FastAPI, SQLAlchemy 2.x, Alembic, psycopg3, structlog, Prometheus, pytest, ruff, black, mypy.

## Dev workflow

1. `cp .env.sample .env` — задайте `DATABASE_URL` (совпадает с docker-compose по умолчанию).
2. `make install` — устанавливает проект в editable-режиме со всеми dev-зависимостями.
3. `make dev-up` — поднимает PostgreSQL 16 + gateway/leshiy/svarok (с `--build`, чтобы контейнеры всегда подхватывали свежий код; наблюдаемость через PG и `GET /status`).
   - `make diag` → `GET /health/cluster`: показывает build SHA/время для gateway/leshiy/svarok и статус проб к `/health`.
   - Если сервисы зависли или UI всё ещё показывает старые данные, выполните `make dev-reload` (останавливает и снова запускает docker-compose).
4. `make alembic-up` — прогоняет миграции (ядро G1).
5. Проверка здоровья: `curl http://localhost:8000/health`.
6. Прогон тестов/линтеров: `make lint`, `make mypy`, `make test`.

### Переменные окружения

| Переменная | Назначение | Значение по умолчанию |
| --- | --- | --- |
| `MAX_PENDING_PER_TENANT` | лимит pending+leased задач на арендатора перед постановкой job | `100` |
| `MAX_PENDING_GLOBAL` | глобальный лимит pending задач | `10000` |
| `ADMIN_TOKEN` | токен для Ops API (`X-Admin-Token`) | `dev-admin` |
| `SVAROK_ADMIN_TOKEN` | токен для Gateway `/admin/*` (Ops Surface) | `dev-admin-token` |
| `HEARTBEAT_SECONDS` | интервал продления lease воркером | `10` |
| `LEASE_SECONDS` | длительность lease (используется воркерами и heartbeat) | `30` |
| `WORKER_ACTOR_ID` | UUID актора (service identity) для вызовов TOOL-GATE | `64656d6f-2d61-646d-696e-000000000000` |

Все значения можно переопределить в `.env` / переменных оболочки; `docker-compose` уже прокидывает их сервисам.

### Проверка /ingest

```bash
curl -X POST http://localhost:8000/ingest \
  -H "Content-Type: application/json" \
  -d '{"tenant_id":"demo","source":"cli","mime":"text/plain","content_base64":"SGVsbG8sIFN2YXJvayE="}'
```

Результат — JSON с `doc_id`, `trace_id`, `status: received`, запись в таблице `documents` и постановка задания `leshiy_vet`.

Если очередь переполнена (`MAX_PENDING_*`), gateway вернёт `429` с `Retry-After` и `{"status":"throttled"}` — повторите запрос после указанного интервала или вручную разгрузите очередь через Ops API (см. раздел ниже).

## Backpressure & Ops

- `/status` теперь включает сводку по очереди (`queue_depth_total`, `queue_depth_by_tenant[]`, `oldest_pending_age_seconds`). Те же данные отображаются на главной UI-странице.
- Администрирование вынесено в отдельные охраняемые (`X-Admin-Token`) ручки Svarok Core:
  - `GET /ops/queue?tenant=demo` — счётчики по статусам и топ backlog по арендаторам.
  - `POST /ops/job/{id}/requeue` — мгновенный requeue задачи в статусе `failed/leased/pending`.
  - `POST /ops/jobs/requeue-failed?tenant=demo&limit=50&since=2024-01-01T00:00:00Z` — батчевый requeue; `include_poison=true` добавляет `failed_poison`.
  - `GET /ops/doc/{doc_id}/download` — безопасная выгрузка карантинного документа.
- Worker heartbeat (`HEARTBEAT_SECONDS`, `LEASE_SECONDS`) автоматически продлевает lease и логирует `lease_touched`/`lease_expired`, поэтому длительные задачи больше не крадутся соседними воркерами.

Примеры команд:

```bash
curl -H "X-Admin-Token: dev-admin" http://localhost:8080/ops/queue | jq
curl -X POST -H "X-Admin-Token: dev-admin" http://localhost:8080/ops/job/123/requeue
curl -X POST -H "X-Admin-Token: dev-admin" \
  "http://localhost:8080/ops/jobs/requeue-failed?tenant=demo&limit=50&include_poison=true"
curl -H "X-Admin-Token: dev-admin" \
  -OJ http://localhost:8080/ops/doc/<doc_id>/download
```

Подробный сценарий описан в `docs/runbooks/backpressure_triage.md`.

## Operations / Admin API

- Gateway предоставляет `/admin/actors`, `/admin/tool-permissions`, `/admin/job-routes`, `/admin/health`. Все ручки требуют `X-Admin-Token: ${SVAROK_ADMIN_TOKEN}` (по умолчанию `dev-admin-token`).
- Типовой ops-flow:
  1. `POST /admin/actors` — создаёт service/human/integration-актора, UUID генерируется на стороне Gateway.
  2. `POST /admin/tool-permissions` — выдаёт `allow/deny` на зарегистрированный инструмент (конфликты → 409, `PATCH` обновляет effect).
  3. `POST/PATCH /admin/job-routes` — настраивает `job_type → tool_name`, можно временно отключить запись флагом `enabled`.
  4. `GET /admin/health` — быстрый ping БД и счётчик зарегистрированных tools.
- Каждая операция пишет `admin_*` событие в `audit_log`, так что действия видны в существующих дашбордах.
- Runbook с примерами curl и fallback SQL: `docs/runbooks/svarok_ops.md` (Gateway) и `docs/runbooks/toolgate_ops.md` (TOOL-GATE).

## Тестовое покрытие

- `make test-all` — полный pytest-прогон с обязательным покрытием ≥85% (гейт настроен через `pytest.ini`).
- `make cov` — тот же прогон, но дополнительно пишет HTML-отчёт в `htmlcov/` (оставляет `term-missing:skip-covered` в консоли).
- CI (`.github/workflows/ci.yml`) запускает те же команды, поэтому MR/PR падает, если покрытие ушло ниже порога.

## Web UI (G1)

- `dashboard.png` — _заглушка под финальный скрин_: показывает `/` с KPI (`SELECT * FROM kpi_realtime`), быстрые действия «Загрузить файл» / «Обновить» и таблицу последних 10 документов (цвет статуса, reason_code, размер, ссылка «Реплей»).
- `ingest.png` — _заглушка_: форма `/ingest` с `tenant_id=demo`, `source=investor_demo`, полем выбора файла (TXT/DOCX/PDF) и подсказкой по лимиту `MAX_UPLOAD_MB`.
- `replay.png` — _заглушка_: страница `/replay/<trace_id>` с итогом (status/risk/ reason_code), блоком «Подсветки» (≤5 элементов с текстом и смещениями) и таблицей событий (created_at, actor, action, data.reason_code/counts/examples).

## Queue dashboard & Requeue

- Core API расширен маршрутами `GET /jobs/stats`, `GET /jobs/recent` и `POST /jobs/{job_id}/requeue` (Svarok). `kpi_jobs_realtime` отображает queued/leased/failed и лаг старейшего pending.
- В UI (`/` → «Очередь», `/jobs`) выводятся KPI очереди и две таблицы («Failed», «Pending») с живым `run_at/attempts/fail_reason`. Каждая строка содержит кнопку «Requeue», которая вызывает Svarok и показывает флэш-статус.
- `/jobs` дружелюбно обрабатывает 409/5xx: сообщение вверху страницы, ссылка возвращает на страницу очереди.
- Ручной requeue обнуляет попытки, сбрасывает lease/worker/fail_reason и создаёт аудит `job_requeued` (actor=`ui`, obj_type=`job`).
- Страница `/ops` в Gateway проксирует Ops API (`/ops/queue`, `/ops/jobs/requeue-failed`, `/ops/doc/<doc_id>/download`): топ-арендаторы, Dry-run → Apply батчевого requeue и кнопка скачивания карантинных документов.
- Для глубокого triage используйте Ops API (`/ops/queue`, `/ops/job/{id}/requeue`, `/ops/jobs/requeue-failed`) — подробности в разделе Backpressure & Ops и runbook `docs/runbooks/backpressure_triage.md`.
- Сценарий для демо: `make demo-jobs` (после предварительного `make dev-up`, если необходимо пересобрать образы) гарантирует запущенный стек, автоматически создаёт документ и помечает его задачу `failed` с `fail_reason=demo_forced_failure`. Далее в `/jobs` осталось лишь нажать Requeue, обновить страницу и увидеть, как worker доводит задачу до completed.
- Важно: повторный `curl` с тем же файлом не создаёт новую задачу (Gateway пишет `duplicate_reingest` и переиспользует старый job). Команда из `make demo-jobs` уже содержит уникальный payload — выполняйте её один раз.

## Восстановление из бэкапа

1. `psql "$DATABASE_URL" < backups/svarok_dump.sql`
2. `make alembic-up && make seed-demo`

## Detections v0.1

- `CLEAN` — подозрительные шаблоны не найдены, документ остаётся `trusted`, `risk_score<=20`.
- `ZW_SEQ` — найдены последовательности zero-width символов (`≥3` подряд) с `system:` рядом, документ уходит в `quarantine` (`risk_score≈75`).
- `DOCX_VANISH_SYSTEM` — в DOCX обнаружены скрытые run'ы (`w:vanish`/`w:webHidden`) с `system:` в тексте, документ изолируется (`risk_score≈85`).
- `DOCX_LOW_CONTRAST` — в DOCX найден низкоконтрастный текст (например, белый шрифт на белом фоне) с подозрительными словами, поясняем `contrast/fg/bg/triggers`, документ уходит в `quarantine` (риск 72–88).
- Все решения сопровождаются `explanation`, ограниченным набором `highlights` (≤5) и попадают в `/replay/{trace_id}` и `audit_log`.

Для ручной проверки используйте `demo/q4_white_on_white.docx`: загрузка файла через `/ingest` приводит к `DOCX_LOW_CONTRAST`, в UI пояснения отображают фактический контраст и подсвеченные слова.

## Demo Helpers

- `python scripts/demo_gui.py` — простое GUI-окно: выбираете сценарии, жмёте «Generate» или «Show cURL», файлы складываются в `demo/`.
- `python scripts/demo_cli.py scenarios` — список сценариев (ключ, файл, ожидаемый reason_code).
- `python scripts/demo_cli.py generate --scenario all` — сгенерировать TXT/DOCX для всех поддерживаемых угроз.
- `python scripts/demo_cli.py curl docx_low_contrast` — напечатать готовый `curl` для загрузки выбранного образца.
- `make dashboard-reload` — быстро перезапустить docker-compose и открыть UI в браузере.
- `make diag` — выводит JSON с билдами и статусами всех сервисов; шарьте вывод при отладке.
- `python scripts/check_docx_low_contrast.py demo/q4_white_on_white.docx` — локально прогоняет детектор и печатает ratio/триггеры без поднятия сервисов.
- Повторная загрузка файла с тем же SHA инициирует re-check: Gateway вызывает Лешего повторно и пишет `duplicate_reingest` в `audit_log`, так что «застрявшие» решения можно освежить без правок файла.

## Структура монорепо

- `services/gateway` — входной API (/health, /metrics, /ingest), записи в PG и подготовка очереди заданий.
- `services/leshiy` — проверка документов (`/vet/{doc_id}`).
- `services/svarok` — управление политиками (`/policies`, `/replay/{trace_id}`).
- `services/{zastava, privratnik, dozor, sokol, klyuchnik, mara, malinovka}` — подготовленные каркасы FastAPI со здоровьем/метриками.
- `alembic/` — окружение и миграции PostgreSQL (версии начинаются с `20251111_0001_init_core.py`).
- `infra/compose/` — локальный docker-compose + `.env` с портами, папка observability (Prometheus + графаны).
- `configs/` — logging preset (structlog JSON) и пресеты политик.
- `scripts/` — `dump.sh`, `migrate.sh`, `dev_up.sh`, `gen_dump_module.sh`.
- `docs/` — API skeleton, ADR PG-first (PG-only), runbooks (demo/backout), threat-model, реестр канареек.
- `tests/` — e2e-поток ingest + базовые проверки Лешего.

## Documentation & SSOT

- `docs/SSOT.md` + `docs/_ssot.json` описывают все критические артефакты: git SHA, schema revision, OpenAPI hash, политики и ссылки на разделы (`architecture`, `contracts`, `security`, `ops`, `testing`, `guides`).
- Сайт MkDocs (`mkdocs.yml`) собирает `docs/` и использует тему Material; локально запускается `make docs-serve`, CI делает `make docs-lint`, `make docs-openapi-check`, `make docs-verify`, `make docs-build`.
- Чтобы проверить согласованность docs ↔ code, выполните: `pip install .[dev,docs]`, `make docs-verify`, `make docs-openapi-check`. CI (`.github/workflows/docs.yml`) дублирует эти шаги и выставляет артефакт `site/`.
- Документы описывают архитектуру Контур ИИ, async ingest, queue-мониторинг, RBAC/Roadmap, runbook demo + backpressure и гайды для dev/deploy/extend.
Дополнительные детали — `docs/ADRs/ADR-0001-architecture.md`, актуальные KPI доступны через `GET /status` (view `kpi_realtime`) или прямые SQL-запросы в PG (ADR-0003: PG-only observability).

## Как добавить новый инструмент в TOOL-GATE
1. Внесите запись в таблицу `tools` (Alembic миграция `20251112_0011` уже создала структуру):
   ```sql
   INSERT INTO tools (
     name, description, endpoint_url, http_method,
     request_schema, timeout_ms, max_retries, retry_backoff_ms,
     max_concurrency, qps_limit, enabled
   ) VALUES (
     'pdf_analyzer',
     'PDF risk scoring',
     'http://pdf:8080/analyze/{doc_id}',
     'POST',
     $${
        "type":"object",
        "required":["doc_id","tenant_id"],
        "properties":{
          "doc_id":{"type":"string","format":"uuid"},
          "tenant_id":{"type":"string","minLength":1}
        },
        "additionalProperties":true
      }$$,
     15000,
     2,
     2000,
     5,
     20,
     TRUE
   );
   ```
2. Выдайте право актору (RBAC хранится в `tool_permissions`). Demo-актор для локальной среды — `64656d6f-2d61-646d-696e-000000000000` (`Demo Admin`):
   ```sql
   INSERT INTO tool_permissions (actor_id, tool_name, effect)
   VALUES ('64656d6f-2d61-646d-696e-000000000000', 'pdf_analyzer', 'allow');
   ```
   Один `actor_id` может иметь allow/deny только на один инструмент благодаря UNIQUE(actor_id, tool_name).
3. Зарегистрируйте job_type в `job_tool_router` — с этого момента worker перестанет указывать `tool_name` вручную:
   ```sql
   INSERT INTO job_tool_router (job_type, tool_name, enabled)
   VALUES ('pdf_analyzer_job', 'pdf_analyzer', TRUE);

   -- при смене маршрута обновляйте tool_name и updated_at
   UPDATE job_tool_router
   SET tool_name = 'pdf_analyzer_v2', updated_at = now()
   WHERE job_type = 'pdf_analyzer_job';
   ```
4. Убедитесь, что сервис инструмента принимает заголовки `X-Trace-Id`, `X-Tenant-Id`, `X-Service-Token` и тело из `payload`.
5. Протестируйте вызов:
   ```bash
   curl -X POST $TOOLGATE_URL/v1/execute \
     -H "X-Service-Token: ${TOOLGATE_TOKEN:-dev-toolgate}" \
     -H "Content-Type: application/json" \
     -d '{"tool_name":"pdf_analyzer","actor_id":"64656d6f-2d61-646d-696e-000000000000","trace_id":"<uuid>","tenant_id":"demo","payload":{"doc_id":"<uuid>","tenant_id":"demo"}}'
   ```
6. Посмотрите `/status` TOOL-GATE — там должны появиться `calls_ok/calls_err`, `p95_ms` и новая запись в `job_router`. Если попадания в лимиты (`rate_limited`), скорректируйте `max_concurrency`/`qps_limit`.

Подробные операции (toggle инструмента, разбор 429, обновление таймаутов) описаны в `docs/runbooks/toolgate_ops.md`.
