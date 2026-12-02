# Data sources — recorded 2026 midterm data (phase 7a)

This file describes the real data behind the recorded replay (`docs/phases/phase-7.md`), **as the team
provided it**. Nobody in this repo downloaded it. The data was pulled and checked outside the dev container (on
the host) and copied to `data/raw/`. So this file is not an API survey. It records:

- what each source holds and what it lacks;
- where each source came from and when;
- what we store, and why that is allowed;
- what the builder (`harness/data/recorded/`, phase 7b) makes of it.

**Where it lives.** Everything is under `data/raw/` (git-ignored). None of it goes in git, not even a small
sample (CLAUDE.md, "Privacy and git"). Test fixtures are synthetic.

**What this means for the phase 7a checklist:**

- **Firewall:** no change. The container never contacts these sources.
- **API keys:** none were needed. No `HARNESS_<SOURCE>_API_KEY` was added.
- **Downloaders:** none. `scripts/download_*.py` are not written.

**Licensing caveat (all sources).** The terms of use below could not be re-checked from inside the container (no
internet, by design). The team should confirm them before any data or derived numbers leave the team's machines.
Until then, the rule is: raw data and the built dataset stay local, and reports quote derived numbers only.

| Source | Folder | Feeds | Coverage (UTC) | In the canonical dataset |
|---|---|---|---|---|
| Kalshi midterm markets | `data/raw/kalshi/` | `markets/` | 2026-10-20 → 2026-11-04 05:03 | Yes |
| Kalshi S&P 500 daily brackets | `data/raw/kalshi/` | — | 2026-10-19 → 2026-11-17 | No (data check only) |
| Equity 1-minute bars (Massive) | `data/raw/equity/` | `prices/`, `entities/` | 2026-08-17 → 2026-11-16, 65 sessions | Yes (as daily bars) |
| Benchmarks (Yahoo Finance) | `data/raw/benchmarks/` | `factors/` | 2026-08-17 → 2026-11-16, 65 sessions | Yes (as daily returns) |
| News summaries (team-written) | `data/raw/news/` | `text/`, `entities/` (actors) | 2026-08-07 → 2026-11-18 | Yes (summaries only) |

---

## 1. Kalshi midterm markets — `data/raw/kalshi/kalshi_midterms_2026_4w.zip` (+ `extracted/`)

- **Provenance:** pulled 2026-11-18 from the public Kalshi API by another team project
  (`event_backtest/fetch/fetch_kalshi.py`, per its README).
  - **Pull window:** 2026-10-20 00:00 → 2026-11-18 00:00 UTC.
  - **Events:** `CONTROLH-2026`, `CONTROLS-2026` and `KXBALANCEPOWERCOMBO-27FEB`.
- **What it holds:** every trade in that window. 448,822 trades in total.
  - **Columns:** `ts_utc` (µs, UTC), `ticker`, `yes_price`, `no_price` (dollars, already in [0, 1]), `size`
    (contracts), `taker_side`, `is_block_trade`, `trade_id`.
  - **`markets.json`:** per market, the title, `rules_primary`, `result` and `close_time`.

| Ticker | Market | Trades | Last trade (UTC) | `close_time` (UTC) | Result |
|---|---|---:|---|---|---|
| `CONTROLH-2026-D` | Democrats win the House | 56,160 | 2026-11-04 05:02:35 | 05:02:53 | yes |
| `CONTROLH-2026-R` | Republicans win the House | 102,352 | 05:02:52 | 05:02:53 | no |
| `CONTROLS-2026-D` | Democrats win the Senate | 86,203 | 04:46:51 | 04:46:52 | yes |
| `CONTROLS-2026-R` | Republicans win the Senate | 97,304 | 04:46:50 | 04:46:52 | no |
| `KXBALANCEPOWERCOMBO-27FEB-DD` | D House and D Senate | 43,879 | 05:03:13 | 05:03:42 | yes |
| `KXBALANCEPOWERCOMBO-27FEB-DR` | D House and R Senate | 24,779 | 05:03:38 | 05:03:42 | no |
| `KXBALANCEPOWERCOMBO-27FEB-RD` | R House and D Senate | 9,667 | 05:02:26 | 05:03:42 | no |
| `KXBALANCEPOWERCOMBO-27FEB-RR` | R House and R Senate | 28,478 | 05:02:42 | 05:03:42 | no |

The first trade of every market is on 2026-10-20 between 00:00 and 00:11 UTC: the pull window starts there.
There is one block trade (on `CONTROLS-2026-R`).

**What it lacks (each one is a gap in the data quality report):**

- **No history before 2026-10-20.** The markets traded long before. Only about two weeks were pulled, and we don't
  fetch more (user decision, 7a).
- **No market open time** in `markets.json`. `opens_at` gets a documented stand-in (the event's first trade in the
  export); see `docs/decisions.md`.
- **No bid/ask or order book:** trades only. Quotes are built with `last` from trades and empty bid/ask. The harness
  already uses `last` when a side is missing.
- **No governor market**, and **no Polymarket**. There is a single venue, so there is no cross-venue gap, and open
  question §16.1 (venue of record) doesn't arise for this dataset.

**What we store:** trade prices and sizes grouped into 1-minute quotes, plus contract metadata. These are
numeric market data. There is no free text apart from contract titles and rules.

**Terms:** Kalshi's market-data terms were not re-checked here. Stored locally for research only.

## 2. Kalshi S&P 500 daily brackets — `data/raw/kalshi/kalshi_sp500_daily_2026_4w.zip`

- **Provenance:** pulled 2026-11-18 by the same script. Window 2026-10-19 → 2026-11-18 UTC. 21 daily `KXINX`
  events, 2026-10-20 → 2026-11-17.
- **Use:** a data check only. On the host, the team confirmed that the S&P 500 close matched Kalshi's winning bracket
  on 20 of 20 days checked.
- **Not in the dataset.** An index-level bracket is neither a driver of this scenario nor a target. Adding it would
  add contracts for agents to stumble over, with no research purpose.

## 3. Equity 1-minute bars — `data/raw/equity/equity_minutes_2026-08-17_to_2026-11-16.zip`

- **Provenance:** pulled by another team project from the **Massive Custom Bars REST API on its free plan**, per the
  notes file in the zip (`three_months_stock_universe_and_data_notes.md`).
  - **When:** the zip members are dated 2026-11-17 (time zone not recorded).
  - **Coverage:** 2026-08-17 → 2026-11-16. 65 full regular sessions; Labor Day is excluded.
- **What it holds:** 47 U.S.-listed stocks, as one-minute trade aggregates (`open, high, low, close, volume, vwap,
  transactions`).
  - **Timestamps:** stamped at the **minute's start**, in UTC and in New York time.
  - **Sessions:** "all sessions" files include premarket and after-hours; "regular hours" files hold 09:30–15:59 New
    York time only.
  - **Adjustment:** prices are **split-adjusted, not dividend-adjusted**.
  - **Missing minutes:** a minute with no eligible trade is absent, not filled. There are 9,111 absent regular
    minutes in total; 25 stocks have every regular minute (`coverage_summary.csv`, `data_coverage.json`).
- **Universe:** `stock_universe_manifest.csv` gives each stock's group, category, subcategory, an `added` flag and a
  written explanation.
  - **Groups:** 37 thematic stocks (data centers, power and storage, semiconductors, cloud customers) and 10
    comparison stocks (WMT, COST, PG, KO, PEP, MCD, JPM, BAC, UNH, JNJ).
  - **Timing:** the notes say the descriptions "reflect information available by November 17, 2026".
  - **Open question:** when the universe was chosen, and what `added` means. See `docs/decisions.md`, "Recorded
    data: what was seen, and when".
- **What we build from it:** daily bars from the regular-hours file. Open = first minute's open, high/low = extremes,
  close = last minute's close, volume = sum. Each bar is stamped at **16:00 America/New_York** in UTC (20:00 before
  Nov 1, 21:00 after).
  - The minute file stays in `data/raw/` and is not used by the harness.
  - Why daily: the only factor data is daily, and the harness matches target returns to factor returns by
    timestamp. See `docs/decisions.md`.
- **What goes in `entities/`:** company name, category and subcategory. The manifest's `sample_group` and
  `explanation` are left out. They are labels from the research design ("a consumer staples comparison"), not facts
  about the company, and would tell an agent which stocks are controls.
- **Terms:** Massive's free-plan terms were not re-checked here. Stored locally for research only.

## 4. Benchmarks — `data/raw/benchmarks/`

- **Provenance:** **Yahoo Finance daily bars**, retrieved 2026-12-01 (US time) from Yahoo Finance's public chart
  endpoint (v8 chart API, interval `1d`, 2026-08-17 → 2026-11-16). The raw responses are in `raw/*.json`.
- **What it holds:** daily `open, high, low, close, adj_close, volume` over the same 65 sessions as the equity file.
  - **`benchmarks_daily.csv`:** `^GSPC`, `SPY`, `XLK`, `XLU`, `XLV`, `XLF`.
  - **`rates_vol_daily.csv`:** `^VIX`, `^TNX` (the 10-year yield in percent, not a price), `IEF`, `TLT`.
- **Known issue:** `^VIX` has a row on 2026-09-07 (Labor Day, market closed). The builder drops it, and the data
  quality report lists the drop.
- **What we build from it:** daily simple returns from `close` to `close`, which are price returns. That is the same
  basis as the stocks, which are not dividend-adjusted either. Factors:

| factor_id | Series | Stamped at (New York) |
|---|---|---|
| `MKT` | SPY | 16:00 |
| `SECTOR_TECH` | XLK | 16:00 |
| `SECTOR_UTIL` | XLU | 16:00 |
| `SECTOR_HEALTH` | XLV | 16:00 |
| `SECTOR_FIN` | XLF | 16:00 |
| `RATES` | IEF | 16:00 |
| `RATES_LONG` | TLT | 16:00 |
| `VOL` | ^VIX (% change of the level) | 16:15, its official close |

  - `^GSPC` is not stored, since SPY covers it and can be traded.
  - `^TNX` is not stored: it is a yield level, not a return, and its close time on Yahoo is unclear.
- **Terms:** Yahoo's terms limit redistribution. Stored locally only; reports quote derived numbers only.

## 5. News summaries — `data/raw/news/`

- **Provenance:** **written by the team (fin556)**, not downloaded.
  - **The work:** team members read real, publicly available articles and wrote detailed summaries.
  - **The files:** `documents_summaries.jsonl` (86 documents, already in the canonical `documents` shape).
    `verified_articles_2026-12-01.tsv` (36 rows) and `verified_candidates_2026-12-01.tsv` (50 rows) give each
    article's publisher, kind, URL and timestamp source. `detailed_part1.tsv` and `detailed_part2.tsv` give
    `available_at`, gaps and the summaries.
- **What is stored: summaries only, never article text.**
  - Each document's `text` is the team's summary and starts with "[Summary written by the fin556 team from the
    published article; not the article…". An agent can therefore see what it is reading.
  - `source_url` is the article's URL and `source_type` is `news_summary`.
  - The spec asks for a hash of the original (phase 7b, "Point-in-time care"). That **can't be met**: we never held
    the original text. So a Claim's quoted span quotes the team's summary, not the article. The source rule still
    works on the stored text, but a report must not present such quotes as verbatim article text.
- **`published_at`:** conservative. It is the later of the publish and update times. A date-only page is stamped at
  the end of that day.

| Timestamp source (`verified_candidates` file) | Count |
|---|---:|
| Visible byline | 40 |
| Updated time only (latest bound) | 5 |
| Date only, set to end of day | 4 |
| JSON-LD `datePublished` | 1 |

- **Coverage:**
  - **By month:** 3 documents in August, 6 in September, 41 in October, 36 in November. The last is 2026-11-18;
    documents after the result stay invisible until their time.
  - **Topics:** mostly Senate, House and governor races, plus CNBC market pieces. Very few are about the target
    companies directly. This goes in the data quality report.
- **Publishers:**
  - **Articles file:** CNBC 19, PBS NewsHour (AP) 8, NBC News 4, Texas Tribune 3, CBS News 1, Votebeat 1.
  - **Candidates file:** spread across NBC, CBS, public radio and local papers.
- **Things a reader should know** (from the TSV notes):
  - **CNBC and Kalshi:** 4 CNBC pieces disclose a commercial relationship with Kalshi.
  - **EST vs EDT:** 4 pages label a time "EST" during daylight time, and the team recorded them as EDT. If the label
    was right, the true time is 1 hour later, so the recorded time is not the conservative one. The builder shifts
    those 4 one hour later (user decision, 7b).
  - **Not read verbatim:** 2 articles were read only through a page reader's own extraction.
  - **Corrections and updates:** some pieces carry corrections or were updated as results came in. `available_at` is
    then the update time.
- **`actor_ids`:** empty in the provided file. Phase 7b tags documents with actors in code, from the team's
  `candidates` column and exact name matches; see `docs/decisions.md`.
- **Outlets that blocked automated access** (reported by the team, 2026-12-02). They are missing from the corpus
  or under-represented in it, which is why it leans toward CNBC, NBC, CBS, PBS and public radio:

| How access failed | Outlets |
|---|---|
| Refused at search | AP, Reuters, The New York Times, The Wall Street Journal, Politico, BBC, The Guardian, USA Today |
| Blocked on fetch, HTTP 451 | CNN |
| Blocked on fetch, HTTP 403 | Washington Post, Bloomberg, The Hill, Axios, Stateline, Maine Morning Star, Iowa Capital Dispatch, Ohio Capital Journal, Kansas Reflector, Alaska Beacon, Mississippi Today, WABE, Houston Public Media |
| Partial | One Post and Courier page was rate-limited (HTTP 429); NPR pages timed out |

  AP stories still appear through PBS NewsHour, and NPR through Ideastream.
- **Terms:** we store our own summaries and the public URL, not the publishers' text, so publisher licensing limits
  on storing full text don't bite.
