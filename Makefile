RUN := uv run --locked

.PHONY: help sync check lint format typecheck test build smoke smoke-pypi

help:
	@echo "make sync      — установить зависимости из uv.lock"
	@echo "make check     — запустить Ruff, mypy и тесты с покрытием"
	@echo "make format    — исправить замечания Ruff и форматирование"
	@echo "make build     — собрать wheel и исходный дистрибутив"
	@echo "make smoke     — проверить дистрибутивы и запустить wheel через uvx"
	@echo "make smoke-pypi — проверить опубликованную версию через uvx"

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
	$(RUN) python scripts/check_dist.py
	MCP_FROM="$(abspath $(wildcard dist/*.whl))" $(RUN) pytest -q tests/test_startup.py

smoke-pypi:
	MCP_FROM="bleschunov-youtube-mcp==$$(uv version --short)" $(RUN) pytest -q tests/test_startup.py
