# Архитектурная сводка

## Цель
Дать краткий паспорт «Контур ИИ»: как мы защищаем чистую зону от грязной, где дерево очередей и каковы точки входа/выхода данных.

## Как
Через описание слоёв (Gateway → Leshiy → Worker → Svarok Core), диаграммы потоков и ссылки на подробные описания модулей/контрактов.

## Результат
Инженер/аналитик видит, что именно происходит при загрузке документа, какие сервисы отвечают за блокировки/квартины, и где искать детали в документации и коде.

## Контур ИИ
1. **Грязная зона (front door).** `Gateway` — единственная внешняя точка приёма: принимает `POST /ingest`, вычисляет SHA256, записывает `documents`/`document_blobs`, регистрирует аудит `ingest_received` и ставит задачу `leshiy_vet` в очередь `jobs`. При переполнении `MAX_PENDING_*` возвращает `429` с `Retry-After` и `{"status":"throttled"}`; аналогичные события пишутся в `audit_log.ingest_throttled`.
2. **Чистая зона.** `Worker` арендует задачу (pending → leased) с `SELECT ... FOR UPDATE SKIP LOCKED`, дергает `Leshiy` по `POST /vet/{doc_id}`, продлевает lease (`HEARTBEAT_SECONDS`, `LEASE_SECONDS`) и при необходимости переводит job в `failed_poison`. `Leshiy` анализирует текст/DOCX/ZIP с детекторами (zero-width, docx hidden, low-contrast) и пишет `documents` (status/risk/reason_code/explanation/highlights) + `audit_log.decision_made`.
3. **Оркестратор.** `Svarok Core` агрегирует очередь (views `kpi_realtime`, `kpi_jobs_realtime`), доверенные документы, Ops API (`/ops/queue`, `/ops/job/{id}/requeue`, `/ops/jobs/requeue-failed`, `/ops/doc/{doc_id}/download`) и UI `/ops`. Он также хранит политики (`policies` + `policy_versions`) и формирует `replay` по `trace_id`.
4. **Обратная связь.** Все действия фиксируются в `audit_log`, а `GET /replay/{trace_id}` возвращает `document` (reason_code/highlights) + события (ingest, decision, job_requeued). Очередные метрики (`queue_depth_total`, `oldest_pending_age_seconds`, `X-Queue-*`) выходят в `/status`, `/ops` и UI.

## Стандартные rd
- `Gateway`/`Worker`/`Svarok` читают `tenant_id` и `trace_id` из `jobs` (materialized `tenant_id`, explicit `trace_id`).
- Детекторы `zw_seq`, `docx_vanish`, `docx_low_contrast` работают по `configs/policies/pol-preset-*.json`; пороги кладутся в `policies`/`policy_versions` и подхватываются guards/Leshiy.
- Логи аудита содержат `actor`, `action` и `data` с `doc_id`, `trace_id`, `reason_code`, `counts`.

## Ограничения MVP
- Не реализуем универсальный tool-bus, сложный мультимодельный роутинг и прямой доступ к LLM. Интеграции проходят через `Leshiy` → `Worker` → `Svarok`.
- Обработка multi-tenant рисков, egress-политики и сложные кэширования описаны в roadmap (см. `docs/security/policy.md` и `docs/ops/slo.md`).
