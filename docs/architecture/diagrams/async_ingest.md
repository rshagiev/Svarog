# Async Ingest Flow

## Цель
Показать, как Gateway превращает HTTP-запрос в асинхронную задачу и резолюцию в базе.

## Как
Диаграмма демонстрирует вставки в `documents`, `document_blobs`, `jobs`, `audit_log` и связь с worker.

## Результат
Понятно, почему клиент получает 202, а решение появляется позже поражая `trace_id`.

```mermaid
sequenceDiagram
    participant Client
    participant Gateway
    participant PG
    participant Worker
    participant Leshiy

    Client->>Gateway: POST /ingest (tenant, file)
    Gateway->>PG: insert document, blob, audit.ingest_received
    Gateway->>PG: insert/refresh jobs(leshiy_vet)
    Gateway-->>Client: 202 Accepted + trace_id
    Worker->>PG: lease job (SKIP LOCKED, pending → leased)
    Worker->>Leshiy: POST /vet/{doc_id}
    Leshiy->>PG: update documents.status/risk/reason_code/highlights + audit.decision_made
    Worker->>PG: mark job completed/failed/failed_poison
```
