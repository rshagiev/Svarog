# Глоссарий

## Цель
Собрать единое пространство терминов `Контур ИИ`: reason_code, trace_id, queue_depth, quarantine, highlight, policy preset, heartbeat, admin token.

## Как
Определяем каждый термин в контексте кода/доков, добавляем ссылки на `docs/contracts/*`, `services/leshiy`, `services/worker`, `services/svarok` и runbooks.

## Результат
Инженеры/техписы быстро понимают, что означает `ZW_SEQ`, как считать `queue_depth`, к какому `audit_log` событию смотреть и что означает `X-Admin-Token`.

### Термины
- **trace_id:** UUID синхронно связывает `documents`, `jobs` и `audit_log`. Используется в `/replay/{trace_id}` и Ops API (`job_requeued`, `doc_downloaded`).
- **reason_code:** `Leshiy` назначает один из: `CLEAN`, `ZW_SEQ`, `DOCX_VANISH_SYSTEM`, `DOCX_LOW_CONTRAST`, `DOCX_PARSE_BLOCKED`. В документах присутствует `status`, `risk_score`, `explanation` и `highlights` (≤5 элементов).
- **highlights:** Первые 5 фрагментов/событий, где детектор нашёл zero-width, hidden docx или low-contrast. Их приводят в `documents.highlights` и UI `/replay`.
- **queue_depth_total/tenant:** Сумма `pending+leased` из таблицы `jobs`; показывается в `/status`, `/ops/queue`, `kpi_realtime` и заголовках `X-Queue-Depth`. Выполняется `get_backpressure_snapshot`.
- **backpressure:** Механизм `MAX_PENDING_PER_TENANT`, `MAX_PENDING_GLOBAL`, `retry-after` и `ingest_throttled` (audit). Триггерит triage через `/ops/jobs/requeue-failed` или `make demo-jobs`.
- **heartbeat:** `Worker` обновляет `jobs.leased_until` каждые `HEARTBEAT_SECONDS`; потеря lease ведёт к `LeaseLostError`, `job_timeout_requeue` в логах и `failed_poison`.
- **ADMIN_TOKEN / X-Admin-Token:** единственный RBAC-механизм для `/ops/*` и `/ops` UI. Нельзя обойти — middleware `_require_admin` сравнивает с env.
- **quarantine / DLQ:** Документ-подозрение (`status=quarantine`) хранится в `documents`, `document_blobs`. `/ops/doc/{doc_id}/download` скачивает с `Content-Disposition`, логирует `audit_log.doc_downloaded`.
- **policy preset:** `configs/policies/pol-preset-*.json` (`docx_default`, `chat_input_default`, `chat_output_default`, `file_vet_default`) задают детекторные пороги/блок-листы; хэшируются (`policy_presets_hash`) и синхронятся с `policies` + `policy_versions`.

### Known gaps
- Нет отдельного `tool bus`/multi model router; roadmap описан в `docs/security/policy.md`.
