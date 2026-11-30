.PHONY: lint fmt test build check

lint:
	poetry run ruff check
	poetry run ruff format --check

fmt:
	poetry run ruff check --fix
	poetry run ruff format

test:
	poetry run pytest --cov --cov-report=term-missing

build:
	poetry build

check: lint test build
