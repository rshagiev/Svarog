# Data Handling & Quarantine

## Цель
Описать, как Svarok хранит/переводит документы по статусам, кто имеет доступ к `document_blobs` и как работают DLQ/poison-процессы.

## Как
Фиксируем метрики `quarantine`, `failed_poison`, `duplicate_reingest`, `doc_downloaded`, а также практики triage через Ops и аудиты типа `job_failed_poison`.

## Результат
Операторы знают, где искать подозрительный контент, какие статусы допустимы для скачивания и как команды аудита/triage помогают предотвратить утечки.

### Статусы документов
- `received`: документ принят, `risk_score=0`, job `leshiy_vet` в `pending`.
- `trusted`: reason_code=`CLEAN`, `risk_score<=20`, highlights пусты. Храним metadata и `document_blobs` до момента очистки, `audit_log` содержит `decision_made`.
- `quarantine`: reason_code ∈ {`ZW_SEQ`, `DOCX_VANISH_SYSTEM`, `DOCX_LOW_CONTRAST`, `DOCX_PARSE_BLOCKED`}. Доступ к `document_blobs` только через `/ops/doc/{doc_id}/download` и `X-Admin-Token`. `audit_log` включает `doc_downloaded`.
- `failed` / `failed_poison`: job `jobs.fail_reason` содержит атрибут, audit пишет `job_failed_poison`. Используется для DLQ.

### Quarantine / DLQ / Triage
1. Любой `quarantine` документ фиксируется в `documents`, `highlights`, `explanation`. Некоторым reason_code соответствуют `risk_score≈70-90`.
2. DLQ-обработка (`failed_poison`) запускается при `PoisonJobError` или `DOCX_PARSE_BLOCKED`. `Worker` ставит `status=failed_poison`, `attempts`, `fail_reason`, `audit_log.job_failed_poison`. Контролируется через `/ops/jobs/requeue-failed` (`include_poison=true`).
3. Контроль доступа к файлам: `document_blobs` доступны только через `/ops/doc/{doc_id}/download` (требует `quarantine` или `failed`) и `X-Admin-Token`. Все скачивания логируются `doc_downloaded` (tenant, status).
4. `duplicate_reingest`: Gateway вычисляет SHA256, если документ уже существует — пишет `duplicate_reingest`, повторно ставит job и возвращает `status: rechecking_initiated`. `trace_id` сохраняется, `audit_log` помогает replay.

### Known gaps
- Нет системы retention/archiving для `document_blobs` (остается на roadmap).
- Квоты egress/LLM пока не реализованы: рабочий поток не обращается к внешним LLM, см. `docs/security/policy.md`.
