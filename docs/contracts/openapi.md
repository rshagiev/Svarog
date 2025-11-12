# API Contracts (OpenAPI v1)

## Цель
Фиксировать версии/пороги доступных эндпоинтов и их полей, чтобы фронт или интеграции могли ссылаться на точную спецификацию (`docs/API/openapi-v1.yaml`).

## Как
Список путей в формате `путь + метод + цель` и минимальные примеры запроса/ответа, скриншот из `OpenAPI`.

## Результат
Службы и документация опираются на одну и ту же `OpenAPI`; `scripts/docs_verify.py` сверяет, что перечисленные пути совпадают с тем, что описано в YAML.

| Путь | Методы | Суть | Ключевые поля |
| --- | --- | --- | --- |
| `/health` | `GET` | Проверка состояния узла (Gateway) | `status`, `service`, HTTP `200`. |
| `/ingest` | `POST` | Gateway принимает документ, сохраняет `documents`/`document_blobs`, ставит job `leshiy_vet`. | `tenant_id`, `source`, `mime`, `content_base64`; ответ `status: received`, `trace_id`, `doc_id`, `risk_score`, `highlights`. |

### Примеры
**Запрос:**
```http
POST /ingest HTTP/1.1
Content-Type: application/json
{
  "tenant_id": "demo",
  "source": "cli",
  "mime": "text/plain",
  "content_base64": "SGVsbG8="
}
```
**Ответ:**
```json
{
  "doc_id": "e2f1-...",
  "trace_id": "e2f1-...",
  "status": "received",
  "risk_score": 0,
  "highlights": []
}
```

**Replay (в Svarok Core, отдельно от Gateway YAML).**
```http
GET /replay/{trace_id}
```
Ответ содержит:
```json
{
  "trace_id": "...",
  "document": {"status":"quarantine","reason_code":"ZW_SEQ","highlights":[...]},
  "events": [{"action":"ingest_received","actor":"gateway","created_at":"..."}, ...]
}
```

Подробнее — `docs/API/openapi-v1.yaml`. Проверка: `scripts/docs_verify.py` парсит YAML и сравнивает совокупность путей/методов. Остальные пути (например, `/replay/{trace_id}`, `/ops/*`) описаны в соответствующих разделах (`docs/runbooks`, `docs/ops`, `services/svarok/api.py`).
