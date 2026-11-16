# Phase 1 — Core objects, data interfaces, replay clock, synthetic midterm data

Goal: the foundation everything else stands on.
1. The nine core objects as versioned Pydantic models.
2. Data interfaces with a hard point-in-time (`as_of`) guarantee.
3. **One canonical on-disk data format**, plus a single file-store adapter that reads it.
4. A deterministic replay clock.
5. A synthetic 2026-midterm dataset with a sealed, known ground truth, written in the canonical format.
6. An `LLMClient` interface with a `FakeLLM` for tests.

**Key idea:** the synthetic generator and the future real-data downloader both write the *same* canonical
format, and the same `FileStoreAdapter` reads both. Moving from mock to recorded real 2026 data is then
"point the adapter at a different folder". A live adapter can come much later behind the same interfaces.

No agents, tools, orchestrator, math beyond the generator, frontend, or database in this phase.

Suggested order (one Claude Code session each, commit after each):
**1a** models + clock → **1b** canonical schema + interfaces + file-store adapter + contract tests →
**1c** synthetic generator + truth + sanity tests → **1d** LLM client + FakeLLM, `make synth`, summary.

---

## 1a. Core objects — `harness/core/models.py`

Every object has: `id: str` (prefixed, e.g. `scn_…`, `clm_…`), `version: int` (starts at 1),
`created_at: datetime` (UTC, tz-aware), `schema_version: str` (module constant, start at `"1.0"`).
Objects are immutable (`frozen=True`); a change means a new object with `version + 1` and the same `id`.
Provide `next_version(**changes)` on a shared base class.

| Object | Key fields (minimum) |
|---|---|
| `Scenario` | `question`, `driver_market_ids: list[str]`, `target_ids: list[str]` (may be empty → discovery later), `trigger_rules: TriggerRules` (min_move_pts, window, debounce, liquidity_floor — with defaults), `budget: Budget` (per_event, per_day), `domain_tags: list[str]` |
| `DriverMarket` | `contract_id`, `venue`, `title`, `outcome_id`, `resolves_at`, `resolution: Resolution | None` |
| `Outcome` | `label`, `components: dict[str, bool]` (contract_id → yes/no; one entry for simple outcomes, several for joint) |
| `ActorProfile` | `name`, `kind`, `stances: list[Stance]` where `Stance = {topic, position, claim_ids, confidence}` |
| `ImpactTarget` | `target_id`, `kind` (`asset` / `contract` / `topic`), `ticker: str | None`, `metadata: dict` |
| `Claim` | `text`, `source_id`, `source_url`, `quoted_span`, `retrieved_at`, `published_at`, `confidence: float [0,1]`, `about: list[str]` (actor/target ids) — validation rejects a missing source or empty quote |
| `ImpactEstimate` | `outcome_id`, `target_id`, `status: Literal["estimated","no_detectable_effect","pending"]`, `mean`, `sd` (both required iff `estimated`, forbidden otherwise), `horizon`, `claim_ids`, `method` |
| `Forecast` | `scenario_id`, `as_of`, `target_id`, `status` (same three values), `mean`, `ci_low`, `ci_high`, `ci_level`, `input_estimate_ids`, `probabilities_used: dict[str,float]` |
| `Event` | `kind: Literal["market_move","new_source","heartbeat","user_edit","resolution"]`, `occurred_at`, `payload: dict` |

Tests: JSON round-trip for each; `next_version` increments and keeps `id`; naive datetimes rejected;
`ImpactEstimate`/`Forecast` with status `no_detectable_effect` cannot carry a `mean`; `Claim` without
`quoted_span` is rejected. No domain words in this module (CLAUDE.md "Do not").

## 1a. Replay clock — `harness/core/clock.py`

- `Clock` protocol: `now() -> datetime`.
- `ReplayClock(start, end)`: `now()`, `advance_to(t)` (error if `t` is before `now()` or after `end`),
  `step(delta)`, `iter_steps(delta)` generator. Fully deterministic, no wall-clock reads.
- `WallClock` for later live use (thin; just `datetime.now(UTC)`).
- Tests: monotonic, refuses going backwards, refuses past `end`, `iter_steps` covers the range exactly.

---

## 1b. Canonical data format — `harness/data/schema.py`

A dataset is a folder. Each table has a fixed column schema defined once in `schema.py` (as pyarrow
schemas) and validated on write and read. All timestamps are UTC, nanosecond-free (`timestamp[us, tz=UTC]`).

```
<dataset>/
  manifest.json              # dataset_id, schema_version, source ("synthetic"|"recorded"), created_at,
                             # coverage_start, coverage_end, generator/downloader version, seed (if synthetic)
  markets/contracts.parquet  # contract_id, venue, title, outcome_label, opens_at, resolves_at,
                             # resolved_at (nullable), resolution (nullable: "yes"|"no")
  markets/quotes.parquet     # ts, venue, contract_id, bid, ask, last, volume
  prices/bars.parquet        # ts, ticker, open, high, low, close, volume
  factors/factors.parquet    # ts, factor_id, value_return
  entities/entities.parquet  # entity_id, kind, name, attributes_json  (companies, actors)
  text/documents.jsonl       # doc_id, published_at, source_type, source_url, actor_ids, title, text
  truth/                     # SYNTHETIC ONLY. Never read by adapters. (see 1c)
```

Notes for the later real-data phase (do not implement now, but make sure the format can hold it):
- Kalshi and Polymarket quotes both map into `quotes.parquet`, distinguished by `venue`. Prices are
  probabilities in [0, 1]; the downloader converts cents to probability.
- `resolved_at` must be the real time the resolution became public, so it is invisible before then.
- Recorded datasets have no `truth/` folder; scoring on real data uses `contracts.resolution` only.

## 1b. Interfaces — `harness/data/interfaces.py`

Protocols (typing.Protocol). Every method takes `as_of: datetime` (tz-aware, required, keyword-only).

- `MarketData`: `list_contracts(as_of)`, `get_snapshot(contract_id, as_of)` (latest quote ≤ as_of per venue),
  `get_history(contract_id, start, as_of, venue=None)`, `search_contracts(query, as_of)`.
  Contracts whose `opens_at > as_of` are invisible; `resolution` and `resolved_at` are hidden (None)
  until `resolved_at <= as_of`.
- `PriceData`: `get_bars(ticker, start, as_of)`, `get_returns(ticker, start, as_of, freq)`,
  `get_factor_returns(factor_ids, start, as_of)`.
- `EntityData`: `lookup(entity_id, as_of)`, `search(query, kind, as_of)`.
- `TextData`: `search(query, as_of, actor_id=None, limit)`, `get(doc_id, as_of)` — only docs with
  `published_at <= as_of`. (Simple keyword search is enough for now.)
- `DataSource`: bundles the four above plus `manifest`.

Any `end`/`start` after `as_of` is clipped to `as_of`, never an error and never a leak.
Requesting something that exists only in the future returns empty / `None`, not an exception.

## 1b. File-store adapter — `harness/data/filestore.py`

`FileStoreAdapter(path)` implements `DataSource` over the canonical format. Loads tables lazily,
validates schema and `schema_version` from `manifest.json` (refuse unknown major versions).
It must not be able to open `truth/` (no code path references it; a test greps for it).

## 1b. Contract tests — `tests/data/test_contract.py`

Written once, parametrized over every `DataSource` implementation (only `FileStoreAdapter` on the
fixture dataset for now; leave a parametrize slot with a skip reason for a future live adapter).
Use hypothesis to pick random `as_of` values. Must check:
- No returned row from any method has a timestamp > `as_of` (quotes, bars, factors, docs).
- Resolution fields are hidden before `resolved_at`.
- Naive datetimes raise `ValueError`.
- Results for a given `as_of` are identical across calls (determinism).
- `truth/` is never read (monkeypatch `open`/pyarrow readers or grep the module source).

Fixture: a tiny canonical dataset in `tests/fixtures/mini_dataset/` (a few contracts, ~2 days of data),
produced by the generator in 1c with a small config, and committed. It is the only data in git:
synthetic only, under 500 KB in total, and it includes its `truth/` folder, since tests need it.
Full datasets (`make synth` output, and later any real data) go to `data/`, which is git-ignored.

---

## 1c. Synthetic midterm generator — `harness/synthetic/`

`generate(config: SyntheticConfig, out_dir) -> None`, deterministic given `config.seed`.
Domain words are allowed here (only here and in configs). Default config `midterms_v1`:

**Timeline.** 2026-06-01 → 2026-11-04 (UTC). Election day 2026-11-03; resolution published
2026-11-04 06:00 UTC. Market quotes hourly, 24/7. Target bars and factors hourly during US equity hours
(13:30–20:00 UTC, weekdays), so attribution later has to align the two clocks.

**Drivers (3 contracts, 2 venues each).**
- `HOUSE_D` (Democrats win House), `SENATE_D` (Democrats win Senate), `GOV_XX` (Dem wins a fictional
  state "XX" governor race).
- Latent logit `x_t = x_{t-1} + σ·ε_t + jumps`. House and Senate shocks correlated (ρ ≈ 0.6);
  governor independent.
- Scheduled jump days: 3 "debate" days and 2 "scandal" days with larger jumps; dates in config.
- Venue A = latent probability + small noise; venue B = venue A + a slowly varying gap (±1–3 pts).
  Bid/ask spread that widens when volume is low; a `volume` series with some low-liquidity stretches.
- Outcomes drawn at the end from the correlated latent state, so final probabilities are informative
  but not certain. Record them in truth. Contracts resolve accordingly at `resolved_at`.

**Factors.** `MKT`, `SECTOR_ENERGY`, `SECTOR_DEFENSE`, `SECTOR_UTIL`, `RATES`, `VOL` — simulated returns
with realistic-ish hourly scale and some cross-correlation.

**Targets (8 tickers).** Hourly return
`r = Σ_d β_{target,d} · Δp_d + Σ_f λ_{target,f} · F_f + ε`, with Δp from venue A, aligned to bar times.

| Ticker | Role | Planted β (illustrative; put real values in config) |
|---|---|---|
| `SYN_ENRG` | energy name, sensitive to House + Senate | β_SENATE < 0, β_HOUSE < 0 |
| `SYN_DEFN` | defense name | β_HOUSE < 0 |
| `SYN_HLTH` | health insurer | β_SENATE > 0 |
| `SYN_XXUT` | utility HQ'd in state XX | β_GOV ≠ 0 only (local-company case) |
| `SYN_WEAK` | small β under heavy noise (low-SNR case) | small β_HOUSE |
| `SYN_NUL1`, `SYN_NUL2`, `SYN_NUL3` | **negative controls** | all β = 0 (factor loadings only) |

**Confounders.** 4 macro-shock days on which one shock moves `MKT` (and `RATES`) *and* `HOUSE_D` together.
Truth records them; later phases must not attribute those moves to the driver.

**Entities.** Companies (8 tickers with sector, HQ state, a couple of revenue-exposure attributes) and
actors (≈6 candidates/party leaders with ids, linked to races).

**Text corpus** (`documents.jsonl`, ~150–300 docs). Template-generated candidate statements, platform
pages and news items with `published_at` spread over the timeline (clustered around debate/scandal days),
`source_url` like `synthetic://news/<doc_id>`. Stated positions are consistent with the planted β signs.
Include ~10 **misleading** docs (wrong direction, or a real-sounding claim with no actual link to the
target); their ids go in truth. Docs about null targets should not imply an effect.

**Truth** (`truth/truth.json`, plus `truth/latent.parquet` if useful): seed, all β and λ values, which
targets are nulls, the low-SNR target, shock days, jump days, misleading doc ids, drawn outcomes,
generator version. Only `harness/synthetic` and `tests/` may read it.

**Sanity tests** (`tests/synthetic/`). These check the *generator*, using truth, not the harness:
- Same seed → byte-identical tables (hash compare); different seed → different.
- Output passes canonical schema validation and loads through `FileStoreAdapter`.
- An oracle OLS of each target's returns on true Δp + true factors (excluding shock days) recovers each
  non-zero β with the right sign and within 2 se on the default config; null targets' β not significant
  at 5% (allow an occasional false positive across seeds — test over several seeds).
- `SYN_WEAK` is genuinely hard: its oracle t-stat sits in a configured band (e.g. 1.5–3).
- On shock days, `MKT` and `HOUSE_D` moves are correlated (the confounder is real).
- Final pre-resolution probabilities are within (0.02, 0.98) — the outcome isn't a foregone conclusion.

`make synth` → `uv run python scripts/generate_synthetic.py --config midterms_v1 --out data/synthetic/midterms_v1`.
Also add `--config mini` that produces the committed test fixture.

---

## 1d. LLM client — `harness/llm/client.py`

- `LLMClient` protocol: `complete(system, messages, tools=None, max_tokens, temperature, metadata) -> LLMResponse`
  where `LLMResponse` has `text`, `tool_calls`, `usage` (input/output tokens), `model`, `raw`.
- `FakeLLM`: returns scripted responses from a queue or a function of the request; records every call
  for assertions; raises if the script runs out.
- `ClaudeCLIClient` (**default real backend**): calls the `claude` CLI in headless/print mode as a subprocess,
  using the user's Claude subscription login inside the container. Check the exact flags with `claude --help`
  rather than assuming them. Requirements:
  - **Pure completion, no agent powers.** Disable all built-in tools (no file edits, no shell, no web), and run with
    `cwd` set to a fresh empty temp directory so the CLI never loads this repo's `CLAUDE.md` or touches repo files.
  - Pass the system prompt through the CLI's system-prompt option; request JSON output; parse text and usage from it.
  - **Tool calls via structured output.** The CLI can't take our tool JSON schemas directly, so the client puts the
    tool list in the prompt, asks for a JSON object `{"tool_calls": [...]} | {"text": ...}`, validates it with
    Pydantic, and retries once on a parse failure. `LLMResponse` looks the same whichever backend produced it.
  - Timeout per call, a concurrency cap (`HARNESS_LLM_MAX_CONCURRENCY`, default 2) to stay within subscription
    limits, and a clear error type for "usage limit reached" / "not logged in" so later phases can pause instead of crash.
  - Must strip `ANTHROPIC_API_KEY` from the subprocess environment, so it always uses the subscription login.
- `ClaudeAPIClient` (optional): thin wrapper over the `anthropic` SDK, reading `HARNESS_ANTHROPIC_API_KEY` only.
- `get_llm_client()` picks the backend from `HARNESS_LLM_BACKEND` (`cli` default, `api`, `fake`).
- Neither real backend is used in any test (tests always use `FakeLLM`). Unit-test `ClaudeCLIClient`'s parsing and
  retry logic by mocking `subprocess`. One manual script, `scripts/llm_ping.py`, makes a single tiny real call
  through the configured backend and prints the reply and token usage (never any credentials).
- Token usage is returned on every call (when the backend reports it) so later phases can enforce per-event budgets.

---

## Out of scope for Phase 1
Tool layer and tool schemas, agents/roles, orchestrator, event router, attribution math, verifier,
aggregator, SQLite persistence of objects, frontend, any real-data download or API client.

## Acceptance checklist
- [x] All nine objects implemented with the shared versioning base; model tests pass.
- [x] `ReplayClock` tests pass.
- [x] Canonical schema defined once; `FileStoreAdapter` validates on load.
- [x] Contract tests pass on the fixture dataset, including hypothesis-driven `as_of` leak checks.
      _(1c: they run on the committed generator fixture `tests/fixtures/mini_dataset/`; the 1b builder is gone.)_
- [x] `make synth` produces `data/synthetic/midterms_v1` in under ~1 minute. _(about 0.5 s)_
- [x] Generator sanity tests pass across ≥ 5 seeds. _(10 fixed seeds; tolerances in `docs/decisions.md`)_
- [x] `FakeLLM` used in at least one test; no test touches the network. _(`tests/conftest.py` blocks outbound sockets)_
- [x] `ClaudeCLIClient` parsing/retry tests pass with mocked `subprocess`; `scripts/llm_ping.py` works inside the
      container on a subscription login with `ANTHROPIC_API_KEY` unset.
- [x] `grep -rniE "election|senate|house|candidate|party" harness/core harness/data harness/llm` returns nothing.
- [x] `make check` passes. Any assumptions logged in `docs/decisions.md`.

## Phase 1 summary

Done 2026-11-16 in four sessions (1a–1d). `make check`: 410 tests pass (28 skipped: the slots reserved for a future
live adapter in the contract tests).

**What was built**
- **Core objects** (`harness/core/models.py`): the nine objects on a shared, frozen, versioned base with
  `next_version`, prefixed ids, strict UTC timestamps, and null kept distinct from zero (`no_detectable_effect`).
  **Replay clock** (`harness/core/clock.py`): `ReplayClock` and `WallClock`.
- **Data layer** (`harness/data/`): the canonical on-disk format (`schema.py`, its own `DATASET_SCHEMA_VERSION` 1.0),
  point-in-time `DataSource` protocols (`interfaces.py`), and `FileStoreAdapter`. The contract tests, driven by
  hypothesis, prove that no read returns anything after `as_of`, that resolutions stay hidden until they are public,
  that naive datetimes are refused, that results are deterministic, and that `truth/` is never read.
- **Synthetic generator** (`harness/synthetic/`, `make synth`, about 0.5 s): the `midterms_v1` dataset, with three
  drivers on two venues, six factors and eight targets. Planted betas, three null controls, a low-SNR target,
  confounding shock days, jump days, and a 200-document corpus with misleading items, all with a sealed truth. The
  sanity tests run over 10 fixed seeds (oracle recovery, nulls, weak-target band, confounder, non-foregone outcomes).
  The committed 43 KB fixture `tests/fixtures/mini_dataset/` comes from `--config mini` and is checked byte for byte.
- **LLM client** (`harness/llm/`): the `LLMClient` protocol, `FakeLLM`, `ClaudeCLIClient` (the default: the `claude`
  CLI with no tools, run in an empty temp dir with API keys removed, JSON tool-call replies with one retry, a
  concurrency cap and distinct limit/login errors), the optional `ClaudeAPIClient`, `get_llm_client()` and
  `scripts/llm_ping.py`. A real ping succeeded inside the container on a subscription login.

**Deferred (by design, to later phases)**
- Tool layer, agents, orchestrator, attribution maths, verifier, SQLite object store, frontend, real-data downloaders.
- Passing tool results back to the model: `Message` carries plain text only. Phase 2 extends it when the tool layer
  defines tool-result messages.

**Known gaps**
- The CLI's usage-limit and not-logged-in wordings are pattern-matched but have not been seen in real output yet;
  only the success path was verified live. The CLI ignores `max_tokens`.
- The synthetic model is deliberately simple: no exchange holidays, constant per-bar variance overnight, no settlement
  quote, and the resolution itself is not priced into target returns (docs/decisions.md, 1c entries).
- `HARNESS_LLM_MAX_CONCURRENCY` must be added to `.env.example` by hand (Claude Code cannot edit it).
- Determinism is byte-identical for the locked dependency versions. A numpy or pyarrow upgrade may change the bytes, and
  then `tests/synthetic/test_fixture.py` asks for the fixture to be regenerated.
