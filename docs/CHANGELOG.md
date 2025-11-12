# Документация и СSoT: Changelog

## [Unreleased]
- Применены ADR 0001..0005: описаны границы `Контур ИИ`, эволюция async-ingest, backpressure/ops, queue-метрики и контроль reason_code (см. `docs/ADRs/ADR-0001*` ... `ADR-0005*`).
- `docs/architecture/*`, `docs/contracts/*`, `docs/security/*`, `docs/ops/*`, `docs/runbooks/*` и `docs/testing/*` обновлены согласно текущему состоянию кода и политик, чтобы соответствовать SSoT-паспортам `docs/SSOT.md` и `_ssot.json`.
- Добавлен валидатор `scripts/docs_verify.py` и CI `docs.yml`, которые проверяют OpenAPI, схемы, policies и SSOT-мета на PR.
- `Makefile`/`Make` цели (`docs-serve`, `docs-build`, `docs-verify`, `docs-lint`, `docs-openapi-check`) + `pyproject` extras позволяют воспроизвести сайт и автоматику локально.

## [2025-11-12]
- Архитектура описывает Async Ingest (Gateway → Jobs → Worker → Leshiy), Leasing, Replay, Backpressure, Ops/console и Detectors (ZW_SEQ, DOCX_VANISH_SYSTEM, DOCX_LOW_CONTRAST).
- Контракты фиксируют OpenAPI, DB-модель (documents, jobs, audits, kpi views), события (`audit_log` actions) и параметры политик (`configs/policies`).
- Безопасность закрепляет RBAC (`ADMIN_TOKEN`, `X-Admin-Token`), quarantine/DLQ-процессы и data-handling.
- Runbooks и Guides показывают demo flow, backpressure triage, локальный dev, deployment stack и как расширить детекторы.
