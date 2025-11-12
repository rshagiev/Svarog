# Single Source of Truth (SSoT)

## Цель
Объединить ключевые факты по версии, структуре, контрактам и процессам в одном месте, чтобы инженер мог за минуту понять, где искать детали и как их проверить.

## Как
Сводим данные из git/миграций/OpenAPI/политик, описываем архитектурные зоны, перечисляем API/таблицы/политики и даём ссылки на все сопутствующие разделы (архитектура, контракты, runbooks, ops, security, testing, guides).

## Результат
Документ даёт обзор текущего состояния системы, а `docs/_ssot.json` служит машинной мета с актуальными SHA/контрольными суммами и позволяет автоматике валидировать соответствие кода и документации.

## Актуальные артефакты
- `git_sha`: `4780344099d6bd737d06f6ab0f5f138eb8acb0ae`
- `schema_revision`: `20251111_0007_jobs_tenant_trace` (последняя миграция Alembic)
- `openapi_checksum`: `2a36c5fc66ba783b4294f98ee325b899a7338c691adaa5f3dead325c085301eb`
- `policy_presets_hash`: `afabbbfac21f448913c2ce219431c4551bcc79b45d72b8f84f1d5118e209af9a`
- `generated_at`: см. `docs/_ssot.json`

## Архитектурный контур
- **Грязная зона (Gateway).** Внешний шлюз принимает `POST /ingest`, проверяет MIME, считанные `MAX_UPLOAD_MB`, вычисляет SHA256 и сохраняет `documents`/`document_blobs`. При переполнении логирует `audit_log.ingest_throttled` и возвращает `429 Retry-After` с `status: throttled`. Подробности — `docs/architecture/overview.md`, `docs/architecture/flows.md`, `docs/contracts/openapi.md`.
- **Чистая зона (Worker + Leshiy).** `Worker` арендует job (`pending → leased`), запускает `POST /vet/{doc_id}` в `Leshiy`, обрабатывает heartbeat/retry/poison и пишет `audit_log.job_leased`/`job_failed_poison`. `Leshiy` вычисляет `reason_code` (`ZW_SEQ`, `DOCX_VANISH_SYSTEM`, `DOCX_LOW_CONTRAST`, `DOCX_PARSE_BLOCKED`), обновляет `documents` (status, risk_score, highlights) и формирует `audit_log.decision_made`. См. `docs/contracts/policies.md`, `docs/guides/extending_detectors.md`, `docs/architecture/flows.md`.
- **Оркестратор (Svarok Core).** Агрегирует `jobs` (`kpi_jobs_realtime`, `kpi_realtime`), предоставляет Ops UI/API (`/ops`, `/ops/queue`, `/ops/job/{id}/requeue`, `/ops/jobs/requeue-failed`, `/ops/doc/{doc_id}/download`), вывозит `/replay/{trace_id}`. Связанные документы — `docs/ops/console.md`, `docs/ops/metrics.md`, `docs/ops/slo.md`, `docs/contracts/events.md`.

## Контракты и сущности
- **API:** `docs/contracts/openapi.md` (выжимка из `docs/API/openapi-v1.yaml`), `docs/runbooks/demo_script.md` и `docs/runbooks/backpressure_triage.md` содержат примеры `curl`/Requeue.
- **DB:** `docs/contracts/db.md` описывает таблицы `documents`, `document_blobs`, `jobs`, `audit_log`, `policy_versions`, `events_outbox`, `canary_runs`, индексы и constraints.
- **События:** `docs/contracts/events.md` разбирает `audit_log.*` (ingest_received, job_leased, decision_made, job_requeued, doc_downloaded и др.).
- **Политики:** `docs/contracts/policies.md` фиксирует `reason_code` и пресеты из `configs/policies/pol-preset-*.json`.

## Безопасность и процессы
- `docs/security/threat-model.md`, `docs/security/policy.md`, `docs/security/data-handling.md` описывают активы, угрозы, RBAC/ADMIN_TOKEN, quarantine/DLQ и triage для poison.
- `docs/runbooks/demo_script.md` и `docs/runbooks/backpressure_triage.md` показывают шаги Async ingest, queue dashboard, requeue и Ops-interop.
- `docs/ops/*` рассказывают про UI/API, метрики и SLO.

## Testing и Guides
- `docs/testing/*` содержит стратегию тестирования, ключевые сценарии и инструкции запуска (`pytest`, `coverage`, `make smoke`, `make demo-jobs`).
- `docs/guides/*` включают локальную разработку (`make star`, `make stop`, `make db-sanity`, `scripts/demo_jobs_seed.py`), деплой (docker compose) и расширение детекторов для `Leshiy`.

## Known gaps
- Roadmap оставляет egress-политики, OAuth/RBAC и сложный tool-bus/мультимодельный роутинг на следующее поколение (см. `docs/security/policy.md`).
- Диаграммы живут в `docs/architecture/diagrams/*.md` и поддерживаются вручную.
