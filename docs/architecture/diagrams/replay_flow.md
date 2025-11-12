# Replay Flow

## Цель
Показать, какие таблицы и события компонуются в `/replay/{trace_id}`.

## Как
Диаграмма объединяет `jobs`, `documents` и `audit_log` по `trace_id`/`doc_id`.

## Результат
Понятно, что трассировка собирается не только из логов, но и из документа и подсветок.

```mermaid
sequenceDiagram
    participant Client
    participant Svarok
    participant PG

    Client->>Svarok: GET /replay/{trace_id}
    Svarok->>PG: SELECT latest jobs.doc_id WHERE trace_id
    PG-->>Svarok: doc_id
    Svarok->>PG: SELECT document (status, reason_code, highlights)
    Svarok->>PG: SELECT audit_log ORDER BY created_at WHERE obj_id=trace_id
    PG-->>Svarok: document + events
    Svarok-->>Client: ReplayResponse (document + events)
```
