# Svarok Ops Surface v1

Admin API живёт в Gateway под `/admin/*` и защищён заголовком `X-Admin-Token` (`SVAROK_ADMIN_TOKEN`, по умолчанию `dev-admin-token`). Все ручки возвращают `{"ok":true,...}` и пишут события `admin_*` в `audit_log`.

## Типовой сценарий: сервис получает доступ к tool

### 1. Создать сервисного актора

```bash
curl -X POST "$GATEWAY_URL/admin/actors" \
  -H "X-Admin-Token: ${SVAROK_ADMIN_TOKEN:-dev-admin-token}" \
  -H "Content-Type: application/json" \
  -d '{"actor_type":"service","display_name":"demo-service"}'
```

Ответ содержит `actor_id` (UUID) — сохраните его для следующих шагов.

### 2. Выдать доступ к инструменту

```bash
curl -X POST "$GATEWAY_URL/admin/tool-permissions" \
  -H "X-Admin-Token: ${SVAROK_ADMIN_TOKEN:-dev-admin-token}" \
  -H "Content-Type: application/json" \
  -d '{"actor_id":"<actor_id>","tool_name":"test_echo","effect":"allow"}'
```

`effect` может быть `allow` или `deny`. Конфликт (`409`) означает, что правило уже существует → используйте `PATCH /admin/tool-permissions/{id}`.

### 3. Настроить job router

```bash
curl -X POST "$GATEWAY_URL/admin/job-routes" \
  -H "X-Admin-Token: ${SVAROK_ADMIN_TOKEN:-dev-admin-token}" \
  -H "Content-Type: application/json" \
  -d '{"job_type":"echo_job","tool_name":"test_echo","enabled":true}'
```

- `GET /admin/job-routes?job_type=echo_job` — проверить текущее сопоставление.
- `PATCH /admin/job-routes/{job_type}` — сменить tool/включить или отключить запись.
- `DELETE /admin/job-routes/{job_type}` — удалить route, worker начнёт получать `job_type_not_routable` (TOOL-GATE 404).

### 4. Проверить, что job исполняется

После настроек worker продолжает вызывать `/v1/jobs/execute`, маршрут и RBAC уже применены. Для smoke-test можно:

1. Завести задачу на `echo_job`.
2. Убедиться, что TOOL-GATE аудирует `job_route_resolved` и `tool_call_*`.

## Health / наблюдаемость

- `GET /admin/health` — быстрый ping (DB + количество записей в `tools`).
- `/admin/actors|tool-permissions|job-routes` отдают списки с `limit`/`offset` (акторы) и фильтрами (`actor_id`, `tool_name`, `job_type`).
- Аудит: `admin_*` события содержат `admin_actor`, объект и метаданные → попадут в существующие дашборды audit_log.

## Fallback и безопасность

- При неверном токене сервера возвращают `403 {"ok":false,"reason":"invalid_admin_token"}`. Обновите `SVAROK_ADMIN_TOKEN` в окружении Gateway/Docker Compose, чтобы сменить пароль.
- SQL остаётся возможным (см. `docs/runbooks/toolgate_ops.md`), но только для аварийных сценариев — admin API валидирует payload и обеспечивает аудит.
