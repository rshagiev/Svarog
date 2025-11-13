# Threat model (Контур ИИ)

## Цель
Сформулировать активы/угрозы и контроли для проекта, где грязная зона (Gateway + upload) отделена от чистой зоны (Leshiy + Svarok).

## Как
Через три категории: активы (policies/policy_versions, documents, audit), угрозы (неавторизованный доступ, подмена политик, утечка) и контролы (PG-ролями, `X-Admin-Token`, audit, RBAC).

## Результат
Службы знают, почему мы подписываем политики, зачем нужен `ADMIN_TOKEN`, что лежит в quarantine/DLQ и как работает heartbeat/lease.

### Активы
- `policies` + `policy_versions` + `configs/policies/pol-preset-*.json`: активная версия политики определяет поведение детекторов.
- `documents`/`document_blobs`: исходный контент и атрибуты (status, reason_code, highlights).
- `jobs` и `audit_log`: очередь асинхронной обработки и цепочка событий.

### Угрозы
1. Неавторизованный доступ к `/ops` или `document_blobs` → `admin_token`. Если серьёзная утечка, `doc_downloaded` фиксируется в audit.
2. Подмена/откат политик → мы версионируем их (`policies` + `policy_versions`) и логируем `policy_version_activated`, проверка подписей в планах.
3. Утечка документов через логи канареек (`audit_log`): мы логируем только метаданные (`doc_id`, `trace_id`, `reason_code`, `counts`).
4. Зацикливание очереди → `MAX_PENDING_*`, `backpressure` + `queue_depth` metrics, `kpi` views, Ops triage.

### Контроли
| Зона | Контроли |
| --- | --- |
| Gateway (грязная) | `POST /ingest` ограничен `MAX_UPLOAD_MB`, проверяется MIME, `X-Queue-*` заголовки пишутся обратно, `ingest_throttled` фиксируется. |
| Leshiy (чистая) | `DOCX` парсер защищён guard’ами (max entries/size), reason_code `ZW_SEQ`, `DOCX_LOW_CONTRAST` и `DOCX_VANISH_SYSTEM` удерживают небезопасный контент в quarantine; `action` (`quarantine`, `review`) берётся из `configs/policies`. |
| Worker | Heartbeat (`HEARTBEAT_SECONDS`) продлевает lease, `PoisonJobError` переводит job в `failed_poison`, `job_failed_poison` записывает детали, `retry_backoff` ограничен `MAX_BACKOFF_SECONDS`. |
| Svarok | `/ops` требует `X-Admin-Token`, batch requeue-аудиты (`jobs_requeue`, `jobs_requeue_dry_run`), `GET /replay/{trace_id}` раскрывает только highlights и `examples`. |

### Known gaps
- Egress-политики перенесены в Roadmap, но в MVP мы не читаем/Leshiy не вызывает внешние LLM напрямую.
- RBAC минимален: только `ADMIN_TOKEN` защищает `/ops`; нет OAuth/SSO.
- Policy signature проверка реализуется через подпись и `policy_versions`, но полноценная проверка подписей/`created_by` ещё не внедрена.
