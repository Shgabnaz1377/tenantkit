.DEFAULT_GOAL := help

BACKEND := backend
FRONTEND := frontend
VENV := $(BACKEND)/.venv
ifeq ($(OS),Windows_NT)
  PY := $(VENV)/Scripts/python.exe
else
  PY := $(VENV)/bin/python
endif
LOCAL_ENV := DJANGO_DEBUG=1 CELERY_TASK_ALWAYS_EAGER=1

.PHONY: help env up down logs seed shell install install-backend install-frontend \
	migrate seed-local dev-backend dev-frontend test test-backend test-frontend lint fmt build

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-18s %s\n", $$1, $$2}'

# --- Docker ------------------------------------------------------------------

env: ## Create .env from .env.example if it does not exist
	@test -f .env || cp .env.example .env

up: env ## Build and start the whole stack (http://localhost:8080)
	docker compose up --build -d

down: ## Stop the stack
	docker compose down

logs: ## Follow logs of all services
	docker compose logs -f

seed: ## Load demo tenants and users into the running stack
	docker compose exec backend python manage.py seed_demo

shell: ## Django shell inside the backend container
	docker compose exec backend python manage.py shell

# --- Local development (no Docker; SQLite, Celery tasks run inline) ----------

install: install-backend install-frontend ## Install backend and frontend dependencies

install-backend:
	python -m venv $(VENV)
	$(PY) -m pip install -r $(BACKEND)/requirements-dev.txt

install-frontend:
	cd $(FRONTEND) && npm ci

migrate: ## Apply migrations to the local SQLite database
	cd $(BACKEND) && $(LOCAL_ENV) ../$(PY) manage.py migrate

seed-local: migrate ## Load demo data into the local SQLite database
	cd $(BACKEND) && $(LOCAL_ENV) ../$(PY) manage.py seed_demo

dev-backend: ## Run Django on :8000
	cd $(BACKEND) && $(LOCAL_ENV) ../$(PY) manage.py runserver 8000

dev-frontend: ## Run Vite on :5173 (proxies /api to :8000)
	cd $(FRONTEND) && npm run dev

# --- Quality -----------------------------------------------------------------

test: test-backend test-frontend ## Run all tests

test-backend:
	cd $(BACKEND) && ../$(PY) -m pytest --cov

test-frontend:
	cd $(FRONTEND) && npm test

lint: ## Ruff (backend) + ESLint and Prettier (frontend)
	cd $(BACKEND) && ../$(PY) -m ruff check . && ../$(PY) -m ruff format --check .
	cd $(FRONTEND) && npm run lint

fmt: ## Auto-format and fix lint where possible
	cd $(BACKEND) && ../$(PY) -m ruff format . && ../$(PY) -m ruff check --fix .
	cd $(FRONTEND) && npm run format

build: ## Production build of the frontend
	cd $(FRONTEND) && npm run build
