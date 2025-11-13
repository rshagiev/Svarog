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
- HTTP `GET /status` — сводка per-tool (`inflight`, лимиты, `last_updated_at`, `calls_ok`, `calls_err`, `p95_ms`, `cache_size`) + секция `job_router` с `route_kind`, целевым `tool_name`/`pipeline_name`, `enabled`, `updated_at`.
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

## Как перенастроить `job_type`
Рекомендуемый путь — admin API Gateway. Укажите `route_kind` и соответствующую цель (tool или pipeline):

```bash
curl -X PATCH "$GATEWAY_URL/admin/job-routes/leshiy_vet" \
  -H "X-Admin-Token: ${SVAROK_ADMIN_TOKEN:-dev-admin-token}" \
  -H "Content-Type: application/json" \
  -d '{"route_kind":"tool","tool_name":"new_tool","enabled":true}'

curl -X PATCH "$GATEWAY_URL/admin/job-routes/leshiy_flow" \
  -H "X-Admin-Token: ${SVAROK_ADMIN_TOKEN:-dev-admin-token}" \
  -H "Content-Type: application/json" \
  -d '{"route_kind":"pipeline","pipeline_name":"leshiy_pipeline_v1"}'
```

- `GET /admin/job-routes?job_type=leshiy_vet` вернёт текущий mapping, `DELETE` полностью уберёт запись.
- TOOL-GATE не кэширует job router, поэтому изменения вступают в силу сразу (можно временно `enabled=false`).
- SQL fallback:
  ```sql
  UPDATE job_tool_router
  SET route_kind = 'tool', tool_name = 'new_tool', pipeline_name = NULL, updated_at = now()
  WHERE job_type = 'leshiy_vet';
  ```

## Перевод job_type на pipeline
1. **Убедитесь, что pipeline готов.** Прогоните `SELECT name, enabled FROM pipelines WHERE name = '<pipeline>'` или `GET /admin/pipelines` — цепочка должна быть `enabled` и иметь шаги.
2. **Переключите маршрут.** Через `/admin/job-routes` выставьте `route_kind=pipeline`, `pipeline_name=<pipeline>` и оставьте `tool_name=NULL`. Флаг `enabled` можно держать `false`, если нужна подготовка.
3. **Проверьте инвентарь.** `GET /admin/job-routes?job_type=<job>` и `/status` TOOL-GATE теперь показывают `route_kind=pipeline` и имя целевой цепочки (UI Ops page → таблица Job routes).
4. **Сделайте пробный запуск.** Вызовите `/v1/jobs/execute` вручную или прогоните воркер по реальному trace. В `/replay/<trace_id>` должны появиться `job_route_resolved` с `route_kind=pipeline`, `pipeline_*` и два `tool_call_*` (по количеству шагов).

## Pipelines

- `GET /admin/pipelines` — читает справочник цепочек (UUID, имя, описание, enabled, количество шагов). Используйте для health-check: pipeline с `enabled=false` не подхватится executor’ом, а `step_count=0` означает незавершённый seed.
- `GET /admin/pipelines/{id}/steps` — разворачивает порядок шагов, `tool_name` и `input_mode` (`initial_payload` или `previous_step_output`). Это единственный способ показать порядок исполнения без SQL.
- Выполнение инициирует TOOL-GATE через `POST /v1/pipelines/{pipeline_name}/execute` (тот же `X-Service-Token`, что и для `/v1/execute`). trace_id единый на всю цепочку; audit содержит `pipeline_*` события и обычные `tool_call_*`.
- `/status` (TOOL-GATE) теперь показывает секцию `pipelines` — удобно, чтобы во время демо показать загруженные цепочки и убедиться, что enable-флаг применился спустя TTL кэша.
- Runbook triage: 1) `GET /admin/pipelines` → убеждаемся, что цепочка активна; 2) `/status` → проверяем, что pipeline прогружен; 3) `POST /v1/pipelines/.../execute` в кластере демо → наблюдаем `pipeline_*` в `/replay/{trace}` для расследования.
