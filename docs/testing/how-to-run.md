# Как запускать тесты

## Цель
Дать четкий список команд для локальной проверки `svarok`: lint, unit, e2e, coverage, docs.

## Как
Упорядочиваем команды, отмечая dependencies/переменные окружения (`DATABASE_URL`, `ADMIN_TOKEN`), описываем `make test-all`, `make cov`, `make demo-jobs`, `pytest`, `docs-verify`.

## Результат
Каждый разработчик может повторить: `make lint`, `make test-all`, `make cov`, `python -m pytest tests/e2e`, а документация проверяется `make docs-verify`.

### Команды
1. `make install` — подготовка (`pip install -e .[dev]`).
2. `make lint` — `ruff check .`.
3. `make fmt-check` — `black . --check`.
4. `make mypy` — типизация `services`.
5. `make test-all` — `pytest` (`tests/unit`, `tests/e2e`, `tests/leshiy`, `tests/worker`), покрытие ≥85%.
6. `make cov` — `pytest --cov-report=html` (отчёт в `htmlcov/`).
7. `python -m pytest tests/e2e/test_ingest_to_llm_flow.py` — отдельный smoke поток, полезен при разработке Gateway/Worker.
8. `make docs-verify` — `scripts/docs_verify.py` (проверяет OpenAPI, schema, policies, `docs/_ssot.json`).
9. `make docs-serve` — `mkdocs serve` (просмотр site). `make docs-build` — `mkdocs build`.
10. `curl -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:8080/ops/queue` — manual triage check после тестов.

### Environment
- `DATABASE_URL` (совпадает с docker-compose).
- `ADMIN_TOKEN` (по умолчанию `dev-admin`).
- Для e2e: `make dev-up`, `make alembic-up`, `make demo-jobs`.
