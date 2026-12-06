# grok-backtester

[![tests](https://github.com/Ashen2330/grok-backtester/actions/workflows/tests.yml/badge.svg)](https://github.com/Ashen2330/grok-backtester/actions/workflows/tests.yml)
[![Open in Streamlit](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://grok-backtester.streamlit.app/)

Type a trading rule in plain English, and this app turns it into a checked rule, runs it on 10 years of Taiwan or US daily prices, and shows whether it beat buy-and-hold.

**Live demo:** [https://grok-backtester.streamlit.app/](https://grok-backtester.streamlit.app/)

![From a plain-English rule, through Grok's checked version, to results and a batch test](docs/demo.gif)

## What it does

- Tests a trading rule on 10 years of daily Taiwan and US stock bars, with realistic fees and Taiwan sell tax.
- Buys on a list of event dates (a CSV or a paste) as well as on price indicators, with a stop, a take-profit, and a maximum hold.
- **Beginner / Expert switch** (Beginner is the default): Beginner shows what NT$100,000 or US$10,000 would have grown to against buy-and-hold, in plain money; Expert keeps the R numbers.
- Reports results in R-multiples (profit or loss measured in units of the initial stop distance), next to buy-and-hold.
- Has a Batch tab that runs the rules across a list of tickers, with one pooled row per rule.
- Raises an early-warning flag when a rule's recent trades look worse than its full history.

## Where Grok fits

Grok (`grok-4.7`, through the xAI Responses API with a JSON schema) turns a plain-English rule into a declarative spec. The app validates that spec against a short list of allowed indicators and comparisons, and it never runs model output as code (no `eval` or `exec`). A second Grok call explains the finished results in ordinary language, using only the numbers it was given.

## Try it

The demo works without a key: the four built-in rules and the Batch tab run on public data. The plain-English Grok builder is enabled on the live demo; to run it locally, add your own `XAI_API_KEY`.

## Run it locally

You need Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest
streamlit run app.py
```

Open the page. The first thing on it is **What do you want to test?** Type a rule or tap a built-in strategy, Event dates, or an Elon post list. The ticker starts at `0050.TW`. Tap T-RSI2b and the strict RSI(2) rule runs on about ten years of daily bars. A bare number such as `2330` is read as `2330.TW`. US symbols such as `SPY` are unchanged. Elon 100M and Elon 50M load those post lists and, while the ticker is still `0050.TW`, switch it to `TSLA`.

The built-in rules and the Batch tab do not need an API key. To let Grok translate a sentence on your own copy, copy the example secrets file and paste a key from [console.x.ai](https://console.x.ai/):

```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```

```toml
XAI_API_KEY = "xai-your-key"
```

You can also set the environment variable `XAI_API_KEY`. The real secrets file is gitignored.

## Part of

This repo is part of the [grok-bot-team](https://github.com/Ashen2330/grok-bot-team) setup, the team of bots that built and runs it.

The numbers are a historical backtest. They are not a prediction and not financial advice.

## Beginner mode

![Beginner mode: what NT$100,000 would have become, against buy-and-hold](docs/screenshots/beginner-mode-0050.png)

Beginner mode (the default) answers "how much money would I have?" first, with a Beat or Lost badge, a currency chart and a few plain metrics. R, profit factor and the early-warning panel sit in a collapsed "Advanced numbers" box, and the Expert view shows them up front.

## What a run is showing

![T-RSI2b on 0050.TW, 2016-12-07 to 2026-12-05](docs/screenshots/builtin-rsi2b-0050.png)

The screenshot above is T-RSI2b on `0050.TW` with the Lab's default numbers, the whole account invested whenever the rule is in a trade, from 7 December 2016 through 5 December 2026.

The rule won 56.7% of 30 trades and still lost 0.05 R per trade after costs. That is the shape this family of rules often has: many small wins, a few larger losses, and fees on every round trip. The account was in a trade on only 3.2% of days, so the compound growth (−0.5% a year) is not a mystery next to buy-and-hold (+22% a year). Most days the account was in cash. Buy-and-hold was in the market every day.

The same rule, same window, same sizing, one sitting on 5 December 2026:

| Ticker | Trades | Win rate | EV / trade | Profit factor | Max drawdown (R) | Max drawdown | CAGR | Buy and hold |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0050.TW | 30 | 56.7% | −0.05 R | 0.81 | −2.46 R | −10.6% | −0.5% | 22.0% |
| 2330.TW | 31 | 58.1% | −0.17 R | 0.52 | −6.25 R | −22.0% | −2.1% | 31.8% |
| SPY | 20 | 55.0% | −0.15 R | 0.63 | −3.72 R | −9.2% | −0.9% | 14.3% |

R is the distance from the entry price to the initial stop. −1 R means the stop was hit and costs made it a little worse. A loss past −1 R means the close (Taiwan) or the open (a US gap) went through the stop.

SPY filled only 20 trades because the US order is a limit 0.5% under the signal close, and 33 signals never traded there. The app cancels those. It does not chase.

RSI(2) below 5 is a sharp line. Yahoo sometimes revises an adjusted price by a fraction of a cent, and that can add or drop a trade. The engine itself is deterministic: the same bars always produce the same trades.

![Early-warning flag on the 0050.TW run](docs/screenshots/early-warning-0050.png)

The early-warning panel is the Lab's 5 December 2026 rule for mean-reversion trades. On this run the last 25 trades have a profit factor of 0.86, under the review line of 1.15. A flag means "look at this", not "turn the rule off".

## Describe a rule

The rule box is the first thing on the page. On a copy without a key, Test this rule on a new sentence explains how to add one, and the example button can still load a sentence that never calls the API. The example is the sentence from the brief. The checker turns it into the bullets below, and the engine runs those bullets. It does not run code from the model.

![Example rule, checked and explained, with no API key](docs/screenshots/plain-english-example.png)

The sentence names 2330. The run still uses the ticker in the box. Grok cannot switch it. On this page that produced 27 trades on `0050.TW`, a 48.1% win rate, and −0.03 R per trade. Most of them exited on the 3-session time stop.

## Event-driven backtests

Tap **Event dates**, **Elon 100M**, or **Elon 50M**. Upload a CSV or paste dates, or use one of those post lists. Each date is a buy. The usual fees still come off, the equity chart still has the buy-and-hold line, and the price chart marks the events. A sentence such as "buy TSLA the day after each event, sell at −8% or +15%" goes through the same JSON checker as any other plain-English rule. The checker still rejects anything that is not on its list, and the app still never runs model output as code. The dates come from you. Grok does not invent them, and the app does not call X.

The first use is buying TSLA after an @elonmusk post clears a view count, then getting out by the stop or the target. [data/events/elon_musk_100m_views.csv](data/events/elon_musk_100m_views.csv) is 72 posts over 100 million views (16 January 2025 through 9 October 2026). [data/events/elon_musk_50m_views.csv](data/events/elon_musk_50m_views.csv) is 1,027 posts over 50 million views (9 January 2025 through 11 November 2026) and includes those 72. Both come from a scan of about 11,000 original posts (8 January 2025 through 6 December 2026). The Event dates page can load either file. The remaining gaps are small: mainly 1–8 January 2025, 31 January–19 February 2025, 28 February–8 March 2025, and scattered overnight hours. `scripts/fetch_x_events.py` can build another CSV. It reads `X_BEARER_TOKEN` from the environment only. Do not commit the token, and do not put it in Streamlit secrets. The deployed app never sees it. The column layout is in [data/events/README.md](data/events/README.md).

**When the order is filled.** Timestamps are UTC unless they have an offset or the row names a timezone. They are converted to US/Eastern (`America/New_York`) for a US ticker and to `Asia/Taipei` for `.TW` and `.TWO`. You buy the first session open strictly after that moment.

- During the cash session (New York 9:30 to 16:00, Taipei 9:00 to 13:30; the close itself is not inside the session) that open is the next session's open.
- Before the open, you buy that session's open.
- After the close, on a weekend, or on a holiday, the event rolls forward to the next session's open. A holiday is a date with no bar in the file. There is no separate holiday calendar.
- A date with no time is midnight UTC, which is still before the cash open in both cities, so a trading-day date enters that session.

"The day after each event" in a plain-English rule is this mapping, with no extra delay. **Extra sessions to wait** (or `event_delay_sessions` in the checked JSON) adds trading days after that open. The checked text says which one will run.

**Exits.** The defaults are an **8% stop-loss**, a **15% take-profit**, and a **maximum hold of 20 trading days**. All three are adjustable. A trade cannot stay open past the hold. Nothing is sold on the entry day. In the US the stop and the target can fill during a later session (at that price, or at the open if the session gaps through it). In Taiwan they are checked on the close, and a wick does not count. If a US bar trades through both the stop and the target, the stop is filled.

**Overlapping events.** One position at a time. A new event is ignored while a trade is open, and it is also ignored on the session that trade exits. It is not queued. If several events map to the same session, the earliest is kept and the others are dropped.

**Costs.** The same commissions as every other rule (and Taiwan's sell tax). There is no extra slippage percentage. The fill is the session open, not the price at the moment of the event.

**Small samples.** Fewer than 10 closed trades is marked on the page: the results aren't statistically meaningful.

```bash
export X_BEARER_TOKEN="paste-your-token-here"
python scripts/fetch_x_events.py \
  --user USERNAME \
  --min-views 100000000 \
  --start 2024-01-01 \
  --end 2024-12-31 \
  --out data/events/USERNAME.csv
```

## Batch

The Batch tab takes a paste of tickers (commas, spaces, or new lines; `2330` still becomes `2330.TW`) or a one-click preset. The presets are today's large caps, so a name that fell out of the list is missing and the study is flattered. The page says that. That is survivorship bias.

You can select any of the four built-in rules, and also the plain-English rule if one has already been checked in the rule box. Dates and account size come from Advanced settings. Each name is its own account. A bad name is a row with a message, not a crash. One run stops at 50 names.

The table has one row per name and rule: trades, win rate, EV per trade in R, profit factor, both drawdowns, both CAGRs, whether that name beat buy-and-hold, and the early-warning flag. Under it, each rule has a pooled row (every closed trade stacked: count, win rate, EV, profit factor) and a line of the form "beat buy-and-hold on N of M tickers." The pooled row is not one combined account, so it has no CAGR. Both the summary and the full trade list download as CSV.

![Batch tab, TW large-cap preset](docs/screenshots/batch-tw-large-caps.png)

## How it works

```mermaid
flowchart LR
  you[You, in the browser] --> app[app.py]
  app --> data[data.py Yahoo daily bars]
  app --> rules[strategies.py four Lab rules]
  app --> grok[ai.py Grok]
  grok --> check[rules_dsl.py the checker]
  check --> rules
  rules --> engine[engine.py one day at a time]
  data --> engine
  costs[costs.py TW and US fees] --> engine
  engine --> metrics[metrics.py R, CAGR, flags]
  metrics --> app
```

`app.py` is the page. Everything else is ordinary Python, and the tests call it without Streamlit.

1. **data.py** downloads daily bars from Yahoo Finance and remembers them for twelve hours. `2330` becomes `2330.TW`. A bad symbol becomes a message, not a traceback.
2. **indicators.py** computes the averages, Wilder RSI, Wilder ATR, IBS, and Bollinger bands. Each value uses only today and earlier days.
3. **strategies.py** is the four rules, plus a rule built from checked JSON. A strategy answers three questions: was today a buy, is today a sell, how far away is the stop.
4. **rules_dsl.py** is the checklist Grok is allowed to fill in. Unknown indicators are rejected. Nothing in that file is executed as code.
5. **ai.py** calls the xAI API (OpenAI-compatible, `https://api.x.ai/v1`, model `grok-4.7` unless you change it). One call translates a sentence. A second call explains a finished run and has to say the result is a historical backtest, not advice. The page says that too, even if the model forgets.
6. **engine.py** walks forward one session at a time. See [Fills](#fills) below.
7. **costs.py** charges Taiwan commission and sell tax, or the US 0.08% online commission.
8. **metrics.py** turns the trades into win rate, EV per trade in R, profit factor, drawdown, CAGR, and the early-warning flags.
9. **charts.py** draws the equity curve, the price with entry and exit marks, and the two warning lines.
10. **batch.py** calls that same engine once per name. It does not contain a second backtester. It stacks the trades into the pooled row and skips a name that Yahoo does not return.

**events.py** turns a list of timestamps into session opens and runs that list through the same engine. It does not call X. `scripts/fetch_x_events.py` is the only piece that talks to X, and only when you run it.

A plain-language walkthrough of every file, written for someone who does not write code, is in [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md).

## The four rules

Defaults match the Lab. Advanced settings can change them.

**T-RSI2b.** Buy when the close is above the 200-day average and Wilder RSI(2) is below 5. Sell at the first of: the close back above the 5-day average, the Lab stop, or 5 sessions. No profit target. The order is a limit on the next session, at the signal close in Taiwan and 0.5% under it in the US. The threshold was tightened from 10 to 5 on 5 December 2026. The published tests had no stop and a 10-day time limit, so a lower win rate here is expected.

**T-D7, Double Seven.** Buy when the close is above the 200-day average and is the lowest close of the last 7 sessions. Sell when the close is the highest close of the last 7 sessions. The Lab stop and the 5-session time stop are on by default. This rule was not an adopted Lab theory on 5 December 2026. The entry and exit come from that day's large-cap backtest note. The default fill is the next session's open, which is a fill you can actually get. A checkbox switches to the published "fill at the signal close" assumption.

**T-IBS.** Buy when the close is above the 200-day average, below the highest high of 10 days minus 2.5 times the 25-day average of high-minus-low, and in the bottom 30% of the day's range. Sell when the close is above the previous day's high. Same Lab stop and time stop as Double Seven, and the same choice of fill.

**T-TOM.** Buy the close of the second-to-last trading day of the month. Sell the close of the third trading day of the next month, or the stop if that comes first. Days are counted on the bars in the file, so a missing session shifts the count. v1 also requires the close to be above the 200-day average. The theory note does not have that filter. The checkbox turns it off.

## Fills

Signals are decided at the close, using only that day and earlier days.

- **Next open** (Double Seven and IBS, by default). Buy at the next session's open.
- **Next limit** (T-RSI2b, and every plain-English rule). Buy on the next session only if price trades at or below the limit. If the open is already through the limit, the fill is the open. If the low touches it later, the fill is the limit. If the session never trades there, the order is cancelled.
- **Signal close** (turn of the month, and the optional published fill). Buy at that close. The calendar is known before the session.

Nothing is sold on the day it was bought. Taiwan's stop is the close, standing in for the Lab's 1:10 PM check. A wick through the stop does not count. A US stop can fill during the session: at the stop price, or at the open if the open gapped through it.

On a bar where more than one exit is true, the stop wins, then the rule's own exit, then the time stop.

One position at a time. The day you exit is not reused as a new signal.

## Costs

**Taiwan.** Commission is 0.1425% of the trade on the buy and again on the sell, at least NT$20 per order, rounded to the nearest dollar with halves rounded away from zero. Sell tax is 0.3% for a stock and 0.1% for an ETF. Codes that start with `00` (0050, 0056, 00878) are treated as ETFs. There is no tax on the buy. Advanced settings can override the guess.

**United States.** 0.08% of the trade per online order, buy and sell. No minimum and no foreign-exchange add-on. The December 2025 Double Seven script also charged 0.05% FX each side. v1 does not.

The NT$20 floor matters on a small position. It rarely binds when the whole NT$100,000 account is invested. Switch sizing to "Fixed risk (Lab-style)" — NT$500 of risk, position capped at NT$12,500 — to see the floor. R always uses the shares you actually got times the stop distance, not the NT$500 you meant to risk.

Buy-and-hold on the chart pays the same schedule once, on the way in and on the way out.

## Position size

The default puts the whole account into the trade and leaves it in cash when the rule is flat. That is the comparison with buy-and-hold. Two other modes are in the Account section: a fixed amount of currency at risk (the Lab's NT$500), or a percent of the account at risk. Taiwan orders are whole shares. US orders can be fractional, to four decimal places, rounded down.

## Early warning

For the mean-reversion rules, after every closed trade, once 25 exist:

| Flag | Fires when |
| --- | --- |
| Profit factor | The last 25 trades have a profit factor below 1.15 |
| Win rate | That window's win rate is more than 10 percentage points below this run's full-period win rate |
| Hold time | That window's average hold is more than 50% longer than this run's average hold |

The Lab compares live trades with an earlier backtest. This screen only has the one run, so "the backtest" here is the full sample of this run. Exactly 10 points below does not fire. More than 10 does.

## Built with Grok

Grok is used for two jobs, and only these two.

1. **Translate.** A sentence goes to the xAI Responses API with a JSON schema. The reply is checked by `rules_dsl.py` before it can run. The checker allows a short list of indicators, comparisons, a stop, a take-profit, and a time stop. It also accepts an event rule: buy the dates you supply, with a percent stop, a percent take-profit, and a maximum hold. It rejects anything else. The page shows the checked rule in words and runs it. The default model is `grok-4.7`, which is the model xAI's text docs were recommending when this was written (docs checked December 2026). The model box in Advanced settings, the `XAI_MODEL` secret, or the environment variable of the same name can change it.
2. **Explain.** After a plain-English rule has run, a second call describes the numbers in ordinary language. The prompt tells it to use only the numbers it was given, and to open with "This is a historical backtest, not financial advice." The page prints that sentence itself as well.

The model never chooses the ticker that gets downloaded, and the app never calls `eval` or `exec` on anything it returns. The tests include a fake xAI client, so they do not need a key, and they include a scan that fails if any module in `backtester/` starts calling `eval` or `exec`.

## Tests

```bash
pytest
```

The tests cover Wilder RSI, Wilder ATR, SMA, and IBS against hand-computed values; the Taiwan minimum commission, half-up rounding, the ETF tax, and the US 0.08% with no minimum; ticker cleanup; the engine's fills, the Taiwan close-stop, the US gap-stop, a round trip that loses only the fees, and a check that editing future bars does not change a finished trade; the four rules on small made-up series; the JSON checker; the translate-then-backtest path with a mocked Grok response; the batch runner (a bad name does not stop the next name, the 50-name cap, and a pool that counts trades rather than tickers); and event dates (a timestamp after the close, on a weekend, and on a holiday, the stop, the take-profit, the maximum hold, and the same fees). The X script is tested with synthetic posts. The tests do not call X.

## Limitations

- **Daily bars only.** There is no intraday path. Taiwan's 1:10 PM check is the daily close. A US stop uses the day's low and open, which is as close as a daily bar can get to a resting stop.
- **Survivorship.** You type a ticker that exists today. A stock that was delisted is not in the test unless you still have its history. A single-name test is not the Lab's 50-stock study.
- **Yahoo's adjustments.** Prices are split-adjusted and dividend-adjusted (`auto_adjust=True`). A split does not look like a crash. Cash dividends are not added as cash. They are baked into the price, which matters for a high-dividend ETF such as 0050. Yahoo sometimes revises those adjusted prices by a tiny amount.
- **One position, long only, no partial fills beyond the limit rule above.** No shorting, no overlapping trades, no market-impact model. An event that arrives while a trade is open is ignored, not queued.
- **Event studies are often short.** Fewer than 10 closed trades is not a statistically meaningful sample. The page says so.
- **The calendar is the bars you have.** A holiday missing from the download shifts turn-of-the-month by a day.
- **Not financial advice.** A backtest is a story about the past. Thirty trades is a small sample. The Lab's own note says an edge much under about 0.4 R per trade will not look real at 30 trades.

## Deploy on Streamlit Community Cloud

1. Merge this project to `main` on GitHub. The repo should be public if you are on the free Community Cloud tier.
2. Sign in at [share.streamlit.io](https://share.streamlit.io) and choose **New app**.
3. Point it at the repo, branch `main`, and main file `app.py`. Under advanced settings, choose **Python 3.11**.
4. In the app's **Settings → Secrets**, paste:

```toml
XAI_API_KEY = "xai-your-key-here"
# optional; the app defaults to grok-4.7
XAI_MODEL = "grok-4.7"
```

5. Deploy. The live demo at [grok-backtester.streamlit.app](https://grok-backtester.streamlit.app/) was set up this way, with the key saved in the app's secrets. The built-in rules work before the secret is saved. The rule box explains where to put the key when a new sentence needs one. Do not put the key in the repo. `.streamlit/secrets.toml` is gitignored. Only `.streamlit/secrets.toml.example` is committed, and its value is the placeholder `xai-REPLACE_ME`.

## License

MIT. Copyright (c) 2026 Ashen2330. See [LICENSE](LICENSE).
