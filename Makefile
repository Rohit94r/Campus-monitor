# CampusFace Makefile. Later agents' scripts plug into the targets below.
COMPOSE ?= docker compose
BACKEND_VENV ?= apps/backend/.venv
PY ?= $(BACKEND_VENV)/bin/python
BASE_URL ?= http://localhost:8080

.PHONY: help env models up up-compreface up-dev up-all up-prod down logs ps build migrate seed test test-worker setup sizing demo demo-rtsp backup restore retention lint fmt health

help:
	@grep -E '^[a-z-]+:.*?## ' Makefile | awk -F':.*?## ' '{printf "  %-16s %s\n", $$1, $$2}'

env: ## create .env from .env.example with generated secrets (no-op if .env exists)
	@scripts/gen-env.sh

models: ## download YuNet + SFace ONNX models into ./models (infra-owned script)
	@if [ -x scripts/ops/fetch_models.sh ]; then scripts/ops/fetch_models.sh; \
	else echo "scripts/ops/fetch_models.sh not present yet (infra agent)"; exit 1; fi

up: env ## start the default stack (opencv_sface engine)
	$(COMPOSE) up -d --build
up-compreface: env ## default stack + CompreFace (amd64 / VPS)
	$(COMPOSE) --profile compreface up -d --build
up-dev: env ## default stack + mediamtx + mock-streamer
	$(COMPOSE) --profile dev up -d --build
up-all: env ## everything
	$(COMPOSE) --profile compreface --profile dev up -d --build
up-prod: ## production (docker-compose.prod.yml, infra-owned)
	$(COMPOSE) -f docker-compose.yml -f docker-compose.prod.yml up -d --build
down: ## stop the stack (all profiles; volumes kept)
	$(COMPOSE) --profile compreface --profile dev down
build:
	$(COMPOSE) build
logs: ## tail logs (SERVICE=backend to filter)
	$(COMPOSE) logs -f --tail=100 $(SERVICE)
ps:
	$(COMPOSE) --profile compreface --profile dev ps

migrate: ## run alembic upgrade head inside the backend container
	$(COMPOSE) exec backend alembic upgrade head

seed: ## demo users/cameras/enrollment via API (scripts/seed.py, demo-owned)
	BASE_URL=$(BASE_URL) $(PY) scripts/seed.py

test: ## backend unit tests (needs apps/backend/.venv; see README)
	cd apps/backend && .venv/bin/pytest
test-worker:
	cd apps/worker && .venv/bin/pytest
setup: ## first-run local setup (scripts/setup.sh)
	scripts/setup.sh
sizing: ## capacity planning helper (scripts/ops/sizing.py)
	python3 scripts/ops/sizing.py --help
demo: ## end-to-end demo with file:// mock cameras (scripts/demo/run_demo.sh)
	BASE_URL=$(BASE_URL) DEMO_CAMERA_MODE=file scripts/demo/run_demo.sh
demo-rtsp: ## same demo but cameras read real RTSP via mediamtx (needs `make up-dev`)
	BASE_URL=$(BASE_URL) DEMO_CAMERA_MODE=rtsp scripts/demo/run_demo.sh

backup: ## Postgres + MinIO backup (scripts/ops/backup.sh, infra-owned)
	scripts/ops/backup.sh
restore: ## restore: make restore FILE=<backup dir>
	scripts/ops/restore.sh $(FILE)
retention: ## run retention now inside the backend container
	$(COMPOSE) exec backend python -m app.cli run-retention

health:
	@curl -fsS $(BASE_URL)/health && echo

lint:
	cd apps/backend && .venv/bin/ruff check .
fmt:
	cd apps/backend && .venv/bin/ruff format . && .venv/bin/ruff check --fix .
