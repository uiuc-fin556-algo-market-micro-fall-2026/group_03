# Phase 5 design target: fin556 Research Console (mockup v2)

The live mockup is a private artifact: <https://claude.ai/artifact/QDhr6tHb9wchbu6JZEssmZ> (ask the repo owner to
share it). These screenshots and `design-tokens.css` are the committed reference. Numbers in the mockup are
illustrative examples; the real ones come from the API. Odds and documents in it come from the synthetic dataset.

| Screen | File | What it must do |
|---|---|---|
| Overview | `v2-overview.png`, `v2-overview-dark.png` | Driver cards (big probability, both venues, 7-day change, sparkline); forecast per company drawn as a **belief curve** (density) with the 80% band shaded, which **widens when venues disagree or trading is thin**; odds chart with event markers; the future greyed out as "not yet known" |
| What-if matrix | `v2-matrix.png` | Outcome x company cells on a blue (+) / red (-) scale, "no detectable effect" as text on grey; clicking a cell opens its lineage panel: claims with quotes, market evidence (beta, se, windows, confounded excluded, placebo), verifier gates |
| Compare dates | `v2-compare.png` | Second date slider vs the scrubber date; odds then -> now; per company the belief curve then (dashed) and now (filled), the change, and **why it changed** (changelog entries between the dates) |
| Evidence graph | `v2-evidence-graph.png` | For one company: sources -> claims and market evidence -> "if each outcome happens" estimates -> forecast, joined by drawn lines; rejected claims in red with dashed links; click any box for the quote in its document, the checks, or **the forecast's arithmetic** |
| Evidence | `v2-evidence.png` | Actor stance profiles; claim cards with the quoted span highlighted inside the source text, source URL, published and retrieved times, confidence; rejected claims stay visible in red |
| AI reasoning | `v2-ai-reasoning.png` | Timeline of events -> the orchestrator's reason in its own words (the directive `reason`) -> role runs, tool calls, gate results, tokens |
| Changelog | `v2-changelog.png` | Material changes only: before -> after, trigger, explanation, links |
| Setup (the mockup's "Scenario"; renamed in 5d) | `v2-scenario.png` | Question, drivers, trigger rules and budget, targets with mechanisms; discovery counts (checked / kept / dropped) |
| Present | `v2-present.png` | Full-screen guided replay from the start of the season with captions generated **by code** from events and the changelog; an Exit button |
| Scenario links | `v2-scenario-links.png` | **Phase 6**, not phase 5: network of scenarios, companies, people and sources; link cards; suggested new scenario |

Not wanted: keyboard shortcuts or a command palette.
