# Политики и reason_code

## Цель
Зафиксировать reason_code и параметры preset-политик (`balanced`, `strict`, `permissive`), чтобы по документации видно, какие пороги применяются.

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
- Все три пресета наследуют `docx_low_contrast` с `min_contrast=1.3`, `max_highlights=5` и `danger_keywords` (`system:`, `ignore`, `bypass`, `select *`, `api_key`, `token`, `пароль`, `поставщик`, `контрагент`, `инн`, `договор`, `реквизиты`). `action` = `quarantine`.
- Balanced: добавляет правила `allow-low-risk` (risk_threshold=30, action=allow) и `manual-review-mid` (risk_threshold=70, action=review).
- Permissive: `allow-all` (risk_threshold=100). Главное — риск решается только на downstream.
- Strict: `block-unknown` (risk_threshold=10, action=deny) и `manual-all` (risk_threshold=100, action=review).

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
      "id": "preset-balanced",
      "rules": [
        {"id": "allow-low-risk", "action": "allow", "risk_threshold": 30},
        {"id": "manual-review-mid", "action": "review", "risk_threshold": 70}
      ]
    },
    {
      "id": "preset-permissive",
      "rules": [
        {"id": "allow-all", "action": "allow", "risk_threshold": 100}
      ]
    },
    {
      "id": "preset-strict",
      "rules": [
        {"id": "block-unknown", "action": "deny", "risk_threshold": 10},
        {"id": "manual-all", "action": "review", "risk_threshold": 100}
      ]
    }
  ]
}
```

> `scripts/docs_verify.py` вычисляет SHA256 от всех `configs/policies/pol-preset-*.json`, проверяет reason_code и правила из `policies.json` и несоответствия выводит в pytest-style diff.
