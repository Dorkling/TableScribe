.PHONY: check test fixtures dev fmt up down logs seed

check:
	uv run ruff check .
	uv run ruff format --check .
	uv run pytest -m "not integration"

test:
	uv run pytest -m "not integration"

fixtures:
	uv run python tests/make_fixtures.py

dev:
	uv run uvicorn tablescribe.app:create_app --factory --reload

fmt:
	uv run ruff format .
	uv run ruff check --fix .

# ---- deployment (Docker) ----
up:                 ## build + start api and worker (http://localhost:8000)
	docker compose up --build -d
	@echo "TableScribe running at http://localhost:8000  (token from your .env)"

down:               ## stop the stack
	docker compose down

logs:               ## tail logs
	docker compose logs -f

seed:               ## create a demo campaign + roster against a running server
	uv run python scripts/seed_demo.py
