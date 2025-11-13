# ADR-0007 — RBAC для TOOL-GATE

## Контекст
- TOOL-GATE v3 обеспечивал ретраи и лимиты, но любой сервис с `TOOLGATE_TOKEN` мог вызвать любой инструмент, в том числе экспериментальные, что размывало security boundary между сервисами.
- audit-log фиксировал только `tool_name`/`tenant_id`, без связи с конкретным актором, поэтому расследовать ошибочные вызовы было сложно и нарушался principle of least privilege.
- Требуется сохранить обратную совместимость c `leshiy_vet`, но при этом ограничить доступ к новым инструментам и дать трассировку по актору.

## Решение
Вводятся таблицы `actors` и `tool_permissions`:

```
actors(
  actor_id   UUID primary key,
  actor_type TEXT check ('human'|'service'|'integration'),
  display_name TEXT,
  created_at timestamptz default now()
)

tool_permissions(
  id bigserial primary key,
  actor_id uuid references actors(actor_id) on delete cascade,
  tool_name text references tools(name) on delete cascade,
  effect text check ('allow','deny'),
  created_at timestamptz default now(),
  unique(actor_id, tool_name)
)
```

API `/v1/execute` теперь требует поле `actor_id` (UUID). TOOL-GATE перед вызовом инструмента выполняет SQL:

```
SELECT effect
FROM tool_permissions
WHERE actor_id = :actor_id AND tool_name = :tool_name;
```

Правило оценки: нет записей → запрет; приоритет deny; allow разрешает вызов. Результат кеширован не нужен, т.к. запрос быстрый и использует точечный индекс.

Формат отказа единый:

```json
{
  "ok": false,
  "tool_name": "...",
  "error": "permission_denied",
  "status_code": 403
}
```

Аудит пополнен событием `tool_call_denied` с `actor_id` и `reason=permission_denied`. События `tool_call_started/completed/failed` теперь также несут `actor_id`, что обеспечивает end-to-end трассировку.

## Последствия
- Worker получает новый ENV `WORKER_ACTOR_ID` (по умолчанию demo-actor) и прокидывает `actor_id` в каждый запрос. При наличии актёра в job payload используется его `actor_id`, сохраняя поведение потоков leshiy.
- Для демонстраций создаётся сервисный актор `Demo Admin`, которому выданы allow на `leshiy_vet` и `test_echo`.
- Любой новый инструмент требует двух шагов: запись в `tools` и выдача права через `tool_permissions`.
- Ошибочный вызов без прав завершится явным 403 и попадёт в аудит, что упрощает расследования и позволяет строить алерты по `tool_call_denied`.
