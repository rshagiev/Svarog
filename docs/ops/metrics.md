# Ops Metrics & Queue Signals

## Цель
Объяснить, какие метрики и заголовки описывают состояние очереди (queue depth, oldest age, ETA) и как они связаны с `kpi_realtime`/`kpi_jobs_realtime`.

## Как
Документ перечисляет таблицы/views (`jobs`, `audit_log`, `kpi_realtime`, `kpi_jobs_realtime`), объясняет Snapshot `get_queue_overview`, `QueueHeaderMetrics` и заголовки `X-Queue-Depth`, `X-Queue-ETA`.

## Результат
Операторы понимают, какие JSON-поля смотреть в `/status`, `/ops/queue`, `/ops/metrics`, а также как `backend` сигнализирует `queue_depth` через HTTP заголовки для массового мониторинга.

### Views & Snapshot
- `kpi_realtime` (создана миграцией 0002) публикует `ingest_1h`, `quarantine_1h`, `p95_ms`, `decided_1h`, `errors_1h` и `queue_depth_*` из `audit_log`/`documents`. Используется Gateway `/status` и UI (`GET /status`).
- `kpi_jobs_realtime` (миграция 0006) считает `queued`, `leased`, `failed`, `pending_oldest_age_sec`. Используется `/jobs/stats` и `/jobs` UI.
- `get_queue_overview(SessionLocal, jobs)` агрегирует `counts`, `queue_depth_total`, `oldest_pending_age_seconds`, `top_tenants`. `/ops/queue` отображает этот объект.

### Заголовки `X-Queue-*`
- Gateway `/ingest` добавляет `QueueHeaderMetrics` (`QueueHeaderMetrics.as_headers()`), возвращающие:
  - `X-Queue-Depth`: pending задач по tenant.
  - `X-Queue-ETA`: оценка времени обработки (tenant_pending / processing_rate). `processing_rate` считается по `audit_log.action == 'decision_made'` за последние 5 минут.
- Если `processing_rate` неизвестен, `X-Queue-ETA` = `-1`, иначе округляется вверх.
- Эти заголовки помогают downstream (LLM, UI) принимать решения (например, `retry-after`).

### Метрики backpressure
- `MAX_PENDING_PER_TENANT`, `MAX_PENDING_GLOBAL` — переменные окружения, которые Gateway проверяет через `get_backpressure_snapshot`. При превышении `snapshot.tenant_total > limit` или `pending_global > limit` генерируется `IngestThrottledError`, `Retry-After` и `audit_log.ingest_throttled`.
- Ops UI/CSV смотрят `queue_depth_total`, `queue_depth_by_tenant`, `top_tenants`, `oldest_pending_age_seconds`. Эти поля позволяют оценить, когда запускать `/ops/jobs/requeue-failed`.

### Metrics for Ops
- `Worker` пишет `lease_touched`/`lease_expired` в лог (structlog) и `audit_log.job_leased`/`job_failed_poison`.
- `Svarok` API `/ops/queue` и `/jobs/stats` позволяют мониторить SLA.
- `QueueOverview.top_tenants` и `QueueHeaderMetrics` используются UI `queue dashboard` (`GET /`), `docs/runbooks/demo_script.md`.

### Known gaps
- Нет интегрированного Prometheus для `queue_depth_*`; метрики Derived из SQL views.
