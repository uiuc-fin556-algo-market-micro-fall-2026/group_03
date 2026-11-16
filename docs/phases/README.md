# Phase index

One file per phase. Work one phase at a time (see `CLAUDE.md`, "How we work"). Each spec has the same shape:
goal, sessions (Na, Nb, …: one Claude Code session and one or more commits each), out of scope, acceptance
checklist, and a summary that Claude Code fills in when the phase is done.

| Phase | File | What it delivers | Depends on | Semester |
|---|---|---|---|---|
| 0 | `phase-0-setup.md` | Repo, dev container, privacy guards, `SETUP.md` | — | Core |
| 1 | `phase-1.md` | Core objects, data interfaces, canonical data format, replay clock, synthetic midterm data, LLM clients | 0 | Core |
| 2 | `phase-2.md` | One static research pass: store, tool layer, planner, researchers, analysts, aggregator, report (**v1 milestone**) | 1 | Core |
| 3 | `phase-3.md` | Event-driven loop on replayed events: detector, router, orchestrator, directives, budgets | 2 | Core |
| 4 | `phase-4.md` | Market attributor, verifier panel, Bayesian update, Monte Carlo intervals, scoring vs synthetic truth | 3 | Core |
| 5 | `phase-5.md` | Single-scenario frontend (FastAPI + custom web page, matching the mockup) | 4 (3 is enough to start) | Core |
| 7 | `phase-7.md` | **Recorded 2026 midterm data** and a replay on it | 1 for 7a; 4 for 7c | Core |
| 6 | `phase-6.md` | Overview board and cross-scenario link graph | 5, and a second scenario | Stretch |
| 8 | `phase-8.md` | Resolution scoring on the archive; sentiment-indicator series | 7 | Stretch |
| 9 | `phase-9.md` | A second scenario from a different domain, to prove the harness is generic | 4 | Stretch |

Phase numbers follow the roadmap in `docs/design.md` §15. The order we actually build in is:

```
0 → 1 → 2 → 3 → 4 → 5 → 7c (midterm replay)        ← semester goal
          └──── 7a/7b (download + map real data) runs in parallel, starting right after phase 1
stretch: 9 → 6 → 8
```

**Why 7a starts early:** the real-data replay depends on getting historical Kalshi / Polymarket prices, target
prices and dated news for June–November 2026. Find out early what is available and save it, before sources
change or remove history. 7a only needs the canonical format from phase 1.

**Cost rule for every phase:** all tests use `FakeLLM`. Real LLM runs (CLI backend, your own Claude login) are
manual, budget-capped, and listed under each phase's "manual runs". Never put a real LLM call in `make check`.

**Starting a phase in Claude Code** (paste, changing N):
```
Read CLAUDE.md, docs/design.md and docs/phases/phase-N.md. We are doing Phase N only, session Na.
Propose a plan (files, order, tests first), then wait for my approval.
```
