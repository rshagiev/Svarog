# Changelog

Все заметные изменения в проекте фиксируются в этом файле и следуют формату «Keep a Changelog».

## [0.1.0] - 2025-11-11
### Added
- Стартовый PG-first монорепозиторий на Python 3.11 с FastAPI, SQLAlchemy 2.x, Alembic и PostgreSQL 16, включая базовые настройки логирования и .env шаблон.
- Весь ingestion-поток G1: сервисы `gateway`, `leshiy`, `svarok` и каркасы для остальных FastAPI-сервисов (`zastava`, `privratnik`, `dozor`, `sokol`, `klyuchnik`, `mara`, `malinovka`) с готовыми health/metrics эндпойнтами.
- Инфраструктура разработки: `Makefile`, docker-compose в `infra/compose`, скрипты `scripts/demo_*.py`, сиды `demo/`, а также вспомогательные утилиты (`check_docx_low_contrast`, `dump`, `migrate`).
- Полноценная документация: README, ADR-ы, API скелет, runbooks (demo/backout), threat-model и реестр canary-тегов.
- Конвейер качества: pytest с требованием покрытия ≥85%, конфиги mypy/ruff/black, настройки CI (`.github/workflows/ci.yml`) и примеры e2e-тестов для ingest-потока.
- Конфигурации политик и наблюдения (`configs/`, `docs/canary_tags_registry.json`) плюс база правил детектов (`CLEAN`, `ZW_SEQ`, `DOCX_VANISH_SYSTEM`, `DOCX_LOW_CONTRAST`).
