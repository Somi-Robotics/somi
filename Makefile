.PHONY: help install lint format typecheck test check clean

help:  ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

install:  ## Install in editable mode with dev extras
	pip install -e ".[dev]"
	pre-commit install || true

lint:  ## Run ruff lint
	ruff check .

format:  ## Auto-format code
	ruff check --fix .
	ruff format .

typecheck:  ## Run mypy
	mypy

test:  ## Run tests with coverage
	pytest --cov=somi --cov-report=term-missing

check: lint typecheck test  ## Run all checks (CI equivalent)

clean:  ## Remove build artifacts
	rm -rf build dist .pytest_cache .mypy_cache .ruff_cache .coverage htmlcov
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
