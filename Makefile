# Targets are exactly the ones listed in CLAUDE.md ("Commands").
# Run them inside the dev container (see SETUP.md).

.PHONY: install test lint typecheck check doctor synth build-real run-static replay score score-math eval api app test-js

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
# Optional: SEED=n writes the same config with another seed to data/synthetic/midterms_v1_s<n>.
# CONFIG=midterms_v1_decoy (7c v2 A/B) adds a decoy null target; default midterms_v1.
synth:
	uv run python scripts/generate_synthetic.py --config $(or $(CONFIG),midterms_v1) --out data/synthetic/$(or $(CONFIG),midterms_v1)$(if $(SEED),_s$(SEED)) --overwrite $(if $(SEED),--seed $(SEED))

# One static research run (phase 2). Writes runs/<run_id>/report.md, report.json, store.sqlite.
# Phase 7b: build the recorded 2026 midterm dataset from the raw files in data/raw/ (git-ignored) into
# data/recorded/<dataset_id> (v1 by default), and its data quality report into runs/data-quality/. No network.
# CONFIG=scenarios/midterms_2026_real_v2.build.yaml builds v2 (7c v2: longer Kalshi history, policy summaries).
build-real:
	uv run python scripts/build_recorded.py --config $(or $(CONFIG),scenarios/midterms_2026_real.build.yaml) --overwrite

# Example: make run-static SCENARIO=scenarios/midterms_2026_synthetic.yaml AS_OF=2026-10-15T00:00:00Z
# Optional: MAX_LLM_CALLS=60 (override the scenario's max_llm_calls_per_run for this run).
run-static:
	@test -n "$(SCENARIO)" -a -n "$(AS_OF)" || { echo "usage: make run-static SCENARIO=path AS_OF=iso-time [MAX_LLM_CALLS=n]"; exit 2; }
	uv run python scripts/run_static.py --scenario $(SCENARIO) --as-of $(AS_OF) $(if $(MAX_LLM_CALLS),--max-llm-calls $(MAX_LLM_CALLS))

# Replay a scenario through the event loop (phase 3). Writes runs/<run_id>/store.sqlite,
# changelog.md, run_manifest.json and checkpoints/. Defaults: STEP=1h ORCH=rule.
# Example: make replay SCENARIO=scenarios/midterms_2026_synthetic.yaml \
#            START=2026-10-01T00:00:00Z END=2026-10-15T00:00:00Z ORCH=llm MAX_LLM_CALLS=150
# Optional: EDITS=file.yaml (user edits), RESUME=<run_id>, MAX_LLM_CALLS=n, MAX_TOKENS=n,
# STOP_ON_BUDGET=1 (exit 3 at a run or day cap instead of degrading to rules; then raise it and RESUME).
# Phase 4e: DATASET=path (another dataset folder, e.g. a seed from `make synth SEED=n`);
# FROM_RUN=<run_id> forks a new run from that run's latest day checkpoint (START comes from it;
# MAX_LLM_CALLS / MAX_TOKENS then cap the fork's own calls). START is not needed with RESUME either.
replay:
	@test -n "$(SCENARIO)" -a -n "$(END)" -a -n "$(START)$(RESUME)$(FROM_RUN)" || { echo "usage: make replay SCENARIO=path START=iso-time END=iso-time [STEP=1h] [ORCH=rule|llm] [EDITS=file] [RESUME=run_id] [FROM_RUN=run_id] [DATASET=path] [MAX_LLM_CALLS=n] [MAX_TOKENS=n] [STOP_ON_BUDGET=1]"; exit 2; }
	uv run python scripts/replay.py --scenario $(SCENARIO) $(if $(START),--start $(START)) --end $(END) --step $(or $(STEP),1h) --orch $(or $(ORCH),rule) $(if $(EDITS),--edits $(EDITS)) $(if $(RESUME),--resume $(RESUME)) $(if $(FROM_RUN),--from-run $(FROM_RUN)) $(if $(DATASET),--dataset $(DATASET)) $(if $(MAX_LLM_CALLS),--max-llm-calls $(MAX_LLM_CALLS)) $(if $(MAX_TOKENS),--max-tokens $(MAX_TOKENS)) $(if $(STOP_ON_BUDGET),--stop-on-budget)

# Score a finished replay against its dataset's synthetic truth (phase 4e, full-system tier).
# Writes runs/<RUN>/score.md and score.json. No LLM. Exits non-zero when a check fails.
score:
	@test -n "$(RUN)" || { echo "usage: make score RUN=<run_id>"; exit 2; }
	uv run python scripts/score.py --run $(RUN)

# Math-tier evaluation (phase 4e): no LLM. Generates seeds 0..SEEDS-1 of midterms_v1 into
# data/synthetic/eval/ (git-ignored, reused), scores detector -> attributor -> Bayesian combine
# against the sealed truth, writes runs/eval_math_<time>_midterms_v1/score.md and score.json.
# Exits non-zero when a check fails. Not part of `make check` (about 30 s of CPU per seed).
# Optional: WORKERS=n (default: one per core, at most SEEDS), FIRST_SEED=n (default 0),
# CALIBRATION=1 (session 4f interval diagnostics).
score-math:
	@test -n "$(SEEDS)" || { echo "usage: make score-math SEEDS=n [FIRST_SEED=n] [WORKERS=n] [CALIBRATION=1]"; exit 2; }
	uv run python scripts/score_math.py --seeds $(SEEDS) $(if $(FIRST_SEED),--first-seed $(FIRST_SEED)) $(if $(WORKERS),--workers $(WORKERS)) $(if $(CALIBRATION),--calibration)

# The phase 4 acceptance run: the math tier on 20 seeds. Must pass before phase 4 closes.
eval:
	$(MAKE) score-math SEEDS=20 $(if $(FIRST_SEED),FIRST_SEED=$(FIRST_SEED)) $(if $(WORKERS),WORKERS=$(WORKERS))

# The web app (phase 5): the frontend at http://localhost:8000/ and the API under /api (FastAPI +
# uvicorn), over runs/. `make api` is the same server. Optional: RUNS=dir (default runs), PORT=n.
app:
	uv run python scripts/api.py --runs-dir $(or $(RUNS),runs) --port $(or $(PORT),8000) $(if $(RUN),--run $(RUN),)

api: app

# Frontend logic tests (phase 5c): Node's built-in test runner, no npm packages.
test-js:
	node --test "tests/app/*.test.mjs"
