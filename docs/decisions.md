# Decisions log

Every non-obvious choice, assumption or deviation from a spec goes here, newest at the bottom.
Code that relies on an assumption is marked `# ASSUMPTION:` and points to the entry.

## Template

### YYYY-MM-DD — Short title
- **Phase:** N
- **Decision:** what we chose.
- **Options considered:** A, B, C.
- **Reason:** why this one.

---

### 2026-11-16 — Force LF line endings with `.gitattributes`
- **Phase:** 0
- **Decision:** `.gitattributes` sets `* text=auto eol=lf`.
- **Options considered:** rely on each person's `core.autocrlf`; force LF in the repo.
- **Reason:** on Windows, `core.autocrlf=true` checks out `init-firewall.sh` and the `Makefile` with CRLF,
  which breaks them inside the Linux container. Forcing LF works the same on every machine.

### 2026-11-16 — `HARNESS_LLM_BACKEND` is empty in `.env.example`
- **Phase:** 0
- **Decision:** `.env.example` has `HARNESS_LLM_BACKEND=` (empty); empty means `cli`. The comment lists `cli | api | fake`.
- **Options considered:** `HARNESS_LLM_BACKEND=cli` as the spec's C3 example shows; empty value.
- **Reason:** the same spec section requires the hygiene test to fail on any non-empty value in `.env.example`.
  Keeping every value empty keeps that rule simple and strict. Code (Phase 1d) must treat empty/unset as `cli`.

### 2026-11-16 — gitleaks runs as a system binary; `make check` also scans history
- **Phase:** 0
- **Decision:** gitleaks is installed as a pinned binary in the dev container image and run from a `local`
  pre-commit hook (`gitleaks git --pre-commit --staged`). `make check` additionally runs `gitleaks git` over
  the whole commit history.
- **Options considered:** upstream `gitleaks` hook (language `golang`); `gitleaks-docker`; system binary.
- **Reason:** the golang hook downloads a Go toolchain on first run, which the firewall blocks, and Docker is
  not available inside the container. The staged-only hook checks nothing during `pre-commit run --all-files`,
  so the history scan is what makes `make check` a real secret scan.

### 2026-11-16 — `Read(./.env.*)` deny also covers `.env.example`
- **Phase:** 0
- **Decision:** keep the spec's deny rule as written.
- **Options considered:** narrower patterns that skip `.env.example`.
- **Reason:** Claude Code deny rules have no exceptions, so Claude Code cannot read or edit `.env.example`.
  This is the safe side; a human edits `.env.example` when a new variable is added (and updates SETUP.md).

### 2026-11-16 — Dev container: Node 22 base, uv-managed Python 3.12, virtualenv outside the repo
- **Phase:** 0
- **Decision:** base image `node:22-bookworm` (reference uses `node:20`); Python 3.12 installed by `uv python install`
  at build time; `UV_PYTHON_DOWNLOADS=never` at runtime; the virtualenv is `/home/node/.venv`
  (`UV_PROJECT_ENVIRONMENT`), not `./.venv`. uv 0.13.6 and gitleaks 8.30.1 are pinned.
- **Options considered:** `mcr.microsoft.com/devcontainers/python:3.12` + Claude Code feature; reference Dockerfile + uv.
- **Reason:** stays closest to Anthropic's reference (firewall, sudoers, volumes) while adding Python. Node 20 is
  end-of-life. Installing Python at build time means the firewall never has to allow interpreter downloads.
  A venv on the bind mount is slow on Windows/macOS and gets synced by OneDrive/iCloud; inside the container it is fast
  and is rebuilt by `make install`.

### 2026-11-16 — Firewall additions to the reference allowlist
- **Phase:** 0
- **Decision:** add `pypi.org`, `files.pythonhosted.org` (required) and the Claude login domains `claude.ai`,
  `console.anthropic.com`, `platform.claude.com`, `statsig.anthropic.com` (optional: a resolve failure is a warning).
  Block IPv6 outbound when ip6tables is usable. Self-check also verifies `pypi.org` is reachable.
  Kalshi / Polymarket / price-vendor domains are present but commented out until the real-data phase.
- **Options considered:** reference list only; wildcard CDN ranges.
- **Reason:** the default LLM backend is the `claude` CLI on a subscription login, which refreshes tokens via the
  claude.ai / console domains. The reference script only filters IPv4, so IPv6 would bypass it.
  Note: CDN IPs are resolved once at container start; if PyPI starts failing hours later, rerun the firewall (SETUP.md).

### 2026-11-16 — `.env` is loaded by the container shell, not by Docker
- **Phase:** 0
- **Decision:** `.devcontainer/load-env.sh` is sourced by `.bashrc`/`.zshrc` and exports `/workspace/.env` if present.
- **Options considered:** `runArgs: ["--env-file", ".env"]`; `initializeCommand` that creates an empty `.env`.
- **Reason:** `--env-file` makes the container fail to start when `.env` doesn't exist yet, and creating `.env`
  automatically hides whether someone has set it up. The harness code still loads `.env` itself via python-dotenv.

### 2026-11-16 — Firewall script: rerunnable, fails closed, retries DNS
- **Phase:** 0
- **Decision:** three fixes to the reference `init-firewall.sh`:
  1. Before the GitHub ranges fetch, allow reply traffic and HTTPS to `api.github.com` only, so a **rerun** works
     (flushing rules keeps the old DROP policies, so the reference script's fetch times out on any rerun).
  2. An `EXIT` trap sets every default policy to DROP if the script fails, so a failed setup leaves **no** outbound
     network rather than an open one (the reference leaves the network open if it fails on first run).
  3. DNS lookups and the "must be reachable" checks retry (`dig +tries=3`, `curl --retry ... --retry-all-errors`);
     Docker Desktop's DNS dropped lookups during fast back-to-back reruns.
- **Options considered:** reset policies to ACCEPT at the start of each run (opens the network for a few seconds);
  tell people to restart the container instead of rerunning.
- **Reason:** SETUP.md and `make doctor` tell people to rerun the script, so it must work; failing closed is the safe
  default. Tested: 7 consecutive runs pass, a forced failure blocks everything, a normal rerun restores the allowlist.

### 2026-11-16 — Terminal-only option: `scripts/dev.sh`
- **Phase:** 0
- **Decision:** add `scripts/dev.sh` (`up`/`shell`/`status`/`stop`/`rebuild`) that runs the same image with the same
  capabilities, volumes and env as `devcontainer.json`, for people who don't use VS Code. The container's start
  command runs the firewall, and results go to a tmpfs (`/run/harness`) so each start reports its own result.
- **Options considered:** VS Code only; the `@devcontainers/cli` (needs Node on the host); plain `docker run` docs.
- **Reason:** with plain Docker nothing runs `postStartCommand`, so after a reboot the container would start with
  open network until someone remembered to rerun the firewall. Making it part of the container's start command
  means it can't be forgotten. No host install needed. `devcontainer.json` remains the source of truth for settings;
  keep the two in sync when either changes.

### 2026-11-16 — Secret scan also catches Claude login tokens (`.gitleaks.toml`)
- **Phase:** 0
- **Decision:** `.gitleaks.toml` extends the built-in rules with `anthropic-any-token`
  (`sk-ant-<letters><2 digits>-...`), which covers subscription OAuth access/refresh tokens (`sk-ant-oat01-`,
  `sk-ant-ort01-`) as well as API/admin keys. `.gitignore` also ignores `.claude.json` (account email/org id).
  `tests/test_repo_hygiene.py` generates fake tokens at run time and fails if gitleaks stops catching them.
- **Options considered:** rely on the built-in rules; ignore-patterns only.
- **Reason:** tested: the built-in rules caught none of three fake login tokens. The default LLM backend uses the
  subscription login, so its tokens are the secret most likely to exist on a dev machine. The rule deliberately
  does not match the spec's placeholder `sk-ant-test123…`.

### 2026-11-16 — Placeholder defaults for `TriggerRules` and `Budget`
- **Phase:** 1a
- **Decision:** `TriggerRules`: `min_move_pts=5.0` (probability points on a 0–100 scale), `window=1h`,
  `debounce=30m`, `liquidity_floor=0.0` (same units as quote `volume`). `Budget`: `per_event=50_000`,
  `per_day=1_000_000`, in LLM tokens; `per_event` may not exceed `per_day`.
- **Options considered:** leave the fields required with no defaults; pick values now.
- **Reason:** the spec asks for defaults, but the real values are open questions §16.2 and §16.3. These are
  placeholders marked `# ASSUMPTION:` in `harness/core/models.py`, to be revisited when the router (Phase 3)
  and the budget meter exist.

### 2026-11-16 — `next_version` requires `created_at`
- **Phase:** 1a
- **Decision:** every core object needs an explicit `created_at` (no wall-clock default), and
  `next_version(**changes)` raises unless `created_at` is among the changes. It also refuses to change
  `id`, `version` or `schema_version`, and re-validates the whole object.
- **Options considered:** default `created_at` to `datetime.now(UTC)`; take a `Clock` argument.
- **Reason:** objects created during a replay must carry replay time, so two runs of the same replay produce
  identical objects. A wall-clock default would leak real time in silently.

### 2026-11-16 — Core object ids
- **Phase:** 1a
- **Decision:** ids are a type prefix (`scn_`, `mkt_`, `out_`, `act_`, `tgt_`, `clm_`, `est_`, `fct_`, `evt_`)
  followed by `uuid4().hex`, via `Model.new_id()`. The prefix is validated on every load. Callers that need
  deterministic ids (generator, tests) pass their own id.
- **Options considered:** random uuid4; ids derived from content or a seed.
- **Reason:** simplest; content-derived ids can be added later without changing the field type.

### 2026-11-16 — `Claim` requires both `source_id` and `source_url`
- **Phase:** 1a
- **Decision:** both are required and must not be blank, as must `text` and `quoted_span`.
  `published_at` must not be after `retrieved_at`.
- **Options considered:** require at least one of the two.
- **Reason:** the canonical document table has both a `doc_id` and a `source_url`, so every claim can carry
  both; the stricter rule is easier to relax later than to tighten.

### 2026-11-16 — Core object conventions: strict types, plain lists, UTC normalisation, one schema version
- **Phase:** 1a
- **Decision:**
  - Models are `frozen`, `extra="forbid"`, `strict=True` (no `"0.8"` → `0.8` coercion) and reject NaN/inf.
  - List and dict fields stay `list` / `dict` as the spec says. `frozen` stops reassignment but not in-place
    mutation of a list; `next_version` deep-copies so versions never share containers. Code must not mutate them.
  - `harness/core/timeutils.py` (`ensure_utc`, `UtcDatetime`) is shared by models and clock: naive datetimes
    raise, aware datetimes in other zones are converted to UTC.
  - Only `schema_version == "1.0"` loads; any other value fails loudly.
- **Options considered:** tuples for list fields; lax coercion; accepting any `schema_version`.
- **Reason:** keeps the spec's field types and JSON shape while failing early on bad input.

### 2026-11-16 — `ReplayClock.iter_steps` shortens the last step
- **Phase:** 1a
- **Decision:** `iter_steps(delta)` yields `now()` first, then advances by `delta` and yields each new time;
  when `delta` does not divide the remaining range, the last step is shortened so the final value is
  exactly `end`. Consuming the generator advances the clock.
- **Options considered:** raise when `delta` does not divide the range; stop at the last full step before `end`.
- **Reason:** "covers the range exactly" in the spec; a replay should always reach its end.
