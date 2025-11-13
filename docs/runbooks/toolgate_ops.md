# TOOL-GATE — runbook

## Включить/отключить инструмент
1. Откройте psql либо используйте `make alembic-shell`.
2. Проверьте запись:
   ```sql
   SELECT name, enabled, updated_at FROM tools WHERE name = 'leshiy_vet';
   ```
3. Обновите флаг:
   ```sql
   UPDATE tools SET enabled = FALSE, updated_at = now() WHERE name = 'leshiy_vet';
   ```
   TOOL-GATE вытеснит запись из кэша автоматически (TTL 10s + проверка `updated_at`).

## Обновить таймауты / лимиты
```sql
UPDATE tools
SET timeout_ms = 15000,
    max_retries = 3,
    retry_backoff_ms = 2000,
    max_concurrency = 5,
    qps_limit = 20,
    updated_at = now()
WHERE name = 'leshiy_vet';
```
Изменения вступают в силу без рестарта. При необходимости можно выставить глобальные fallback'и через ENV `TOOL_QPS_DEFAULT`, `TOOL_CONCURRENCY_DEFAULT`.

## Проверить статус / метрики
- HTTP `GET /status` — сводка per-tool (`inflight`, лимиты, `last_updated_at`, `calls_ok`, `calls_err`, `p95_ms`, `cache_size`) + секция `job_router` с текущими `job_type → tool_name`, `enabled`, `updated_at`.
- `/metrics` — стандартные Prometheus метрики FastAPI + кастомные счетчики worker'а.
- Healthcheck: `/healthz`.

## Разбор `429 rate_limited`
Ответ TOOL-GATE:
```json
{
  "ok": false,
  "tool_name": "...",
  "error": "rate_limited",
  "reason": "qps|concurrency"
}
```
1. Снимите `/status` и убедитесь, что лимиты совпадают с ожиданием.
2. Проверьте логи `toolgate` (`tool_rate_limited`) — там будет `trace_id` и `reason`.
3. Если лимит корректный — расширьте `max_concurrency`/`qps_limit` для инструмента.
4. Если нет — возможно, worker flood'ит из‑за повторов → проверьте `/replay/{trace_id}` и убедитесь, что инструмент не падает по 5xx.

## Как добавить новый инструмент
1. Вставьте строку в `tools` (минимум `name`, `endpoint_url`, `request_schema`). См. README раздел «Добавить инструмент».
2. Убедитесь, что JSON Schema принимает `doc_id` и `tenant_id`.
3. Проверка:
```bash
curl -X POST $TOOLGATE_URL/v1/execute \
  -H "X-Service-Token: $TOOLGATE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"tool_name":"new_tool","actor_id":"<uuid>","trace_id":"<uuid>","tenant_id":"demo","payload":{"doc_id":"<uuid>","tenant_id":"demo"}}'
```
4. Следите за `/status` → `calls_ok`, `calls_err`, `p95_ms`.

## Как выдать права инструменту актору
Начиная с Ops Surface v1 используйте Gateway admin API (SQL — только fallback):

```bash
curl -X POST "$GATEWAY_URL/admin/tool-permissions" \
  -H "X-Admin-Token: ${SVAROK_ADMIN_TOKEN:-dev-admin-token}" \
  -H "Content-Type: application/json" \
  -d '{"actor_id":"<uuid>", "tool_name":"leshiy_vet", "effect":"allow"}'
```

- `effect` может быть `allow` или `deny`. Уникальность `(actor_id, tool_name)` гарантируется API → 409 на дубль.
- Изменения мгновенные: TOOL-GATE перечитывает права перед каждым вызовом инструмента.
- SQL fallback:
  ```sql
  INSERT INTO tool_permissions (actor_id, tool_name, effect)
  VALUES ('<uuid>', 'leshiy_vet', 'allow');
  ```

## Как перенастроить `job_type` на другой инструмент
Рекомендуемый путь — admin API Gateway:

```bash
curl -X PATCH "$GATEWAY_URL/admin/job-routes/leshiy_vet" \
  -H "X-Admin-Token: ${SVAROK_ADMIN_TOKEN:-dev-admin-token}" \
  -H "Content-Type: application/json" \
  -d '{"tool_name":"new_tool","enabled":true}'
```

- `GET /admin/job-routes?job_type=leshiy_vet` вернёт текущий mapping, `DELETE` полностью уберёт запись.
- TOOL-GATE не кэширует job router, поэтому изменения вступают в силу сразу (можно временно `enabled=false`).
- SQL fallback:
  ```sql
  UPDATE job_tool_router
  SET tool_name = 'new_tool', updated_at = now()
  WHERE job_type = 'leshiy_vet';
  ```
