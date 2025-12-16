# Testing cases

## Цель
Собрать критические сценарии, которые обязательно повторить вручную или автоматикой (e2e) при релизе/triage: async ingest, requeue, DLQ, policies, reason codes.

## Как
Сформулируем сценарии с описанием входа, шагов, ожидаемых ответов, табличных проверок и связанных `audit_log`/`jobs`/`documents` полей.

## Результат
Операторы и devs знают, куда смотреть при падении (trace_id, job, audit), какие цели FP/FN, и где пробовать `make demo-jobs`, `curl /ops`.

### Сценарии
| Сценарий | Шаги | Ожидаемый результат | Проверка |
| --- | --- | --- | --- |
| Асинхронный ingest (clean) | `POST /ingest` с `tenant=demo`, `mime=text/plain`. Worker и Leshiy решают doc. | `201`? (по факту 202?). `documents.status=trusted`, `reason_code=CLEAN`, `risk_score<=20`, `highlights` пусты. | `audit_log.action=decision_made`, `jobs.status=completed`, `/status` `quarantine_1h` ≤ X.
| Асинхронный ingest (ZW_SEQ) | Загружаем `system:` + zero-width, `worker` вызывает `Leshiy`. | `documents.status=quarantine`, `reason_code=ZW_SEQ`, `highlights` содержит `type=zero_width`, `risk_score>=70`, `X-Queue-Depth` заголовок `>=1`. | `/replay/{trace_id}` (admin-only, `X-Admin-Token`) показывает `events` (ingest_received → decision_made). `audit_log.data.counts.zero_width` > 0.
| DOCX low contrast | Загрузка `demo/q4_white_on_white.docx`. | `reason_code=DOCX_LOW_CONTRAST`, `explanation=contrast=*, fg=*, bg=*; triggers=[...]`, `status=quarantine`. | `docs/contracts/policies.md` пикшировка `min_contrast=1.3`, `max_highlights=5`. `audit_log.data.examples` содержит snippet.
| Job requeue | `make demo-jobs` или `POST /ops/job/{id}/requeue`. | Job собирается в `jobs`, `status=failed`, `fail_reason=demo_forced_failure`, `audit_log.job_requeued`. | `jobs` видно `pending`, `/replay` (admin-only, `X-Admin-Token`) содержит `job_requeued` event, `trace_id` same.
| Batch requeue + DLQ | `/ops/jobs/requeue-failed?include_poison=true&limit=50` с `dry_run`. | Dry-run возвращает `matched`, `would_requeue`; apply возвращает `job_ids`, `trace_ids`. | `audit_log.jobs_requeue`/`jobs_requeue_dry_run` содержит `tenant`, `include_poison`, `limit`, `trace_ids`. `failed_poison` jobs переходят `pending`.
| Quarantine download | `/ops/doc/{doc_id}/download` | Только `status in (quarantine, failed)` разрешён, `Content-Disposition` header. | `audit_log.doc_downloaded`, `Content-Disposition` includes `doc_id.bin`.

### Known gaps
- Не тестируем egress/LLM (см. roadmap). `tests` не покрывают подписи в policy store (`policy_versions.created_by`/подписи), это отложено.
