# ADR-0010: Svarok Ops Surface v1

## Контекст

- RBAC (`actors`, `tool_permissions`) и маршрутизация `job_tool_router` обслуживаются напрямую через SQL. Это безопасно только для core-команды и замедляет операции (ручные скрипты, psql в проде, отсутствие аудита).
- TOOL-GATE уже применяет RBAC и job router (ADR-0007/0008), а worker вызывает только `/v1/jobs/execute`. Не хватает верхнего слоя, чтобы операторы без доступа в БД могли управлять идентичностями/маршрутами.
- Coverage >90% и стабильные пайплайны запрещают модифицировать worker/toolgate прямо сейчас; нужно добавить слой управления поверх Gateway.

## Решение

1. В Gateway добавлен `SVAROK_ADMIN_TOKEN` и helper `ensure_admin(request)` для всех `/admin/*` ручек. Аутентификация по `X-Admin-Token`, неверный токен → 403 с `reason=invalid_admin_token`.
2. Новый admin API (FastAPI) покрывает CRUD для:
   - `/admin/actors`: сервисные/человеческие/интеграционные акторы с пагинацией и UUID генерацией на стороне сервиса.
   - `/admin/tool-permissions`: выдача allow/deny на зарегистрированные инструменты, защита от дубликатов.
   - `/admin/job-routes`: управление `job_type → tool_name`, включая toggle `enabled`.
   - `/admin/health`: lightweight DB probe + счётчик зарегистрированных tools.
3. Все операции логируются в `audit_log` (`admin_*` события содержат admin actor и целевой объект) и используют существующий SQLAlchemy session layer.
4. Docker Compose/README/runbooks документируют токен, стандартный ops-flow (actor → permission → route) и curl-примеры.

## Скоуп

- Только внутренние операции (operators/infra). Нет UI и нет делегирования прав между разными админами: существует один admin token.
- Worker/TOOL-GATE/ingest пайплайны не меняются. Admin API живёт в Gateway и обслуживает POST/GET PATCH DELETE запросы поверх тех же таблиц.
- Health/status для Gateway вне скоупа (кроме `/admin/health`), public API не затронут.

## Дальнейшая работа

- Разделить админов на роли (read-only vs. write) или завести отдельные сервисные акторы вместо токена.
- Построить web-UI поверх `/admin/*` для самообслуживания ops и светить audit-ивенты в наблюдаемость.
- Увязывать admin-операции с tenant контекстом / change requests, плюс автоматизировать onboarding новых инструментов (bulk flows).
