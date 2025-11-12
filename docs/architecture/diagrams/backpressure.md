# Backpressure & Queue Metrics

## Цель
Собрать взаимодействие `/status`, `GET /ops/queue`, `X-Queue-*` и лимиты `MAX_PENDING_*`.

## Как
Диаграмма показывает snapshot из `jobs`, ответ на `/status`, триггер throttling и Ops UI/queue.

## Результат
Операторы видят, как попасть в `backpressure` и почему надо requeue/limit и какие метрики читать.

```mermaid
graph TD
    Client -->|POST /ingest| Gateway[Gateway]
    Gateway -->|get_backpressure_snapshot| Jobs[jobs table]
    Jobs -->|queue_depth_total| Status[GET /status]
    Jobs -->|queue_depth_by_tenant| OpsQueue[/ops/queue]
    Gateway -->|429 Throttle|
    Gateway -->|audit.ingest_throttled| Audit[audit_log]
    OpsQueue -->|dry_run/apply| OpsUI[/ops UI]
    Status -->|X-Queue-Depth/ETA| Clients
    Note1[(MAX_PENDING_PER_TENANT/GLOBAL)]:::note
    Jobs --> Note1
    class Note1 note
    classDef note fill:#fef3c7,stroke:#fbbf24
```
