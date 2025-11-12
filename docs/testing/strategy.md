# Testing strategy

## Цель
Обозначить набор тестов (unit, e2e, coverage) и их границы, чтобы команда знала, когда запускать локально и что покрывается в CI.

## Как
Используем pytest + async fixtures, `tests/unit`, `tests/e2e`, `tests/leshiy`, `tests/worker`; `pytest.ini` нацеливает `asyncio_mode=auto`, `make test-all` запускает полный прогон, `make cov` даёт HTML отчёт.

## Результат
Любая ветка должна пройти `make test-all` (покрытие ≥85%), `ruff`, `black --check`, `mypy services`. E2E-интеграции (`gateway`, `worker`, `svarok`) прогоняются через `tests/e2e`, а smoke/coverage — через `make test-all`.

### Этапы
- `tests/unit`: FastAPI endpoints, queue logic, `docs/runbooks/backpressure_triage.md` покрывает `ops` flows, reason_code (ZW_SEQ, DOCX). Unit-тесты запускаются в CI (см. `.github/workflows/ci.yml`).
- `tests/e2e`: асинхронный ingest (Gateway → Worker → Leshiy), queue requeue, demo flows. Используют `pytest-asyncio` с `AsyncClient`.
- `tests/leshiy`: проверяют DOCX-детекторы (`zero-width`, `docx hidden`, `docx low contrast`). Эти сценарии служат также основой для `docs/guides/extending_detectors.md`.

### Качество
- Покрытие: `pytest --cov-report=html` сохраняет отчет в `htmlcov/`. Гейт требует ≥85% (настроено через `pytest.ini`).
- Static: `ruff check .`, `black . --check`, `mypy services`.
- CI: `.github/workflows/ci.yml` уже запускает `pytest`, `ruff`, `black`, `mypy`.
