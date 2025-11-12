# Worker Leasing & Heartbeat

## Цель
Показать, как воркер удерживает lease и обрабатывает ошибочные/poison задачи.

## Как
Диаграмма показывает `lease_job`, `heartbeat`, retry/backoff и пакует `Fail` → `failed_poison`.

## Результат
Инженер понимает, какие поля `jobs` мутируют и какие audit-события важны.

```mermaid
sequenceDiagram
    participant Worker
    participant PG
    participant HeartbeatLoop

    Worker->>PG: SELECT job (pending, run_at <= now)
    PG-->>Worker: job + trace_id, doc_id
    Worker->>PG: UPDATE jobs SET status=leased, leased_until, worker_id
    Worker->>PG: INSERT audit_log (job_leased)
    activate HeartbeatLoop
    HeartbeatLoop->>PG: UPDATE jobs.leased_until (if status=leased)
    HeartbeatLoop-->>Worker: OK (heartbeat)
    HeartbeatLoop->>PG: (if lease lost) raise LeaseLostError
    Worker->>PG: on success → status=completed, leased_until=NULL
    Worker->>PG: on fail/retry → reschedule or failed (attempts, run_at)
    Worker->>PG: on poison → failed_poison, fail_reason, audit job_failed_poison
    deactivate HeartbeatLoop
```
