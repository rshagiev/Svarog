# ADR-0006 — TOOL-GATE dispatcher

## Статус
Accepted — 2025-11-12

## Контекст
- Worker напрямую обращался к `leshiy`, что делало его завязанным на конкретный инструмент и не позволяло централизованно управлять лимитами/аудитом.
- Реестр инструментов находился «в коде», поэтому при добавлении нового endpoint приходилось катить worker.
- Нет единой точки для метрик, токенов и retry-политик инструментов, а поток `leshiy_vet` нельзя менять без простоя.

## Решение
Вводим сервис **TOOL-GATE** (FastAPI) и таблицу `tools`, которая описывает все инструменты:

| column             | notes                                                                    |
|--------------------|--------------------------------------------------------------------------|
| `name`             | primary key, используется в API `/v1/execute`                            |
| `endpoint_url`     | шаблон URL (например `http://leshiy:80/vet/{doc_id}`)                     |
| `http_method`      | HTTP метод (по умолчанию POST)                                           |
| `request_schema`   | JSON Schema для payload (опционально)                                   |
| `timeout_ms`       | таймаут вызова                                                           |
| `max_retries`      | количество повторов, `retry_backoff_ms` отвечает за экспоненциальный backoff |
| `max_concurrency`  | лимит одновременных вызовов (0 = без ограничения)                        |
| `qps_limit`        | token-bucket QPS (0 = без ограничения)                                   |
| `enabled`          | флаг активации инструмента                                               |
| `created_at/updated_at` | ведутся триггером `tools_set_updated_at`                            |

API TOOL-GATE:

```
POST /v1/execute
Headers: X-Service-Token == TOOLGATE_TOKEN
Body: {
  "tool_name": "...",
  "actor_id": "...",
  "trace_id": "...",
  "tenant_id": "...",
  "payload": {...}
}

Ответ:
{
  "ok": true|false,
  "tool_name": "...",
  "status_code": 200,
  "latency_ms": 42,
  "data": {...} | null,
  "error": "..." | null
}
```

Поведение:
- По `tool_name` вытягиваем запись из таблицы (in-proc cache c TTL=10s и инвалидизацией по `updated_at`).
- Перед валидацией payload проверяем `tool_permissions`: отсутствие записи или `deny` → `403 permission_denied` + событие `tool_call_denied`. `actor_id` обязателен.
- Валидируем payload через `fastjsonschema` (кешируем компиляцию на `tool_name@updated_at`).
- Лимиты: token-bucket (QPS) + счётчик inflight (max_concurrency), оба с ENV fallback (`TOOL_QPS_DEFAULT`, `TOOL_CONCURRENCY_DEFAULT`). Нарушение → `429 {"error":"rate_limited","reason":"qps|concurrency"}`.
- Вызов инструмента — `httpx` с заголовками `X-Trace-Id`, `X-Tenant-Id`, `X-Service-Token` (TOOL_INTERNAL_TOKEN). Повторяем до `max_retries`.
- Аудит: `tool_call_started`, затем `tool_call_completed` или `tool_call_failed` с полями `tool_name`, `tenant_id`, `trace_id`, `status_code`, `latency_ms`, `error`, `attempts` и `actor_id`; при отказе по правам пишем `tool_call_denied`.
- Метрики `/status`: per-tool `inflight`, лимиты, `last_updated_at`, `calls_ok`, `calls_err`, `p95_ms`.

Worker теперь обращается только к TOOL-GATE (`TOOLGATE_URL/v1/execute`). Payload `{doc_id, tenant_id, actor...}` проксируется к инструменту; retry/poison логика осталась прежней. Все события `tool_call_*` появляются в `/replay`.

## Альтернативы
1. **Оставить прямой вызов инструментов из worker.** Не решает централизованный аудит/лимиты; любое изменение инструмента требует деплой worker.
2. **Встроить реестр в gateway.** Всё равно потребовался бы отдельный диспетчер вызывающий инструменты, но gateway уже нагружен ingest UI и не подходит под требования low-latency.

## Последствия
Плюсы:
- Единственное место для токенов, лимитов, retry/backoff и аудита всех инструментов.
- Cache + JSON Schema позволяют эволюционировать контракты без рестартов worker.
- Метрики и `/status` сразу показывают QPS/inflight/p95.

Минусы / риски:
- Появился дополнительный hop: latency увеличивается на RTT TOOL-GATE. Нужен мониторинг p95 и health-check.
- TOOL-GATE сам становится SPOF для всех инструментов → обязательно healthcheck, compose и алерты.
- Требуется миграция `tools` и seed `leshiy_vet` перед запуском worker.
