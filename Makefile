PYTHON ?= python3.11
ALEMBIC ?= $(PYTHON) -m alembic
COMPOSE_FILE ?= infra/compose/docker-compose.yml
COMPOSE_ENV ?= infra/compose/.env
ENV_FILE ?= .env
M ?= describe-change
GIT_SHA ?= $(shell git rev-parse HEAD)
BUILD_TIME ?= $(shell date -u +"%Y-%m-%dT%H:%M:%SZ")
-include $(COMPOSE_ENV)
-include $(ENV_FILE)
HOST_DATABASE_URL ?= postgresql+psycopg://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@localhost:$(POSTGRES_PORT)/$(POSTGRES_DB)
FAIL_JOB_B64 ?= $(shell python3 -c 'import base64,time;payload=f"system:fail-me-{int(time.time())}";print(base64.b64encode(payload.encode()).decode(), end="")')
PRUNE_ARGS ?=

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
	$(ALEMBIC) revision -m "bootstrap"

alembic-rev:
	$(ALEMBIC) revision --autogenerate -m "$(M)"

alembic-up:
	$(ALEMBIC) upgrade head

alembic-down:
	$(ALEMBIC) downgrade -1

DEV_COMPOSE = GIT_SHA=$(GIT_SHA) BUILD_TIME=$(BUILD_TIME) docker compose \
	$(if $(wildcard $(COMPOSE_ENV)),--env-file $(COMPOSE_ENV),) \
	$(if $(wildcard $(ENV_FILE)),--env-file $(ENV_FILE),) \
	$(if $(wildcard .env.local),--env-file .env.local,) \
	-f $(COMPOSE_FILE)

dev-up:
	$(DEV_COMPOSE) up --build -d

dev-down:
	$(DEV_COMPOSE) down

dev-reload:
	$(DEV_COMPOSE) down
	$(DEV_COMPOSE) up --build -d

gateway-hot:
	PYTHON=$(PYTHON) scripts/dev_gateway_hot.sh

gateway-cold:
	scripts/gateway_cold.sh

# Ollama helpers (for local LLM provider)
OLLAMA_CONTEXT_LENGTH ?= 2048
OLLAMA_KEEP_ALIVE ?= 30s
OLLAMA_KV_CACHE_TYPE ?= q8_0
OLLAMA_MAX_LOADED_MODELS ?= 1
OLLAMA_MAX_QUEUE ?= 32
OLLAMA_MODEL ?= $(SVAROK_LLM_MODEL)

ollama-ps:
	ollama ps

ollama-stop:
	ollama stop $(if $(OLLAMA_MODEL),$(OLLAMA_MODEL),llama3.2)

ollama-serve-low:
	OLLAMA_CONTEXT_LENGTH=$(OLLAMA_CONTEXT_LENGTH) \
	OLLAMA_KEEP_ALIVE=$(OLLAMA_KEEP_ALIVE) \
	OLLAMA_KV_CACHE_TYPE=$(OLLAMA_KV_CACHE_TYPE) \
	OLLAMA_MAX_LOADED_MODELS=$(OLLAMA_MAX_LOADED_MODELS) \
	OLLAMA_MAX_QUEUE=$(OLLAMA_MAX_QUEUE) \
	ollama serve

star:
	scripts/pg_switch.sh start
	$(MAKE) dev-up
	$(MAKE) alembic-up

start: star

stop:
	$(MAKE) dev-down
	scripts/pg_switch.sh stop

db-local:
	scripts/pg_switch.sh init-local

db-sanity:
	scripts/pg_switch.sh sanity

migrate:
	ENV_FILE=$(ENV_FILE) scripts/migrate.sh

dump:
	scripts/dump.sh

seed-demo:
	bash scripts/seed_demo.sh

smoke:
	@bash -c 'set -euo pipefail; VET_SMOKE_CHAOS=0 bash scripts/vet_worker_smoke.sh'
	@bash -c 'set -euo pipefail; bash scripts/demo_data_access_smoke.sh'

smoke-chaos:
	@bash -c 'set -euo pipefail; VET_SMOKE_CHAOS=1 bash scripts/vet_worker_smoke.sh'
	@bash -c 'set -euo pipefail; bash scripts/demo_data_access_smoke.sh'

prune-report:
	python scripts/prune_chat_uploads.py $(PRUNE_ARGS)

prune-apply:
	@if [ "$${PRUNE_CONFIRM:-0}" != "1" ]; then echo "Set PRUNE_CONFIRM=1 to enable prune-apply"; exit 1; fi
	python scripts/prune_chat_uploads.py --apply $(PRUNE_ARGS)

demo-ui:
	open http://localhost:8000/

demo-jobs:
	@echo "↳ Обновляю docker-compose стек..."
	@$(DEV_COMPOSE) up -d --scale worker=1 >/dev/null
	@printf "⌛ Жду готовности gateway"; \
	while ! curl -sf http://localhost:8000/health >/dev/null 2>&1; do printf "."; sleep 1; done; echo ""
	@echo "↳ Накатываю миграции (alembic upgrade head)..."
	@$(MAKE) alembic-up
	@echo "↳ Создаю демо-документ и выставляю задачу в failed..."
	@$(PYTHON) scripts/demo_jobs_seed.py --db-url "$(HOST_DATABASE_URL)"
	@echo "👉 1) Откройте http://localhost:8000/jobs — задача уже в блоке Failed."
	@echo "👉 2) Нажмите Requeue (или выполните: curl -X POST http://localhost:8002/jobs/<job_id>/requeue)."
	@echo "👉 3) Обновите /jobs — запись уйдёт в Pending и worker автоматически доведёт её до completed."

vet-worker-smoke:
	bash scripts/vet_worker_smoke.sh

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

docs-serve:
	mkdocs serve

docs-build:
	mkdocs build

docs-lint:
	python3.11 scripts/docs_links.py

docs-verify:
	python3.11 scripts/docs_verify.py

docs-openapi-check:
	yamllint docs/API/openapi-v1.yaml
	@python3.11 -c "import hashlib, pathlib; path = pathlib.Path('docs/API/openapi-v1.yaml'); print('openapi sha256', hashlib.sha256(path.read_bytes()).hexdigest())"

colima-clean:
	scripts/colima_clean.sh

.PHONY: install lint fmt fmt-check mypy alembic-init alembic-rev alembic-up alembic-down dev-up dev-down dev-reload gateway-hot gateway-cold ollama-ps ollama-stop ollama-serve-low star start stop db-local db-sanity migrate dump seed-demo smoke smoke-chaos prune-report prune-apply demo-ui demo-jobs vet-worker-smoke dashboard-reload diag test test-all cov tag-demo docs-serve docs-build docs-lint docs-verify docs-openapi-check colima-clean
