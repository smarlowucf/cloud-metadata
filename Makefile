.PHONY: lint fmt test build check

lint:
	poetry run ruff check
	poetry run ruff format --check

fmt:
	poetry run ruff check --fix
	poetry run ruff format

test:
	poetry run pytest

build:
	poetry build

check: lint test build
