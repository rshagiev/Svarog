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
| `ingest_throttled` | Gateway | tenant/tenant_id | `scope`, `tenant_backlog`, `tenant_pending`, `tenant_leased`, `tenant_limit`, `pending_global`, `leased_global`, `global_limit` | `scope`=`tenant`/`global`. |
| `job_leased` | Worker | document/trace_id | `doc_id`, `job_id`, `job_type` | `Worker` написывает при аренде; используется для `QueueHeaderMetrics`. |
| `decision_made` | Leshiy | document/doc_id | `reason_code`, `counts`, `examples`, `policy_id`, `policy_version` | `counts` включает zero_width/docx_hidden/docx_low_contrast; `policy_*` фиксирует активную политику. |
| `job_failed_poison` | Worker | document/trace_id | `doc_id`, `job_id`, `job_type` | `PoisonJobError`/детекторные reason_code (DOCX_PARSE_BLOCKED, ZIP_BOMB). |
| `job_requeued` | Svarok (admin/UI) | document/trace_id | `doc_id`, `job_id`, `job_type` | `ops`/`/jobs/{id}/requeue`. |
| `jobs_requeue` | Svarok | job/batch | `tenant`, `include_poison`, `limit`, `requeued`, `job_ids`, `trace_ids`, `since` | При `dry_run=false` (иначе `jobs_requeue_dry_run`). |
| `jobs_requeue_dry_run` | Svarok | job/batch | `tenant`, `include_poison`, `limit`, `matched`, `would_requeue`, `since` | `dry_run=true`. |
| `doc_downloaded` | Svarok | document/doc_id | `status` | только для `status` in (`quarantine`, `failed`). |
| `data_domain_access_granted` | Gateway | chat_file/trace_id | `actor_id`, `file_ids`, `domains[]` | Записывается при успешной проверке доменного доступа перед `/chat/send`. |
| `data_domain_access_denied` | Gateway | chat_file/trace_id | `actor_id`, `file_ids`, `domains[]` | Если у актора нет `allow` на домен вложения, пайплайн не стартует, в ответе выдаётся `data_access_denied`. |

> **Note:** `obj_id` всегда `trace_id`, даже если данные лежат в `documents.id`/`jobs.doc_id`, чтобы replay возвращал единую цепочку.

### Actor metadata

Каждое событие из таблицы выше дополняет `data` полями инициатора:

```json
{
  "actor_id": "string",
  "actor_type": "human | app | integration | ops"
}
```

- `actor_type = "human"` — пользовательские запросы (UI/CLI), по умолчанию и для `/jobs/{id}/requeue`.
- `actor_type = "app"` — машинные клиенты, передающие `actor_id` в `/ingest`.
- `actor_type = "integration"` — внешние системы.
- `actor_type = "ops"` — ручные команды через `/ops/*`; `actor_id` читается из заголовка `X-Ops-Actor` (fallback `ops-admin`).
- Очередь (`jobs.payload.actor`) хранит расширенный объект `{actor_id, actor_type, source, tenant_id}` и прокидывается в `Worker`/`Leshiy`.

### Known gaps
- `audit_log` не содержит поля `model`/`service`: `actor` указывает `gateway`, `leshiy`, `worker:<id>` или `ops`.
- `events_outbox`/`canary_runs` пока не используются в публичных flows; см. `docs/contracts/db.md`.

### Machine reference
```json
{
  "events": [
    {
      "action": "ingest_received",
      "required_fields": [
        "doc_id",
        "mime",
        "sha256",
        "size",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "document",
      "obj_id_source": "trace_id"
    },
    {
      "action": "duplicate_reingest",
      "required_fields": [
        "doc_id",
        "sha256",
        "size",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "document",
      "obj_id_source": "trace_id"
    },
    {
      "action": "job_enqueued",
      "required_fields": [
        "doc_id",
        "job_type",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "document",
      "obj_id_source": "trace_id"
    },
    {
      "action": "ingest_throttled",
      "required_fields": [
        "scope",
        "tenant_backlog",
        "tenant_pending",
        "tenant_leased",
        "tenant_limit",
        "pending_global",
        "leased_global",
        "global_limit",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "tenant",
      "obj_id_source": "tenant_id"
    },
    {
      "action": "job_leased",
      "required_fields": [
        "doc_id",
        "job_id",
        "job_type",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "document",
      "obj_id_source": "trace_id"
    },
    {
      "action": "decision_made",
      "required_fields": [
        "reason_code",
        "counts",
        "policy_id",
        "policy_version",
        "examples",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "document",
      "obj_id_source": "doc_id"
    },
    {
      "action": "job_failed_poison",
      "required_fields": [
        "doc_id",
        "job_id",
        "job_type",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "document",
      "obj_id_source": "trace_id"
    },
    {
      "action": "job_requeued",
      "required_fields": [
        "doc_id",
        "job_id",
        "job_type",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "document",
      "obj_id_source": "trace_id"
    },
    {
      "action": "jobs_requeue",
      "required_fields": [
        "tenant",
        "include_poison",
        "limit",
        "requeued",
        "job_ids",
        "trace_ids",
        "since",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "job",
      "obj_id_source": "batch"
    },
    {
      "action": "jobs_requeue_dry_run",
      "required_fields": [
        "tenant",
        "include_poison",
        "limit",
        "matched",
        "would_requeue",
        "since",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "job",
      "obj_id_source": "batch"
    },
    {
      "action": "doc_downloaded",
      "required_fields": [
        "status",
        "actor_id",
        "actor_type"
      ],
      "obj_type": "document",
      "obj_id_source": "doc_id"
    },
    {
      "action": "data_domain_access_granted",
      "required_fields": [
        "actor_id",
        "file_ids",
        "domains"
      ],
      "obj_type": "chat_file",
      "obj_id_source": "trace_id"
    },
    {
      "action": "data_domain_access_denied",
      "required_fields": [
        "actor_id",
        "file_ids",
        "domains"
      ],
      "obj_type": "chat_file",
      "obj_id_source": "trace_id"
    }
  ]
}
```
