.PHONY: help install test lint format run seed cleanup-guests lock
.DEFAULT_GOAL := help

# --locked fails if uv.lock does not match pyproject.toml instead of silently updating it.
UV_RUN := uv run --locked

help: ## List available targets
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

install: ## Create .venv with the exact versions from uv.lock
	uv sync --locked

test: ## Run the test suite
	$(UV_RUN) pytest

test-security: ## Run only the tests that name a security requirement (marker sr, #22); needs the database, see `make test-security` in the repo root
	@test -n "$$TEST_DATABASE_URL" || { echo "test-security needs a database (the tagged tests skip without one): run 'make test-security' in the repo root, or set TEST_DATABASE_URL"; exit 1; }
	$(UV_RUN) pytest -m sr

lint: ## Check lint and formatting (no changes)
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .

format: ## Fix lint findings where safe and format the code
	$(UV_RUN) ruff check --fix .
	$(UV_RUN) ruff format .

run: ## Start the API with the variables from .env
	$(UV_RUN) --env-file .env python -m doctorholiday

seed: ## Fill the local database with dev accounts and appointments (needs SEED_DEV_DATA=true in .env)
	$(UV_RUN) --env-file .env python -m doctorholiday.seed

cleanup-guests: ## Erase guest contact data 30 days after the appointment (BR-24; daily job)
	$(UV_RUN) --env-file .env python -m doctorholiday.jobs.guest_cleanup

lock: ## Re-resolve uv.lock after editing pyproject.toml
	uv lock
