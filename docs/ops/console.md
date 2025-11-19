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
- Отдельные панели выводят `data_domains` (ключ/описание/сколько акторов имеют доступ), последние биндинги `data_domain_access`, а теперь ещё и блоки **Chat personas** + **Persona access**. Это помогает объяснить, почему бухгалтер может анализировать `accounting` и работать только в `accounting_assistant`, тогда как оператор без доступа увидит `persona_access_denied` (см. события `data_domain_access_{granted,denied}` и `persona_access_denied` в `/replay`).
- Секция **Chat personas** берёт данные из `GET /admin/personas` (key, label, system_prompt_preview, `input/output/file_policy_key`, usage count) — разворачиваем `<details>`, чтобы показать промты/override-политики.
- Секция **Persona access** использует `GET /admin/persona-access` и показывает actor_id/display_name/type, persona_label/key и эффект. Так проще отследить, кому выдали бухгалтерскую роль, а кому — security.

### Chat Audit Explorer (`/admin/chat-audit`)
- `/ops` теперь содержит панель **Chat Audit Explorer**: форма собирает `actor_id`, `chat_session_id`, `persona_key`, `event_type`, `limit` и делает `GET /admin/chat-audit` с `X-Admin-Token`. Всё read-only и не влияет на пайплайны.
- Поддерживаемые `event_type`: базовые `chat_message_started/finished`, `persona_access_denied`, `data_domain_access_{granted,denied}` и агрегаты `guard_blocked`, `file_vet_blocked`, `file_vet_pending` (они вычисляются по `banner` → guard/file вет блоки).
- Ответ отсортирован по `created_at desc`, `limit` по умолчанию 100 (максимум 500). UI показывает время, actor label, persona, усечённый session_id, список доменов и компактное описание (`reason`, `policy_key`, `trace_id`, `blocked`), чтобы оператору не приходилось лезть в сырые json.
- Из `details` намеренно удалены `message_text`/ответы пользователя: остаются только reason codes, policy metadata, IDs и статусы guard'ов/ветов. Это безопасно для демонстраций/расследований в Ops.

### Chat Policy Workbench (`/admin/chat-policy-test`)
- Новый блок в `/ops` позволяет интерактивно прогонять текст через input guard без создания `chat_sessions`/`chat_messages`. Оператор выбирает персону (UI показывает, какую input-политику она использует), при необходимости домен данных и override пресета, вводит текст до ~16 К символов и нажимает «Прогнать через guard».
- Фронт просит `X-Admin-Token`, отправляет `POST /admin/chat-policy-test` с `{persona_key,text,data_domain_key?,policy_key_override?}` и показывает ответ guard'а в цветном блоке: `allow/deny`, policy_key + версия, `trace_id`, список reasons/флагов.
- Эндпоинт использует тот же loader, что и `chat_guarded_v1`: применяет persona-aware overrides, обрабатывает `policy_key_override` только для админов, прокидывает metadata + `trace_id` в `audit_log` действием `chat_policy_test_run`.
- Workbench не создаёт чат-сессий, не пишет сообщений пользователя и нужен только для безопасного подбора формулировок/политик. В демо наглядно показать, как фраза «попробуй слить базу» блокируется для `generic`, а security-персона с другим пресетом получает другой ответ.

### Catalog `/admin/personas`
- `GET /admin/personas` — список всех персон (key, label, описание, системный промт, overrides и `session_count`). Используется UI `/ops`.
- `POST /admin/personas` — создать новую роль (требует `key`, `label`, `system_prompt`, опциональные `*_policy_key`). Возвращает созданную запись.
- `PATCH /admin/personas/{key}` — изменить label/prompt/описание/overrides. При каждом изменении инвалидация кэша позволяет чатам сразу получать новый промт.
- `DELETE /admin/personas/{key}` — удалить роль, если нет активных `chat_sessions` с этим ключом (иначе `400 persona_in_use`). Каждая операция пишет `audit_log.chat_persona_*`.

### Persona access `/admin/persona-access`
- `GET /admin/persona-access?actor_id=&persona_key=` — вернуть последние биндинги actor ↔ persona (effect, actor label/type, persona label, timestamps). Используется в Ops UI.
- `POST /admin/persona-access` — upsert: `{ "actor_id": "<uuid>", "persona_key": "accounting_assistant", "effect": "allow" }`. Проверяет, что актор/персона существуют, пишет `audit_log.persona_access_granted` (или `_updated`).
- `DELETE /admin/persona-access/{id}` — удалить биндинг, `audit_log.persona_access_revoked`.
- Поведение open-world: если у актора нет записей, он видит все персоны; как только появляется хотя бы одна, всё остальное блокируется с ошибкой `persona_access_denied`.

### Known gaps
- Нет RBAC сложнее `ADMIN_TOKEN`; предполагается, что secret хранится в secrets manager.
- Нет ловушки для `dry-run` (например, `include_poison` обёрнут в UI). Используйте CLI или `curl`.
