# События аудита и контракты

## Цель
Упорядочить `audit_log`-события: какие flux/actors пишут, какие dataset-ключи содержит `data`, куда смотреть для triage.

## Как
Перечислим основные `action`, `actor`, `obj_type`, `obj_id`, обязательные поля `data` (JSON), а также связь с HTTP-эндпоинтами.

## Результат
Руководство Triag-оператора знает, где искать `doc_downloaded`, `job_requeued`, `ingest_throttled`, `decision_made` и др.

| Событие | Источник | `obj_type`/`obj_id` | `data` | Примечания |
| --- | --- | --- | --- | --- |
| `ingest_received` | `services/gateway.ingest` | document/trace_id | `doc_id`, `mime`, `sha256`, `size` | Добавляется при `POST /ingest`. |
| `duplicate_reingest` | Gateway | document/trace_id | `doc_id`, `sha256`, `size` | дубликаты не создают новый `doc_id`. |
| `job_enqueued` | Gateway | document/trace_id | `doc_id`, `job_type` | когда `jobs` создаётся/обновляется. |
| `ingest_throttled` | Gateway | tenant/tenant_id | `scope`, `tenant_limit`, `tenant_pending`, `pending_global`, `leased_global`, `global_limit` | `scope`=`tenant`/`global`. |
| `job_leased` | Worker | document/trace_id | `doc_id`, `job_id`, `job_type` | `Worker` написывает при аренде; используется для `QueueHeaderMetrics`. |
| `decision_made` | Leshiy | document/trace_id | `reason_code`, `counts`, `examples` | `counts` включает zero_width/docx_hidden/docx_low_contrast. |
| `job_failed_poison` | Worker | document/trace_id | `doc_id`, `job_id`, `job_type` | `PoisonJobError`/детекторные reason_code (DOCX_PARSE_BLOCKED, ZIP_BOMB). |
| `job_requeued` | Svarok (admin/UI) | document/trace_id | `doc_id`, `job_id`, `job_type` | `ops`/`/jobs/{id}/requeue`. |
| `jobs_requeue` | Svarok | job/batch | `tenant`, `include_poison`, `limit`, `requeued`, `job_ids`, `trace_ids`, `since` | При `dry_run=false` (иначе `jobs_requeue_dry_run`). |
| `jobs_requeue_dry_run` | Svarok | job/batch | `tenant`, `include_poison`, `limit`, `matched`, `would_requeue`, `since` | `dry_run=true`. |
| `doc_downloaded` | Svarok | document/doc_id | `status` | только для `status` in (`quarantine`, `failed`). |

> **Note:** `obj_id` всегда `trace_id`, даже если данные лежат в `documents.id`/`jobs.doc_id`, чтобы replay возвращал единую цепочку.

### Known gaps
- `audit_log` не содержит поля `model`/`service`: `actor` указывает `gateway`, `leshiy`, `worker:<id>` или `ops`.
- `events_outbox`/`canary_runs` пока не используются в публичных flows; см. `docs/contracts/db.md`.
