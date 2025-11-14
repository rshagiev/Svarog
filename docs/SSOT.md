# Single Source of Truth (SSoT)

## Цель
Объединить ключевые факты по версии, структуре, контрактам и процессам в одном месте, чтобы инженер мог за минуту понять, где искать детали и как их проверить.

## Как
Сводим данные из git/миграций/OpenAPI/политик, описываем архитектурные зоны, перечисляем API/таблицы/политики и даём ссылки на все сопутствующие разделы (архитектура, контракты, runbooks, ops, security, testing, guides).

## Результат
Документ даёт обзор текущего состояния системы, а `docs/_ssot.json` служит машинной мета с актуальными SHA/контрольными суммами и позволяет автоматике валидировать соответствие кода и документации.

## Актуальные артефакты
- `git_sha`: `58f18ba8be0eec766a44822078a398d38248d364`
- `schema_revision`: `20251127_0001` (последняя миграция Alembic)
- `openapi_checksum`: `c1bf23f5da62f2dd5b058e7f32794a0f255362b1c65b0f5b4f45c178cd70a68b`
- `policy_presets_hash`: `afabbbfac21f448913c2ce219431c4551bcc79b45d72b8f84f1d5118e209af9a`
- `generated_at`: см. `docs/_ssot.json`

## Архитектурный контур
- **Грязная зона (Gateway).** Внешний шлюз принимает `POST /ingest`, проверяет MIME, считанные `MAX_UPLOAD_MB`, вычисляет SHA256 и сохраняет `documents`/`document_blobs`. При переполнении логирует `audit_log.ingest_throttled` и возвращает `429 Retry-After` с `status: throttled`. Подробности — `docs/architecture/overview.md`, `docs/architecture/flows.md`, `docs/contracts/openapi.md`. Чат-слой (`/chat/upload`, `/chat/send`) стал многоступенчатым: каждый файл попадает в очередь `chat_file_vet` (pipeline `file_vet_v1`), таблица `chat_files` хранит `vet_status`/`vet_reason`, а сообщения с вложениями отправляются только если все `vet_status=vetted_ok`, после чего запускается pipeline `file_analysis_guarded_v1`. Текстовые сообщения без вложений унифицированы через `chat_guarded_v1` (input guard → LLM → output guard), поэтому `/replay/{trace_id}` теперь показывает полную трассу guard-шагов для каждого запроса. Файлы дополнительно маркируются `data_domain_id`, а Gateway сверяет `data_domain_access` перед запуском пайплайна, логируя `data_domain_access_{granted,denied}`. Каталог чат-персон хранится в `chat_personas` (key/label/description/system_prompt + `*_policy_key` overrides) и используется `/chat/profile`, `/chat/sessions`, `tool_chat_llm` и guard-инструментами, чтобы подставлять системный промт и нужные политики на каждую роль. Таблица `persona_access` добавляет слой RBAC на роли: если для актора есть хотя бы один биндинг, чат-API и UI разрешают только перечисленные ключи и возвращают `persona_access_denied`, когда пользователь пытается выбрать чужую роль.
- **Чистая зона (Worker + Leshiy).** `Worker` арендует job (`pending → leased`), запускает `POST /vet/{doc_id}` в `Leshiy`, обрабатывает heartbeat/retry/poison и пишет `audit_log.job_leased`/`job_failed_poison`. `Leshiy` вычисляет `reason_code` (`ZW_SEQ`, `DOCX_VANISH_SYSTEM`, `DOCX_LOW_CONTRAST`, `DOCX_PARSE_BLOCKED`), обновляет `documents` (status, risk_score, highlights, policy marker) и формирует `audit_log.decision_made` c `policy_key/policy_version/policy_version_id`. См. `docs/contracts/policies.md`, `docs/guides/extending_detectors.md`, `docs/architecture/flows.md`.
- **Оркестратор (Svarok Core).** Агрегирует `jobs` (`kpi_jobs_realtime`, `kpi_realtime`), предоставляет Ops UI/API (`/ops`, `/ops/queue`, `/ops/job/{id}/requeue`, `/ops/jobs/requeue-failed`, `/ops/doc/{doc_id}/download`), вывозит `/replay/{trace_id}`. Связанные документы — `docs/ops/console.md`, `docs/ops/metrics.md`, `docs/ops/slo.md`, `docs/contracts/events.md`. Ops-страница теперь выводит списки `data_domains`, последние `data_domain_access`, а также секции *Chat personas* (GET `/admin/personas`) и *Persona access* (GET `/admin/persona-access`), чтобы быстро показать промты/override-политики и то, кто какими ролями может пользоваться.

## Контракты и сущности
- **API:** `docs/contracts/openapi.md` (выжимка из `docs/API/openapi-v1.yaml`), `docs/runbooks/demo_script.md` и `docs/runbooks/backpressure_triage.md` содержат примеры `curl`/Requeue.
- **DB:** `docs/contracts/db.md` описывает таблицы `documents`, `document_blobs`, `jobs`, `audit_log`, `policies`, `policy_versions`, `events_outbox`, `canary_runs`, индексы и constraints. `chat_files` теперь хранит `data_domain_id` (FK → `data_domains`), таблица `data_domains` описывает справочник доменов, а `data_domain_access` — биндинги actor ↔ domain (уникальные пары, `effect=allow`). Таблица `chat_personas` стала каталогом чат-ролей (key, label, description, system_prompt, `input/output/file_policy_key`, `created_at`), а `chat_sessions.persona_key` логически ссылается на неё, чтобы валидировать выбор персоны и прокидывать overrides в guard-инструменты. `persona_access` добавляет аналогичный биндинг actor ↔ persona и служит единственным источником прав, когда нужно ограничить выбор ролей.
- **События:** `docs/contracts/events.md` разбирает `audit_log.*` (ingest_received, job_leased, decision_made, job_requeued, doc_downloaded и др.) и трассировки пайплайнов `file_vet_v1`/`file_analysis_guarded_v1`/`chat_guarded_v1`.
- **Политики:** `docs/contracts/policies.md` фиксирует `reason_code` и пресеты. Истина — `policies` + `policy_versions` (активная версия берётся из БД, fallback на `configs/policies/pol-preset-*.json` нужен только для bootstrap/dev).

## Безопасность и процессы
- `docs/security/threat-model.md`, `docs/security/policy.md`, `docs/security/data-handling.md` описывают активы, угрозы, RBAC/ADMIN_TOKEN, quarantine/DLQ и triage для poison.
- `docs/runbooks/demo_script.md` и `docs/runbooks/backpressure_triage.md` показывают шаги Async ingest, queue dashboard, requeue и Ops-interop.
- `docs/ops/*` рассказывают про UI/API, метрики и SLO.

## Testing и Guides
- `docs/testing/*` содержит стратегию тестирования, ключевые сценарии и инструкции запуска (`pytest`, `coverage`, `make smoke`, `make demo-jobs`).
- `docs/guides/*` включают локальную разработку (`make star`, `make stop`, `make db-sanity`, `scripts/demo_jobs_seed.py`), деплой (docker compose) и расширение детекторов для `Leshiy`.

## Known gaps
- Roadmap оставляет egress-политики, OAuth/RBAC и сложный tool-bus/мультимодельный роутинг на следующее поколение (см. `docs/security/policy.md`).
- Диаграммы живут в `docs/architecture/diagrams/*.md` и поддерживаются вручную.

## Acceptance чек-лист
1. **Сходимость SSoT**
   - `make docs-verify` → все проверки `OK`.
   - `docs/contracts/db.md` синхронизирован с актуальной схемой и миграциями.
   - `docs/contracts/openapi.md` совпадает с OpenAPI-спецификацией.
   - `docs/contracts/policies.md` совпадает с пресетами (`reason_code`/`thresholds`).
   - `docs/_ssot.json` обновлён (`git_sha`, Alembic revision, checksums).
2. **Док-сайт**
   - `make docs-build` и `make docs-serve` проходят без ошибок.
   - Главная страница — `SSOT.md`, диаграммы рендерятся.
3. **Тесты и покрытие**
   - `pytest -q` зелёный, гейты покрытия выполняются.
4. **Ингест и очередь**
   - `POST /ingest` (любой файл из `demo/`) → `202 Accepted` + заголовки `X-Queue-Depth`, `X-Queue-ETA`, `X-Trace-Id`.
   - При нагрузке/квотах получаем `429` и те же `X-Queue-*` заголовки.
5. **Воркер и реплей**
   - После прогона воркера документ доходит до вердикта.
   - `/replay/{trace_id}` показывает события в порядке: `ingest_received → job_enqueued → job_leased → decision_made`.
6. **Ops-поверхность**
   - `/ops` доступен с админ-токеном; dry-run requeue работает, лимиты и батчи соблюдены.
   - `quarantine-download` защищён.

## Мини-демо (20–30 минут)
1. **Frontdoor.** Загрузите `demo/q4_white_on_white.docx` → `202` + `X-Queue-*`; откройте `/replay/{trace_id}` и покажите объяснение `DOCX_LOW_CONTRAST` и хайлайты.
2. **Backpressure.** Поднимите порог/создайте N запросов → `429 throttled` и `X-Queue-ETA`.
3. **Worker lease.** Покажите логи heartbeat-продлений и защиту от просрочки лиза.
4. **Ops.** Выполните dry-run requeue (с отчётом), затем apply; покажите DLQ/poison-поток и безопасную выгрузку.
5. **SSOT.** Откройте сайт документации (`SSOT.md`), диаграмму async-ingest, разделы `policies/DB/contracts`; покажите `docs_verify` как единственный источник правды.

## Что фиксируем в PR-описании
- «Единая точка истины» = `docs/SSOT.md` + `_ssot.json` + `docs_verify.py`.
- Асинхронный ingest с метриками и заголовками `X-Queue-*`.
- Ops-панель: dry-run/apply requeue, quarantine download.
- Low-contrast DOCX детектор в продовом флоу.
- Миграции: материализация `tenant/trace` + индексы.
- Data Domains & Access Control: `data_domains`, `data_domain_access`, проверки в `/chat/send`, UI `/ops`.
