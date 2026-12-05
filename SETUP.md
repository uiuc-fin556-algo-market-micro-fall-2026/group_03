# Setup guide

This gets you from nothing to a working setup, step by step. You don't need to have used dev containers before.
Everything runs inside a **dev container**: a small Linux machine (in Docker) that has the right Python, tools,
Claude Code and a locked-down network. Everyone on the team uses the same one, so "works on my machine" problems go away.

It takes about 30–45 minutes the first time, most of it waiting for downloads.
If a step doesn't show what this guide says you should see, jump to [9. Troubleshooting](#9-troubleshooting).

---

## 1. What you need first

| You need | Where to get it | Check |
|---|---|---|
| **Docker Desktop** (Windows / macOS) or Docker Engine (Linux) | Windows: <https://docs.docker.com/desktop/setup/install/windows-install/> · macOS: <https://docs.docker.com/desktop/setup/install/mac-install/> (pick Apple Silicon or Intel to match your Mac) · Linux: <https://docs.docker.com/engine/install/> | Open Docker Desktop and **make sure it's running** (whale icon in the taskbar / menu bar, status "Engine running"). In a terminal, `docker info` prints details instead of an error. |
| **VS Code** | <https://code.visualstudio.com/> | It opens. |
| **Dev Containers extension** for VS Code | In VS Code: Extensions (Ctrl+Shift+X / Cmd+Shift+X) → search **Dev Containers** (by Microsoft, id `ms-vscode-remote.remote-containers`) → Install | A green/blue `><` button appears in the bottom-left corner of VS Code. |
| **git** | Windows: <https://git-scm.com/download/win> · macOS: run `git --version` and accept the prompt to install · Linux: your package manager | `git --version` prints a version. |
| **A GitHub account with access to the repo** | The repo is **private**. Ask the repo owner (**mnaylor2** on GitHub) to add your GitHub username under *Settings → Collaborators*, then accept the email invite. | You can open <https://github.com/mnaylor2/fin556> in your browser while logged in. |
| **A Claude account with a subscription** (Pro or Max) | <https://claude.ai> | You can log in at claude.ai. |

An Anthropic **API key is optional**. You only need one if you deliberately use the `api` LLM backend (see step 4).

**Windows users:** Docker Desktop should use the **WSL 2 backend** (Docker Desktop → Settings → General →
"Use the WSL 2 based engine", on by default). For speed, clone the repo **inside WSL** (step 2) or at least into a
plain folder like `C:\dev`, **not** inside OneDrive, Dropbox or iCloud — those sync tools fight with git and Docker.

---

## 2. Get the code

Open a terminal (Windows: preferably an **Ubuntu (WSL)** terminal; otherwise Git Bash or PowerShell; macOS/Linux: Terminal) and run:

```
mkdir -p ~/dev && cd ~/dev
git clone https://github.com/mnaylor2/fin556.git
cd fin556
code .
```

**Windows + WSL only, once per machine, before cloning:** let git inside WSL use the GitHub login that Windows
already has (Git Credential Manager, which comes with Git for Windows). In the Ubuntu terminal:

```
git config --global credential.helper "/mnt/c/Program\ Files/Git/mingw64/bin/git-credential-manager.exe"
```

Your GitHub token stays in Windows Credential Manager; WSL and the dev container only ask it when git needs to log in.
Without this, git in WSL (and in a dev container opened from WSL) says `could not read Username for 'https://github.com'`.

**You should see:** git prints `Cloning into 'fin556'...` and finishes without errors, and VS Code opens the folder.

- If git asks you to log in, a browser window opens: log in to GitHub there.
- `Repository not found` means GitHub doesn't think you have access. Check you accepted the collaborator invite and
  are logged in to git as the right GitHub account (see [Troubleshooting](#9-troubleshooting)).
- `code: command not found`: open VS Code yourself and use *File → Open Folder…* to open `fin556`.

---

## 3. Open the container

1. Make sure Docker Desktop is **running**.
2. In VS Code, a popup may say *"Folder contains a Dev Container configuration file. Reopen in Container"* — click
   **Reopen in Container**. No popup? Press **F1** (or Ctrl+Shift+P / Cmd+Shift+P), type
   **Dev Containers: Reopen in Container**, press Enter.
3. Wait. The **first build takes about 5–15 minutes** (it downloads Linux, Python, Node, Claude Code and the project's
   Python packages). Click *"show log"* in the bottom-right notification if you want to watch. Later starts take seconds.

**How to tell it worked:**
- The bottom-left corner of VS Code shows **`Dev Container: Research Harness`**.
- Open a terminal in VS Code (*Terminal → New Terminal*). The prompt shows you're in `/workspace`.
- The startup log ends with lines like:
  ```
  Firewall verification passed - unable to reach https://example.com as expected
  Firewall verification passed - able to reach https://api.github.com as expected
  Firewall verification passed - able to reach https://pypi.org as expected
  ```
  The container blocks all internet traffic except an allowlist (GitHub, PyPI, Anthropic/Claude, VS Code).
  That's on purpose: it limits what any code or AI agent in the container can reach.

All commands from here on are typed **in the VS Code terminal inside the container**.

### Option B: terminal only, no VS Code

Prefer the terminal? `scripts/dev.sh` runs the same container with the same settings. From the repo folder on your
computer (Windows: the Ubuntu/WSL terminal; macOS/Linux: Terminal), with Docker running:

```
scripts/dev.sh up       # first time: builds (5–15 min), starts, turns on the firewall, installs packages
scripts/dev.sh shell    # opens a shell inside the container
```

**You should see** `Firewall ON.` (after the three "Firewall verification passed" lines) and `make install ok`.
Then type all the commands from step 4 onwards in the shell that `scripts/dev.sh shell` opens.

| Command | What it does |
|---|---|
| `scripts/dev.sh up` | Start the container (builds it the first time). The firewall turns on **automatically on every start**, including after a reboot. |
| `scripts/dev.sh shell` | Open a shell inside (starts the container if needed). Type `exit` to leave. |
| `scripts/dev.sh status` | Is it running, and is the firewall on? |
| `scripts/dev.sh stop` | Stop it. Your files, Claude login and packages are kept. |
| `scripts/dev.sh rebuild` | Rebuild after `.devcontainer/` changes. Your Claude login is kept. |

Notes:
- If the firewall can't be set up (e.g. no internet at that moment), it **fails closed**: the container gets no
  network at all and `up` says `Firewall setup FAILED`. Fix your connection, then `scripts/dev.sh stop && scripts/dev.sh up`.
- Your git name and email are copied into the container so commits made inside it are yours.
  **Push from your own terminal** (outside the container); the container has no GitHub login, on purpose.
- The VS Code route and `scripts/dev.sh` use separate containers and separate Claude logins. Pick one.
- **The web app (phase 5)** runs inside the container on port 8000 and opens at <http://localhost:8000> on your
  computer. The port is published on `127.0.0.1` only, so nothing else on your network can reach it. A container
  created before this setting existed needs `scripts/dev.sh rebuild` once (your Claude login is kept). The VS Code
  route forwards the same port automatically.

---

## 4. Your private settings (`.env`)

```
cp .env.example .env
```

Then open `.env` in VS Code. For now **you can leave every value empty** — the defaults are fine.

| Variable | What it does |
|---|---|
| `HARNESS_LLM_BACKEND` | Which LLM the harness uses for real runs: `cli` (default when empty: uses your Claude login), `api` (Anthropic API key) or `fake` (no LLM). Tests always use a fake, whatever this says. |
| `HARNESS_ANTHROPIC_API_KEY` | Only needed if you set `HARNESS_LLM_BACKEND=api`. Leave empty otherwise. |
| `HARNESS_LLM_MAX_CONCURRENCY` | How many `claude` CLI calls the harness runs at once (default `2` when empty), to stay within your subscription's limits. A positive whole number. |

In plain words:
- **`.env` stays on your computer only.** It is listed in `.gitignore`, so git never uploads it.
- **Never paste anything from `.env` into a chat, issue, PR, commit message or screenshot.** Treat it like a password.
- `.env.example` is the committed template. It must only ever contain *empty* values (a test checks this).
- **Never add `ANTHROPIC_API_KEY`** (without the `HARNESS_` prefix) — see step 5.

After editing `.env`, open a new terminal (the container loads `.env` into each new terminal).

---

## 5. Log in to Claude Code

In the container terminal:

```
claude
```

Choose **log in with your Claude account** (your Pro/Max subscription — *not* "API key"). A link appears; open it in
your browser, approve, and paste the code back if asked. Then type `/exit` to leave Claude Code.

What to know:
- **Everyone logs in with their own Claude account.** Cloning the repo never gives you anyone else's login, and you
  never share yours: don't copy `~/.claude` folders, don't share tokens.
- Your login is stored in a **Docker volume on your machine** (`claude-code-config-…`), not in the repo. It survives
  *Rebuild Container*. A fresh clone on a new machine always asks you to log in.
- The harness's real LLM runs (later phases) use **this same login** through the `claude` command.
- **Do not set `ANTHROPIC_API_KEY` anywhere** — not in `.env`, not in your shell profile (`.bashrc`, `.zshrc`),
  not in Windows environment variables. If it's set, Claude Code uses that key and **bills the API** instead of your
  subscription. The harness only ever reads `HARNESS_ANTHROPIC_API_KEY`. `make doctor` checks this.
- Subscriptions have **usage limits**. A long run can hit them and pause until the limit resets; that's expected.

---

## 6. Check everything

```
make doctor
```

**You should see** all ✅, for example:

```
✅ running inside the dev container
✅ Python 3.12.x
✅ uv on PATH
✅ claude logged in as you@example.com (subscription: pro) — check it's you
✅ .env exists
✅ HARNESS_LLM_BACKEND is valid (empty → cli)
✅ HARNESS_ANTHROPIC_API_KEY: not set (fine unless backend=api)
✅ ANTHROPIC_API_KEY is not set (good: Claude uses your subscription)
✅ pre-commit hook installed
✅ firewall active (example.com blocked, pypi.org reachable)
✅ no git-ignored files are tracked

All checks passed.
```

**Check the `claude logged in as …` line shows *your* account.** Any ❌ line has a `fix:` hint under it.
`make doctor` never prints a key's value, only "set" / "not set".

Then:

```
make check
```

This runs the linter, the type checker, the tests, the secret scanner and the large-file guard.
**You should see** ruff report no problems (`All checks passed!` and `N files already formatted`), mypy say
`Success: no issues found`, pytest end with `N passed`, and every pre-commit hook say `Passed`, followed by gitleaks
reporting `no leaks found`. The command exits without an error.

`make test` (also part of `make check`) runs the tests in parallel on every CPU core with pytest-xdist
(`pytest -q -n auto`), so the whole suite takes about a minute and a half on a 20-core machine instead of several
minutes. pytest-xdist is a dev dependency, installed by `make install`. To run tests one at a time (easier to read
when debugging), use `uv run pytest -q` or `uv run pytest -q path/to/test_file.py`; to see the slowest tests, add
`--durations=15`. New tests must be safe to run in parallel: write files only under `tmp_path` /
`tmp_path_factory`, never into the repo, and seed every random draw (Hypothesis is set to derandomized examples in
`tests/conftest.py`).

**Optional: check a real LLM call.** This makes one tiny call through your configured backend (by default the
`claude` CLI on your subscription login, so it uses a little of your plan's usage):

```
uv run python scripts/llm_ping.py
```

**You should see** `reply:   'pong'` plus the model name and the token usage. It refuses to run if
`ANTHROPIC_API_KEY` is set. If it says you're not logged in, run `claude` once and log in (step 5).
If it reports a usage limit, wait for your plan's limit to reset. Tests never make real calls.

You're set up. 🎉

---

## 7. Daily workflow

1. **Pull** the latest: `git checkout main && git pull`.
2. **Open the container** (VS Code usually reopens it automatically; otherwise *Reopen in Container*).
3. **Make a branch** for your work, named after the phase step: `git checkout -b phase-1a-models`.
4. **Work one phase at a time with Claude Code.** Start `claude` in the container terminal. It reads `CLAUDE.md`
   (project rules) automatically. The current phase spec is in `docs/phases/`; Claude proposes a plan first and
   waits for your OK.
5. **Run `make check`** before every commit. Fix anything it reports.
6. **Commit by file name** — never `git add .` or `git add -A` blindly:
   ```
   git status                     # look at what changed
   git add harness/core/models.py tests/core/test_models.py
   git commit -m "Add core object models with versioning base"
   ```
   The pre-commit hook scans the commit for secrets and files over 500 KB and blocks it if it finds any.
   Commit **inside the container**: the hook is installed there, so commits from a terminal outside the container fail.
7. **Push and open a pull request**: `git push -u origin phase-1a-models`, then open a PR on GitHub.
   **A teammate reviews it** before it's merged into `main`.

### Synthetic data

```
make synth
```

writes the default synthetic dataset to `data/synthetic/midterms_v1/` (git-ignored) in a few seconds.
**You should see** `wrote midterms_v1 (seed 20261103) to data/synthetic/midterms_v1: … KB in …s`.
Running it again replaces that folder. The output is identical on every machine for the same code.
`make synth SEED=101` writes the same config with seed 101 to `data/synthetic/midterms_v1_s101/` (phase 4e: the
full-system evaluation uses fresh seeds 101–103, never the default one).
`make synth CONFIG=midterms_v1_decoy SEED=101` writes the 7c v2 A/B variant (midterms_v1 plus a decoy null target,
`SYN_DRIL`) to `data/synthetic/midterms_v1_decoy_s101/`; the scenarios `scenarios/midterms_2026_ab_v{1,2}.yaml` use it.

The small committed test fixture `tests/fixtures/mini_dataset/` is the `mini` config's output. If you change the
generator or `harness/synthetic/configs.py` on purpose, `make test` tells you the fixture is stale; regenerate it with
`uv run python scripts/generate_synthetic.py --config mini --out tests/fixtures/mini_dataset --overwrite`
and commit it with your change. Each dataset has a `truth/` folder with the planted answers: only the generator,
scoring code and tests may read it (CLAUDE.md rule 3), so never point anything else at it.
`.claude/settings.json` also blocks Claude Code from reading any `truth/` folder; for an authorised truth comparison, add a temporary `Read` allow rule to your `.claude/settings.local.json` and remove it afterwards.

### Recorded 2026 midterm data (phase 7b)

The real data is **not in git** and is not downloaded by this repo. A teammate gives you the raw files; put them
under `data/raw/` exactly as `docs/data-sources.md` lists them (`kalshi/`, `equity/`, `benchmarks/`, `news/`).
Then:

```
make build-real
```

builds `data/recorded/midterms_2026_real_v1/` and writes the data quality report to
`runs/data-quality/midterms_2026_real_v1.md` (both git-ignored). It needs no network and no API key and takes
about ten seconds. **You should see** `wrote midterms_2026_real_v1 … contracts 8, quotes 88,009, bars 3,055,
factors 512, entities 83, documents 86` and `point-in-time spot check: ok`. If a raw file differs from the one the
team signed off on, the build stops with an error naming it; the manifest's `inputs_sha256` changes with any input.

What the build follows is set in `scenarios/midterms_2026_real.build.yaml` and in the two signed-off files
`scenarios/midterms_2026_real.contracts.yaml` and `scenarios/midterms_2026_real.actors.yaml`. Change those only
with the team's agreement and a `docs/decisions.md` entry. `scenarios/midterms_2026_real.targets.yaml` holds the
target roles (including the negative controls); only the evaluation reads it.

**v2 dataset (phase 7c v2).** `make build-real CONFIG=scenarios/midterms_2026_real_v2.build.yaml` builds
`data/recorded/midterms_2026_real_v2/`. It also needs `data/raw/kalshi/kalshi_midterms_2026_history_0817_1020.zip`
(Kalshi trades from 2026-08-17, joined to the 4-week pull) and `data/raw/news/policy_summaries_v2.jsonl` (the team's
policy-position summaries, in the same format as `documents_summaries.jsonl`). The v1 dataset and its config are
unchanged. The build stops if the two Kalshi archives overlap in time, repeat a `trade_id` or have different
`markets.json`, or if a `doc_id` appears in both document files.

**v3 dataset (phase 7c v3, state races).** `make build-real CONFIG=scenarios/midterms_2026_real_v3.build.yaml` builds
`data/recorded/midterms_2026_real_v3/`. On top of the v2 inputs it needs `data/raw/kalshi/state_races_2026/`
(`trades_all.csv` and `markets.json`, plain files) and `data/raw/news/state_race_summaries_v3.jsonl` with
`state_race_news_v3_verified.tsv`. It uses the v3 contract and actor files (`scenarios/midterms_2026_real_v3.*`),
which are v1's plus the state races. Build settings added for it:
- `kalshi.folders`: further contracts as plain files in a folder. Their tickers must not appear in any other source;
  their trades may overlap the others in time. Their `markets.json` may be an object keyed by ticker, without
  results. Such contracts have `resolution: null` in the contracts file and are never resolved in the dataset.
- `tag_sources[].unknown_names: ignore`: names in the column that are not actors are skipped (the default `error`
  stops the build).

The race results are in `data/eval_only/state_race_results_2026.json` (git-ignored). The builder, the replay and
every tool never read that file; only the evaluation reads it, through `harness/eval/eval_only.py` (`tests/test_eval_only_sealed.py` enforces this).

### A static research run (phase 2)

```
make run-static SCENARIO=scenarios/midterms_2026_synthetic.yaml AS_OF=2026-10-15T00:00:00Z MAX_LLM_CALLS=60
```

runs one research pass (planner, stance researchers, impact analysts, reporter) on the scenario's dataset at
`AS_OF`, and writes `runs/<run_id>/report.md`, `report.json` and `store.sqlite` (all git-ignored). Run
`make synth` first. It uses real LLM calls on your subscription through the `claude` CLI (or the backend set by
`HARNESS_LLM_BACKEND`), at most `HARNESS_LLM_MAX_CONCURRENCY` at once. `MAX_LLM_CALLS` is optional and caps this
one run below the scenario's `max_llm_calls_per_run`; keep it small while trying things out.
**You should see** three lines: `run id: run_…`, `budget: N LLM calls of M, tokens …` and `report: runs/…/report.md`,
then `report check: ok`. If the check fails, the problems are listed, both report files are still written, and the
command exits with status 1. To try the plumbing without any LLM call, put `HARNESS_LLM_BACKEND=fake` in front:
every role then stops at once and the report shows everything as pending.

How a run spends its budget is set in the scenario's `research:` section: `role_token_shares` splits
`max_tokens_per_run` between the planner, the stance researchers, the impact analysts and the reporter (so a later
role always gets some budget), and `keep_recent_results` sets how many recent tool results each role sees in full
(older ones are shortened). The scenario YAML files in `scenarios/` explain each setting in a comment.

Four `research:` settings were added in phase 7c v2; all are off by default, so a scenario without them runs
exactly as before:
- `exposure_reasoning: true` lets the impact and independent analysts use `propose_exposure_estimate`. It joins a
  sourced claim with a labelled exposure fact (`model_background` or `entity_record`), which is never a source.
  It is refused when the opening-pass market evidence for the target and driver has enough data and its 95%
  interval excludes the estimate (the exposure veto).
- `exposure_min_sd_multiple` (default 2.0) sets the minimum interval for such an estimate:
  `sd >= max(multiple x min_prior_sd, |mean|)`.
- `opening_market_evidence: true` runs the market attributor's code step once per driver at a replay's start
  (the move condition is waived there only).
- `repair_rationale_ids: true` makes the estimate tools write a shortened claim id (`clm_017`) out in full when it
  names exactly one cited claim, and refuse at once a rationale that would fail the `rationale_ids` review gate.

Three settings were added in phase 7c v2.1 (two in `research:`, one in `analysis:`); all are off by default, so a
scenario without them runs exactly as v2:
- `research.commit_to_views: true` adds a prompt section asking the analysts for a wide, directional estimate when a
  plausible sourced mechanism exists (and to fix and resubmit a refused proposal), and one asking the reasoning
  reviewer to accept such an estimate. The verifier then does not flag an estimate for resting on one source when
  its `sd` is at least `max(exposure_min_sd_multiple x min_prior_sd, |mean|)`.
- `research.stance_doc_coverage: true` hands every document published before the opening pass to exactly one stance
  researcher (listed in its context, with a prompt section to read each and claim every policy area in it). During
  a replay, a new document that names no profiled actor goes to one researcher, picked by its doc id.
- `analysis.market_prior_from_unpassed: true` (with `aggregation: bayesian`) combines market evidence that did not
  pass with the research cells, the same way as passed evidence, so a cell research left without a number gets
  the wide neutral prior blended with it. The forecast's method is then `bayesian_market_prior`, and one that rests
  on nothing else keeps the label "no detectable effect" (`no_detectable_label`) next to its number.

One setting was added in phase 7c v2.2, off by default (a scenario without it runs exactly as v2.1):
- `research.exposure_widen_sd: true` (with `exposure_reasoning`) makes `propose_exposure_estimate` store an `sd`
  below its minimum at the minimum, and say so in the result's `note`, instead of refusing the call. The requested
  `sd` stays in the tool-call log. The analysts get a short prompt section saying so. Every other check still
  refuses as before.

Two scenario sections were added in phase 7c v3; both are optional, and a scenario without them runs as before:
- `driver_scopes: {<driver contract id>: {targets: {<ticker>: <fact>}}}` limits a driver to the listed targets, each
  with the fact that links it to the driver. A target outside the scope has no cells and no forecast term for that
  driver: the opening pass gives the driver's outcomes analysts for the listed targets only, and the estimate tools
  and the orchestrator's directives refuse other cells. A scoped driver's outcome is drawn independently of every
  other driver (the unscoped drivers keep their copula), and it is not a control in the attributor's regression.
  Analysts of a scoped outcome see each target's fact and a prompt section on reasoning from a stated position to
  the target's exposure. At least one driver must stay unscoped.
- `evidence_contracts: [<contract id>, ...]` lists dataset contracts that are not drivers. Every role's scenario block
  lists those open at the time (id, title, outcome). In such a scenario the analysts, independent analysts and stance
  researchers also get the read-only market tools (`get_market_snapshot`, `get_market_history`, `search_markets`)
  to read their prices.

No tool shows a contract's scheduled close time (`resolves_at`): a real market closes when its outcome is called,
so the close time hints at the result (`tests/test_no_close_time.py`).

The analysis tools (phase 4: factor regression, event study, placebo test, block bootstrap) read the scenario's
`analysis:` section. `factor_ids` must name the dataset's factor series used as controls (the regression tools refuse
to run without them); the other settings (`confound_factor_sd`, `placebo_windows`, `bootstrap_draws`,
`event_estimation_bars`, `event_window_bars`, `hac_lags`) have defaults. Their outputs label units: a probability
change `dp` is in probability (1.00 = 100 points) and `beta` is the return per 1.00 change in probability.
The market attributor (phase 4b) also reads `attribution_alpha` (default 0.05: the significance level of both its
regression and its placebo test) and `attribution_lookback_days` (default 60). On every market move it stores a
`MarketEvidence` record per dependent target in code; it makes LLM calls only when some evidence passed its three
tests.

How forecasts are combined (phase 4c) is set by `analysis.aggregation`: `simple` (the default in code; phase 2's
evidence-score weighting with a normal interval) or `bayesian` (the committed midterms scenarios use it). `bayesian`
treats the analysts' estimates as the prior, combines them with market evidence that passed the attributor's tests,
and takes the mean and the 50 / 80 / 95% intervals from seeded Monte Carlo draws over each driver's probability band
and a Gaussian copula for joint outcomes. Its settings, all with defaults: `mc_draws` (20000),
`band_fallback_spread` (0.10, probability), `neutral_prior_sd` (0.10, return), `min_prior_sd` (0.02, return; set it
to `null` to turn the floor off), `copula_lookback_days` (60) and `copula_min_obs` (48). Nothing else to install.

The verifier panel (phase 4d) is set by the scenario's `verify:` section; `enabled` is `false` by default and the
committed midterms scenarios turn it on. With it on, only estimates the panel accepted reach the forecast. Code gates
(point in time, sources, the ids named in a rationale, overconfidence, placebo, honest null) run on every change; the
LLM judges (a reasoning reviewer, and on a sample of changes an independent analyst that cannot see the first
analyst's work) run only after the code gates pass and only for changes above `verify_threshold`. Escalations go to
the human review queue (the `escalations` log). Their LLM calls come from `research.role_token_shares.verifier`
(0.10; the impact analysts' share is now 0.40). When the budget runs out first, the change is shown as **awaiting
review** in the report and the replay's `run_manifest.json` (`verification.awaiting_review`), never as pending, and
is reviewed again once budget is back. Nothing else to install.

### A replay through the event loop (phase 3)

```
make replay SCENARIO=scenarios/midterms_2026_synthetic.yaml START=2026-10-01T00:00:00Z END=2026-10-15T00:00:00Z ORCH=rule
```

walks a replay clock from `START` to `END` (default `STEP=1h`) through the scenario's dataset. It first runs the
research pass at `START`, then turns market moves, new documents, heartbeats, resolutions and user edits into
events, lets the orchestrator decide which roles to wake (`ORCH=rule`: fixed rules, no orchestrator LLM calls;
`ORCH=llm`: an LLM orchestrator that falls back to the rules), re-weights the forecasts and keeps a changelog. It
writes `runs/<run_id>/store.sqlite`, `changelog.md`, `run_manifest.json` and `checkpoints/` (all git-ignored). Run
`make synth` first. Roles use real LLM calls on your subscription (or the backend set by `HARNESS_LLM_BACKEND`).
Optional: `MAX_LLM_CALLS=n` and `MAX_TOKENS=n` cap the whole run below the scenario's `max_llm_calls_per_run` and
`max_tokens_per_run`; the scenario's `budget:` section also caps each event and each simulated day
(`max_llm_calls_per_event`, `max_llm_calls_per_day`, `per_event` and `per_day` tokens). When a day's budget runs out,
the rest of that day runs on the rules with no LLM roles. `EDITS=file.yaml` injects user edits (a list of
`{at: "<time with zone>", edit: {description, changes}}`).
**You should see** `run id: replay_…`, the days covered, `degraded days: …`, the LLM calls and tokens used, and the
paths of the changelog and the manifest. A replay stopped part-way (Ctrl-C, a crash) continues from its last daily
checkpoint with the same settings plus `RESUME=<run_id>` (`START` may then be left out). `DATASET=path` replays
another dataset folder than the scenario's (for example a seed from `make synth SEED=n`); the manifest records it
and a resume reuses it. `FROM_RUN=<run_id>` forks a **new** run from that run's latest daily checkpoint, with a new
`END` (and `ORCH`), so a saved opening research pass is not paid for again; the parent is not changed, `START`
comes from it, and `MAX_LLM_CALLS` / `MAX_TOKENS` cap the fork's own calls on top of what the parent spent. A
parent that ends at midnight UTC gives the fork a fresh simulated day. A fork may run another scenario file with
the same scenario id (phase 7c v2.1): its manifest then records its own file, config hash and commit (the
parent's stay under `forked_from`), and every target is re-aggregated once at the fork point under the new file. `scenarios/midterms_2026_eval.yaml` is the
scenario for the phase 4e full-system tier (same settings, larger budgets that are still a proposal: see its
header). Concurrency here defaults to 1
(`HARNESS_LLM_MAX_CONCURRENCY`), so a replay with the rule orchestrator and a fake LLM is fully repeatable.

`STOP_ON_BUDGET=1` (phase 7c) stops the replay with exit status 3 at the first event after a run or day cap is
used up, instead of running on with the rules and no LLM roles. It prints which cap and the run id. Raise the cap
(`MAX_LLM_CALLS` / `MAX_TOKENS`) and run again with `RESUME=<run_id>`: the run restarts from its last daily
checkpoint and redoes the partial day. A run that stops during its opening pass has no checkpoint yet and must be
started again.

To check that a replay worked without seeing any forecast:

```
uv run python scripts/run_health.py runs/<run_id>
```

prints the run's errors, empty cells (outcome x target cells with no estimate), budget fallbacks, look-ahead
signals (point-in-time gate failures, clipped `as_of` requests, escalations that mention look-ahead) and the
models that answered, and never a forecast value. **You should see** the run line, the LLM line, the four sections
and `result: clean` (exit 0) or `result: to look at: …` (exit 1).

### Evaluating a replay on recorded data (phase 7c)

```
uv run python scripts/eval_recorded.py --llm-run <run_id> --baseline-run <run_id> \
    [--synthetic-run <run_id> ...] [--notes findings.md]
```

scores a finished LLM-orchestrator replay and its RuleOrchestrator baseline side by side, with no ground truth
and no LLM call, using the rules fixed before the run (`docs/decisions.md` "7c freeze" and "7c evaluation
reading"). It reads each run's store and dataset and the scenario's `.targets.yaml` (roles and the primary set;
`--targets` overrides it). It writes `real-eval.md` and `real-eval.json` into both run folders (git-ignored).
`--synthetic-run` adds a synthetic full-tier run (one with a `score.json`) to the comparison; `--notes` adds a
written findings section. **You should see** one coverage line per set and orchestrator and `wrote real-eval.md
…` (exit 0); exit 2 when a driver is unresolved, a target is missing from the targets file or a run is missing.

To compare two LLM runs instead (for example v2.1 beside v1), and to read a run that stopped before the clear
time at a state the user accepted as its result:

```
uv run python scripts/eval_recorded.py --llm-run <new_run_id> --compare-run <old_run_id> \
    [--llm-state-at 2026-10-20T01:00:00Z] [--llm-label v2.1] [--compare-label v1] [--title "..."] \
    --targets scenarios/midterms_2026_real.targets.yaml
```

`--compare-run` replaces `--baseline-run`; the report is written only into `--llm-run`'s folder, so the compared
run's own `real-eval.md` stays as it was. `--llm-state-at` reads `--llm-run` at that time (between its start and
the clear time, and no later than its last stored forecast; an unfinished run is accepted only this way); the
clear time then comes from the compared run, and the report says which run was read early. The v2 and v2.1
scenario files have no `.targets.yaml` companion of their own, so pass `--targets`.

`--also-run <run_id>,<label>[,<UTC time>]` (repeatable) adds a column for another run, read under the same clear
time and rules (at its own accepted state time when one is given); only `--llm-run`'s folder is written.
`--changes-from <UTC time>` adds a section on how each of `--llm-run`'s forecasts changed from that time to the time
it is read at, split into research (the evidence stored in between) and odds (the driver market odds), each the
average over the two orders so they add up to the change.

**7c v3 (state races).** Some driver contracts (the governor races) are never resolved in the dataset; their
results are delivered separately under `data/eval_only/` (git-ignored) and only the evaluation reads them:

```
uv run python scripts/eval_recorded.py --llm-run <v3_run_id> --llm-state-at 2026-11-03T20:00:00Z \
    --compare-run <v1_run_id> --also-run <v2.2_run_id>,v2.2,2026-11-03T00:00:00Z \
    --sealed-results <results file name> [--contracts scenarios/midterms_2026_real_v3.contracts.yaml] \
    --changes-from 2026-10-20T01:00:00Z --split-from 2026-10-20T01:00:00Z \
    --targets scenarios/midterms_2026_real.targets.yaml
```

`--sealed-results` takes a bare file name in `data/eval_only/`; `--contracts` maps its tickers to contract ids
(default: the run's scenario's `.contracts.yaml`). Every driver the dataset leaves unresolved then needs a result
there, and the realized row fixes it too; the clear time still comes from the drivers resolved in the dataset.
`--split-from <UTC time>` adds where each forecast comes from by driver group (unscoped vs scoped drivers): the
realized row split into research priors and market evidence, the unconditional terms, and the change from that
time split into research and each group's odds.

### Scoring against the synthetic truth (phase 4)

```
make eval                      # = make score-math SEEDS=20
make score-math SEEDS=5 WORKERS=4
```

runs the **math tier** of the evaluation: no LLM, no `.env` needed. For each seed 0..SEEDS-1 it generates a
`midterms_v1` dataset into `data/synthetic/eval/midterms_v1_s<seed>/` (git-ignored; reused on the next run), runs
the market-move detector, the market attributor's code step, the code-only evidence review and the Bayesian
combine, and scores the result against the dataset's sealed truth (read only by `harness/eval`). It writes
`runs/eval_math_<time>_midterms_v1/score.md` and `score.json`. Expect about 30 s of CPU per seed; `WORKERS`
defaults to one process per core; `FIRST_SEED=n` scores seeds n..n+SEEDS-1 instead (also for `make eval`), and
`CALIBRATION=1` adds the session 4f interval diagnostics to the score. **You should see** one `PASS`/`FAIL` line per check, `overall: …` and the
paths; the command exits non-zero when any check fails. It is not part of `make check`.

```
make score RUN=<run_id>
```

scores a finished replay (the **full-system tier**) against the sealed truth of the dataset it ran on, at one hour
before the result is published (or at the run's end, if earlier). No LLM call. It writes `runs/<run_id>/score.md` and
`score.json`: the four checks, the forecasts against their true values, and diagnostics (the low-signal target,
misleading documents cited by accepted estimates, LLM calls and tokens per event, gate results, reviews awaiting
review, escalations). With 2–3 seeds the coverage lines are reported, not judged.

### The web app and its API (phase 5)

```
make app
make app RUN=replay_20261205T021740Z_a60389   # open on this run (7c v3, the final real run)
```

`RUN=` names the run the frontend opens when its URL names none (the run must be under `runs/`; else the server
refuses to start). Without it the frontend opens the newest run of the first scenario. A link can always pick a
run itself: `http://localhost:8000/#overview?run=<run_id>`.

`make app` serves the web app (FastAPI on uvicorn, port 8000) over the runs under `runs/`: the frontend at
<http://localhost:8000/> and the API under `/api` (its endpoint list, which you can try out, is at
<http://localhost:8000/api/docs>). `make api` is the same command. The VS Code route forwards port 8000 by itself.
On the `scripts/dev.sh` route the port is published on `127.0.0.1` only (a container created before that setting
needs `scripts/dev.sh rebuild` once). Nothing else on your network can reach it. Run a replay (`make replay ...`)
first, or the list is empty. Optional: `RUNS=dir` (another runs folder) and `PORT=n`. `fastapi` and `uvicorn` are
ordinary dependencies, installed by `make install` / `uv sync`. The frontend is plain HTML, CSS and JavaScript in
`app/` (no build step, no CDN; fonts are in `app/vendor/fonts/`). Every endpoint takes `as_of` (an ISO time with a
zone, e.g. `2026-10-05T12:00:00Z`) and returns the state as it was then. The matrix and evidence-graph endpoints
need the run's scenario file unchanged since the run (they answer 409 otherwise). The API never returns secrets,
environment values, prompts or raw LLM replies.
**You should see** `App on port 8000: http://localhost:8000/ ...`, then uvicorn's `Uvicorn running on
http://0.0.0.0:8000` (inside the container; use `localhost` in your browser). Stop it with Ctrl-C.

**Class demo in one command (phase 5f).**

```
scripts/demo.sh
```

builds the demo run, or reuses it (`runs/demo/api_test`: a scripted replay of the committed synthetic mini fixture,
about a minute the first time). It makes **no LLM calls**, uses no network and needs no `.env`. It then starts the
web app and prints the URL and a guided path through the screens (about 4 minutes).
- **Where it listens:** `127.0.0.1:8000` inside the container. The VS Code route forwards that port by itself. On
  the `scripts/dev.sh` route the container's published port needs `HOST=0.0.0.0 scripts/demo.sh` (still reachable
  only from your own machine, as with `make app`).
- **Options:** `PORT=n` for another port; `REBUILD=1` to rebuild the demo run first.
- **You should see** the guided path, then uvicorn's `Uvicorn running on http://127.0.0.1:8000`. Open
  <http://localhost:8000/>. Stop it with Ctrl-C.

**Frontend tests and screenshots (phase 5c).** `make test-js` runs the frontend's logic tests with Node's built-in
test runner (no npm packages; part of `make check`). The browser end-to-end test and the screenshot script use
Playwright with Chromium, which is installed in the dev container image (`.devcontainer/Dockerfile`; the
`playwright` Python package is a pinned dev dependency, and the two versions must match). Until your container is
rebuilt with that image, the browser test is skipped. To capture every screen for a visual review:
`uv run python scripts/screenshots.py --run-id <run_id>` saves light and dark, desktop and phone screenshots to
`runs/screens/<run_id>/` (git-ignored). It needs no LLM calls. `--picks HOUSE_D:yes,GOV_XX:no` (and
`--picks-target SYN_ENRG`) sets what the "Pick the winners" screen shows; by default nothing is picked.

**What-if timing check (session 5d).** The "Pick the winners" screen calls the what-if endpoint on every click. To
check it stays well under a second on the full scenario, run `make score-math SEEDS=1 FIRST_SEED=40` once (it writes
a store with all 8 targets and no LLM call), then
`uv run python scripts/time_what_if.py --store runs/eval_math_<time>_midterms_v1/seeds/s40.sqlite --dataset data/synthetic/eval/midterms_v1_s40`.
**You should see** one line per set of picks with its median time and `slowest median: … (OK)`; add `--profile`
to see where the time goes. It writes nothing.

**The API only answers requests addressed to `localhost:8000` or `127.0.0.1:8000`** (with `PORT=n`, that port).
This protects it from other web pages open in your browser. Any other host name gets `400`; from scripts, use
`http://localhost:8000/api/...`. Requests that change something (`POST`, `DELETE`) must send
`Content-Type: application/json`, even with an empty body (`-H 'Content-Type: application/json' -d '{}'` in curl).

**Starting and steering a replay from the API (phase 5b).** `POST /api/runs` starts a replay in a separate worker
process (`scripts/replay_worker.py`, output in `runs/<run_id>/worker.log`), so stopping or restarting the API
doesn't stop the run. The body needs the scenario's file name in `scenarios/` (just the name, e.g.
`midterms_2026_synthetic.yaml`), `start` and `end` (with a zone), **and both `max_llm_calls` and `max_tokens`**.
Even with the default `orchestrator: "rule"`, the research roles make real LLM calls on your subscription (or the
backend set by `HARNESS_LLM_BACKEND`). Optional: `step_seconds` (default 3600), `speed` (simulated hours per
second, default 1; `0` = as fast as possible), `run_id`, `start_paused`. Then:
`POST /api/runs/<id>/pause`, `/resume`, `/step` (one clock step while paused) and `DELETE /api/runs/<id>` (stop).
`GET /api/runs/<id>` shows the state; `GET /api/runs/<id>/stream` is the live feed (Server-Sent Events). Two things to
know, also shown in every run status: **stop is final**; and if the worker dies (container restart, crash),
`resume` restarts it from the run's last daily checkpoint, which redoes up to one simulated day and spends those
LLM calls again. The API refuses to start runs while `ANTHROPIC_API_KEY` is set.

**Operator actions (phase 5e)**, on runs started through the API that haven't ended (each body needs a `reason`):
- `POST /api/runs/<id>/budget` with `per_day` (tokens) and/or `max_llm_calls_per_day`. Each value can be lowered,
  or restored, between the per-event cap and the scenario's own value; never raised past the scenario file.
- `POST /api/runs/<id>/redirect` with `instance_id` and `instructions` (up to 2000 characters): new instructions for
  a live role instance.
- `POST /api/runs/<id>/flags` with `claim_id`: flag a claim as wrong. Every estimate citing it is held out of the
  forecast until it is re-reviewed. `POST /api/runs/<id>/flags/withdraw` with `claim_id` withdraws the flag.
- `POST /api/runs/<id>/escalations/<escalation id>/resolve` with `decision` (`accept` or `reject`), phase 5g: your
  verdict on an item of the escalation queue.
  - **Accept:** the escalated version reaches the forecast. It is refused (`422`) when a code gate failed in the
    escalated review; then only reject is possible.
  - **Reject:** the version never reaches the forecast, and the cell keeps its earlier accepted version or its status.
  - **When it can't be resolved:** an item whose estimate has a newer version is "superseded".
  - **Runs outside the API** (for example `make replay`) show the queue read-only.

`GET /api/runs/<id>/operator` shows the budget in force and its limits, the instances you can redirect and the
active flags. The API checks each action at once (`422` with the reason). The worker applies it at the replay clock
it has reached (also while paused) and records it in `runs/<id>/control.sqlite`. `GET /api/runs/<id>` lists each
action with `applied` or `rejected`. Applied actions show in the AI reasoning view and the changelog. In the web
app, these controls are on the AI reasoning screen (budget, redirect, the escalation queue with each item's gates
and reasons) and on each claim card (flag). `GET /api/escalations?run=<id>` lists the queue with each item's status
(`open`, `accepted`, `rejected` or `superseded`).

If you add a new setting, env var, tool or setup step, update this file in the same commit.

---

## 8. What never goes in git

| Stays local only | Where it lives |
|---|---|
| API keys, tokens, passwords | `.env` (copied from the committed `.env.example`, which has empty values) |
| Personal Claude Code settings and notes | `.claude/settings.local.json`, `CLAUDE.local.md`, `~/.claude` (container volume) |
| Any dataset: synthetic output, downloaded real market / price / news data | `data/` |
| Run outputs, LLM transcripts, logs, archives, SQLite files | `runs/`, `logs/`, `archive/`, `*.db`, `*.sqlite` |
| Editor / OS clutter | `.vscode/settings.json` (personal), `.DS_Store`, etc. |

All of these are in `.gitignore`, and `make check` fails if any of them is tracked. The only data in git is the
small synthetic test fixture under `tests/fixtures/`. Real recorded data never goes in git, not even a small sample
(it may have licensing limits).

Personal tweaks to Claude Code permissions go in `.claude/settings.local.json` (ignored), not in the shared
`.claude/settings.json`.

**If you accidentally committed a secret** (even if you haven't pushed):
1. **Tell the team** right away.
2. **Revoke the key immediately** (e.g. Anthropic Console → API keys → delete it) and make a new one.
   Assume it is compromised the moment it was committed.
3. Then remove it from git history (ask a teammate for help; tools like `git filter-repo`). **Deleting the file in a
   new commit is not enough** — the old commit still contains it.

---

## 9. Troubleshooting

**Docker isn't running** — `Cannot connect to the Docker daemon`, `error during connect`, or *Reopen in Container*
fails immediately. Start Docker Desktop and wait until it says "Engine running", then try again.

**Build fails at the firewall step** (`postStartCommand`, `iptables` errors, `Operation not permitted`).
The container needs the `NET_ADMIN` / `NET_RAW` capabilities, which `devcontainer.json` requests. Make sure Docker
Desktop is up to date and (Windows) uses the WSL 2 engine. Then F1 → **Dev Containers: Rebuild Container**.
If it says `Failed to resolve <domain>`, your network or DNS was down during startup: check your internet and rebuild.

**`pypi.org` stops working after hours** (`uv sync` or `make install` hangs or fails, doctor says pypi.org not reachable).
The firewall looks up the allowed sites' addresses when the container starts, and big sites change addresses.
Rerun it: `sudo /usr/local/bin/init-firewall.sh`. If `uv sync` is blocked for a *new* site, that site isn't on the
allowlist — ask the team before adding it to `.devcontainer/init-firewall.sh` (we don't loosen the firewall casually).

**`claude` asks you to log in again.** This happens if the Docker volume was deleted (e.g. "remove volumes", Docker
reset). Just log in again (step 5). A normal *Rebuild Container* keeps your login.

**`make doctor` shows the wrong Claude account.** Run `claude auth logout`, then `claude` and log in as yourself.

**`git clone` says `Repository not found`.** The repo is private. Either you haven't accepted the collaborator invite
yet, or your computer is logged in to GitHub as a different account. On Windows: *Credential Manager → Windows
Credentials →* remove `git:https://github.com`, then clone again and log in as the right account.
On macOS: Keychain Access → search `github.com` → delete, then clone again.

**`git commit` outside the container fails with `pre-commit not found` / `No such file`.** The hook is installed inside
the container. Commit from the VS Code terminal inside the container.

**`uv: command not found` / `make: command not found`.** You're in a terminal on your own computer, not in the
container. Use the VS Code terminal while the bottom-left says *Dev Container*.

**Apple Silicon vs Intel Macs.** Both work: the image builds natively for your chip (arm64 or amd64). Install the
Docker Desktop build that matches your Mac. The first build on Apple Silicon may take a little longer.

**WSL: `could not read Username for 'https://github.com'`.** Git in WSL has no GitHub login yet: run the
`git config --global credential.helper ...` command from step 2, then try again.

**Windows: Reopen in Container fails for a repo inside WSL.** Docker Desktop → Settings → Resources →
WSL integration → turn on **Ubuntu** → Apply & restart.

**Windows: slow file access or a slow build.** Clone the repo inside WSL 2 (`\\wsl$\Ubuntu\home\<you>\dev\fin556`)
instead of `C:\...`, and keep it out of OneDrive. Open it with `code .` from the WSL terminal, then *Reopen in Container*.

**Windows: `\r` errors** like `bash\r: No such file or directory`. A file got Windows line endings. The repo's
`.gitattributes` prevents this on fresh clones; to fix an existing clone run `git add --renormalize . && git status`
in the container and ask the team.

**Anything else:** run `make doctor`, copy the output (it contains no secrets — but double-check before posting),
and ask the team.
