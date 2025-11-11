PYTHON ?= python3
COMPOSE_FILE ?= infra/compose/docker-compose.yml
COMPOSE_ENV ?= infra/compose/.env
ENV_FILE ?= .env
M ?= describe-change
GIT_SHA ?= $(shell git rev-parse HEAD)
BUILD_TIME ?= $(shell date -u +"%Y-%m-%dT%H:%M:%SZ")

install:
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e .[dev]

lint:
	ruff check .

fmt:
	black .

fmt-check:
	black . --check

mypy:
	mypy services

alembic-init:
	alembic revision -m "bootstrap"

alembic-rev:
	alembic revision --autogenerate -m "$(M)"

alembic-up:
	alembic upgrade head

alembic-down:
	alembic downgrade -1

DEV_COMPOSE = GIT_SHA=$(GIT_SHA) BUILD_TIME=$(BUILD_TIME) docker compose --env-file $(COMPOSE_ENV) -f $(COMPOSE_FILE)

dev-up:
	$(DEV_COMPOSE) up --build -d

dev-down:
	$(DEV_COMPOSE) down

dev-reload:
	$(DEV_COMPOSE) down
	$(DEV_COMPOSE) up --build -d

migrate:
	ENV_FILE=$(ENV_FILE) scripts/migrate.sh

dump:
	scripts/dump.sh

seed-demo:
	bash scripts/seed_demo.sh

smoke:
	$(MAKE) dev-up
	$(MAKE) alembic-up
	$(MAKE) seed-demo
	curl -s http://localhost:8000/status

demo-ui:
	open http://localhost:8000/

dashboard-reload:
	$(MAKE) dev-reload
	open http://localhost:8000/

diag:
	$(PYTHON) scripts/show_cluster_health.py

test:
	pytest -q

test-all:
	pytest

cov:
	pytest --cov-report=html

tag-demo:
	git tag v0.1.0-demo
	git push origin v0.1.0-demo

.PHONY: install lint fmt fmt-check mypy alembic-init alembic-rev alembic-up alembic-down dev-up dev-down dev-reload migrate dump seed-demo smoke demo-ui dashboard-reload diag test test-all cov tag-demo
