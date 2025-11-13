# ADR-0011: Pipelines v1 (E3-lite)

## Контекст

- TOOL-GATE умел вызывать один инструмент за раз (прямой `/v1/execute` или `job_router`), поэтому агентные цепочки приходилось реализовывать вне ядра.
- E3-lite подразумевает линейные последовательности инструментов с единым `trace_id`, audit-трассой и привычными лимитами/QPS.
- Ops Surface должен показывать состояние таких цепочек, а Postgres – хранить декларативное описание без полноценного DAG-движка.

## Решение

1. **Хранилище.** Добавлены таблицы `pipelines` (UUID, уникальное `name`, описание, `enabled`, `created_at`) и `pipeline_steps` (UUID, FK → pipeline, `step_order`, `step_name`, `tool_name`, `input_mode ∈ {initial_payload, previous_step_output}`, `created_at`, уникальность `(pipeline_id, step_order)`).
2. **TOOL-GATE API.**
   - `POST /v1/pipelines/{pipeline_name}/execute` принимает `trace_id`, `tenant_id`, `payload` (initial) и `actor_id`.
   - `lookup_pipeline` загружает pipeline + steps; выбрасывает `PipelineNotFound/Disabled/StepsEmpty`.
   - `execute_pipeline` последовательно вызывает шаги через существующий executor, передаёт `initial_payload` либо `previous_step_output`, наследует `trace_id` и прежние лимиты/RBAC.
   - Audit: `pipeline_started`, `pipeline_step_started`, `pipeline_step_completed`, `pipeline_failed`, `pipeline_completed` (плюс стандартные `tool_call_*`).
   - При 403 (RBAC) или падении инструмента пробрасывается соответствующий HTTP-код и `ok=false`, цепочка останавливается.
   - `/status` теперь показывает загруженные pipeline’ы (id, имя, enabled, step_count, created_at).
3. **Canonical audit.** `services/lib/audit_events.py` пополнен новыми экшенами для pipeline-событий.
4. **Gateway Ops Surface.**
   - Admin API только для чтения: `GET /admin/pipelines`, `GET /admin/pipelines/{id}/steps` (RBAC по `X-Admin-Token`).
   - Ops UI отображает список pipeline’ов (имя, UUID, шаги, enable state, описание) и подсказку про `/admin/pipelines/{id}/steps`.
5. **Документация.** README получил чеклист добавления pipeline, runbook `docs/runbooks/toolgate_ops.md` описывает мониторинг/отладку, добавлен ADR.
6. **Тесты.**
   - Unit: загрузка pipeline (positive + ошибки) и executor (один шаг, chaining, failure, RBAC).
   - E2E: `tests/e2e/test_pipeline_flow.py` проверяет двойной `test_echo` + audit-события, `test_ingest_trace_replay.py` расширен проверкой, что `/replay` отображает pipeline_* в верном порядке.

## Последствия

- Миграция `20251116_0001_pipelines.py` обязательна (`make alembic-up`).
- TOOL-GATE держит только линейные цепочки: branching и async fan-out по-прежнему вне скоупа.
- Ops UI демонстрирует состояние pipeline’ов, но CRUD по-прежнему выполняется напрямую (SQL / Alembic seed).
- Новые audit-экшены автоматически попадают в `/replay/{trace_id}`, что гарантирует совместимость с существующими расследованиями.
