# Changelog

Все заметные изменения в проекте фиксируются в этом файле и следуют формату «Keep a Changelog».

## [Unreleased]
### Added
- Gateway теперь считает pending+leased по tenant и глобально, применяет `MAX_PENDING_PER_TENANT/ MAX_PENDING_GLOBAL`, возвращает `429 Retry-After` с `{"status":"throttled"}` и записывает `ingest_throttled` в `audit_log` при превышении лимитов; новые helper-и из `services/lib/queue_metrics.py` наполняют `/status` и UI данными `queue_depth_*`, `oldest_pending_age_seconds` и очередными заголовками.
- Svarok Core получил Ops API (`/ops/queue`, `/ops/job/{id}/requeue`, `/ops/jobs/requeue-failed`, `/ops/doc/{doc_id}/download`) с `X-Admin-Token`, расширенными requeue-аудитами и новым справочным runbook-ом `docs/runbooks/backpressure_triage.md`, что позволяет triage/разгружать очередь без прямого доступа к БД.
- Worker heartbeat (`HEARTBEAT_SECONDS`, `LEASE_SECONDS`) продлевает lease, логирует `lease_touched`/`lease_expired`, помечает `failed_poison` и пишет соответствующие audit-события, поэтому долгие HTTP-вызовы больше не "теряются" другим воркером.
- Добавлена миграция `20251111_0007_jobs_tenant_trace`: материализованный `jobs.tenant_id`, явный `jobs.trace_id`, новый индекс `idx_jobs_tenant_status_runат`, уникальный `uq_jobs_trace_type` и проверенный unit-тестом сценарий upgrade/downgrade.
- Минимальный Ops UI (`GET/POST /ops`) в Svarok с защитой `X-Admin-Token`: таблица топ-тенантов и формы Dry-run → Apply для батчевого requeue с отображением результата.
- Gateway UI получил страницу `/ops`, которая использует `ADMIN_TOKEN` и проксирует Ops API: отображает счётчики/топ арендаторов, выполняет Dry-run/Apply батчевого requeue и даёт кнопку скачивания quarantine-документов.

### Changed
- README, runbook `docs/runbooks/demo_script.md` и новый triage-guide описывают поведение backpressure/queue dashboard, Ops-команды и новые переменные окружения (`MAX_PENDING_*`, `ADMIN_TOKEN`, `HEARTBEAT_SECONDS`, `LEASE_SECONDS`), включая команды `curl`/make для демонстрации triage.
- Все сервисы (Gateway, Worker, Svarok) читают `tenant_id`/`trace_id` из одноимённых колонок: единый helper `make_ingest_response` выставляет `X-Queue-*` заголовки, audit события `job_requeued`/`jobs_requeue*` теперь логируются по `trace_id`, а Svarok `/replay` и Ops API резолвят документы через `jobs.trace_id`.

## [0.2.0] - 2025-11-12
### Added
- Асинхронный ingest через очередь `jobs`: gateway больше не вызывает `leshiy` напрямую, а ставит задачи `leshiy_vet` в очередь с `leased_until/worker_id/fail_reason`; всё записывается в аудит, дубликаты переиспользуют существующую задачу и возвращают 202 Accepted. Новый сервис `worker` арендует задачи (`SELECT ... FOR UPDATE SKIP LOCKED`), обрабатывает HTTP-вызовы к `leshiy`, повторяет с экспоненциальным бэкoffом и сообщениями об ошибке, а docker-compose и `Makefile` (`demo-jobs`) включают его в стек и готовый сценарий `scripts/demo_jobs_seed.py`.
- Каналы наблюдения: новая view `kpi_jobs_realtime` и эндпоинты Svarok (`/jobs/stats`, `/jobs/recent`, `/jobs/{job_id}/requeue`) плюс UI `/jobs` в gateway отображают очереди, failed/pending таблицы, KPI и позволяют вручную requeue задачи с флэш-уведомлениями; runbook `docs/runbooks/demo_script.md` и README описывают демонстрацию очереди/перезапросов.
- `scripts/dump.sh` вырос в v3: структурирует файлы по слоям, поддерживает режимы `--full`, `--focus` и `--include-docs`, добавляет контекст проекта и подсказки, что ускоряет получение архитектурного среза для ревью.

### Changed
- Применены новые Alembic-миграции: `20251111_0005_async_jobs_leasing` расширяет `jobs` (doc_id, leased_until, fail_reason, уникальный индекс по doc+job_type) и `20251111_0006_jobs_kpi_views` добавляет `kpi_jobs_realtime`.
- `Makefile` по умолчанию использует `python3.11`, а цель `demo-jobs` поднимает стек, накатывает миграции, seed-ит неудачную задачу и объясняет шаги requeue; README и runbook описывают queue dashboard/requeue.

## [0.1.0] - 2025-11-11
### Added
- Стартовый PG-first монорепозиторий на Python 3.11 с FastAPI, SQLAlchemy 2.x, Alembic и PostgreSQL 16, включая базовые настройки логирования и .env шаблон.
- Весь ingestion-поток G1: сервисы `gateway`, `leshiy`, `svarok` и каркасы для остальных FastAPI-сервисов (`zastava`, `privratnik`, `dozor`, `sokol`, `klyuchnik`, `mara`, `malinovka`) с готовыми health/metrics эндпойнтами.
- Инфраструктура разработки: `Makefile`, docker-compose в `infra/compose`, скрипты `scripts/demo_*.py`, сиды `demo/`, а также вспомогательные утилиты (`check_docx_low_contrast`, `dump`, `migrate`).
- Полноценная документация: README, ADR-ы, API скелет, runbooks (demo/backout), threat-model и реестр canary-тегов.
- Конвейер качества: pytest с требованием покрытия ≥85%, конфиги mypy/ruff/black, настройки CI (`.github/workflows/ci.yml`) и примеры e2e-тестов для ingest-потока.
- Конфигурации политик и наблюдения (`configs/`, `docs/canary_tags_registry.json`) плюс база правил детектов (`CLEAN`, `ZW_SEQ`, `DOCX_VANISH_SYSTEM`, `DOCX_LOW_CONTRAST`).
