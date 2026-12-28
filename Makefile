.PHONY: db computer-image migrate api web test-db test lint smoke

# Docker Desktop's own builder; avoids a stale default buildx builder hanging the build.
BUILDER ?= $(shell docker buildx ls 2>/dev/null | grep -q '^desktop-linux' && echo desktop-linux)

db:            ## Start Postgres + pgvector (Homebrew postgresql@18 if installed, else Docker)
	@if brew list postgresql@18 >/dev/null 2>&1; then brew services start postgresql@18; else docker compose up -d db; fi

computer-image: ## Build the per-user agent computer image
	docker build $(if $(BUILDER),--builder $(BUILDER)) -t pocketsaathi-computer:latest sandbox/computer

migrate:       ## Apply database migrations
	cd services/api && uv run alembic upgrade head

api:           ## Run the backend on :8000
	cd services/api && uv run uvicorn app.main:app --reload --port 8000

web:           ## Run the frontend on :3000
	cd apps/web && pnpm dev

test-db:       ## Create the separate test database (tests migrate it themselves)
	@if brew list postgresql@18 >/dev/null 2>&1; then \
		psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='pocketsaathi_test'" | grep -q 1 \
			|| createdb -O pocketsaathi pocketsaathi_test; \
		psql -d pocketsaathi_test -qc "CREATE EXTENSION IF NOT EXISTS vector"; \
	else \
		docker compose exec -T db sh -c "psql -U pocketsaathi -d postgres -tAc \"SELECT 1 FROM pg_database WHERE datname='pocketsaathi_test'\" | grep -q 1 || createdb -U pocketsaathi pocketsaathi_test; psql -U pocketsaathi -d pocketsaathi_test -qc 'CREATE EXTENSION IF NOT EXISTS vector'"; \
	fi

test: test-db  ## Backend unit tests (on pocketsaathi_test, never the dev database)
	cd services/api && uv run pytest -q

lint:          ## Lint backend and frontend
	cd services/api && uv run ruff check . && uv run ruff format --check .
	cd apps/web && pnpm lint && pnpm exec tsc --noEmit

smoke:         ## Live Sarvam model validation (costs a few API calls)
	cd services/api && uv run python scripts/smoke_sarvam.py
