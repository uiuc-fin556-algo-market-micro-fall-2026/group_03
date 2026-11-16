# Targets are exactly the ones listed in CLAUDE.md ("Commands").
# Run them inside the dev container (see SETUP.md).

.PHONY: install test lint typecheck check doctor synth

# Install dependencies (uv sync) and the git pre-commit hook.
install:
	uv sync
	uv run pre-commit install

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy harness

# lint + typecheck + test + secret scan / large-file guard. Run before every commit.
# The pre-commit hooks scan staged changes; `gitleaks git` also scans every commit already in history.
check: lint typecheck test
	uv run pre-commit run --all-files
	gitleaks git --redact --no-banner .

doctor:
	uv run python scripts/doctor.py

synth:
	@echo "make synth: not implemented until Phase 1 (see docs/phases/phase-1.md, 1c)."
