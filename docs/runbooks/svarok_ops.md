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

## Управление пользователями и чат-демо

1. **Создать (или выбрать) актора.** Через API:
   ```bash
   curl -X POST "$GATEWAY_URL/admin/actors" \
     -H "X-Admin-Token: ${SVAROK_ADMIN_TOKEN:-dev-admin-token}" \
     -H "Content-Type: application/json" \
     -d '{"actor_type":"human","display_name":"demo-chat"}'
   ```
   Сохраните `actor_id`.
2. **Сгенерировать bcrypt-хеш.** Проще всего выполнить локально:
   ```bash
   python - <<'PY'
   from services.gateway.api import hash_password
   print(hash_password("secret-pass"))
   PY
   ```
3. **Завести пользователя (psql).**
   ```sql
   INSERT INTO users (username, password_hash, actor_id)
   VALUES ('demo-chat', '<bcrypt-hash>', '<actor_uuid>');
   ```
   Таблица имеет уникальный `username`, а `actor_id` должен ссылаться на существующего актора.
4. **Логин.**
   ```bash
   TOKEN=$(curl -s -X POST "$GATEWAY_URL/auth/login" \
     -H "Content-Type: application/json" \
     -d '{"username":"demo-chat","password":"secret-pass"}' | jq -r '.access_token')
   ```
5. **Работа с чат-эндпоинтами.**
   - `POST /chat/upload` (multipart `file=@...`) → `{file_id}`; файлы складываются в `CHAT_UPLOAD_DIR`, записи — в `chat_files`.
   - `POST /chat/send` с `Authorization: Bearer $TOKEN` и телом `{"message":"...", "attachment_ids":["<file_id>"]}` → синхронный ответ пайплайна.
   - `GET /chat` проверяет, что токен рабочий и чат-UI доступен.
6. **Проверить маршрут TOOL-GATE.**
   - Через API: `GET /admin/job-routes?job_type=chat_message` → убедитесь, что `route_kind="pipeline"` и `pipeline_name` ожидаемый (например, `chat_guarded_v1`).
   - Через SQL: `SELECT job_type, route_kind, pipeline_name FROM job_tool_router WHERE job_type='chat_message';`
   - В journaling (`/replay` / `audit_log`) появятся события `job_route_resolved`/`pipeline_*`, actor_id будет совпадать с пользователем.
7. **Отладка.** Если чат возвращает `blocked`/`access_denied`, проверяйте:
   - `tool_permissions` для актора.
   - Ответ TOOL-GATE в логах (`gateway` и `toolgate` контейнеры).
   - Корректность заголовка `Authorization` и срока жизни токена (`SVAROK_AUTH_TOKEN_TTL`).
