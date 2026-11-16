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
