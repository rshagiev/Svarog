# Ops Console & API

## Цель
Документировать `/ops` UI и защищённые `/ops/*` API, чтобы оператор понимал, как triage/вновь запустить задачи и загрузить quarantine.

## Как
Расписываем `GET /ops/queue`, `POST /ops/jobs/requeue-failed`, `POST /ops/job/{job_id}/requeue`, `/ops/doc/{doc_id}/download`, команды dry-run/apply и заголовок `X-Admin-Token`.

## Результат
Оператор знает, где взять queue snapshot, как включить `include_poison`, какие проверки выполняет dry-run и какие поля записываются в `audit_log`.

### Queue snapshot (`/ops/queue`)
- Требует `X-Admin-Token` (`_require_admin`).
- Ответ содержит `counts` (pending, leased, failed, failed_poison, completed), `queue_depth_total`, `oldest_pending_age_seconds`, `top_tenants` + `tenant` (если задан `tenant=demo`).
- Использует `get_queue_overview` (jobs snapshot) и `get_backpressure_snapshot` (тенант Оops). Ссылается на `docs/ops/metrics.md`.

### Dry-run / apply requeue (`/ops/jobs/requeue-failed`)
- Админ выбирает `tenant`, `limit` (max 5000), `include_poison`, `since`, `dry_run`.
- Dry-run (`dry_run=true`) считает `matched`_jobs и логирует `jobs_requeue_dry_run` в `audit_log` (tenant, limit, would_requeue, since).
- Apply (`dry_run=false`) получает пачки (`BATCH_REQUEUE_CHUNK_SIZE=1000`), обновляет `jobs` → `pending`, `attempts=0`, `leased_until=NULL`, `fail_reason=NULL`, записывает `job_requeued` и `jobs_requeue`, возвращает `BatchRequeueResponse`.
- Команда `include_poison` дополняет выборку `failed_poison` (см. `docs/runbooks/backpressure_triage.md`).

### Requeue одиночных задач (`/ops/job/{job_id}/requeue`)
- Поддерживает `failed`, `leased`, `pending` статусы.
- `_prepare_job_payload` обеспечивает `tenant_id`/`trace_id`, `doc_id`, `job_type`, чтобы `audit_log.job_requeued` был полным.
- Возвращает `JobRequeueResponse` (`status: pending`, `trace_id`).

### Quarantine download (`/ops/doc/{doc_id}/download`)
- Обязателен `X-Admin-Token` и `status in {quarantine, failed}`.
- Отдаёт `document_blobs.content` с заголовком `Content-Disposition: attachment; filename="{doc_id}.bin"`.
- Добавляет `audit_log.doc_downloaded` (tenant, status).

### UI `/ops`
- Показывает queue summary, форму `tenant/limit/include_poison/since`, результат dry-run/apply.
- При `POST /ops` с dry-run/apply вызывает ту же логику, что `/ops/jobs/requeue-failed`, и обновляет контекст шаблона `ops.html`.
- `make demo-jobs` и `docs/runbooks/backpressure_triage.md` рекомендуют эту форму для triage.
- Отдельные панели выводят `data_domains` (ключ/описание/сколько акторов имеют доступ) и последние биндинги `data_domain_access`. Это помогает сразу объяснить, почему бухгалтер может анализировать `accounting`, а оператор без доступа — нет (см. события `data_domain_access_{granted,denied}` в `/replay`).
- Добавлена секция **Chat personas**: список `GET /admin/personas` (key, label, system_prompt_preview, `input/output/file_policy_key`, usage count). На демо можно раскрыть `<details>` и показать, что бухгалтерский ассистент и security-аналитик приходят с разными промтами/политиками.

### Catalog `/admin/personas`
- `GET /admin/personas` — список всех персон (key, label, описание, системный промт, overrides и `session_count`). Используется UI `/ops`.
- `POST /admin/personas` — создать новую роль (требует `key`, `label`, `system_prompt`, опциональные `*_policy_key`). Возвращает созданную запись.
- `PATCH /admin/personas/{key}` — изменить label/prompt/описание/overrides. При каждом изменении инвалидация кэша позволяет чатам сразу получать новый промт.
- `DELETE /admin/personas/{key}` — удалить роль, если нет активных `chat_sessions` с этим ключом (иначе `400 persona_in_use`). Каждая операция пишет `audit_log.chat_persona_*`.

### Known gaps
- Нет RBAC сложнее `ADMIN_TOKEN`; предполагается, что secret хранится в secrets manager.
- Нет ловушки для `dry-run` (например, `include_poison` обёрнут в UI). Используйте CLI или `curl`.
