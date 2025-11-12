# Backpressure & Queue Triage Runbook

## Цель
Дать инженеру/оператору набор рецептов: как понять backpressure, прочитать `queue_depth`, `oldest_pending_age_seconds`, запустить dry-run/apply для requeue и при необходимости скачивать quarantine.

## Как
Используем `/status`, `/ops/queue`, `/ops/jobs/requeue-failed`, `/ops/job/{job_id}/requeue`, `/ops/doc/{doc_id}/download`, `X-Admin-Token`, `audit_log.ingest_throttled`, `QueueHeaderMetrics` и `kpi` views.

## Результат
Оператор получает безопасный путь triage без доступа к БД: dry-run > apply > `doc_downloaded`, все операции фиксируются в `audit_log` и запускаются heartbeat/retry.

### Ops UI
- Gateway теперь включает `/ops`: страница берёт `ADMIN_TOKEN`, делает запросы к Svarok `/ops/*` и показывает очередь.
- Блок «Batch requeue» даёт форму (tenant/limit/since/include_poison) и кнопки **Dry-run** / **Apply**, которые вызывают `/ops/jobs/requeue-failed`.
- Таблица «Top Tenants» и snapshot по отдельному арендатору соответствуют `GET /ops/queue`.
- Форма «Скачать карантин» проксирует `/ops/doc/<doc_id>/download`, поэтому можно получить документ без `curl`.

### 1. Проверка /status
```bash
curl -s http://localhost:8000/status | jq
```
- `queue_depth_total` + `queue_depth_by_tenant[]` показывают backlog;
- `oldest_pending_age_seconds` > 0 указывает на долгие pending задачи;
- `quarantine_1h`, `p95_ms`, `ingest_1h` (см. `kpi_realtime`).
- При `429` Gateway возвращает `{"status":"throttled"}` + `Retry-After`, пишет `audit_log.ingest_throttled`.

### 2. Опрашиваем `/ops/queue`
```bash
curl -s -H "X-Admin-Token: dev-admin" "http://localhost:8080/ops/queue?tenant=demo" | jq
```
- Ответ содержит `counts` (`pending`, `leased`, `failed`, `failed_poison`, `completed`), `queue_depth_total`, `oldest_pending_age_seconds`, топ-тенантов.
- `get_backpressure_snapshot` выдаёт `tenant_pending`, `tenant_leased` (см. `QueueOpsTenant`).
- UI `/ops` показывает те же данные и автоматически обновляет блок snapshot при передаче `?tenant=...`.

### 3. Requeue сценарии
#### Один job
```bash
curl -X POST -H "X-Admin-Token: dev-admin" \
  http://localhost:8080/ops/job/<job_id>/requeue
```
- Работает для `failed`, `leased`, `pending` (см. `_load_job_for_requeue`).
- Сбрасывает `attempts`, `run_at`, `leased_until`, `fail_reason`, вставляет `audit_log.job_requeued` (`actor=ops`).

#### Батч `requeue-failed`
```bash
curl -X POST -H "X-Admin-Token: dev-admin" \
  "http://localhost:8080/ops/jobs/requeue-failed?tenant=demo&limit=50&include_poison=true&dry_run=true"
```
- Dry-run: считает `matched` и `would_requeue`, записывает `jobs_requeue_dry_run`;
- Apply (`dry_run=false`): разбивает на chunki по 1000, манипулирует `jobs` (pending, attempts, fail_reason) и логирует `jobs_requeue` (`trace_ids`, `job_ids`).
- При необходимости `include_poison=true` включает `failed_poison` (описано в `scripts/worker/main.py`).
- На UI `/ops` Dry-run/Apply выполняются кнопками, а результат отображается во флэш-блоке (количество, job/trace IDs).

### 4. Скачивание карантинных документов
```bash
curl -H "X-Admin-Token: dev-admin" -OJ http://localhost:8080/ops/doc/<doc_id>/download
```
- Доступно только если `documents.status in ('quarantine', 'failed')`.
- Логируется `audit_log.doc_downloaded` с `tenant`, `status`.
- Используйте для forensic-анализа (`DOCX_LOW_CONTRAST`, `ZW_SEQ`).
- В UI `/ops` достаточно ввести `doc_id` и нажать «Скачать» — Gateway проксирует запрос и вернёт файл.

### 5. Observability
- Heartbeat: `Worker` пишет `lease_touched`/`lease_expired`, `jobs` переходят из `leased` в `failed`/`pending`.
- `queue_depth_total` виден в `/status`, `X-Queue-Depth` заголовках, `QueueHeaderMetrics`.
- `kpi_jobs_realtime` предоставляет `pending_oldest_age_sec` (используется в `/jobs/stats`).

### 6. Из runbook в docs
- `docs/runbooks/demo_script.md` описывает demo flow и `docs/ops/console.md`/`docs/ops/metrics.md` дополняют интерфейсы.
- Для triage указываем `docs/SSOT.md`, `docs/contracts/db.md`, `docs/contracts/events.md`.
