# Ops Requeue Flow

## Цель
Зафиксировать ожидаемые шаги `dry_run/apply` в `/ops/jobs/requeue-failed` и `ops/job/{id}/requeue`.

## Как
Показываем выборку кандидатов (`statuses`, `tenant`, `since`), переброску job в `pending` и запись аудита.

## Результат
Операторы знают, почему dry-run и apply ведут себя одинаково, и откуда берутся `X-Admin-Token` события.

```mermaid
sequenceDiagram
    participant Operator
    participant Svarok
    participant PG

    Operator->>Svarok: POST /ops/jobs/requeue-failed?dry_run=true
    Svarok->>PG: SELECT jobs WHERE status IN (failed[,_poison]) AND filters
    PG-->>Svarok: matched_count
    Svarok-->>Operator: BatchRequeueDryRunResponse

    Operator->>Svarok: POST /ops/jobs/requeue-failed?dry_run=false
    Svarok->>PG: SELECT jobs FOR UPDATE (skip locked)
    PG-->>Svarok: row batch
    Svarok->>PG: UPDATE jobs → pending, attempts=0, lease=NULL
    Svarok->>PG: INSERT audit job_requeued
    Svarok-->>Operator: BatchRequeueResponse (job_ids, trace_ids)

    Operator->>Svarok: POST /ops/job/{job_id}/requeue
    Svarok->>PG: SELECT job WHERE status IN (pending, leased, failed)
    Svarok->>PG: same update + audit
```
