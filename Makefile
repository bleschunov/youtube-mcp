RUN := uv run --locked

.PHONY: help sync check lint format typecheck test build smoke

help:
	@echo "make sync      — установить зависимости из uv.lock"
	@echo "make check     — запустить Ruff, mypy и тесты с покрытием"
	@echo "make format    — исправить замечания Ruff и форматирование"
	@echo "make build     — собрать wheel и исходный дистрибутив"
	@echo "make smoke     — проверить собранный wheel через uvx"

sync:
	uv sync --locked

check: lint typecheck test

lint:
	$(RUN) ruff check .
	$(RUN) ruff format --check .

format:
	$(RUN) ruff check --fix .
	$(RUN) ruff format .

typecheck:
	$(RUN) mypy

test:
	$(RUN) pytest --cov --cov-report=term-missing

build:
	uv build --no-sources

smoke:
	test -f "$(wildcard dist/*.whl)"
	MCP_WHEEL="$(wildcard dist/*.whl)" $(RUN) pytest -q tests/test_startup.py
