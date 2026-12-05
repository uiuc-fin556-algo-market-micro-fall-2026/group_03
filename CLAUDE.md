# CLAUDE.md — Event-Driven Research Harness

Read this file at the start of every session. It holds the rules that apply to all work in this repo.

## What this project is

A generic, event-driven research harness. For one research **Scenario** it keeps a living answer to:
"if outcome X happens, what happens to target Y?" — as conditional effects with confidence intervals,
re-weighted whenever prediction-market probabilities move, with a sourced evidence trail.

- First use case: a **replay of the 2026 US midterms** (Kalshi / Polymarket driver markets).
- We build on **synthetic data first**, then swap in recorded real 2026 data, with no changes above the data layer.
- The harness itself contains **no election-specific code**. A new use case is a new Scenario config, not new code.
- Out of scope: trading, order placement, live market ingestion (for now).

Full design: `docs/design.md` (master design). Current work: `docs/phases/`. Decisions: `docs/decisions.md`.

## Non-negotiable rules

1. **Data only through the data interfaces.** Agents, tools and analysis code never open files, call HTTP,
   or import an adapter directly. They receive an object implementing the interfaces in `harness/data/interfaces.py`.
2. **Every data read takes `as_of`.** Interfaces must never return anything with a timestamp after `as_of`
   (quotes, bars, documents, resolutions). Naive datetimes are an error. All timestamps are timezone-aware UTC.
3. **Ground truth is sealed.** Synthetic `truth/` files are readable only by the generator, the scoring code
   and tests. No adapter, tool or agent may read them. Never "fix" a failing test by peeking at truth.
4. **No source, no claim.** Every Claim carries a source id/URL, a quoted span and `retrieved_at`.
5. **Null is a result.** "No detectable effect" is its own state, never stored or shown as `0.0`.
6. **Judgment to the LLM, determinism to code.** Routing, math, storage and the clock are plain Python with
   unit tests. LLM calls go only where judgment is needed, and always through `harness/llm/client.py`.
7. **Tests never hit the network or a real LLM.** Use the file-store adapter with fixture data and `FakeLLM`.
8. **Everything is versioned and replayable.** Core objects carry `id`, `version`, `created_at` and `schema_version`.
   Never mutate a stored object in place; write a new version.
9. **One canonical on-disk data format** (see `docs/phases/phase-1.md`, "Canonical data format").
   The synthetic generator and any real-data downloader both write it. Changing it requires bumping
   `schema_version` and recording the change in `docs/decisions.md`.

## Privacy and git (this repo is shared; private things stay on each person's machine)

The git repo holds **code, configs, docs and small synthetic test fixtures only**. Never commit, and never
suggest committing, any of the following. They are all in `.gitignore`; if you find one staged, unstage it and tell the user.

| Stays local only | Where it lives |
|---|---|
| API keys, tokens, passwords | `.env` (copied from the committed `.env.example`, which has empty values) |
| Personal Claude Code settings and notes | `.claude/settings.local.json`, `CLAUDE.local.md`, `~/.claude` (container volume) |
| Any dataset: synthetic output, downloaded real market / price / news data | `data/` |
| Run outputs, LLM transcripts, logs, archives, SQLite files | `runs/`, `logs/`, `archive/`, `*.db`, `*.sqlite` |
| Editor / OS clutter | `.vscode/settings.json` (personal), `.DS_Store`, etc. |

Rules:
- Never print, log, echo or write a secret's value (including in test output, error messages, commit messages
  or docs). Check that a key is *set*, never what it is.
- Never read `.env` yourself; code loads it through `python-dotenv`. `.claude/settings.json` denies reading it.
- Real recorded data may have licensing limits; it never goes in git, even a small sample. Test fixtures are synthetic only.
- Before every commit: `make check` runs the secret scanner (`gitleaks`, via the pre-commit hook) as well as the tests.
- New config that holds anything personal goes in an ignored `*.local.*` file, with a committed `*.example` template.
- When you add any new setting, env var, tool or setup step, update `SETUP.md` **in the same commit** so a
  teammate can follow it without asking anyone.

## How we work

- **One phase at a time.** Only build what the current phase spec in `docs/phases/` asks for. Do not start
  later phases or add speculative abstractions "for later".
- **Plan first.** At the start of a phase, read the spec, propose a plan (files, order, tests), and wait for approval.
- **Tests first where the spec gives acceptance criteria.** Write the failing test, then the code.
- **Open questions are not yours to settle silently.** If the spec is ambiguous or touches an open question in
  `docs/design.md` §16, ask. If you must proceed, choose the simplest option, mark it `# ASSUMPTION:` in code,
  and add an entry to `docs/decisions.md`.
- **Small commits** with clear messages, one logical change each. Run `make check` before every commit.
- When a phase is done, update its spec's checklist and write a short "Phase N summary" at the bottom of the spec:
  what was built, what was deferred, known gaps.

## Stack

- Python 3.12, dependency management with `uv` (`pyproject.toml`, `uv.lock` committed).
- Pydantic v2 for core objects; pandas + pyarrow for tables; numpy / statsmodels for math.
- pytest (+ hypothesis where useful), ruff (lint + format), mypy on `harness/`.
- Storage: Parquet / JSONL files for market, price and text data; SQLite later for objects. No Postgres yet.
- LLM: behind `LLMClient`. Default real backend is the **`claude` CLI in headless mode** (`ClaudeCLIClient`),
  running on the user's Claude subscription inside the container. Optional second backend: the Anthropic API
  (`ClaudeAPIClient`), keyed by `HARNESS_ANTHROPIC_API_KEY` in `.env`.
  **Never set or use `ANTHROPIC_API_KEY`**: if that variable is set, Claude Code itself may bill the API key
  instead of the subscription. The harness reads only `HARNESS_ANTHROPIC_API_KEY`.
- Later phases: FastAPI, asyncio event bus, and a custom web frontend served by FastAPI (plain HTML/CSS/JS,
  no build step; design target in `docs/phases/phase-5.md`).

## Commands

```
make install     # uv sync
make test        # pytest -q
make lint        # ruff check + ruff format --check
make typecheck   # mypy harness
make check       # lint + typecheck + test + secret scan (run before committing)
make doctor      # checks this machine's setup (container, tools, .env set, firewall, git hooks); prints no secrets
make synth [SEED=n] [CONFIG=midterms_v1_decoy]   # generate the synthetic midterm dataset into data/synthetic/<config>[_s<n>] (default midterms_v1)
make build-real [CONFIG=scenarios/midterms_2026_real_v2.build.yaml]  # recorded 2026 midterm dataset from data/raw/ -> data/recorded/<dataset_id> (v1 default) + runs/data-quality/ report (no network)
make run-static SCENARIO=... AS_OF=...   # one static research run -> runs/<run_id>/report.md (real LLM)
make replay SCENARIO=... START=... END=... [STEP=1h] [ORCH=rule|llm] [RESUME=run_id]   # event-loop replay -> runs/<run_id>/
             # [DATASET=path] another dataset folder; [FROM_RUN=run_id] fork from that run's checkpoint
             # [STOP_ON_BUDGET=1] exit 3 at a run/day cap instead of degrading to rules (then raise it and RESUME)
uv run python scripts/run_health.py runs/<run_id>   # a run's errors, empty cells, budget fallbacks, look-ahead signals (no forecasts)
uv run python scripts/eval_recorded.py --llm-run <id> --baseline-run <id>   # 7c evaluation on recorded data -> runs/<id>/real-eval.md (no LLM)
             # or --compare-run <id> [--llm-state-at T] [--llm-label/--compare-label]: two LLM runs, report in --llm-run only
             # [--also-run <id>,<label>[,T]] more columns; [--changes-from T] research vs odds split of each forecast's change
             # [--sealed-results <name> [--contracts path]] results of drivers the dataset leaves unresolved (data/eval_only, eval only)
             # [--split-from T] each forecast by driver group (scoped vs unscoped), research vs market, and its change
make score RUN=<run_id>          # score a finished replay vs its synthetic truth (no LLM) -> runs/<run_id>/score.md
make score-math SEEDS=n [FIRST_SEED=n] [WORKERS=n] [CALIBRATION=1]   # math-tier score vs synthetic truth (no LLM) -> runs/eval_math_*/score.md
make eval        # make score-math SEEDS=20: the phase 4 acceptance run (not part of make check)
make app [RUN=run_id]   # web app on port 8000: frontend at /, API under /api (make api = same); RUN = the run it opens
make test-js     # frontend logic tests (node --test, no npm packages); part of make check
```

## Layout

Planned layout. The phase in brackets is when each part is first created; don't create a folder before its phase.

```
harness/
  core/        # [1] core objects (models.py), replay clock (clock.py)
               # [2] scenario config loader (scenario_config.py), per-run budget meter (budget.py)
  data/        # [1] interfaces.py, canonical schema (schema.py), file-store adapter (filestore.py)
               # [7] recorded/: builder from provided raw files -> canonical format (no downloaders); optional live adapter
  llm/         # [1] LLMClient interface, FakeLLM, ClaudeCLIClient, ClaudeAPIClient
  synthetic/   # [1] synthetic generator + its config
  store/       # [2] SQLite object store (append-only, versioned), repositories
               # [5] control.sqlite: a run's command table (control.py)
  tools/       # [2] tool registry, typed tools, per-role permissions, as_of injection, call log
  agents/      # [2] role runner, role definitions; prompts/ holds one .md prompt per role
  quant/       # [2] aggregator; [4] attribution, placebo, Monte Carlo, Bayesian combine; [8] lead-lag
  runtime/     # [3] event bus, market-move detector, router, orchestrator, directives,
               #     per-event/day budgets, replay runner; [5] replay worker (worker.py)
  verify/      # [4] verifier panel gates
  eval/        # [4] scoring vs synthetic truth; [8] resolution scoring
  api/         # [5] FastAPI read + control API, live feed (SSE), request guard (security.py)
  links/       # [6] cross-scenario link queries
app/           # [5] web frontend: index.html, styles/, js/, vendor/ (served by FastAPI; no build step)
scenarios/     # [2] scenario config files (YAML): domain words allowed here
scripts/       # CLI entry points (generate_synthetic.py, run_static.py, replay.py, download_*.py, ...)
tests/         # mirrors harness/; fixtures in tests/fixtures/
data/          # generated/downloaded datasets: synthetic/, raw/ (provided real data), recorded/ (gitignored)
runs/          # run outputs: reports, logs, checkpoints (gitignored)
docs/          # design.md, phases/ (README.md is the phase index), decisions.md
```

When a phase adds a folder or a `make` target, update this file and `SETUP.md` in the same commit.

## Do not

- Do not add Kalshi / Polymarket / news API clients until the phase that asks for them.
- Do not put domain words (election, candidate, party, House, Senate) in `harness/core`, `harness/data`
  or `harness/llm`. They belong only in scenario configs and the synthetic generator's config.
- Do not disable or loosen the dev container firewall without asking.
- Do not commit `.env`, API keys, personal settings, or anything under `data/`, `runs/`, `logs/` or `archive/`.
  The only committed data is the small synthetic fixture in `tests/fixtures/`.
- Do not use `git add -A` / `git add .` without first checking `git status`; stage files by name.
