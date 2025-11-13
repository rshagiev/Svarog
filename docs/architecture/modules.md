# Модули Сварок (Contour AI)

## Цель
Зафиксировать существующие модули и их зоны ответственности.

## Как
Перечисляем сервисы/конфигурации, сопоставляем источники данных (PG, policies, audit) и отмечаем ответственные точки наблюдаемости.

## Результат
Читатель быстро видит, кто за что отвечает, какие базы/объекты затрагиваются, и какой модуль развернуть при диагностике.

| Модуль | Основная ответственность | Ключевые зависимости / артефакты |
| --- | --- | --- |
| `gateway` | Приём файлов, dedup/ingest, постановка задач `leshiy_vet`, `GET /status`/`/jobs` UI, `X-Queue-*` заголовки. | `models.documents`, `documents_blobs`, `jobs`, `configs/policies` (для MIME-валидации). |
| `leshiy` | Эмуляция детекторов (zero-width, docx hidden/low-contrast), обновление `documents` (status, risk_score, reason_code, highlights), `audit_log.decision_made`. | `document_blobs`, `documents`, `configs/policies`, `DOCX` парсер. |
| `worker` | Leasing queue, heartbeat, retry/backoff, HTTP-вызовы к `Leshiy`, перевод задач в `failed/failed_poison`, логирование `lease_touched`/`job_leased`. | `jobs` table, `_Leshiy` HTTP, `audit_log` (job_leased/job_failed_poison). |
| `svarok` | Core queue view/ops/replay: `/replay/{trace_id}`, `/ops` UI/API, Batch requeue, `/policies`, KPI views (`kpi_realtime`, `kpi_jobs_realtime`). | `policies`, `policy_versions`, `audit_log`, `jobs`, `documents`, `document_blobs`. |
| Политики | `configs/policies/pol-preset-*.json` (`docx_default`, `chat_input_default`, `chat_output_default`, `file_vet_default`) определяют `docx_low_contrast`, блок-листы и `rules`. | Загружаются в Leshiy/guards через переменные окружения, активная версия хранится в `policies` + `policy_versions`. |
| SQL + Alembic | `alembic/versions/0001..0007` фиксируют таблицы/индексы, `kpi`/view, `jobs` constraints. | `alembic.ini`, `scripts/migrate.sh`. |

### Наблюдаемость и Ops
- `GET /status`, `queue_depth_*`, `oldest_pending_age_seconds`, `queue_depth_by_tenant[]` (через `services.lib.queue_metrics`).
- `/ops/queue`, `/ops/job/{id}/requeue`, `/ops/jobs/requeue-failed` и `/ops/doc/{doc_id}/download` защищены `X-Admin-Token` (см. `docs/ops/console.md`).
- `/ops` UI предлагает `dry_run` → `apply`, показывает `top_tenants` и результат (`BatchRequeueResponse`).
