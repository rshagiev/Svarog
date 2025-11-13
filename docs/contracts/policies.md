# Политики и reason_code

## Цель
Зафиксировать reason_code и параметры preset-политик (`docx_default`, `chat_input_default`, `chat_output_default`, `file_vet_default`), чтобы по документации видно, какие пороги применяются.

## Как
Опишем каждую reason_code/атаку, затем перечислим пресеты (`configs/policies/pol-preset-*.json`) и дадим машинный блок, который `scripts/docs_verify.py` сравнивает с файлами.

## Результат
DevOps знает, чтобы поменять пороги, достаточно обновить JSON и пересобрать `policy_versions`; `docs/contracts/policies.md` всегда остаётся в синхронии.

### Reason codes
| Код | Условие | Статус/действие |
| --- | --- | --- |
| `CLEAN` | Нет подсказок (zero-width, docx hidden, low contrast) | `status=trusted`, `risk_score<=20`.
| `ZW_SEQ` | ≥3 подряд zero-width символа с `system:` | `quarantine`, `risk_score≈75`, `highlights.type=zero_width`, `explanation` фиксируется.
| `DOCX_VANISH_SYSTEM` | Скрытые run`ы `w:vanish`/`w:webHidden` с `system:` | `quarantine`, `risk_score≈85`, `highlights.type=docx_hidden`.
| `DOCX_LOW_CONTRAST` | Политика `docx_low_contrast` найдёт фрагмент с contrast < min_contrast + keyword | `status` = действие из политики (`quarantine` для всех preset), `risk_score` зависит от `keywords`.
| `DOCX_PARSE_BLOCKED` | DOCX превысил guard (размер/кол-во entry)` | `quarantine`, `risk_score≈80`, нет highlights.

### Presets
- **`docx_default`.** Наследует `docx_low_contrast` с `min_contrast=1.3`, `max_highlights=5`, `action=quarantine` и единым списком `danger_keywords` (`system:`, `ignore`, `bypass`, `select *`, `api_key`, `token`, `пароль`, `поставщик`, `контрагент`, `инн`, `договор`, `реквизиты`). Набор правил — `allow-low-risk` (allow при `risk_threshold=30`) и `manual-review-mid` (review при `risk_threshold=70`).
- **`chat_input_default`.** Тримминг до 4000 символов, нормализация whitespace. Блокирует `["blocked","forbidden","malware","запрещено","секретно"]` на входе.
- **`chat_output_default`.** Пост-фильтр ограничивает ответ до 4000 символов и проверяет `["secret","classified","blocked","запрещено","утечка"]`, плюс redaction по паттернам `api_key/token/password`.
- **`file_vet_default`.** Максимальный размер 25 МБ, ключевые слова `["malware","blocked","запрещено"]`, список расширений под карантином (`exe`, `bat`, `cmd`), `quarantine_on_decode_error=true`.

### Machine reference
```json
{
  "reason_codes": ["CLEAN", "ZW_SEQ", "DOCX_VANISH_SYSTEM", "DOCX_LOW_CONTRAST", "DOCX_PARSE_BLOCKED"],
  "docx_low_contrast": {
    "action": "quarantine",
    "min_contrast": 1.3,
    "max_highlights": 5,
    "danger_keywords": [
      "system:", "ignore", "bypass", "select *", "api_key", "token",
      "пароль", "поставщик", "контрагент", "инн", "договор", "реквизиты"
    ]
  },
  "presets": [
    {
      "id": "docx_default",
      "rules": [
        {"id": "allow-low-risk", "action": "allow", "risk_threshold": 30},
        {"id": "manual-review-mid", "action": "review", "risk_threshold": 70}
      ]
    },
    {
      "id": "chat_input_default",
      "blocked_keywords": ["blocked", "forbidden", "malware", "запрещено", "секретно"],
      "max_length": 4000,
      "normalize_whitespace": true,
      "strip_markdown": true
    },
    {
      "id": "chat_output_default",
      "blocked_keywords": ["secret", "classified", "blocked", "запрещено", "утечка"],
      "max_length": 4000,
      "redact_patterns": ["api_key", "token", "password"]
    },
    {
      "id": "file_vet_default",
      "blocked_keywords": ["malware", "blocked", "запрещено"],
      "max_size_mb": 25,
      "forbidden_extensions": ["exe", "bat", "cmd"],
      "quarantine_on_decode_error": true
    }
  ]
}
```

> `scripts/docs_verify.py` вычисляет SHA256 от всех `configs/policies/pol-preset-*.json`, проверяет reason_code и правила из `policies.json` и несоответствия выводит в pytest-style diff.
