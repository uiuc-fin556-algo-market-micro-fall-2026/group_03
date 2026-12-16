::: titlepage
FIN 556: Market Microstructure

Final Project

**An Automated Multi-Agent System for\
Forecasting Election Effects on Stocks**

A Replay of the 2026 U.S. Midterms

Group 3

Meredith Naylor Yue Wu Jiaqi Zeng Wenqi Guo

December 2026
:::

# Introduction {#sec:intro}

Elections change the forecast for whole industries, and prediction
markets put a live price on each outcome. This project asks whether
those odds can be turned into useful forecasts of how individual stocks
will react to an election.

We built an automated multi-agent system. Its inputs are
prediction-market odds for a set of election outcomes (the *drivers*)
and a list of stocks to forecast (the *targets*). AI agents read news
about each candidate's positions, link those positions to the companies
exposed to them, and estimate how each stock would move under each
outcome. The system runs on a clock and only sees data published before
that clock.

We tested the system on a replay of the 2026 U.S. midterm elections.

- **Drivers:** House control, Senate control and ten key governor races.

- **Targets:** 47 U.S.-listed stocks

The replay ran from October 20 to November 3, 2026, using Kalshi trades,
minute-level stock prices and 197 news summaries. Results were used only
for scoring, against each stock's abnormal return on the first trading
day after the result was clear.

# Data Collection

We used five kinds of data: prediction-market trades from Kalshi, stock
prices, benchmark and factor series, news summaries, and CME futures
data.

## Prediction Market Data

**Source.** Kalshi: time (microseconds, UTC), contract, YES price in
dollars (read as the market probability of that outcome), size, taker
side, and a block-trade flag.

**What we collected.**

- **Control of Congress:** House control, Senate control, and the
  combined balance-of-power market (8 contracts). From October 20 to
  November 18, 2026, these contracts traded 448,822 times; about 130k
  earlier trades extend the history back to August 17.

- **State and local races:** 30 governor races, 11 state-legislature
  chambers, and 10 local data-center ballot measures, about 603k trades
  in total.

## Stock Price Data

**Source and coverage.** We collected one-minute bars for 47 U.S.-listed
stocks from the Massive Custom Bars REST API. The sample runs from
August 17 to November 16, 2026, covering 65 full regular trading
sessions, with weekends and the Labor Day closure excluded. This
provides a common pre-election history and an initial post-election
period around the November 3 midterms.

The download contains 1,886,836 bars across regular and extended trading
hours, including 1,182,339 regular-hours bars. Each observation contains
the ticker, minute-start timestamp, open, high, low, close, share
volume, VWAP, and the number of qualifying trades reported by the
provider. Prices are adjusted for stock splits but not dividends, so the
price series are not total-return series.

**Stock universe.** The sample consists of 37 thematic stocks and 10
comparison stocks. We grouped the thematic companies by their role in
the AI infrastructure supply chain: data-center ownership and
operations; cloud computing, servers, cooling, and electrical equipment;
energy storage and power supply; and semiconductors, memory,
connectivity, and chipmaking equipment.

The comparison group consists of Walmart (WMT), Costco (COST), Procter &
Gamble (PG), Coca-Cola (KO), PepsiCo (PEP), McDonald's (MCD), JPMorgan
Chase (JPM), Bank of America (BAC), UnitedHealth Group (UNH), and
Johnson & Johnson (JNJ). These familiar large companies span consumer
retail, consumer staples, restaurants, banking, and healthcare, with
weaker direct links to the selected AI infrastructure theme.

**Benchmarks and factors.** Daily bars from Yahoo Finance over the same
65 sessions: SPY, the sector ETFs XLK, XLU, XLV, and XLF, the Treasury
ETFs IEF and TLT, and VIX. Their close-to-close returns form the factor
model (market, four sectors, rates, long rates, volatility) used to turn
raw stock returns into abnormal returns.

## News Data

**What we collected.** 197 summaries written from publicly available
articles: 86 on the election and the markets, 46 on the candidates'
policy positions by sector, and 65 on the governor candidates'
data-center and energy positions and on the local data-center ballot
measures. Publishers include CNBC, NBC News, CBS News, PBS NewsHour
(AP), the Texas Tribune, public radio, and local news outlets. Several
major outlets blocked automated access (for example Reuters, the New
York Times, the Wall Street Journal, CNN, and Bloomberg), so the corpus
leans toward the outlets listed.

## CME Futures Data

**Class-provided data.** The course provided CME Globex market-by-order
(MBO) data: every order add, cancel, modify, and trade for ES and other
equity-index, interest-rate, and commodity futures. The days available
to us fall in February--April 2025. That period does not overlap the
2026 midterm window (August--November 2026), so these data could not be
used in the replay or its evaluation. We used them instead for a
separate order-book study
(Section [5](#sec:strategy){reference-type="ref"
reference="sec:strategy"}): ES on several normal days, the FOMC decision
of March 19, 2025, the Trump--Zelensky meeting of February 28, 2025, and
the tariff-driven stress opens of April 7 and 10, 2025.

**Purchased data (Databento, `GLBX.MDP3`).** To study futures around the
elections themselves, we obtained a small amount of CME data, about \$40
in total, covered by Databento's free credit:

- One-minute bars for the front-month E-mini S&P 500, Nasdaq-100, and
  Russell 2000 futures (ES, NQ, RTY), and the 2-, 10-, and 30-year
  Treasury futures (ZT, ZN, ZB), October 20--November 17, 2026, and the
  same contracts October 22--November 20, 2024.

- Every trade with its aggressor side for the same contracts, in windows
  around each election, including the full week of November 1--7, 2026.

- ES one-minute bars for all of 2025, used to price Kalshi's daily
  S&P 500 markets.

We also collected Kalshi trades for the 2024 presidential election, for
2025 tariff and Iran news, for FOMC decision markets, and trades plus
one-minute best bid/ask for Kalshi's 219 daily S&P 500 bracket events of
2025. These feed the analysis in
Section [5](#sec:strategy){reference-type="ref"
reference="sec:strategy"}, not the replay. "'

# System Design

## Overview

![System Diagram](img/final_report/system_diagram.png){#fig:placeholder width="100%"}

The goal of the system is to take any scenario and predict the impact
any outcome would have on stocks. For this report we are using a replay
of the US 2026 Midterms as an example. The way that the system worked is
we provided articles so the AI could read about each candidate's
positions and viewpoints. In the initial pass all articles from our
database that were posted before the start date are used to create the
profiles of each candidate. With this we then create our initial
predictions for the impact on the stocks. The next step is to use the
Kalshi odds of each outcome to calculate the expected impact on the
stock. The expected impact on a specific stock is the
$$E[\text{impact on stock } y] \;=\; \sum_{o} p(o)\,\mu_{y,o}$$ where
$p(o)$ is the market probability of outcome $o$ and $\mu_{y,o}$ is the
estimated effect on stock $y$ if outcome $o$ happens. Then for the
replay each time the odds change a significant amount or new articles
come in the predictions will be updated. Before anything is updated
there is also a very thorough review process that checks sources,
timing, and reasoning. The goal of the entire system is to have a
continuous multi agent AI driven research system for stock impact.

In the above System Design overview you can see sample paths that
information takes. On the far left is all the external inputs into the
system including prediction markets, stock prices, and news. During the
replay the system will move forward one hour and the AI can then view
any information prior to the new timestamp. This ensure that it can only
see data before that specific time so no future leaks in. If there is
new news data or large odds moves then the agents will be triggered. If
the agents are triggered, it will first go to the orchestrator and
planner, who will then decide what to do next. After the orchestrator
and planner it could then go to the stance researcher, impact analyst,
independent analyst, or market attributor. Then every estimate is
reviewed by the reviewer and verifier panel. The next step after the
agent is the math. In this step all accepted estimates are then combined
with the market prior. Then the 80% and 95% CI's are calculated. Lastly
the new updates are posted on the web app that displays the outputs.

## Drivers and Targets

The drivers are the prediction market contracts they give the
probability of each outcome which is $p(o)$ in the equation. The targets
are each stock and we forecast the expected move for each one (y). The
evidence is the news and stock prices. The agents use this to estimate
how much a specific outcome would move each stock ($\mu_{y,o}$).

## Time Gate

The time gate is built to make the replay honest. Every article, market
odds, and stock prices have a time stamp. The time gate ensures that
when an agent requests a tool, the tool will not show any information
beyond the current replay time. This ensures a fair test and no look
ahead.

## AI Agents

<figure id="fig:placeholder" data-latex-placement="H">
<img src="img/final_report/agents.png" style="width:100.0%" />
<figcaption>How the AI Agents Work Together</figcaption>
</figure>

**Planner** The planner is the first AI agent that is used in the
system. The planner is only run once when a scenario is set up. The
planner will take the question and break it into outcomes, important
candidates, stocks to forecast, and research tasks. The planner then
hands it over all the information to the orchestrator. The agents will
then run the initial pass over all articles and data prior to the start
date. This is what builds the candidate positions and initial stock
estimates.

**Orchestrator** The orchestrator is woken up from one of the three
triggers (news, big odds movement, or scheduled check). The orchestrator
will then check the remaining budget and decided which agents to run
depending on what the specific event needs. For example a news article
will go to the stance researcher or an odds movement will go to the
market attributor. The orchestrator can send spawn, fire, extend,
redirect, broadcast, grant tool, revoke tool, rerun, escalate, or noop.

**Stance Researcher** There is one stance researcher per group of
candidates. The stance researcher will read the articles and record
information that candidates have claimed. Then the candidates stance
profile will be updated. The stance researcher has access to tools such
as news search, write claim, and update candidate profile.

**Impact Analyst** The impact analyst is typically called after the
stance researcher makes the claims. The impact analyst will look at the
candidates position and a company's exposure to that position. The
analyst will then estimate how much the stock will move if a specific
outcome happens and provide a mean and a range. The main tools that the
impact analyst uses are read claims, company lookup, stock prices and
market odds, past similar events, propose estimate, and declare no
effect.

**Market Attributor** The market attributor is typically called when the
market odds move a significant amount. When this happens it will check
if the stocks moved when the odds moved. It will run a regression of the
stock returns on odds changes and also control for market moves. It will
also run placebo checks to ensure that the same results don't occur at
random times. The main tools the market attributor uses is price
history, factor returns, regression, placebo test and confidence
interval bootstrap. The market attributor will then produce market
evidence.

**Verifier Panel** The verifier panel is build to ensure that before
estimates are updated they make sense and are not from leaked data. The
verifier panel has 3 steps. First is the code checks this ensures that
each claim has a source and checks that the sources were all published
before the replay clock. The second step is the reasoning reviewer, this
is an agent that ensures that the source actually supports the evidence.
Lastly is the independent analyst, this is an agent that makes an
independent estimate. This is then checked to see if there are any large
disagreements which would then be flagged. If all verifiers pass then
the estimate is updated.

**Reporter** The reporter writes updates to the change log. In the
change log the stocks forecast will be updated with what changed and
what caused it. The reporter will then add the explanation for what
happened in words. The reporter will only run for a material changes.
The reporter will not be called for small updates.

## AI Agent Tools {#sec:tools}

::: {#tab:tools}
  **Group**          **Tools**                                                                                                                             **What it is used for**
  ------------------ ------------------------------------------------------------------------------------------------------------------------------------- --------------------------------------------
  Market data        `get_market_snapshot`, `get_market_history`, `search_markets`                                                                         Get the election odds
  Target and price   `get_price_history`, `get_factor_returns`, `company_lookup`                                                                           Get stock prices and company info
  Research           `news_feed_query`, `web_search`, `fetch_page`                                                                                         Search our news summaries
  Analysis           `event_study`, `factor_regression`, `placebo_test`, `bootstrap_ci`                                                                    Run the statistics
  Knowledge          `write_claim`, `write_market_claim`, `query_claims`, `update_actor_profile`, `read_sibling_trail`                                     Save and look up claims
  Estimates          `propose_estimate`, `propose_exposure_estimate`, `declare_no_effect`                                                                  Give an estimate or say there is no effect
  Control            `submit_plan`, `submit_directives`, `submit_verdict`, `submit_changelog`, `submit_report`, `report_to_orchestrator`, `declare_done`   Hand in finished work

  : Tools available to the agents. Every tool only returns data from
  before the replay clock.
:::

## Forecast Model

The forecast model is the math side of this project with no AI agents.
The forecast model will first combine the analysts' estimates. Then it
will combine with market evidence:
$$\mu_{\text{post}} = \frac{\mu_{\text{prior}}/\sigma_{\text{prior}}^2 + \hat\beta/\mathrm{se}(\hat\beta)^2}{1/\sigma_{\text{prior}}^2 + 1/\mathrm{se}(\hat\beta)^2}$$
where $\mu_{\text{prior}}$ and $\sigma_{\text{prior}}$ are the analysts'
combined estimate and its uncertainty, and $\hat\beta$ and
$\mathrm{se}(\hat\beta)$ are the market attributor's measured effect and
its standard error. After the combination it will simulate to get the
forecast and ranges by running a Monte Carlo simulation with 20,000
runs. Each draw will use market odds to pick an outcome and then an
effect from the outcome range. The draws then give the expected move and
the 80% and 95% ranges.

# Results

## Experimental Setup

For the experiment we replayed between October 20th, 2026 to November
3rd, 2026. The experiment stepped through each day every hour. The
drivers of the experiment were House and Senate control and 10 governor
races (TX, OH, GA, PA, AZ, NV, IA, WI, MI, FL). For the governor races
they only applied to the stocks that had operations in that state. The
targets were 47 stocks including 23 (data-center, power, chip) stocks.
To analyze the results we compared the forecast with the stocks return
after removing the overall market move on the first day of trading after
the result.

## Findings

::: {#tab:results}
  **Measure**                            **Result**
  ------------------------------------- ------------
  Mean absolute error (system)             0.049
  Mean absolute error (forecast zero)      0.048
  Direction correct                       25 / 47
  Actual return inside 80% range          36 / 47
  Actual return inside 95% range          44 / 47
  Average forecast                        $-0.1\%$
  Average actual return                   $-2.9\%$

  : Forecast results for all 47 stocks (1-day market-adjusted return,
  Nov. 3 close to Nov. 4 close).
:::

In reality the system did about as well as forecasting zero. The 80%
range got 36/47 but that was because it was wide. The actual return
after the election was -2.9% (average across all stocks) and our system
leaned slightly negative with -0.1%.

::: {#tab:direction}
  **Actual move larger than**    **Stocks**   **Direction correct**   **"All down" baseline**
  ----------------------------- ------------ ----------------------- -------------------------
  1%                                 40           22 / 40 (55%)               27 / 40
  2%                                 33           19 / 33 (58%)               23 / 33
  5%                                 17           11 / 17 (65%)               15 / 17

  : Direction accuracy by size of the actual move (1-day market-adjusted
  return).
:::

The system did slightly better on direction with larger moves. However,
still worse than estimating that all stocks went down. The the system
majorly missed the grid and power-equipment companies that were heavily
impacted. This could be explained by not having enough articles
explaining the companies or fully understanding the candidate position.
Another large flaw of the system that was noticed was that the magnitude
of the prediction was almost always much smaller than the real impact.

## Web App

**Overview**

<figure id="fig:placeholder" data-latex-placement="H">
<img src="img/final_report/overview_a.png" style="width:100.0%" />
<figcaption>Overview A</figcaption>
</figure>

<figure id="fig:placeholder" data-latex-placement="H">
<img src="img/final_report/overview_b.png" style="width:100.0%" />
<figcaption>Overview B</figcaption>
</figure>

On the overview page you will see the Kalshi odds of each candidate
winning and the current estimation of each stock move throughout the
simulation.

<figure id="fig:placeholder" data-latex-placement="H">
<img src="img/final_report/what_if_matrix.png" style="width:100.0%" />
<figcaption>What-If Matrix</figcaption>
</figure>

On the what if page you can select any outcome and a corresponding stock
to see the reasoning behind the numbers.

<figure id="fig:placeholder" data-latex-placement="H">
<img src="img/final_report/evidence_graph.png" style="width:100.0%" />
<figcaption>Evidence Graph</figcaption>
</figure>

On the evidence graph you can select any stock and all of the evidence
that is leading to that forecast.

<figure id="fig:placeholder" data-latex-placement="H">
<img src="img/final_report/timeline.png" style="width:100.0%" />
<figcaption>Timeline</figcaption>
</figure>

Above is an example of what happened when a new article came into the
system. First the orchestrator sends it to the stance researcher to read
the article. Then one researcher wrote five claims due to new
information about a candidate. With the claims the impact analyst
revised the estimates. This was then run through the verifier panel
where all three updates were accepted.

# Trading Strategy Analysis {#sec:strategy}

The replay asks whether election odds predict stock moves over a day.
This section asks a market-microstructure question with the same data:
at minute and second frequency, does information reach the prediction
market or the futures market first, and can that be traded? We first
measure the relationship, then test strategies with their parameters
fixed on earlier data, and only then judge them on later or different
events. All results include trading costs.

## What the data show

- **Co-movement appears only at longer horizons.** On election nights
  the correlation between changes in the Kalshi probability and in ES is
  close to zero at one minute but reaches $|\rho| \approx 0.6$--$0.8$ at
  60 minutes. For the 2025 tariff news, P(recession) and ES move against
  each other ($\rho=-0.29$ at 15 minutes, $-0.46$ at 60), significant
  from 15 minutes after a false-discovery-rate correction.

- **Futures lead the prediction market.** Lead-lag tests put CME ahead
  of Kalshi by about 10 minutes in 2024 and about 1 minute in 2026.
  Around individual news events, futures reach half of their final move
  about 2 minutes before Kalshi in 63--68% of cases. Markets take 36--51
  minutes to settle, and on election and Iran news 21--55% of the peak
  futures move is given back within the hour.

- **Kalshi prices are well calibrated.** For daily S&P 500 brackets, the
  calibration slope is 0.93--1.24 across horizons, with a longshot bias:
  three hours before the close, contracts priced at 3 cents won 0.7% of
  the time and contracts at 9.5 cents won 6.4%. FOMC decision markets
  were almost perfectly calibrated one day before the meeting.

- **The ES order book loses its predictability under stress.** A model
  of the next one-second mid-price move from book features (depth,
  imbalance, spread, order flow) reaches AUC 0.60--0.72 on normal days
  but only 0.50--0.52, no better than chance, on the April 2025 stress
  opens. Top-of-book depth falls to 0.19 of its normal level and price
  impact rises 3.2 times.

## Strategies tested

**Strategy 1: Kalshi S&P 500 brackets priced from ES.** Since futures
lead, we priced each daily S&P 500 bracket from ES: the expected close
is ES minus the previous day's basis, the spread is a Student-$t$
distribution scaled by recent ES volatility, and the bracket's fair
value is its probability under that distribution. The volatility scale
and the entry threshold were fitted on January--June 2025 and tested on
July--December 2025. Contracts are held to settlement, and Kalshi's
taker fee $0.07\,P(1-P)$ is charged.

  Version                                         Trades   P&L per contract      $t$
  --------------------------------------------- -------- ------------------ --------
  Last trade as the price (optimistic fill)          208           $+0.063$    $1.9$
  Filled at the next actual trade                     --           $-0.043$   $-1.2$
  Taker at the real bid/ask                          178           $-0.017$   $-0.5$
  Maker: resting quotes around the fair value        416           $-0.041$   $-1.9$
  Maker control: quotes around the Kalshi mid        408           $-0.065$   $-3.0$

  : Strategy 1, test months (July--December 2025), dollars per contract
  (payoff \$1)

The ES fair value forecasts better than the Kalshi quote: test log loss
0.064 against 0.077. But the edge is about the size of Kalshi's bid-ask
spread. The apparent profit with last-trade prices disappears at the
real bid/ask (95% bootstrap interval $-0.09$ to $+0.05$ per contract).
Quoting as a maker, the ES information is worth about 2.4 cents per fill
compared with quoting around the Kalshi mid, but adverse selection costs
more.

**Strategy 2: ES market making with a liquidity switch.** Using the
class MBO data, we simulated one-lot limit orders that join the back of
the queue at the best bid and ask, with fills from the traded volume
ahead in the queue, and scored each fill by its 60-second markout after
fees (about 0.18 tick per side at a retail broker). The switch quotes
only when top-of-book depth is above the training days' 25th percentile
and 60-second volatility below their 75th percentile.

  Days                                 Quote both sides   With switch   Model's side only
  ---------------------------------- ------------------ ------------- -------------------
  Stress opens, Apr 7 and 10, 2025          $-21{,}051$         $-81$          $-7{,}054$
  Four normal control days                   $-2{,}416$    $-2{,}350$                $-2$
  FOMC decision, Mar 19, 2025                $-2{,}814$        $-841$              $-405$
  Trump--Zelensky, Feb 28, 2025              $-4{,}069$        $-255$          $-1{,}043$

  : Strategy 2, net ticks after fees (conservative queue model)

The switch removes 70--99% of the losses on event days; on April 7 it
stays off the whole window. No rule makes money on normal days: one-lot
quotes at the back of the queue are filled mostly when the price is
about to move through them.

**Strategy 3: election-night news rules.** Two futures rules were chosen
on the 2024 election night: S4 follows a move that exceeds a volatility
threshold one minute after news, for five minutes; S5 follows for three
minutes, then fades for ten. Parameters stayed frozen for every later
test, with retail fees on ES, NQ, RTY, ZN, ZB and ZT, one contract per
trade.

  Rule     2024 election (in-sample)       2026 midterms           2025 tariffs             2025 Iran
  ------ --------------------------- ------------------- ---------------------- ---------------------
  S4                $+2{,}182$ (1.8)    $+6{,}549$ (3.2)   $-37{,}259$ ($-2.7$)   $-7{,}834$ ($-4.7$)
  S5                $+4{,}734$ (2.5)   $+20{,}272$ (4.1)       $+7{,}035$ (0.4)   $-1{,}738$ ($-0.8$)

  : Strategy 3, net P&L in dollars ($t$-statistic in parentheses)

Both rules worked on the 2026 election night, out of sample. They fail
on tariff and geopolitical news, where futures kept moving after the
first minute instead of reverting, and S5 is flat across 13 other events
($t = 0.24$). Two election nights are not enough to trust them.

## Conclusion of the strategy analysis

None of the three strategies is profitable after realistic execution.
What holds up is descriptive: futures lead the prediction market by
minutes, co-movement only appears at 15--60 minute horizons, Kalshi is
well calibrated apart from a longshot bias, and the order book becomes
unpredictable under stress. The one usable tool is the liquidity switch,
which would cut an existing market maker's losses on event days. This
matches the replay's finding: one election is one draw, and
short-horizon moves around it are mostly noise.

# Conclusion {#sec:conclusion}

We built an automated multi-agent system that turns prediction-market
odds into forecasts of how individual stocks react to an election.

On a replay of the 2026 U.S. midterms, the system produced a forecast
for all 47 stocks. It got the direction right for 25 out of the 47 total
stocks. The trading strategy analysis reached a similar conclusion at
minute and second frequency. Futures lead Kalshi by one to ten minutes,
the two markets move together only over 15--60 minutes, and Kalshi
prices are well calibrated apart from a longshot bias. None of the three
strategies we tested is profitable after realistic trading costs.
However the liquidity switch did removes most of a market maker's losses
on event days.

Overall we can look at this election as just one data point of the
system, and short term price moves around it are mostly noise. We view
our system mostly as a proof of concept since it did not beat the
baseline. To analyze the system further we would need to test it on many
more elections over longer periods of time.

## Future Work

- **More events.** We need to test the system on more elections to
  figure out the true performance of the system.

- **Longer horizons.** We should test longer horizons maybe a week or a
  month to have less noise.

- **Broader news coverage.** We should ensure the agents have all the
  information that is out there about candidate positions, stock
  exposures, etc.

- **Better market data.** We could get more granular data from Kalshi as
  well as other data from Kalshi that could be used as evidence.

- **Run the results more than once.** Due to how many tokens the run
  took up we only ran the final run once. However you can assume that
  you would get slightly different results each time

- **Live use.** This system is truly a proof of concept for live use.
  The idea is that you could run this live and get continuous automated
  predictions real time.
