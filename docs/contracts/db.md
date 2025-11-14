# DB contracts и миграции 0001-0007

## Цель
Задокументировать текущую схему, индексы и уникальные ограничения, описанные в `alembic/versions/20251111_0001_*`…`0007_*`.

## Как
Для каждой таблицы приводим колонку/индексы/ограничения в JSON-формате, чтобы `scripts/docs_verify.py` мог сравнивать фактическую схему и документацию.

## Результат
Инженеры получают актуальную карту таблиц и индексов; миграции можно сверить с розовой диаграммой в этом файле.

### Таблица `policies`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "key", "type": "TEXT", "nullable": false},
    {"name": "description", "type": "TEXT", "nullable": true},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [
    {"name": "policies_key_key", "columns": ["key"]}
  ],
  "indexes": []
}
```

### Таблица `policy_versions`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "policy_id", "type": "UUID", "nullable": false},
    {"name": "version", "type": "INTEGER", "nullable": false},
    {"name": "is_active", "type": "BOOLEAN", "nullable": false},
    {"name": "body", "type": "JSONB", "nullable": false},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false},
    {"name": "created_by", "type": "TEXT", "nullable": true}
  ],
  "primary_key": ["id"],
  "unique_constraints": [
    {"name": "uq_policy_versions_policy_version", "columns": ["policy_id", "version"]}
  ],
  "indexes": [
    {"name": "ix_policy_versions_policy_active", "columns": ["policy_id", "is_active"]}
  ],
  "foreign_keys": [
    {"name": "policy_versions_policy_id_fkey", "columns": ["policy_id"], "references": ["policies", "id"], "ondelete": "CASCADE"}
  ]
}
```

### Таблица `audit_log`
```json
{
  "columns": [
    {"name": "id", "type": "BIGINT", "nullable": false},
    {"name": "tenant_id", "type": "TEXT", "nullable": false},
    {"name": "actor", "type": "TEXT", "nullable": false},
    {"name": "action", "type": "TEXT", "nullable": false},
    {"name": "obj_type", "type": "TEXT", "nullable": false},
    {"name": "obj_id", "type": "TEXT", "nullable": false},
    {"name": "data", "type": "JSONB", "nullable": false},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [],
  "indexes": [
    {"name": "idx_audit_created_at", "columns": ["created_at"]},
    {"name": "idx_audit_action", "columns": ["action"]}
  ]
}
```

### Таблица `documents`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "tenant_id", "type": "TEXT", "nullable": false},
    {"name": "source", "type": "TEXT", "nullable": false},
    {"name": "mime", "type": "TEXT", "nullable": false},
    {"name": "status", "type": "TEXT", "nullable": false},
    {"name": "risk_score", "type": "INTEGER", "nullable": false},
    {"name": "reason_code", "type": "TEXT", "nullable": true},
    {"name": "explanation", "type": "TEXT", "nullable": true},
    {"name": "highlights", "type": "JSONB", "nullable": false},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [],
  "indexes": [
    {"name": "ix_documents_tenant_id", "columns": ["tenant_id"]},
    {"name": "ix_documents_created_at", "columns": ["created_at"]},
    {"name": "idx_documents_status_created_at", "columns": ["status", "created_at"]}
  ]
}
```

### Таблица `document_blobs`
```json
{
  "columns": [
    {"name": "doc_id", "type": "UUID", "nullable": false},
    {"name": "content", "type": "BYTEA", "nullable": false}
  ],
  "primary_key": ["doc_id"],
  "unique_constraints": [],
  "indexes": []
}
```

### Таблица `jobs`
```json
{
  "columns": [
    {"name": "id", "type": "BIGINT", "nullable": false},
    {"name": "doc_id", "type": "UUID", "nullable": false},
    {"name": "job_type", "type": "TEXT", "nullable": false},
    {"name": "payload", "type": "JSONB", "nullable": false},
    {"name": "tenant_id", "type": "TEXT", "nullable": true},
    {"name": "trace_id", "type": "UUID", "nullable": false},
    {"name": "run_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": true},
    {"name": "leased_until", "type": "TIMESTAMP WITH TIME ZONE", "nullable": true},
    {"name": "worker_id", "type": "TEXT", "nullable": true},
    {"name": "fail_reason", "type": "TEXT", "nullable": true},
    {"name": "status", "type": "TEXT", "nullable": false},
    {"name": "priority", "type": "INTEGER", "nullable": false},
    {"name": "attempts", "type": "INTEGER", "nullable": false},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [
    {"name": "uq_jobs_doc_job_type", "columns": ["doc_id", "job_type"]},
    {"name": "uq_jobs_trace_type", "columns": ["trace_id", "job_type"]}
  ],
  "indexes": [
    {"name": "ix_jobs_status_run_at", "columns": ["status", "run_at"]},
    {"name": "ix_jobs_status_leased_until", "columns": ["status", "leased_until"]},
    {"name": "idx_jobs_status_leased_until", "columns": ["status", "leased_until"]},
    {"name": "idx_jobs_tenant_status_runat", "columns": ["tenant_id", "status", "run_at"]}
  ]
}
```

### Таблица `chat_files`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "owner_actor_id", "type": "UUID", "nullable": false},
    {"name": "data_domain_id", "type": "UUID", "nullable": true},
    {"name": "original_name", "type": "TEXT", "nullable": false},
    {"name": "stored_path", "type": "TEXT", "nullable": false},
    {"name": "mime_type", "type": "TEXT", "nullable": false},
    {"name": "size_bytes", "type": "BIGINT", "nullable": false},
    {"name": "vet_status", "type": "TEXT", "nullable": false},
    {"name": "vet_reason", "type": "TEXT", "nullable": true},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "indexes": [
    {"name": "ix_chat_files_owner_actor_created_at", "columns": ["owner_actor_id", "created_at"]},
    {"name": "ix_chat_files_vet_status", "columns": ["vet_status"]}
  ],
  "foreign_keys": [
    {"name": "chat_files_owner_actor_id_fkey", "columns": ["owner_actor_id"], "references": ["actors", "actor_id"], "ondelete": "CASCADE"},
    {"name": "chat_files_data_domain_id_fkey", "columns": ["data_domain_id"], "references": ["data_domains", "id"], "ondelete": "SET NULL"}
  ],
  "check_constraints": [
    {"name": "ck_chat_files_vet_status", "definition": "vet_status IN ('uploaded','vetted_ok','blocked','error')"}
  ]
}
```

### Таблица `chat_sessions`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "user_id", "type": "UUID", "nullable": false},
    {"name": "title", "type": "TEXT", "nullable": false},
    {"name": "persona_key", "type": "TEXT", "nullable": true},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false},
    {"name": "updated_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false},
    {"name": "last_message_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": true}
  ],
  "primary_key": ["id"],
  "indexes": [
    {"name": "ix_chat_sessions_user_created_at", "columns": ["user_id", "created_at"]}
  ],
  "foreign_keys": [
    {"name": "chat_sessions_user_id_fkey", "columns": ["user_id"], "references": ["users", "id"], "ondelete": "CASCADE"}
  ]
}
```

### Таблица `chat_personas`
```json
{
  "columns": [
    {"name": "key", "type": "TEXT", "nullable": false},
    {"name": "label", "type": "TEXT", "nullable": false},
    {"name": "description", "type": "TEXT", "nullable": true},
    {"name": "system_prompt", "type": "TEXT", "nullable": false},
    {"name": "input_policy_key", "type": "TEXT", "nullable": true},
    {"name": "output_policy_key", "type": "TEXT", "nullable": true},
    {"name": "file_policy_key", "type": "TEXT", "nullable": true},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["key"]
}
```
> `chat_sessions.persona_key` логически ссылается на `chat_personas.key` и определяет, какой системный промт и override-политики будут использованы guard-инструментами и LLM harness.

### Таблица `persona_access`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "actor_id", "type": "UUID", "nullable": false},
    {"name": "persona_key", "type": "TEXT", "nullable": false},
    {"name": "effect", "type": "TEXT", "nullable": false},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [
    {"name": "uq_persona_access_actor_persona", "columns": ["actor_id", "persona_key"]}
  ],
  "indexes": [
    {"name": "ix_persona_access_actor_id", "columns": ["actor_id"]},
    {"name": "ix_persona_access_persona_key", "columns": ["persona_key"]}
  ],
  "foreign_keys": [
    {"name": "persona_access_actor_id_fkey", "columns": ["actor_id"], "references": ["actors", "actor_id"], "ondelete": "CASCADE"},
    {"name": "persona_access_persona_key_fkey", "columns": ["persona_key"], "references": ["chat_personas", "key"], "ondelete": "CASCADE"}
  ],
  "check_constraints": [
    {"name": "ck_persona_access_effect", "definition": "effect = 'allow'"}
  ]
}
```

### Таблица `chat_messages`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "owner_actor_id", "type": "UUID", "nullable": false},
    {"name": "role", "type": "TEXT", "nullable": false},
    {"name": "message_text", "type": "TEXT", "nullable": false},
    {"name": "attachments", "type": "JSONB", "nullable": false},
    {"name": "metadata", "type": "JSONB", "nullable": false},
    {"name": "trace_id", "type": "UUID", "nullable": true},
    {"name": "chat_session_id", "type": "UUID", "nullable": false},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "indexes": [
    {"name": "ix_chat_messages_owner_created_at", "columns": ["owner_actor_id", "created_at"]},
    {"name": "ix_chat_messages_session_created_at", "columns": ["chat_session_id", "created_at"]}
  ],
  "foreign_keys": [
    {"name": "chat_messages_owner_actor_id_fkey", "columns": ["owner_actor_id"], "references": ["actors", "actor_id"], "ondelete": "CASCADE"},
    {"name": "chat_messages_chat_session_id_fkey", "columns": ["chat_session_id"], "references": ["chat_sessions", "id"], "ondelete": "CASCADE"}
  ]
}
```

### Таблица `data_domains`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "key", "type": "TEXT", "nullable": false},
    {"name": "description", "type": "TEXT", "nullable": true},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [
    {"name": "uq_data_domains_key", "columns": ["key"]}
  ]
}
```

### Таблица `data_domain_access`
```json
{
  "columns": [
    {"name": "id", "type": "UUID", "nullable": false},
    {"name": "actor_id", "type": "UUID", "nullable": false},
    {"name": "data_domain_id", "type": "UUID", "nullable": false},
    {"name": "effect", "type": "TEXT", "nullable": false},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [
    {"name": "uq_data_domain_access_actor_domain", "columns": ["actor_id", "data_domain_id"]}
  ],
  "indexes": [
    {"name": "ix_data_domain_access_domain", "columns": ["data_domain_id"]}
  ],
  "foreign_keys": [
    {"name": "data_domain_access_actor_id_fkey", "columns": ["actor_id"], "references": ["actors", "actor_id"], "ondelete": "CASCADE"},
    {"name": "data_domain_access_data_domain_id_fkey", "columns": ["data_domain_id"], "references": ["data_domains", "id"], "ondelete": "CASCADE"}
  ],
  "check_constraints": [
    {"name": "ck_data_domain_access_effect", "definition": "effect = 'allow'"}
  ]
}
```

### Таблица `events_outbox`
```json
{
  "columns": [
    {"name": "id", "type": "BIGINT", "nullable": false},
    {"name": "topic", "type": "TEXT", "nullable": false},
    {"name": "key", "type": "TEXT", "nullable": false},
    {"name": "payload", "type": "JSONB", "nullable": false},
    {"name": "status", "type": "TEXT", "nullable": false},
    {"name": "attempts", "type": "INTEGER", "nullable": false},
    {"name": "next_try_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": true},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [],
  "indexes": [
    {"name": "ix_events_outbox_status", "columns": ["status"]},
    {"name": "ix_events_outbox_topic", "columns": ["topic"]}
  ]
}
```

### Таблица `canary_runs`
```json
{
  "columns": [
    {"name": "id", "type": "BIGINT", "nullable": false},
    {"name": "suite", "type": "TEXT", "nullable": false},
    {"name": "case_id", "type": "TEXT", "nullable": false},
    {"name": "tenant_id", "type": "TEXT", "nullable": false},
    {"name": "result", "type": "TEXT", "nullable": false},
    {"name": "details", "type": "JSONB", "nullable": false},
    {"name": "created_at", "type": "TIMESTAMP WITH TIME ZONE", "nullable": false}
  ],
  "primary_key": ["id"],
  "unique_constraints": [],
  "indexes": [
    {"name": "ix_canary_runs_suite", "columns": ["suite"]},
    {"name": "ix_canary_runs_tenant_id", "columns": ["tenant_id"]},
    {"name": "ix_canary_runs_created_at", "columns": ["created_at"]}
  ]
}
```

### Views и helpers
- `kpi_realtime` (модель `KPI_VIEW_SQL` в `alembic/versions/0002`): сводка ingest/quarantine/p95, используется в `gateway /status`.
- `kpi_jobs_realtime` (модель `alembic/versions/0006_jobs_kpi_views.py`): queued/leased/failed + `pending_oldest_age_sec`.

Все изменения описаны в миграциях `0001..0007`; индекс `idx_jobs_tenant_status_runat` обновляется последним (`0007`).
