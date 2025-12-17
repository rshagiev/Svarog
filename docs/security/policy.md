# Политическая безопасность и RBAC

## Цель
Описать контексты, в которых действуют `ADMIN_TOKEN`, политики `policy_versions`, `X-Admin-Token` и что делать с egress.

## Как
Рассмотрим негоскрипты: admin-токен для `/ops`, подписанные `configs/policies`, ограничение доступа к `document_blobs`, `quarantine` и возможные egress-политики на будущее.

## Результат
Лицо, отвечающее за безопасность, знает, какие периметры охраняются кодом и какие части инфраструктуры надо усилить при переходе к production.

### ADMIN_TOKEN & RBAC
- `ADMIN_TOKEN` (по умолчанию `dev-admin`) лежит в `.env`/Compose и прокидывается в `svarok`/`gateway`. Он обязателен для всех `/ops/*` и `/ops` UI (`Depends(_require_admin)`).
- `X-Admin-Token` рассматривается как фактический `RBAC`-контрол: отсутствующий/неверный токен → `403 forbidden`. Нет других ролей или JWT; токен считается секретом проекта.
- CLI/ops-скрипты используют `curl -H "X-Admin-Token: $ADMIN_TOKEN" ...` или `make demo-jobs` запускает `demo` workflow, не хранящий дополнительного токена.

### Политики / подписки
- Файлы `configs/policies/pol-preset-*.json` включают `docx_low_contrast`, `rules` (actions/risk_threshold) и список `danger_keywords`. При запуске `Leshiy`/guard-инструменты выбирают `DOCX_POLICY_PRESET`, `CHAT_INPUT_POLICY_PRESET`, `CHAT_OUTPUT_POLICY_PRESET`, `FILE_VET_POLICY_PRESET` (ключи вроде `docx_default`, `chat_input_default`). Значение берётся из БД; если записей нет, используется локальный JSON.
- В `Svarok` политики сохраняются в `policies` + `policy_versions` (UUID PK, `is_active` флаг). Новые версии должны подписываться (поля `created_by` и CI-подпись в файле). Admin API `/admin/policies`/`/admin/policies/{id}/activate` логируют события `policy_version_activated` в `audit_log`.

### Ограничение доступа к контенту
- `document_blobs` доступны только через `GET /ops/doc/{doc_id}/download` (требует `quarantine|failed`). Все другие сервисы читают результат из `documents` + `highlights`.
- `audit_log` содержит только метаданные (без контента). `examples` в `decision_made` ограничены первыми 5 highlight'ами.

### Data domains & chat/files
- Таблица `data_domains` задаёт именованные домены (`generic`, `accounting`, `hr`, `security`). `chat_files.data_domain_id` ссылается на домен, который указывает владелец в `/chat/upload` (`data_domain_key` параметр, по умолчанию `generic`).
- Допуск оформляется через `data_domain_access`: только `effect=allow`, пары actor ↔ domain уникальны. Админ API: `GET/POST /admin/data-domains`, `GET/POST/DELETE /admin/data-access`.
- `/chat/send` собирает домены всех вложений и сверяет `data_domain_access`. Если хотя бы одного `allow` нет, пайплайн не стартует, в ответе `{"reason":"data_access_denied"}`, а в `audit_log` появляются события `data_domain_access_denied`. Успешная проверка логирует `data_domain_access_granted` (domains[], file_ids[]), чтобы `/replay` показывал, какой домен был одобрен.
- `/ops` выводит текущие домены и биндинги, чтобы операторы могли быстро показать заказчику, кто имеет доступ к бухгалтерским/HR файлам.

### Еgress / Roadmap
- В MVP `Leshiy` не вызывает внешние LLM напрямую; выгрузка заранее задана (см. `docs/guides/extending_detectors.md`).
- Планируется: egress-политики (источники/целевые LLM) → отдельный таск, пока `worker` обращается только к `Leshiy`.
