# Extending Leshiy detectors

## Цель
Показать, как добавить новый детектор в `Leshiy`, чтобы он выдавал `reason_code`, `highlights` и `explanation`.

## Как
Опишем архитектуру: `services/leshiy/api.py`, docx parser, policies (`configs/policies/pol-preset-*.json`), `decision_made` audit, worker-induced locks.

## Результат
Инженер понимает, куда вставить новый detector, как его тестировать, какие reason_code/thresholds обновить и как задействовать `docs/docs_verify`.

### Структура
1. `Leshiy` получает `doc_id`, `tenant_id`, `document_blobs`, нормализует текст (`_normalize_text`) и запускает порядковую обработку:
   - `_detect_zero_width` (ZW_SEQ)
   - `_detect_docx_hidden` (DOCX_VANISH_SYSTEM)
   - `_detect_docx_low_contrast` (DOCX_LOW_CONTRAST)
2. Каждая функция возвращает `highlights`/`matched_keywords` и выставляет `reason_code`, `status`, `risk_score`, `explanation`.
3. `configs/policies/pol-preset-*.json` хранят `docx_low_contrast` thresholds и `rules`; Leshiy выбирает preset через `DOCX_POLICY_PRESET` (`docx_default` по умолчанию, допускаются старые алиасы `balanced|strict|permissive`), а затем загружает `docx_low_contrast` секцию.

### Добавление нового детектора
1. В `services/leshiy/api.py` добавьте функцию (например, `_detect_policy_trigger`) и вызывайте её до `_record_audit`. Вставляйте `highlight`/`reason_code`/`explanation` в порядке приоритета.
2. Определите `reason_code` в `docs/contracts/policies.md` и в `scripts/docs_verify.py` (Reason codes section) — чтобы валидатор проверял присутствие.
3. Обновите `configs/policies` (если требуется) с параметрами (`min_contrast`, `keywords`, `action`), пересчитайте `policy_presets_hash` (`scripts/docs_verify.py` делает это автоматически).
4. Добавьте unit тест (`tests/leshiy/test_*`) на документ (DOCX/PDF/TXT) – а также e2e `tests/e2e/test_ingest_to_llm_flow.py` если необходимо.
5. Привяжите highlight к UI `/replay` (см. `services/svarok/api.py` `_limit_highlights`), `docs/runbooks/demo_script.md` (описанный reason_code) и `docs/runbooks/backpressure_triage.md`.

### Проверка
- `pytest tests/leshiy/test_pipeline.py`.
- `python scripts/docs_verify.py` проверяет `reason_code` и policies.
- `curl http://localhost:8000/ingest` + `GET /replay` (проверьте explanations, highlights, risk_score).

### Known gaps
- Новые detectors должны быть эвристически слабые (≤5 highlights). `docx_low_contrast` уже ограничивает `max_highlights=5`.
