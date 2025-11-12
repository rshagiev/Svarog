# SLO & Observability

## Цель
Определить целевые уровни обслуживания: latency для чистых текстовых запросов, KPI false positives/negatives, queue depth и oldest age, чтобы команды мониторинга знали, когда поднять тревогу.

## Как
Используем `kpi_realtime.p95_ms` для `clean`-запросов, `queue_depth`/`oldest_pending_age_seconds` из `jobs`, `p95` зависит от выбранной LLM и описывается в `docs/security/policy.md`.

## Результат
Операторы уверены, какие метрики смотреть (`quarantine_1h`, `p95_ms`, `queue_depth_total`, `pending_oldest_age_sec`), а также знают ориентиры для FP/FN и действия при их нарушении.

### SLOs
- **Latency (p95).** `kpi_realtime.p95_ms` измеряет время от `ingest_received` до `decision_made` (Gateway → Leshiy). Цель — < 1200 мс для `status=trusted` текстовых запросов; учитываем, что задержка зависит от модели (см. `docs/security/policy.md`).
- **Queue depth.** `queue_depth_total` + `oldest_pending_age_seconds` (из `jobs`) должны оставаться в пределах `MAX_PENDING_*`. Порог: `pending_oldest_age_seconds` < 300s и `queue_depth_total` < `MAX_PENDING_GLOBAL`.
- **False Positives/Negatives.** Ориентиры: `FP` < 5%, `FN` < 3% (из runbooks/demo_script scenarios). Эти числа — не жесткое требование, а сигнал для triage/ops.

### Observability
- Метрики доступны через `/status` (Gateway), `/jobs/stats`, `/ops/queue` и `kpi_realtime`/`kpi_jobs_realtime` views.
- `Prometheus`/`Grafana` интеграция варьируется; use `QueueHeaderMetrics` (headers `X-Queue-Depth`, `X-Queue-ETA`), `kpi` views и `audit` events (`ingest_throttled`, `decision_made`).
- Heartbeat events (`lease_touched`, `lease_expired`) фиксируют `Worker` (structlog); `failed_poison` visible through `/ops/jobs/requeue-failed?include_poison=true`.

### Incident steps
1. Check `/status` queue_depth + oldest_pending_age; if `queue_depth_total` > limit or `oldest_pending_age_seconds` high → run `curl -H "X-Admin-Token" http://localhost:8080/ops/queue`.
2. If backlog is tenant-specific, call `/ops/jobs/requeue-failed?tenant=<id>&limit=50` (dry run before apply).
3. Use `/ops/doc/{doc_id}/download` for forensic sample; `doc_downloaded` audit ensures trace.
4. Update `docs/_ssot.json` (via `scripts/docs_verify.py`) when new policies or schema revisions appear.
