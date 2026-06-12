.PHONY: check test fixtures dev fmt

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
