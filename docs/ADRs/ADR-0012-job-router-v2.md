# ADR-0012 — Job Router v2 (tool + pipeline)

## Контекст
- В v1 маршрутизатор `job_tool_router` умел указывать только `tool_name`, поэтому любое сложное ветвление приходилось реализовывать внутри инструмента или вручную редактировать цепочки задач.
- После появления pipelines v1 (`pipelines`, `pipeline_steps`, executor в TOOL-GATE) мы хотим перенести orchestration на уровень job router, но worker и API `/v1/jobs/execute` должны остаться неизменными.

## Решение
- Таблица `job_tool_router` расширена полями `route_kind` (`tool` \| `pipeline`) и `pipeline_name`; `tool_name` стал nullable. Чек‑констрейнты гарантируют, что для tool-route задан `tool_name`, а для pipeline-route — `pipeline_name`.
- `/v1/jobs/execute` теперь:
  - резолвит маршрут через `route_kind`,
  - кэш инструмента используется только для `route_kind=tool`,
  - для `route_kind=pipeline` вызывается pipeline executor c тем же `trace_id`/`actor_id`, а в ответ добавляются `route_kind`, `pipeline_name`, `pipeline_result` и финальный `data`.
- Admin API `/admin/job-routes` и Ops UI показывают `route_kind` и целевой объект; PATCH позволяет переключать режим без SQL.
- Audit (`job_route_*`, `pipeline_*`, `tool_call_*`) пишет `route_kind`, `tool_name`, `pipeline_name`, поэтому `/replay/<trace>` отражает весь сценарий в одном trace.

## Последствия
- Миграция `20251117_0001` требует переезда БД (новые столбцы + чек‑констрейнты). Downgrade удаляет pipeline-маршруты.
- Нету breaking change для worker: он по-прежнему вызывает `/v1/jobs/execute` и принимает unified payload.
- `/status` и Ops UI дают единый инвентарь job routes → легко видеть, какой job_type уже переведён на pipeline.
