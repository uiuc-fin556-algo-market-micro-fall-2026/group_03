# Event-Driven Auto-Research System — Master Design

Nov 15, 2026 · Anit. Converted from the master design PDF; the two diagrams are written out as a table and a Mermaid flowchart.
Where this file and a phase spec in `docs/phases/` disagree on *what to build now*, the phase spec wins;
on *how the system should work*, this file wins. Log any conflict in `docs/decisions.md`.

---

## 1. Overview

This system is an always-on, AI-driven research loop. For one research scenario, it keeps a living answer with
confidence intervals: how much each possible outcome of an event would affect which assets or other events.

The system treats prediction-market contract probabilities as a known input and does not try to predict them.
Whenever a probability moves or new information arrives, it researches again, re-weights the answer, and records
why the answer changed.

**Positioning.** From our earlier search, existing products mostly do the opposite: they estimate a fair probability
for the contract itself and then trade it. We found no established product that takes contract probabilities as
input and systematically studies how they transmit to other assets and events.

**Three levels of the system:**
- **Single scenario:** one research configuration drives one independent research loop and produces forecasts,
  evidence and a change record.
- **Shared knowledge store:** the evidence, estimates and history of every scenario go into one store, so later
  scenarios can reuse them.
- **Overview board:** sits above all scenarios, aggregates their state and shows the links between them.

**Out of scope for v1:** no trading or order placement; no live market data. v1 runs on synthetic data first, and
real sources are added later through adapters.

---

## 2. Design principles

| Principle | Meaning |
|---|---|
| A scenario is configuration | A new research scenario is a new configuration, not new code. The system itself holds no domain-specific knowledge. |
| Data only through the tool layer | Agents never call an external data source directly. All data access goes through the tool layer, which enforces point-in-time limits and permissions. |
| Judgment to the LLM, determinism to code | Routing, math and storage are plain code and can be tested without an LLM. LLM calls go only where judgment is needed. |
| No source, no claim | Every claim carries a source link, a quoted span and a retrieval time. Claims without a source are dropped. |
| A null result is a first-class result | "No detectable effect" is a formal conclusion, distinct from zero. Forcing a number is not allowed. |
| Everything can be replayed | Every object is versioned and timestamped, so the system can return to any past moment and rerun on the data visible then. |
| Verify before publishing | Every estimate passes the validation gates before it reaches the forecast. Failures go back to the proposer for revision. |
| Budget per event | Each event has a budget cap and wakes only the roles it needs, so no fixed heavy pipeline burns compute. |
| Knowledge accumulates | All scenarios write to one knowledge store. The more scenarios have run, the more reference material later research has. |

One overall stance sits above these: samples are scarce by nature, so the system's main value is organizing
evidence and hypotheses in a structured way. Numbers support that; they are not the goal.

---

## 3. Input

The user gives the system one thing: a research scenario configuration, called a **Scenario**. The user supplies the
question and the configuration, not the data; the system fetches data itself (see §11).

| Part | Content | Required |
|---|---|---|
| Research question | One sentence stating the causal question to study | Required |
| Driver markets | The prediction-market contracts that supply probabilities | Required |
| Impact targets | The assets, topics or other contracts whose response is estimated | May be left empty |
| Trigger rules | How large a probability move, over what window, counts as an event | Has defaults |
| Budget and caps | LLM usage allowed per event and per day | Has defaults |

**Open-ended questions.** When impact targets are left empty, the system first runs a round of target discovery,
then enters the normal loop:
1. The planner proposes a list of candidate targets from stances, policy issues and historical analogs.
2. Each candidate comes with a transmission mechanism and an initial confidence score.
3. Candidates with a low score or an unclear mechanism are dropped here and do not enter later research.
4. The user confirms the remaining list, which then runs as an ordinary Scenario.

This makes "which targets are affected" the research output of the first round. The final report must state plainly
how many candidates were checked and how many showed a detectable effect.

---

## 4. Output

Each scenario continuously produces five kinds of result. Every number traces back to the evidence and price data
that produced it.

| Output | Content | Purpose |
|---|---|---|
| Forecast snapshot | The current expected effect and confidence interval for each target, with a version number | Answers "what is the best estimate now" |
| Conditional matrix | An outcome × target table; each cell holds a conditional mean and interval, and cells without evidence read "no detectable effect" | Answers "what happens if a given outcome occurs" |
| Evidence store | Sourced claims, actor stance profiles, verifier records | Makes every number checkable |
| Changelog and alerts | The trigger, the change and the explanation for each forecast change; an alert when a threshold is crossed | Answers "what changed, and why" |
| Indicator series | The gap between market-implied probability and a rational estimate, plus its lead-lag tests against traditional indicators | Supports the sentiment-indicator research (see §13) |

Two more outputs exist across scenarios: a link graph between scenarios, and the combined expectation for a single
target across all scenarios (see §12).

---

## 5. Core objects

Nine objects make up the system's entire data model. None of them is tied to a domain, so the same code can carry
any scenario.

| Object | Definition |
|---|---|
| Scenario | The research question and its configuration: driver markets, targets, thresholds, budget |
| Driver market | A prediction-market contract that supplies the probability of an outcome over time |
| Outcome | One discrete world state; several drivers can combine into a joint outcome |
| Actor profile | An entity whose positions shape how an outcome transmits, with its sourced stance record |
| Impact target | Anything whose response the system estimates |
| Claim | One atomic, sourced statement with a confidence score and a retrieval time |
| Impact estimate | The conditional effect of an outcome on a target, expressed as a distribution |
| Forecast | The probability-weighted effect with its confidence interval, stored as a versioned snapshot |
| Event | Any signal that triggers work |

**How the objects relate.** A Scenario defines driver markets and targets. Driver markets combine into outcomes.
Claims support actor profiles and impact estimates. Impact estimates, weighted by outcome probabilities, form the
forecast. An event triggers an update anywhere along this chain.

---

## 6. System architecture

Seven layers; agents reach data only through the tool layer. Upper layers call lower layers.

| Layer | Contains |
|---|---|
| Frontend | Overview board · scenario setup · matrix · evidence · changelog |
| API | REST · WebSocket push of forecast versions and agent activity |
| Agent runtime (LLM) | Planner · orchestrator · 3 research roles · verifier panel · reporter |
| Core services (code) | Event router · forecast aggregator · replay clock · budget meter |
| Tool layer | Typed functions: point-in-time limits and per-role permissions |
| Data adapters | Synthetic generator · prediction markets · prices + factors · web/news |
| Storage | Scenarios · events · claims · estimates · forecasts · vector search |

Core services are plain code, so the deterministic parts (routing, math, the replay clock) can be tested without
LLM calls. Swapping synthetic data for real sources means replacing the data adapter layer only.

---

## 7. Research loop

Every event runs the same loop: the orchestrator decides which roles to wake, and the verifier panel decides what
reaches the forecast. (4 triggers, 3 research roles, 2 gates.)

```mermaid
flowchart TD
    T1["Market move<br/>Δp past threshold"] --> R
    T2["New source<br/>news, filing, data"] --> R
    T3["Heartbeat<br/>scheduled sweep"] --> R
    T4["User edit<br/>scenario changed"] --> R
    R["Event router (code)<br/>debounce · dedupe · classify · attach context"] --> O
    O["Orchestrator (LLM)<br/>reads state and budgets, decides which roles to wake"]
    O -- directives --> S["Stance researchers<br/>build actor stance profiles"]
    O -- directives --> I["Impact analysts<br/>conditional effect and spread"]
    O -- directives --> M["Market attributor<br/>driver-explained price moves"]
    S -- reports --> O
    I -- reports --> O
    M -- reports --> O
    S <--> TL["Tool layer: typed functions, point-in-time limits and permissions"]
    I <--> TL
    M <--> TL
    TL -- "write claims + estimates" --> K["Knowledge store (shared, versioned)<br/>claims + sources · actor profiles · estimates"]
    K --> V["Verifier panel (LLM judges)<br/>sources · timing · reasoning · placebo · confidence"]
    V --> P{"Passes?"}
    P -- "fails: revise" --> M
    P -- pass --> A["Forecast aggregator (code)<br/>combine evidence · mixture over outcomes · interval"]
    A --> C{"Material change?"}
    C -- no --> L["Log version and wait"]
    C -- yes --> RP["Reporter: changelog, alert"]
```

Note: a failed verification goes back to **whichever role proposed the change** (the diagram draws one arrow for space).

Research roles can report to the orchestrator at any time. A failed verification sends the change back to the role
that proposed it. Both end states return to idle until the next trigger.

Most events wake only one kind of role: a market move wakes the attributor, and a new source wakes the stance
researcher for that actor. At scenario setup, the planner runs once first to break the question into outcomes,
actors, targets and research tasks, and only then does the loop start.

---

## 8. Roles and tools

The system has seven LLM roles and two code components (the market attributor, quant code wrapped by an LLM, is
counted as an LLM role). Each role can call only the tools assigned to it; the orchestrator grants or revokes more
as needed.

| Component | Type | Runs when | Job | Can call |
|---|---|---|---|---|
| Planner | LLM | At scenario setup and on user edit | Breaks the question into outcomes, actors, targets and research tasks; runs target discovery | Web search, market search, entity lookup |
| Event router | Code | Always on | Debounces, dedupes and classifies events, and attaches context | Market feed, news feed |
| Orchestrator | LLM | On each routed event and heartbeat | Reads state, issues directives, manages budget | Directives only |
| Stance researchers | LLM, one per actor | When new sources arrive for that actor | Build stance profiles from public statements, records and platforms | Search, filings, record lookup, claim store |
| Impact analysts | LLM, one per outcome × target group | When profiles or attribution change | Estimate the conditional effect and its spread from mechanism and historical analogs | Analog search, event study, claim store, sibling trails |
| Market attributor | Quant code wrapped by an LLM | When a driver moves past threshold | Separates the part of a target's move explained by the driver from other factors | Price history, factor regression, placebo test |
| Verifier panel | LLM judges | On any proposed change past threshold | Checks sources, point-in-time, reasoning chain and overconfidence | Claim store, placebo test |
| Forecast aggregator | Code | After a change is verified | Combines evidence; computes the mixture over outcome probabilities and the interval | Math only |
| Reporter | LLM | When the forecast changes materially | Writes the changelog entry and the alert | Forecast store |

**Orchestrator directives.** The orchestrator acts only through directives and does no research itself.

| Directive | Effect |
|---|---|
| `spawn` / `fire` | Start or stop a research role |
| `extend` / `redirect` | Add budget, or change the research direction |
| `broadcast` | Send one message to all roles |
| `grant_tool` / `revoke_tool` | Grant or revoke a tool permission |
| `rerun` | Refresh a single estimate |
| `escalate` | Hand over to human review |
| `noop` | No action needed for this event |

**Tool registry.** Each tool is a typed function with a JSON schema, and each takes an `as_of` timestamp.

| Group | Tools |
|---|---|
| Market data | `get_market_snapshot`, `get_market_history`, `search_markets` |
| Target data | `get_price_history`, `get_factor_returns`, `company_lookup` |
| Research | `web_search`, `fetch_page`, `news_feed_query`, `filings_search`, `voting_record` |
| Analysis | `event_study`, `factor_regression`, `analog_search`, `placebo_test`, `bootstrap_ci` |
| Knowledge | `write_claim`, `query_claims`, `update_actor_profile`, `read_sibling_trail` |
| Control | `report_to_orchestrator`, `request_budget`, `propose_estimate`, `declare_done`, `declare_no_effect` |

---

## 9. Update logic

The forecast is a mixture of conditional effects weighted by outcome probabilities. Two things move it: the market's
outcome probabilities, which change often, and the system's own conditional estimates, which change only when
research or price reactions bring new evidence.

**Step 1: expected effect now.** For each outcome *o*, take the de-vigged market probability *p(o)* and the
conditional effect's mean μ and standard deviation σ:

$$
E_t[\Delta y] = \sum_{o} p_t(o)\,\mu_{y,o} \qquad
\mathrm{Var}_t[\Delta y] = \sum_{o} p_t(o)\left(\sigma_{y,o}^2 + \mu_{y,o}^2\right) - E_t[\Delta y]^2
$$

Confidence intervals come from Monte Carlo draws of the mixture. The probability itself is also drawn from a band
whose width is set by the bid-ask spread and the gap between quotes on different markets, so thinner liquidity gives
a wider interval.

**Step 2: learn from market moves without over-attributing.** When a driver probability moves, regress target
returns on the probability change and control for broad market factors:

$$
r_{y,t} = \beta_y\,\Delta p_t + \gamma_y^{\top} F_t + \varepsilon_t
$$

Here *F* holds market factors such as the broad index, sector, rates and volatility. For a binary driver, β is the
market-implied gap between the conditional effects of the two outcomes. The attributor reports β only when all three
tests pass:
- the probability move is past the trigger threshold;
- the residual return is still significant after factor controls;
- a placebo test on random timestamps with the same window shows no comparable effect.

**Step 3: combine research with market evidence.** The impact analyst's estimate is the prior and the market-implied
β is the likelihood. Each is weighted by its precision:

$$
\mu_{\text{post}} = \frac{\mu_{\text{prior}}/\sigma_{\text{prior}}^2 + \hat{\beta}/\mathrm{se}(\hat{\beta})^2}
{1/\sigma_{\text{prior}}^2 + 1/\mathrm{se}(\hat{\beta})^2}
$$

This guards against over-attribution in two ways. Factor controls strip out broad market moves. A noisy β has a wide
standard error and a low weight, so a single day cannot override the research prior.

**Simplification for v1.** v1 can skip the Bayesian combination in step 3 and use simple evidence-score weighting
instead, then switch to the full version once the main pipeline runs.

---

## 10. Honesty and validation gates

Nothing reaches the forecast without passing validation. The gates exist to stop the system from reporting effects
that are not there.

| Gate | What it checks | On failure |
|---|---|---|
| Point-in-time guard | Every tool call carries `as_of`; tools refuse data after that time | The call is refused |
| Source check | Every claim has a link, a retrieval time and a quoted span | The claim is dropped |
| Reasoning-chain review | A real source does not make the reasoning valid; the causal chain from evidence to conclusion is reviewed separately | Returned to the proposer for revision |
| Independent double estimate | Two analysts estimate separately without seeing each other, and the disagreement is compared | Large disagreements go to human review |
| Placebo-timestamp test | The same attribution is repeated on random non-event windows | If those give a similar β, the effect is rejected |
| Overconfidence check | An interval that narrows without new evidence, or an estimate built on too few independent claims | The estimate is flagged |
| Honest null | `declare_no_effect` is a formal conclusion; the UI shows "no detectable effect", not zero | Not applicable |
| Calibration tracking | Brier score and interval coverage are logged for every resolved market and replayed episode | The orchestrator down-weights badly calibrated roles |
| Human escalation | Large changes, conflicting high-confidence claims, or one gate failing three times in a row | Enters the human review queue |

Reasoning-chain review and the independent double estimate target the main weakness of LLM researchers: the material
they cite can be real while the causal story they build on it is wrong.

---

## 11. Data and archive

The system pulls live data itself, historical data is stored in advance, and everything the system pulls is archived
automatically. Over the long run, the archive is the most valuable asset this system has.

**Where data comes from.**

| Data | How it is obtained |
|---|---|
| Prediction-market contract prices and spreads | Pulled live by adapters |
| Target asset prices and market factors | Pulled live by adapters |
| News, announcements, public records, entity information | Retrieved on demand by adapters |
| Historical data for replay tests | Fetched and stored in advance, because sources may not offer enough history |
| Everything the system fetches while running | Archived automatically with timestamps |

v1 uses synthetic data throughout. Moving to real sources means replacing adapters only; the layers above do not change.

**Four uses of the archive.**
1. **Scoring.** When a contract resolves, every forecast version from the time is pulled and scored for Brier score
   and interval coverage, logged by role type and scenario category. The resolution event must trigger this automatically.
2. **Historical analogs.** Claims and estimates from past scenarios can be retrieved by new scenarios and serve as
   reference for impact analysis.
3. **Replay.** The system can be set back to any moment and rerun on the data visible then. This is the only way to
   verify that an algorithm change is really better.
4. **Indicator series.** The sentiment indicator needs years of continuous data to be statistically meaningful, so it
   is stored steadily from day one and its definition is not changed midway.

**Storage tiers.**

| Tier | Content | How it is kept |
|---|---|---|
| Hot | Recent price snapshots and claims | In the database, queryable at any time |
| Warm | Full forecast version chains and evidence of resolved scenarios | Packed and compressed into object storage, loaded for replay |
| Cold | Large content such as raw full text | Hash, summary and quoted spans only; full text kept only where licensing allows |

**Two constraints to settle early.** Every record carries a schema version, so old data stays readable as formats
evolve. Licenses for market and news data often limit long-term storage of full text, so what may be stored and what
may only be quoted must be decided before each source is connected.

---

## 12. Overview board

The overview board sits above all scenarios, aggregates global state and shows the links between scenarios. A single
scenario is a leaf; the overview board is the whole tree.

**Where links come from.** All scenarios share one knowledge store, so links can be queried straight from the data.
No LLM guessing is needed.

| Link type | How it is determined | Implementation |
|---|---|---|
| Shared target | Two scenarios study the same target | Code query |
| Shared actor | The same actor profile is cited by two scenarios | Code query |
| Correlated drivers | The driver probabilities of two scenarios have moved together historically | Correlation computed in code |
| Shared evidence | The same source is cited by two scenarios independently | Source matching in code |

On top of this, an LLM scans the links periodically and writes one sentence per link on what common factor they may reflect.

**Layout.**

| Area | Shows | Main interaction |
|---|---|---|
| Top: global status | Scenarios running, events today, budget used, items awaiting human review | Open the review queue |
| Left: scenario list | One card per scenario: driver probability trend and the latest material change | Click through to the single-scenario panel |
| Center: link graph | Nodes are scenarios and targets; edges are the four link types, with thickness for strength | Click an edge to see its evidence |
| Right: target view | For a chosen target, its combined expectation across all scenarios | Switch targets; see each driver's contribution |
| Bottom: global timeline | Forecast changes from all scenarios merged by time | Scrub the timeline to replay any moment |

The single-scenario panel has six views: scenario configuration, live overview, outcome × target matrix, evidence
explorer, agent activity, changelog.

**Operable, not view-only.** From the panel a user can pause a scenario, adjust its budget, redirect a role by hand,
and flag a claim as wrong.

**Suggesting new scenarios.** When the link graph shows several scenarios pointing at the same set of targets with
conflicting direction or strength, the system suggests opening a new scenario to study the combined effect. The system
thereby extends from answering questions to proposing the questions worth asking.

**Technology choice.** v1 is built in Streamlit, with the link graph as a Plotly network chart or an embedded graph
component. It moves to Next.js once the overview board is confirmed to be in regular use.

---

## 13. Sentiment-indicator research line

Whether prediction-market data can serve as a sentiment indicator is a research question the system can answer along
the way. The phrase has two meanings, each with its own proof path, and the market attribution module produces both.

| | Expectation indicator | Sentiment indicator |
|---|---|---|
| Hypothesis | Contract probabilities reflect the market's rational expectation of an event | Contract probabilities contain traders' biases and overreactions |
| What must be shown | Probability changes consistently lead the pricing of traditional assets | The gap between probability and a rational estimate moves with, or ahead of, traditional sentiment indicators |
| Method | Lead-lag tests | Bias decomposition, then lead-lag tests on the gap series |
| Added output | Lead time of each driver over each target | A time series of the gap |
| Main difficulty | The two markets may only share one information set, with no transmission from one to the other | A credible "rational probability" benchmark is needed |

Research found in our earlier search shows that low-priced contracts win systematically less often than their prices
imply. That bias is the starting point for the second path.

**What this asks of the system.** The attribution module adds two computations beside β: lead-lag tests and bias
decomposition. Once the gap series is defined, the definition is frozen and the series is archived long term.

---

## 14. Risks and known limits

Five problems are not fully solved by the design, and event-level confounding has no reliable technical fix today.

| Risk | Description | Response |
|---|---|---|
| Scarce samples | A single event resolves once and has a limited number of meaningful probability jumps, so the standard error of β may be too large to use | Structured evidence first, numbers second; accumulate samples across scenarios; lower the weight of market evidence automatically when standard errors are large |
| Event-level confounding | One news item moves the driver probability and the target price at the same time, and factor controls cannot separate them | State it explicitly in reports; placebo tests; handle confounded days separately and exclude them from attribution |
| Plausible but wrong reasoning | The sources are real but the causal chain does not hold | Reasoning-chain review; independent double estimates with disagreement compared |
| Thin liquidity | In a thin order book, a probability jump may come from a few large orders, not new information | Widen intervals using the spread and cross-market gap; moves below a liquidity floor do not trigger events |
| Correlated joint outcomes | Outcomes of several drivers are correlated and cannot be treated as independent marginals | A joint distribution is required; the modeling choice is an open question |

In addition, open-ended questions tend to produce target lists where everything looks relevant. Scoring and
elimination at target discovery, and honest counts in the final report, constrain this.

---

## 15. Build roadmap

First get the "plan, research, verify, report" line running on synthetic data, then add event-driven operation, the
full math, the frontend and real data layer by layer.

**v1 scope.** Manual trigger, one run per request; simple weighting in place of the Bayesian combination; output as a
Streamlit page or a Markdown report. The success criterion: for one scenario, a report in which every number carries a source.

**Phase order.**
1. Schema for the nine core objects, the synthetic data generator, the replay clock.
2. One static pass: planner, researchers, impact analysts, aggregator, with no events.
3. Event router, orchestrator and directives; the loop runs on replayed events.
4. Market attributor, verifier panel, Bayesian update, Monte Carlo intervals; score against the synthetic truth.
5. Single-scenario frontend: overview, matrix, evidence explorer, activity feed, changelog.
6. Overview board and link graph on the shared knowledge store.
7. Read-only adapters for real prediction markets.
8. Automated archive scoring and the sentiment indicator series.
9. A second scenario from a different domain, to prove the system is generic.

(Repo note: Phase 0 in `docs/phases/` is repo and container setup, and comes before roadmap phase 1. The current
semester target is roadmap phases 1–5 plus a replay of recorded 2026 midterm data.)

**Acceptance on synthetic data.** The generator plants a known truth: some targets have a real effect, some have zero
effect, macro-shock days move a driver and the market factor together, and the text corpus includes misleading items.
The system is scored on four checks.

| Check | Pass condition |
|---|---|
| Recovery | The sign of every non-zero effect is correct, and the posterior mean is within one standard error |
| Null control | Every zero-effect target gets "no detectable effect" |
| Coverage | 80% confidence intervals contain the truth 75% to 85% of the time across random seeds |
| Confounding | Price moves on macro-shock days are not attributed to drivers |

**Tech stack.** Python, FastAPI, an asyncio event bus, Postgres with pgvector (SQLite at first), statsmodels and numpy
for the attribution math, and the Claude API for all LLM roles.

---

## 16. Open questions

1. When different prediction markets quote the same event differently, which one is the probability of record, or do we blend them?
2. What probability-move threshold and debounce window should trigger attribution?
3. What is the LLM budget cap per event and per day?
4. With so few resolved events of the same kind, how do we evaluate on real data? Can we obtain enough history for replay?
   (Note, Nov 16: the 2026 midterms have resolved, so a recorded 2026 replay is the planned real-data test.)
5. How should joint outcomes be modeled: a copula, or contracts that price the combination directly?
6. Where does target price data come from, and how much storage and display does its license allow?
7. How is the "rational probability" benchmark for the sentiment indicator defined?
8. On the overview board, how are effects from several correlated drivers combined into one expectation without double counting?
9. Is the long-term direction research only, or eventual support for trading decisions? This sets how strict the validation gates must be.
