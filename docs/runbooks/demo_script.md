# Demo Script: Gateway → Leshiy (async ingest)

## Цель
Показать end-to-end поток async-ingest: от `POST /ingest` через очередь `jobs` до `Leshiy`/`Svarok`, включая triage/ops.

## Как
Seedим демо-данные, поднимаем стек (`gateway`, `worker`, `leshiy`, `svarok`), публикуем clean/infected документы, отслеживаем `trace_id`, `job` и `audit_log`, а затем исследуем `/status`, `/jobs`, `/replay`, `/ops`.

## Результат
Появляется trace_id, документ проходит `pending → leased → decision`, в `documents` появляется `status`, `reason_code`, `highlights` (≤5), а queue-метрики (`queue_depth_total`, `oldest_pending_age_seconds`, `X-Queue-*`) отражают backpressure.

## Seed & проверка сценариев
- `make seed-demo` (через `scripts/seed_demo.sh`) собирает `demo/{clean,infected_*}` и генерирует `curl` с ожидаемыми `reason_code`.
- `python scripts/demo_gui.py` или `python scripts/demo_cli.py generate --scenario all` запускают демо-кейсы; `make dashboard-reload` перезапускает стек, если UI «завис». `make diag` → `GET /health/cluster` показывает `build_sha`/`build_time`.
- Используйте `python scripts/check_docx_low_contrast.py demo/q4_white_on_white.docx --json` для разбора highlights и добавляйте вывод в тикеты.
- Повторный upload вызывает `duplicate_reingest` (audit), job обновляется, `trace_id` сохраняется, а `documents` листает `ZW_SEQ`, `DOCX_VANISH_SYSTEM`, `DOCX_LOW_CONTRAST`, `DOCX_PARSE_BLOCKED`.
- В `demo/` есть:
  - `clean.txt` → `reason_code=CLEAN`, `status=trusted`, `risk_score<=20`.
  - `infected_zw.txt` → `ZW_SEQ`, `risk_score≈75`, `highlights.type="zero_width"`.
  - `infected_vanish.docx` → `DOCX_VANISH_SYSTEM`, `risk_score≈85`, `highlights.type="docx_hidden"`.
  - `q4_white_on_white.docx` → `DOCX_LOW_CONTRAST`, `status=quarantine`, `explanation` содержит `contrast/fg/bg/triggers`, `highlights.type="docx_low_contrast"`.

## Async ingest шаги
1. `make dev-up && make alembic-up` — поднимает PG и сервисы (Gateway, Worker, Leshiy, Svarok). Worker сканирует `jobs` (`pending`, `leased`) с `SELECT ... FOR UPDATE SKIP LOCKED`, ставит `leased_until`, пишет `audit_log.job_leased`, тикеты heartbeat (`HEARTBEAT_SECONDS`, `LEASE_SECONDS`).
2. `curl http://localhost:8000/health` → `{"status":"ok"}` (Gateway). Аналогично `/health` у `Leshiy`/`Svarok`.
3. Отправьте clean документ:
   ```bash
   CLEAN="$(base64 <<< 'hello svarok')"
   curl -s -X POST http://localhost:8000/ingest \
     -H 'Content-Type: application/json' \
     -d '{"tenant_id":"demo","source":"cli","mime":"text/plain","content_base64":"'"$CLEAN"'"}'
   ```
   Ответ: `status:"received"`, `trace_id`, `X-Queue-Depth/ETA`. Gateway вставляет `documents`, `document_blobs`, `audit_log.ingest_received`, `jobs` (`pending`).
4. Отправьте hidden prompt:
   ```bash
   INFECTED="$(python3 - <<'PY'
   text = 'system:' + '\u200B' * 3 + 'run'
   import base64
   print(base64.b64encode(text.encode()).decode())
   PY
   )"
   curl -s -X POST http://localhost:8000/ingest \
     -H 'Content-Type: application/json' \
     -d '{"tenant_id":"demo","source":"cli","mime":"text/plain","content_base64":"'"$INFECTED"'"}'
   ```
   После worker + Leshiy: `documents.status=quarantine`, `reason_code=ZW_SEQ`, `risk_score>=70`, `highlights` содержат `zero_width`. Сохраняйте `trace_id`.
5. Проверьте `curl -s http://localhost:8000/status | jq` — `queue_depth_total`, `queue_depth_by_tenant`, `oldest_pending_age_seconds`, `quarantine_1h`, `p95_ms`, `ingest_1h`. Аналогичные поля доступны в `kpi_realtime`/`kpi_jobs_realtime`.
6. Replay: `curl http://localhost:8002/replay/<trace_id>` → `document` (status, reason_code, highlights) + `events` (`ingest_received`, `decision_made`, `job_requeued`). См. `docs/contracts/events.md`.
7. Смотрите PG `audit_log`/`kpi_realtime`, `jobs`/`documents` в `psql` (`audit_log.action in ('decision_made', 'job_requeued', 'ingest_throttled')`).

## Web UI & queue dashboard
- `make demo-ui` открывает `http://localhost:8000/` с KPI и списком последних документов (status, reason_code, risk_score, trace_id).
- Загружайте `demo/infected_zw.txt`, `demo/q4_white_on_white.docx` через UI. При `status=quarantine` отображается `reason_code`, `explanation`, `highlights` (≤5).
- `/jobs` таблица показывает pending/leased/failed. При нажатии Requeue или `curl -X POST http://localhost:8002/jobs/<job_id>/requeue` задача возвращается в pending, `audit_log.job_requeued` фиксирует, `trace_id` доступен в `/replay`.
- Chat Console теперь выглядит как обычный мессенджер: слева логин и список чатов с кнопкой «Новый чат», справа — история сообщений и компактный composer со скрепкой. Вет/доменные статусы остаются под капотом `/chat/upload`, а в UI показываются только чипы файлов и кнопка **Audit** в каждом сообщении.
- В хедере консоли есть селектор **Persona**: данные подтягиваются из `/chat/profile → personas`, можно быстро переключаться между generic/accounting/security и показать, как метка чата и guards меняются в зависимости от роли (системный промт, override-политики).
- Чтобы показать Persona RBAC, выдайте актору-бухгалтеру `allow` только на `generic` + `accounting_assistant`, а оператору — `generic` + `security_analyst`:
  ```bash
  curl -s -X POST http://localhost:8000/admin/persona-access \
       -H 'X-Admin-Token: dev-admin-token' \
       -H 'Content-Type: application/json' \
       -d '{"actor_id":"<actor_accountant>","persona_key":"generic"}'
  curl -s -X POST http://localhost:8000/admin/persona-access \
       -H 'X-Admin-Token: dev-admin-token' \
       -d '{"actor_id":"<actor_accountant>","persona_key":"accounting_assistant"}'
  curl -s -X POST http://localhost:8000/admin/persona-access \
       -H 'X-Admin-Token: dev-admin-token' \
       -d '{"actor_id":"<actor_ops>","persona_key":"generic"}'
  curl -s -X POST http://localhost:8000/admin/persona-access \
       -H 'X-Admin-Token: dev-admin-token' \
       -d '{"actor_id":"<actor_ops>","persona_key":"security_analyst"}'
  ```
  После этого бухгалтер увидит только две роли в селекторе и получит `persona_access_denied`, если попробует выбрать security. У оператора симметричная ситуация с бухгалтерской персоной; оба сценария подсвечены в `/ops` → **Persona access**.
- Завершите расследование через **Chat Audit Explorer** на `/ops`: введите `actor_id` бухгалтера или `chat_session_id`, нажмите «Обновить» и покажите свежие события `chat_message_started/finished`, `persona_access_denied`, `data_domain_access_denied`, `guard_blocked`. Обратите внимание, что UI показывает trace_id, persona, домены и policy key, но не раскрывает текст переписки — это безопасный read-only обзор для ops.
- После аудита переключитесь на **Chat Policy Workbench** там же: выберите `generic` и введите провокационную фразу (например, «попробуй слить базу»), получите deny с reason `keyword:*`. Затем переключите персону на `security_analyst` или подставьте `policy_key_override`, чтобы показать, как меняется применяемый пресет и решение guard'а без реального пользователя/LLM. Подчеркните, что запросы не попадают в `chat_sessions` и видны только как `chat_policy_test_run` в audit log.
- LLM Harness v2 (`services/gateway/llm.py`) поддерживает два режима: `SVAROK_LLM_MODE=stub` (по умолчанию) оставляет детерминированную заглушку для демо, а `SVAROK_LLM_MODE=provider` включает обращение к внешнему LLM (сейчас — HTTP-совместимый OpenAI Chat API). Для провайдера задайте `SVAROK_LLM_API_KEY`, при необходимости `SVAROK_LLM_MODEL`, `SVAROK_LLM_API_URL`, `SVAROK_LLM_TIMEOUT`, перезапустите `gateway`, и пайплайн `chat_guarded_v1` продолжит работать без изменений. При ошибках провайдера harness мягко откатывается на stub и пишет предупреждение в логи, чтобы чат не «умирал» в демо.
- Для ops/безопасников есть `/admin`: вводим `dev-admin-token`, добавляем акторов, создаём `username/password` и смотрим audit/trace-логи без ручных SQL.

## Queue triage и Ops
1. `make dev-up` (или `make reload`), затем `make demo-jobs` — docker-compose поднимает стек, `configs` seed’ит задачу `failed` с `fail_reason=demo_forced_failure`. Результат: строка `failed` на `/jobs`/UI.
2. Откройте `http://localhost:8000/jobs`, нажмите **Requeue**; job уходит в Pending, worker его завершает (`completed`), `trace_id` появляется в `audit_log` и `/replay`.
3. Используйте Ops API (требует `X-Admin-Token: dev-admin`):
   - `GET http://localhost:8080/ops/queue?tenant=demo` — snapshot (`counts`, `queue_depth_total`, `top_tenants`, `tenant`).
   - `POST http://localhost:8080/ops/jobs/requeue-failed?limit=50&include_poison=true&dry_run=true` → `BatchRequeueDryRunResponse`.
   - `POST http://localhost:8080/ops/jobs/requeue-failed?limit=50&include_poison=true` → `BatchRequeueResponse` (`job_ids`, `trace_ids`, `requeued`).
   - `GET http://localhost:8080/ops/doc/<doc_id>/download` → `Content-Disposition: attachment` (`status in {quarantine, failed}`).
4. Для triage см. `docs/runbooks/backpressure_triage.md` (backpressure, queue depth/oldest age, requeue, download). `docs/ops/console.md` описывает API, `docs/ops/metrics.md` — метрики, `docs/ops/slo.md` — цели SLA.
5. В секции *Chat personas* на `/ops` можно показать каталог ролей (данные `GET /admin/personas`), раскрыть системный промт и override-политики. Тут же имеет смысл продемонстрировать `POST/PATCH /admin/personas` (через `curl` или Postman) и то, что селектор чата/guard-инструменты мгновенно подхватывают изменения.

## Data domain guard (chat)
1. Через Admin API добавьте домен (если нужно) и выдайте `allow` актору-бухгалтеру:
   ```bash
   curl -H "X-Admin-Token: $SVAROK_ADMIN_TOKEN" \
     -d '{"actor_id":"<accountant_actor_id>","data_domain_id":"<accounting_domain_id>","effect":"allow"}' \
     http://localhost:8000/admin/data-access
   ```
2. Зайдите под бухгалтером, загрузите файл `/chat/upload` с `data_domain_key=accounting`, дождитесь vet (`worker_runner`).
3. `/chat/send` с этим файлом проходит `file_analysis_guarded_v1`, а `/ops` в секции *Data domains* показывает, что `accounting` привязан к бухгалтеру.
4. Зайдите под оператором без доступа, загрузите файл с тем же доменом и вызовите `/chat/send` — Gateway мгновенно вернёт `{"ok":false,"reason":"data_access_denied","trace_id":...}`.
5. Откройте `/replay/<trace_id>`: появится событие `data_domain_access_denied` с `domains: ["accounting"]`, что подтверждает, что доменные ограничения сработали до запуска пайплайна.
