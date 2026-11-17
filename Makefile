# Targets are exactly the ones listed in CLAUDE.md ("Commands").
# Run them inside the dev container (see SETUP.md).

.PHONY: install test lint typecheck check doctor synth run-static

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

# Generate the default synthetic dataset (git-ignored). Reruns replace the previous output.
# The committed test fixture is the `mini` config: see tests/synthetic/test_fixture.py.
synth:
	uv run python scripts/generate_synthetic.py --config midterms_v1 --out data/synthetic/midterms_v1 --overwrite

# One static research run (phase 2). Writes runs/<run_id>/report.md, report.json, store.sqlite.
# Example: make run-static SCENARIO=scenarios/midterms_2026_synthetic.yaml AS_OF=2026-10-15T00:00:00Z
# Optional: MAX_LLM_CALLS=60 (override the scenario's max_llm_calls_per_run for this run).
run-static:
	@test -n "$(SCENARIO)" -a -n "$(AS_OF)" || { echo "usage: make run-static SCENARIO=path AS_OF=iso-time [MAX_LLM_CALLS=n]"; exit 2; }
	uv run python scripts/run_static.py --scenario $(SCENARIO) --as-of $(AS_OF) $(if $(MAX_LLM_CALLS),--max-llm-calls $(MAX_LLM_CALLS))
