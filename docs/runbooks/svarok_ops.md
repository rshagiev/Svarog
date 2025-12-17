# Svarok Ops Surface v1

Admin API живёт в Gateway под `/admin/*` и защищён заголовком `X-Admin-Token` (`SVAROK_ADMIN_TOKEN`, по умолчанию `dev-admin-token`). Все ручки возвращают `{"ok":true,...}` и пишут события `admin_*` в `audit_log`.

## Безопасность ops surface (MVP)

- **Gateway ops UI**: `/ops`, `/jobs`, `/replay/*` требуют ops-аутентификации: BasicAuth (`OPS_BASIC_AUTH_USER/OPS_BASIC_AUTH_PASSWORD`) или `X-Admin-Token: $SVAROK_ADMIN_TOKEN` (скрипты).
- **Gateway internal tools**: `/internal/tools/*` (есть чтение файлов с диска) доступны только сервисам и требуют `X-Service-Token: $TOOL_INTERNAL_TOKEN`.
- **Svarok UI-ручки**: `/replay/*`, `/jobs/stats`, `/jobs/recent`, `/jobs/clear`, `/jobs/{id}/requeue` требуют `X-Admin-Token: $ADMIN_TOKEN` (dev-only bypass: `SVAROK_UNSAFE_PUBLIC_OPS=1`).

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
- **Worker health.** UI `/ops` не пингует воркера напрямую — она тянет `GET /ops/queue` (см. `services/gateway/api.py::_fetch_ops_summary`), который отражает `pending/leased/oldest_pending_age_seconds`. Сервис считают healthy, пока в срезе присутствуют `leased > 0` и `oldest_pending` не растёт; если `pending`/`oldest_pending` замирают, оператор видит «усталый» воркер.
- **Container healthcheck.** Docker health для `worker` использует `pgrep -f "services.worker.main"` (см. `services/worker/Dockerfile`). Если `pgrep` не найден или процесс умер, `docker ps` покажет `unhealthy`, а `docker logs compose-worker-1`/`docker inspect ... .State.Health.Log` подскажут причину.
- **Regression smoke.** `scripts/vet_worker_smoke.sh` (таргет `make vet-worker-smoke`) создаёт временного пользователя через admin API, делает `POST /chat/upload`, ждёт `chat_history.files[].vet_status = vetted_ok`, а затем отправляет `POST /chat/send`. Скрипт падает с диагнозом (`last_status`, `last_trace_id`), если воркер не забрал job в течение `VET_SMOKE_TIMEOUT` или отправка вернёт `vet_pending`.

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

## Chat Files & Vetting

- **Статусы `chat_files`.**
  - `uploaded` — файл сохранён на диск, задача `chat_file_vet` ещё не завершилась.
  - `vetted_ok` — файл проверен пайплайном `file_vet_v1`, доступен для анализа.
  - `blocked` — политика запретила использование (ответ `/chat/send` вернёт `reason=file_blocked`).
  - `error` — пайплайн не смог обработать файл (техническая ошибка или формат не поддержан).
- **Пайплайны.**
  - `file_vet_v1`: шаг `chat_file_loader` → `chat_file_vet_guard`. Запускается автоматически после `/chat/upload` через job `chat_file_vet`.
  - `file_analysis_guarded_v1`: шаги `chat_files_guard` → `chat_files_loader` → `chat_file_analysis`. Используется в `/chat/send`, когда все вложения уже `vetted_ok`.
- **Диагностика.**
  - Проверить очередь: `SELECT job_type, status FROM jobs WHERE job_type='chat_file_vet' ORDER BY id DESC LIMIT 5;`
  - Узнать статус файла: `SELECT vet_status, vet_reason FROM chat_files WHERE id = '<file_uuid>';`
  - Повторно запустить vet: обновите `vet_status='uploaded'` и удалите старую задачу либо создайте новую через `INSERT INTO jobs (...) VALUES (..., 'chat_file_vet', ...)`.
  - Трассировка: `/replay/{trace_id}` должна содержать `job_leased`, `pipeline_started`, `pipeline_step_*` и `pipeline_completed` с `pipeline_name=file_vet_v1` / `file_analysis_guarded_v1`.
- **Troubleshooting.**
  - Если `/chat/send` отвечает `vet_pending`, дождитесь завершения `chat_file_vet` или ускорьте воркер.
  - Для ручной разблокировки измените `vet_status` и `vet_reason`, но обязательно задокументируйте операцию в `audit_log`.

### Hygiene & Retention

- **Директории.** Каждый домен хранит вложения в `CHAT_UPLOAD_DIR/<domain>/{quarantine,vetted}/`. Дополнительные системные каталоги начинаются с `_` (`_orphaned`, `_stale`) и не должны содержать активные файлы.
- **Как долго держим quarantine.** Рабочее правило — не более 30 дней. Файлы со статусом `uploaded` или `blocked` старше лимита перемещаются в `CHAT_UPLOAD_DIR/_stale/<domain>/` для последующей ручной проверки.
- **Скрипт обслуживания.** `scripts/prune_chat_uploads.py` показывает сводку и (опционально) перемещает файлы:
  ```bash
  # dry-run по умолчанию
  python scripts/prune_chat_uploads.py --older-than-days 45

  # переместить в _stale/<domain>/
  python scripts/prune_chat_uploads.py --older-than-days 45 --apply
  ```
  Скрипт не удаляет файлы, а только выводит список и перемещает их под `_stale/`, чтобы ops успели выгрузить/проверить артефакты.
- **Уборка rejected.** После ручного решения по `blocked`/`error` файлам перенесите их в `_stale` (или архивируйте) и обновите `vet_status` в БД, чтобы пользователи не видели “вечные” pending вложения.
- **Документирование.** Каждую массовую уборку фиксируйте в `VerificationReport.md` или runbook (время, объём, команда). Это облегчает RCA, если пользователь запросит исторический файл.
- **Команды для ops.**
  - `make smoke` — быстрый smoke (vet worker без chaos + `demo_data_access_smoke`), занимает ≈3 c при запущенном dev-стеке.
  - `make smoke-chaos` — тот же сценарий с `VET_SMOKE_CHAOS=1`; добавляет повторный вызов `/internal/tools/chat-file/vet` и занимает ≈5 c.
  - `make prune-report` — dry-run `prune_chat_uploads.py`; дополнительные ключи пробрасывайте через `PRUNE_ARGS="--older-than-days 60"`.
  - `PRUNE_CONFIRM=1 make prune-apply` — перемещает кандидатов в `_stale/`, без подтверждения команда не выполняется.

## Guarded text chat

- **Пайплайн.** `chat_guarded_v1` состоит из трёх шагов: `chat_input_guard` (фильтрация/нормализация prompt) → `chat_llm` (генерация ответа) → `chat_output_guard` (финальная проверка и обрезка). Все текстовые сообщения без вложений идут через `job_type=chat_message` и попадают в этот пайплайн.
- **Диагностика блокировок.**
  - Если input guard что-то запретил, `/chat/send` вернёт `reason=policy_blocked`, а в `/replay/{trace_id}` последним событием будет `pipeline_failed` после шага `chat_input_guard`.
  - Если output guard сработал уже на готовом ответе, причина будет `output_policy_blocked`, а в `pipeline_step_*` видно, что упал шаг `chat_output_guard`.
- **Настройка инструментов.** Три guard-инструмента живут в таблице `tools` (см. миграцию `20251120_0001`). Через `/admin/tools` или SQL можно обновить `endpoint_url`, таймауты и лимиты. Дайте доступ нужным сервисным идентичностям через `tool_permissions`, после чего обновите `job_tool_router`, если нужен другой пайплайн/версии.
- **Ops-последовательность.** При расследовании проблем включайте в отчёт `trace_id`, шаг (`input_guard`/`output_guard`) и конкретный keyword (`keyword:*` в `reason`). Это позволяет быстро отличить пользовательскую ошибку от пост-генерации, а также сверить историю изменений в политиках.

## Policy Store

- **Истина в БД.** Таблица `policies` хранит ключ/описание, `policy_versions` — конкретные JSON тела. Только один `policy_versions.is_active=true` на политику, поэтому guards и Leshiy всегда берут один и тот же snapshot.
- **Admin API.**
  - `GET /admin/policies` показывает все политики и активную версию (`active_version`, `active_version_id`).
  - `GET /admin/policies/{id}/versions` — список версий (номер, `created_at`, `is_active`).
  - `POST /admin/policies/{id}/activate {"version":2}` — помечает нужную версию активной, остальные `is_active=false`; событие `policy_version_activated` падает в `audit_log`.
- **Fallback.** При старте гарды читают БД, но если записей нет, используют локальные файлы `configs/policies/pol-preset-*.json`. Это удобно для dev/CI: базовая политика всегда доступна.
- **Ops UI.** В `Gateway /ops` добавлен блок Policies: таблица ключ/активная версия и простая форма с `policy_id`, `version` и `X-Admin-Token`. Это дублирует API и позволяет на демо включить другую версию без psql.
- **Реплей.** Каждая guard-решение теперь несёт `policy_key`, `policy_version`, `policy_version_id` и `policy_source` (db/file). В `/replay/{trace_id}` и `audit_log` видно, какой snapshot применился на момент allow/deny.
