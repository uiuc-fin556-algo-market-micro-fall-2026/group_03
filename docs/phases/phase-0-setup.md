# Phase 0 — Repo and dev container setup

Goal: an empty but working repo that every teammate opens in the **same dev container**, with Claude Code
installed inside it, a locked-down network, and `make check` passing on a smoke test.

No harness code is written in this phase.

---

## Part A — What you do by hand (about 20 minutes, once per laptop)

1. **Install Docker Desktop** (macOS / Windows) or Docker Engine (Linux) and start it.
2. **Install VS Code** and the **Dev Containers** extension (`ms-vscode-remote.remote-containers`).
3. **Create the repo**
   ```
   mkdir event-research-harness && cd event-research-harness
   git init
   mkdir -p docs/phases
   ```
   Copy in `CLAUDE.md` (root), `docs/phases/phase-0-setup.md`, `docs/phases/phase-1.md`,
   and the master design as `docs/design.md` (export the doc to Markdown, or paste its text).
   Create an empty `docs/decisions.md`.
4. **Bootstrap with Claude Code on your laptop** (this one session runs outside a container, because the
   container doesn't exist yet). From the repo folder run `claude`, then paste the prompt in Part B.
   Review every file it writes before accepting — this is the only session with access to your machine.
   - No Claude Code on your laptop? Create `.devcontainer/devcontainer.json` containing only the minimal
     config in the "Fallback" box below, Reopen in Container, run `claude` there, and paste the Part B prompt.
5. **Open in the container.** In VS Code: Command Palette → *Dev Containers: Reopen in Container*.
   First build takes a few minutes.
6. **Inside the container:** run `claude` and choose **log in with your Claude account** (subscription, not API key).
   Then `cp .env.example .env` (you can leave every value empty for now), then run `make doctor` and `make check`.
7. **Create the GitHub repo as Private** (GitHub → New repository → *Private*; add teammates as collaborators).
   Before the first push, run `git status` and confirm that `.env`, `data/` and `.claude/settings.local.json` are **not**
   listed. Then commit and push.
8. Teammates follow `SETUP.md` (which Claude Code writes in Part C), not this file.

> **Fallback minimal devcontainer.json** (only if you need to bootstrap without Claude Code on the host):
> ```json
> {
>   "image": "mcr.microsoft.com/devcontainers/python:3.12",
>   "features": { "ghcr.io/anthropics/devcontainer-features/claude-code:1.0": {} }
> }
> ```

---

## Part B — Prompt to paste into Claude Code

```
Read CLAUDE.md and docs/phases/phase-0-setup.md (Part C). We are doing Phase 0 only.
This is a private git repo shared with teammates: nothing private (keys, data, personal settings) may be
committed, and SETUP.md must let a new teammate get set up without asking anyone.
Propose a plan listing every file you will create, then wait for my approval before writing anything.
Base the container on Anthropic's reference dev container for Claude Code
(github.com/anthropics/claude-code/.devcontainer: Dockerfile, devcontainer.json, init-firewall.sh)
and adapt it for Python 3.12 + uv as described in Part C. Do not install anything on my host machine.
```

---

## Part C — What Claude Code builds

### C1. `.devcontainer/`
- `Dockerfile`
  - Start from Anthropic's reference Dockerfile (or `mcr.microsoft.com/devcontainers/python:3.12` plus the
    Claude Code dev container feature `ghcr.io/anthropics/devcontainer-features/claude-code:1.0`).
  - Python 3.12, `uv`, git, make, `jq`, and the packages the firewall script needs (iptables, ipset, etc.).
  - Non-root user; workspace mounted at `/workspace`.
- `devcontainer.json`
  - Builds the Dockerfile; runs the firewall script on start (`postStartCommand`), which needs
    `--cap-add=NET_ADMIN` and `--cap-add=NET_RAW` in `runArgs`, as in the reference.
  - Named volume for Claude Code config (`~/.claude`) so login survives rebuilds, as in the reference
    (`source=claude-code-config-${devcontainerId}`).
  - Named volume for the uv cache.
  - `postCreateCommand`: `uv sync`.
  - VS Code extensions: Python, Pylance, Ruff, Jupyter.
  - Loads `.env` into the container environment if present.
- `init-firewall.sh`
  - Default-deny outbound, adapted from the reference script.
  - Allowlist: Anthropic API and Claude Code auth domains (keep the reference list), GitHub, PyPI
    (`pypi.org`, `files.pythonhosted.org`), the VS Code marketplace and update domains from the reference.
  - A clearly marked, **commented-out** block for later data sources, with a comment explaining it is
    enabled in the real-data phase:
    `# api.elections.kalshi.com, gamma-api.polymarket.com, clob.polymarket.com, <price data vendor>`
  - The script verifies itself at the end: a request to `example.com` must fail and one to `pypi.org` must succeed.

### C2. Python project
- `pyproject.toml` (uv): package `harness`, Python `>=3.12,<3.13`.
  - Runtime deps: `pydantic>=2`, `pandas`, `pyarrow`, `numpy`, `statsmodels`, `anthropic`, `python-dotenv`.
  - Dev deps: `pytest`, `hypothesis`, `ruff`, `mypy`, `pandas-stubs`.
  - Ruff config: line length 100, rules `E,F,I,B,UP,SIM`. mypy: strict on `harness/`.
- `Makefile` with exactly the targets listed in `CLAUDE.md` (`synth` may print "not implemented until Phase 1").
- Empty package skeleton matching the layout in `CLAUDE.md` (`__init__.py` files only).
- `tests/test_smoke.py`: imports `harness` and asserts Python is 3.12.

### C3. Privacy guards (see "Privacy and git" in CLAUDE.md)
- `.gitignore`, grouped with a comment on each group:
  - secrets: `.env`, `.env.*` but **not** `!.env.example`; `*.pem`, `*.key`, `secrets/`
  - personal Claude Code files: `.claude/settings.local.json`, `CLAUDE.local.md`, and any credential file
    (`.credentials.json`, `*credentials*`, `*.token`) anywhere in the repo, as a safety net (logins normally live in
    `~/.claude`, outside the repo)
  - data and outputs: `data/`, `runs/`, `logs/`, `archive/`, `*.db`, `*.sqlite*`, `*.parquet` outside `tests/fixtures/`
    (use `!tests/fixtures/**` so the synthetic fixture stays committed)
  - Python/tool caches: `.venv/`, `__pycache__/`, `.mypy_cache/`, `.ruff_cache/`, `.pytest_cache/`, `.hypothesis/`
  - editor/OS: `.vscode/settings.json`, `.idea/`, `.DS_Store`
- `.env.example`: every env var the project uses, with **empty** values and a one-line comment each:
  - `HARNESS_LLM_BACKEND=cli` — "cli (default, uses your Claude login) | api | fake".
  - `HARNESS_ANTHROPIC_API_KEY=` — "optional; only for the api backend; tests never use it".
  - A prominent comment: "Do NOT add ANTHROPIC_API_KEY here. If it is set, Claude Code will use the API key
    instead of your Claude subscription."
  - Placeholder lines, commented out, for later data-source keys.
- `devcontainer.json` must not set or forward `ANTHROPIC_API_KEY`.
- `.claude/settings.json` (committed, shared): permission rules that **deny** `Read(./.env)`, `Read(./.env.*)`,
  `Read(./secrets/**)`, and deny `Bash(git push --force*)`; allow `make *`, `uv run *`, `pytest *`, `git status`, `git diff *`.
  Personal overrides go in the ignored `.claude/settings.local.json`.
- Secret scanning: `.pre-commit-config.yaml` with `gitleaks` plus `check-added-large-files` (limit ~500 KB),
  so a big data file or a key can't be committed by accident. `make install` also runs `pre-commit install`;
  `make check` runs `pre-commit run --all-files`. (Add `pre-commit` to dev deps.)
- `tests/test_repo_hygiene.py`: fails if `git ls-files` contains `.env`, anything under `data/`, `runs/`, `logs/`,
  `archive/`, a `*.local.*` file, any file whose name contains `credential` or ends in `.token`, or a file over
  500 KB; and if `.env.example` has any non-empty value.
- **One login per person.** The Claude login volume is per machine (`claude-code-config-${devcontainerId}`), never a
  bind mount of a shared folder, and nothing in the repo or `devcontainer.json` may contain or copy Claude credentials.

### C4. Setup docs for teammates — `SETUP.md` (the most important file in this phase)
Written for a teammate who has never used dev containers and wasn't in the setup session. Numbered steps,
exact commands, and what you should see after each one. Sections:
1. **What you need first**: Docker Desktop (with download links per OS, and "make sure it's running"),
   VS Code + Dev Containers extension, git, a GitHub account added to the private repo, and a Claude account
   with a subscription (Pro or Max). An API key is optional and only needed for the `api` backend.
2. **Get the code**: `git clone …`, `cd …`, open the folder in VS Code.
3. **Open the container**: *Reopen in Container*; expected first-build time; how to tell it worked.
4. **Your private settings**: `cp .env.example .env`, fill in values. Explain in plain words that `.env` stays
   on your computer only, is git-ignored, and must never be pasted into chats, issues or commits.
5. **Log in to Claude Code** inside the container (`claude` → log in with your Claude account). The login is stored in a
   container volume, not the repo, and the harness's real LLM runs use this same login through the `claude` CLI.
   Warn clearly: do not export `ANTHROPIC_API_KEY` anywhere (shell profile, `.env`, Windows env vars), or usage
   goes to the API bill instead of the subscription. Mention the subscription's usage limits: long runs can pause.
   State plainly: **everyone logs in with their own Claude account.** Cloning the repo never gives you anyone
   else's login, and you never share yours (no copying `~/.claude`, no sharing tokens). `make doctor` shows which
   account you're logged in as, so you can check it's you.
6. **Check everything**: `make doctor` then `make check`, with the expected output.
7. **Daily workflow**: pull → open container → work one phase at a time with Claude Code → `make check` →
   commit by file name → push. Branch naming (`phase-1a-models` etc.) and "open a PR, a teammate reviews".
8. **What never goes in git**: the table from CLAUDE.md, plus "if you accidentally committed a secret: tell the team,
   **revoke the key immediately**, then remove it from history" (deleting the file in a new commit is not enough).
9. **Troubleshooting**: Docker not running; build fails on firewall step (Docker Desktop needs NET_ADMIN, how to rebuild);
   `claude` asks to log in again; `uv sync` blocked (firewall allowlist); Apple Silicon vs Intel notes; Windows: clone
   inside WSL2 for speed.
- `README.md`: one paragraph on the project and a link to `SETUP.md`. `SETUP.md` is the single source for setup.

### C5. `make doctor` — `scripts/doctor.py`
Prints a ✅/❌ line per check, with a one-line fix hint for each ❌, and **never prints a secret value**:
running inside the dev container; Python 3.12; `uv` present; `claude` on PATH and logged in, **printing which
account is logged in** (the account's email/name only, shown locally, never logged or written to a file)
(e.g. `claude auth status` or a tiny headless call — Claude Code checks the right command with `claude --help`);
`.env` exists; `HARNESS_LLM_BACKEND` is valid; `HARNESS_ANTHROPIC_API_KEY` reported as "set"/"not set (fine unless
backend=api)"; **❌ if `ANTHROPIC_API_KEY` is set in the environment**, with a fix hint; pre-commit hook installed;
firewall active (`example.com` blocked, `pypi.org` reachable); `git status` clean of ignored-but-forced files.

### C6. Other
- `docs/decisions.md`: a heading and a template entry (date, decision, options considered, reason, phase).

### Out of scope for Phase 0
Postgres / Docker Compose, CI, any harness code, any data download.

---

## Acceptance checklist

- [ ] Container builds from scratch on at least two teammates' machines.
- [x] `claude` runs inside the container and stays logged in after *Rebuild Container*.
- [x] Inside the container: `curl -sI https://example.com` fails; `uv pip install --dry-run requests` succeeds.
- [x] `make check` passes (lint, typecheck, smoke test, repo-hygiene test, secret scan).
- [x] `make doctor` is all ✅ and prints no secret values.
- [x] Privacy guard test: create a fake `.env` with `HARNESS_ANTHROPIC_API_KEY=sk-ant-test123…` (a made-up value, never a real key), run `git add -f .env && git commit` —
      the pre-commit hook blocks it. Also try committing a 2 MB file under `data/` — blocked. Clean up afterwards.
- [x] Claude Code inside the container cannot read `.env` (ask it to; it should be denied by `.claude/settings.json`).
- [x] The GitHub repo is set to **Private**.
- [ ] A teammate's fresh clone + container asks them to log in to Claude (it does not arrive logged in), and after
      logging in, `make doctor` shows **their** account, not yours.
- [ ] A teammate who wasn't in the setup session gets from zero to `make check` passing using **only `SETUP.md`**,
      and notes anything unclear; fix `SETUP.md` before closing the phase.

## Phase 0 summary

**Status (2026-11-16):** done on the first machine (Windows 11 + WSL 2 + Docker Desktop). 8 of 10 checklist items
verified; the two teammate items (second machine, SETUP.md-only dry run) are open and close the phase.

**What was built**
- Dev container (`.devcontainer/`): Anthropic's reference Claude Code container on `node:22-bookworm`, plus pinned
  uv and gitleaks, uv-managed Python 3.12, a virtualenv outside the repo, and per-machine named volumes for the
  Claude login and uv cache. Never sets `ANTHROPIC_API_KEY`.
- Firewall (`init-firewall.sh`): default-deny outbound with an allowlist (GitHub, PyPI, Anthropic/Claude login, npm,
  VS Code); IPv6 blocked; data-source domains present but commented out; self-verification. Also rerunnable,
  fails closed on any error, and retries DNS (all three are fixes to the reference script).
- `scripts/dev.sh`: terminal-only option (`up`/`shell`/`status`/`stop`/`rebuild`); the firewall runs on every start.
- Python project: `pyproject.toml`, `uv.lock`, `Makefile` (CLAUDE.md targets; `synth` stubbed), empty `harness/`.
- Privacy guards: `.gitignore`, `.env.example` (all empty), `.claude/settings.json` (deny `.env`, secrets,
  force-push), pre-commit with gitleaks + 500 KB file limit, `.gitleaks.toml` adding a rule for Claude login tokens,
  `tests/test_repo_hygiene.py`.
- `scripts/doctor.py` (`make doctor`), `SETUP.md`, `README.md`, `docs/decisions.md`.

**How it was verified:** `make check` passes (ruff, mypy strict, 11 tests, pre-commit, gitleaks history scan);
`make doctor` all ✅; firewall blocks example.com/Google/Pastebin/raw IPs and allows PyPI/GitHub/Anthropic, survives
7 back-to-back reruns and container restarts, and a forced failure leaves no network; the hook blocks a fake API
key in `.env`, a fake Claude login token in an ordinary file, and a 2 MB file in `data/`; with `Read` explicitly
allowed, Claude Code is still denied reading `.env`; the Claude login survives a full rebuild; the pushed history
contains no secrets or private files.

**Deferred / not done:** CI (out of scope); the VS Code *Reopen in Container* route was built but only the
terminal route (`scripts/dev.sh`, same image and settings) was exercised end to end; macOS / Apple Silicon untested.

**Known gaps:** DNS (UDP 53) is open to any resolver and GitHub is fully allowed, both inherited from the reference
design; firewall IPs for CDN-hosted domains are resolved at start and can go stale (rerun the script);
`Read(./.env.*)` also blocks Claude from reading `.env.example`; `scripts/dev.sh` duplicates `devcontainer.json`
settings and must be kept in sync by hand.
