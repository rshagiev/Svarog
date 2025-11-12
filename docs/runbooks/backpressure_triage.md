# Backpressure & Queue Triage Runbook

## 1. Диагностика лимитов /ingest

1. Проверяем `/status`:
   ```bash
   curl -s http://localhost:8000/status | jq
   ```
   - `queue_depth_total` и `queue_depth_by_tenant[]` показывают фактический backlog.
   - `oldest_pending_age_seconds` > 0 означает, что очередь не успевает обрабатываться.
2. При 429 от `/ingest` клиент увидит `{"status":"throttled"}` и заголовок `Retry-After`. В `audit_log` появится `ingest_throttled` с деталями (tenant, глобальные счётчики).

## 2. Просмотр очереди через Ops API

> Все команды требуют `X-Admin-Token` (по умолчанию `dev-admin`, задаётся `ADMIN_TOKEN`).

```bash
curl -s -H "X-Admin-Token: dev-admin" \
  "http://localhost:8080/ops/queue?tenant=demo" | jq
```

- `counts.*` — pending/leased/failed/failed_poison/completed.
- `top_tenants[]` — топ backlog по арендаторам.
- `tenant` — точные pending/leased для выбранного tenant_id (если был указан `?tenant=`).

## 3. Requeue сценарии

### Одиночный job

```bash
curl -X POST -H "X-Admin-Token: dev-admin" \
  http://localhost:8080/ops/job/123/requeue
```

- Допускает статусы `failed`, `leased`, `pending`. Полностью сбрасывает lease/worker/attempts и пишет `job_requeued` (actor=`ops`).

### Батчевый requeue

```bash
curl -X POST -H "X-Admin-Token: dev-admin" \
  "http://localhost:8080/ops/jobs/requeue-failed?tenant=demo&limit=50&since=2024-01-01T00:00:00Z"
```

- По умолчанию трогает только `failed`.
- Если нужно вернуть `failed_poison`, добавьте `&include_poison=true`.
- Ответ содержит количество и список job_ids; отдельный аудит `jobs_requeue_batch`.

## 4. Выгрузка карантинных документов

```bash
curl -H "X-Admin-Token: dev-admin" \
  -OJ http://localhost:8080/ops/doc/<doc_id>/download
```

- Доступно только для `documents.status in ('quarantine','failed')`.
- В `audit_log` фиксируется `doc_downloaded`.

## 5. Наблюдение за воркерами

- Heartbeat (`HEARTBEAT_SECONDS`, по умолчанию 10) продлевает lease до `LEASE_SECONDS` (по умолчанию 30). В логах появляются события `lease_touched`.
- Если продлить lease не удалось, воркер пишет `lease_expired` и планирует задачу повторно (`job_timeout_requeue`). Это видно в `jobs` и `audit_log`.

## 6. Типовой сценарий triage

1. Получили сигналы о 429 или задержке. Проверяем `/status`.
2. Через `/ops/queue` убеждаемся, что backlog держится в пределах лимитов. Если один tenant выделяется — используем `?tenant=`.
3. Делаем `curl` для `/ops/jobs/requeue-failed` с разумным `limit` (например, 50). При необходимости повторяем с `include_poison=true`.
4. Проверяем `/ops/doc/{doc_id}/download`, если нужно отправить образец в форензику.
5. Мониторим `/status` и логи воркера, пока `queue_depth_total` не вернётся в допустимые значения.
