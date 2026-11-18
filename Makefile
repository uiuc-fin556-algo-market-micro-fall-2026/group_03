# Targets are exactly the ones listed in CLAUDE.md ("Commands").
# Run them inside the dev container (see SETUP.md).

.PHONY: install test lint typecheck check doctor synth run-static replay api app test-js

# Install dependencies (uv sync) and the git pre-commit hook.
install:
	uv sync
	uv run pre-commit install

# Tests run in parallel on every core (pytest-xdist); see tests/conftest.py.
test:
	uv run pytest -q -n auto

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy harness

# lint + typecheck + test + secret scan / large-file guard. Run before every commit.
# The pre-commit hooks scan staged changes; `gitleaks git` also scans every commit already in history.
check: lint typecheck test test-js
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

# Replay a scenario through the event loop (phase 3). Writes runs/<run_id>/store.sqlite,
# changelog.md, run_manifest.json and checkpoints/. Defaults: STEP=1h ORCH=rule.
# Example: make replay SCENARIO=scenarios/midterms_2026_synthetic.yaml \
#            START=2026-10-01T00:00:00Z END=2026-10-15T00:00:00Z ORCH=llm MAX_LLM_CALLS=150
# Optional: EDITS=file.yaml (user edits), RESUME=<run_id>, MAX_LLM_CALLS=n, MAX_TOKENS=n.
replay:
	@test -n "$(SCENARIO)" -a -n "$(START)" -a -n "$(END)" || { echo "usage: make replay SCENARIO=path START=iso-time END=iso-time [STEP=1h] [ORCH=rule|llm] [EDITS=file] [RESUME=run_id] [MAX_LLM_CALLS=n] [MAX_TOKENS=n]"; exit 2; }
	uv run python scripts/replay.py --scenario $(SCENARIO) --start $(START) --end $(END) --step $(or $(STEP),1h) --orch $(or $(ORCH),rule) $(if $(EDITS),--edits $(EDITS)) $(if $(RESUME),--resume $(RESUME)) $(if $(MAX_LLM_CALLS),--max-llm-calls $(MAX_LLM_CALLS)) $(if $(MAX_TOKENS),--max-tokens $(MAX_TOKENS))

# The web app (phase 5): the frontend at http://localhost:8000/ and the API under /api (FastAPI +
# uvicorn), over runs/. `make api` is the same server. Optional: RUNS=dir (default runs), PORT=n.
app:
	uv run python scripts/api.py --runs-dir $(or $(RUNS),runs) --port $(or $(PORT),8000)

api: app

# Frontend logic tests (phase 5c): Node's built-in test runner, no npm packages.
test-js:
	node --test "tests/app/*.test.mjs"
