# Архитектурные потоки

## Цель
Обозначить ключевые операции (ingest, leasing, replay, requeue, backpressure) и дать ссылку на диаграммы.

## Как
Через описания шагов каждого потока и ссылочные диаграммы в `docs/architecture/diagrams`.

## Результат
Команда быстро понимает, какие таблицы/эндпойнты участвуют в критических сценариях и где подглядывать в код.

### Асинхронный ingest
- `POST /ingest` принимает контент, вычисляет SHA256, пишет `documents`, `document_blobs`, `audit_log.ingest_received`, и ставит job `leshiy_vet` в `jobs`.
- `jobs` проходят состояния: `pending` → worker `leased` (skip-locked) → `completed/failed` (`failed_poison` при опасных reason_code).
- `Gateway` применяет backpressure (`MAX_PENDING_PER_TENANT/GLOBAL`) и `QueueHeaderMetrics` (X-Queue-Depth/ETA). Подробности см. [диаграмма потока](diagrams/async_ingest.md).

### Leasing и heartbeat
- `Worker` снимает job (`for update skip locked`), фиксирует `leased_until`, затем запускает `leshiy` через `POST /vet/{doc_id}` + heartbeat (HEARTBEAT_SECONDS). При потере lease пишется `lease_expired`, задача пересоздаётся.
- `LeaseLostError`/`PoisonJobError` кодируются в `jobs.fail_reason`; `audit_log` фиксирует `job_leased`, `job_failed_poison`.
- См. [диаграмму Leasing](diagrams/worker_leasing.md).

### Replay trace
- `GET /replay/{trace_id}` (admin-only, `X-Admin-Token`) собирает документ (status/risk_code/explanation/highlights) и `audit_log` события (`ingest_received`, `decision_made`, `job_requeued`, прочее).
- Документ, `trace_id` и `events` показываются вместе, что позволяет воссоздать путь от загрузки до решения.
- См. [диаграмму Replay](diagrams/replay_flow.md).

### Ops requeue & quarantine
- `/ops/job/{job_id}/requeue` (admin-only) переходит в `pending`, сбрасывает `attempts`, `fail_reason`, и логирует `job_requeued`.
- `/ops/jobs/requeue-failed` работает dry-run и apply, поддерживая `include_poison`, `since`, `limit`, и отправляет аудиты `jobs_requeue`/`jobs_requeue_dry_run`.
- `/ops/doc/{doc_id}/download` защищён, выставляет `Content-Disposition`, логирует `doc_downloaded`, требует `status in quarantine|failed`.
- См. [диаграмму Requeue](diagrams/ops_requeue.md).

### Backpressure & Ops-интерфейс
- Metrics `queue_depth_total`, `oldest_pending_age_seconds`, `top_tenants`, `queue_depth_by_tenant` строятся через `services.lib.queue_metrics` и `kpi` views.
- `/ops/queue` показывает snapshot, `/status` даёт `queue_depth_*`, `/ops` UI позволяет triage.
- `X-Queue-Depth`/`X-Queue-ETA` в Gateway заголовках помогают downstream балансировать задержки.
- См. [диаграмму Backpressure](diagrams/backpressure.md).
