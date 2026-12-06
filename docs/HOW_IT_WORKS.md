# How grok-backtester works

This is a walkthrough of the project for someone who does not write code, so you can explain it out loud. Each section is one file. The file names are the ones in the repository.

The one-sentence version: the page downloads daily prices, a rule says "buy" or "sell" using only the days that have already happened, the engine pretends to place the order the Lab could actually place, fees come off, and the page reports the result in R.

## The page you see

`app.py` is the Streamlit page. Streamlit is a library that turns a Python script into a website. `streamlit run app.py` is the whole start command, and it is also what Streamlit Community Cloud runs.

The page opens on **What do you want to test?** That block is the first thing on the screen, above the result. It has a box for a rule in ordinary words, a ticker, and buttons for the four built-in rules, for event dates you upload or paste, and for the two Elon post lists (100 million and 50 million views). Typing a sentence and pressing Test this rule, or tapping one of those buttons, runs the test. The result is drawn underneath.

Dates, fees, the stop or take-profit, starting capital, and the Beginner / Expert switch sit in a collapsed **Advanced settings** section. The defaults are already filled in. Changing one of them runs the same test again. On a phone the choice buttons stack into a list you can tap.

**Beginner and Expert.** Beginner is the default. Beginner leads with simulated money: "if you had put NT$100,000 (US$10,000 for US names) into this rule on the first day, you'd have about X by the last day, and buy-and-hold would have given Y", a Beat / Lost badge, a two-line account-value chart in currency, and plain metrics (total return, yearly growth, worst drop from a peak, trades that made money, average per trade, time invested). R, profit factor and the early-warning panel move into a collapsed "Advanced numbers" box. Expert is the original view, unchanged. Both views read the same equity curve and buy-and-hold line from the one engine, so there is no second backtester. In Batch, Beginner shows each name's final money against buy-and-hold and the "beat buy-and-hold on N of M" line.

**A typed rule.** If there is no key, Test this rule on a new sentence tells you where to put one, and the example buttons still load a sentence that never calls Grok. If there is a key, Test this rule asks Grok for a checklist, shows that checklist in words, and runs it. After that run, Grok writes a short explanation. The page also says, in its own words, that the result is a historical backtest and not advice. Nothing Grok returns is executed as code.

The key is read from the environment variable `XAI_API_KEY` or from Streamlit's secrets under the same name. The code never writes the key into a file, and the error text shown on the page has any `xai-...` token scrubbed out.

**Built-in rules and event dates.** T-RSI2b, T-D7, T-IBS, and T-TOM run at the Lab defaults and do not need a key. Event dates buys on a CSV or a paste. The Elon buttons load the post lists in this repo. If the ticker is still `0050.TW`, those buttons switch it to `TSLA`. This page does not call X.

**Batch** is the expander under the result. You paste names, or you press "TW large caps" or "US large caps". Those lists are the large caps of December 2026. A company that used to be large and no longer is does not appear, so the study is kinder than the past really was. The caption there says that. It is called survivorship bias.

You tick one or more of the four Lab rules. If you have already checked a plain-English rule in the box above, you can tick that too. The dates and the account size are the ones in Advanced settings. Each name is simulated as its own account, with the same engine the one-ticker test uses. There is no second copy of the backtest. A name Yahoo does not know becomes a row that says why, and the run continues. More than 50 names is cut off, so one click cannot ask the free host to download the whole market.

When it finishes you get a table you can sort, a line that says the rule beat buy-and-hold on N of M names, and a pooled row per rule. The pooled row puts every closed trade in one pile and recomputes the win rate, the average R, and the profit factor. A name with three losses counts three times, not once. It is not the growth rate of a single account that held all of them at once, so the pooled row has no CAGR. Two CSV buttons download the table and every trade.

## A trade, from signal to result

Walk this once with T-RSI2b. The same steps apply to the other rules. Only the "is today a buy" test changes.

1. **Warm-up.** A 200-day average does not exist on day one. The download starts about a year and a half before the date you picked, so the average is ready on the first day of the test. Those earlier days are not scored.
2. **Signal, at the close.** The rule looks at today's close, today's RSI, and today's average. It is not allowed to look at tomorrow. If the close is above the 200-day average and RSI(2) is below 5, today is a signal.
3. **Order, for the next session.** Taiwan: a limit buy at today's close. US: a limit buy 0.5% under today's close. If tomorrow never trades at that price, the order is cancelled. The app does not raise the limit to chase the price. That is the Lab's "no chasing" rule.
4. **Stop distance, known before the fill.** The stop sits 2 times ATR(14) under the fill, and it is not allowed to be tighter than 1 times ATR or 4% of the price in Taiwan (2.5% in the US). "Not tighter" means the distance is the largest of those numbers. The ATR used is the signal day's ATR, which was already known when the order was placed.
5. **Size.** By default the whole account is invested. You can instead risk a fixed amount (the Lab uses NT$500, with the position capped at NT$12,500) or a percent of the account. Taiwan shares are whole shares. If one share does not fit, the signal is skipped and the page says so.
6. **No same-day sale.** The earliest exit is the next session. This matches the Lab's Taiwan rule that the entry day is day 0.
7. **Each later day, in this order.** First the stop. In Taiwan that is the close, standing in for the 1:10 PM check. A wick through the stop does not count, because selling the low of a panic day was the lesson the Lab wrote down. In the US a resting stop can fill during the day: at the stop, or at the open if the market gapped through the stop. Then the rule's own exit (for RSI, the close back above the 5-day average). Then the time stop, which for this rule is 5 sessions after the entry day, sold at that close.
8. **Fees.** Taiwan: 0.1425% commission each side, at least NT$20, plus 0.3% sell tax on a stock or 0.1% on an ETF. US: 0.08% each side, no minimum. The profit after those fees is what gets scored.
9. **R.** R is the money you planned to lose if the stop was hit: shares times the stop distance. The result of the trade divided by that number is the trade's R. A stop that is hit cleanly is about −1 R, a bit worse after fees. A gap through the stop can be worse than −1 R. That is reported, not hidden.
10. **The end of the file.** A trade still open on the last day is marked to that close, after the sell fee, so the equity curve ends at a number you could actually receive. It is listed in the trade table and it is not counted in the win rate or the average R.

One position at a time. The day you exit is not also a new entry day.

## What each file does

### `app.py`

The website. It does not contain the trading rules. It collects the inputs, calls the other files, and draws the tables and charts. If a ticker is bad, it shows the message and stops. It does not try to be clever about it.

### `backtester/data.py`

Talks to Yahoo Finance, through the `yfinance` library.

- `2330` and `2330.tw` both become `2330.TW`. `SPY` stays `SPY`. A symbol with a space or a semicolon is rejected before anything is downloaded.
- Anything ending in `.TW` or `.TWO` is Taiwan. Everything else is treated as US, which is how Yahoo writes US symbols.
- A Taiwan code that starts with `00` is treated as an ETF, because that is how the TWSE numbers ETFs (0050, 00878). Advanced settings can override this. It is a naming convention, not a lookup of the exchange's list, and it can be wrong for an unusual code.
- Prices come back split-adjusted and dividend-adjusted. A stock split does not look like a crash. Dividends are not paid to you as cash inside the test. They are folded into the price. Say that out loud if someone asks about 0050, which pays a large dividend.
- Empty downloads and unusable rows become a clear error. Rows with a high below the low, or a zero price, are dropped.

`app.py` wraps the download in Streamlit's cache for twelve hours, so clicking around does not hammer Yahoo. The tests call the download function's pure pieces (the ticker cleanup, the table cleanup) and never hit the network.

### `backtester/indicators.py`

The math the rules share. Four of them are the ones the tests check by hand.

- **SMA.** The simple average of the last N closes. The 200-day average is this with N = 200.
- **RSI, Wilder.** The Lab asked for Wilder's RSI, not the other common version. The first value is an ordinary average of the first N up-moves and down-moves. After that, each day updates the average as `(previous × (N − 1) + today) / N`. RSI near 100 means recent days were up. RSI near 0 means recent days were down. RSI(2) below 5 means the last couple of days were sharply down.
- **ATR, Wilder.** Average true range, same smoothing. True range is the widest of today's high-low and the two gaps from yesterday's close. It is the rule's measure of "how much this thing usually moves."
- **IBS.** Where the close sits in the day's range. 0 means it closed at the low, 1 means it closed at the high. A bar with no range is left blank, so the IBS rule does not fire on a day that did not move.
- **Bollinger bands.** A simple average, plus and minus two population standard deviations. "Population" means divide by N, which is what most chart screens do.

The older Double Seven script used a pandas shortcut (`ewm`) for the Wilder average. After a year of warm-up the two are very close. This app uses the textbook version because you can recompute it on a napkin: first a simple average, then the update formula above.

Nothing here reads a future row. A test edits the end of a series and checks that the RSI at earlier dates does not change.

### `backtester/costs.py`

One round trip.

Taiwan, from section 0 of the theory list. Commission is 0.1425% of the trade value, charged on the buy and again on the sell, with a minimum of NT$20 per order. 5,000 times 0.1425% is about NT$7, so the minimum binds and the fee is NT$20. On a NT$100,000 trade the percentage is larger than NT$20, so you pay the percentage. Halves round away from zero (28.5 becomes 29). The older script used Python's default rounding, which would have made 28.5 into 28. The difference is at most one dollar. This app uses the broker-style rounding and says so.

Sell tax is 0.3% of the sale for a stock and 0.1% for an ETF. Nothing is taxed on the buy.

US, from the v1 brief: Ku's broker, 0.08% of the trade per online order, no minimum, no FX add-on. The December 2025 script also added 0.05% for FX. v1 does not, because the brief does not.

### `backtester/strategies.py`

Each built-in rule is a small class with the numbers as defaults and three methods: prepare the columns, is this bar an entry, is this bar an exit. The stop distance is a shared function, `lab_stop_distance`, so the four rules cannot drift apart on what "the Lab stop" means.

Read the docstring at the top of each class. It is the rule in sentences, with the date the Lab tightened RSI from 10 to 5, and with the note that Double Seven and IBS were a backtest and not yet an adopted theory.

`RuleStrategy` is the same shape of object, built from a JSON checklist that has already passed the checker. It adds the columns the checklist names and compares them. There is no expression interpreter and no `eval`.

### `backtester/rules_dsl.py`

The allowed checklist. A rule has:

- a name and a one-paragraph restatement (for you to read, not for the engine)
- `mentioned_ticker`, which is displayed and never downloaded
- `entry_all`: comparisons that must all be true at the close
- `exit_any`: comparisons where any one of them sells at that close
- a stop, either a percent or an ATR stop
- a time stop in sessions

An indicator is one of: close, open, high, low, sma, rsi, atr, ibs, the three Bollinger bands, highest high, lowest low, highest close, lowest close, average range, the previous day's high or low or close, or a plain number.

`validate_rule_spec` either returns a cleaned-up checklist or raises an error you can show to a person. Extra fields are rejected, which is how a reply that contains a chunk of code is refused. Calling the checker twice gives the same checklist.

`explain_rule` writes the bullets on the page from that checklist, using the program's own phrases. It does not trust the model's paragraph. Both are shown. If they disagree, the bullets are what will run.

### `backtester/ai.py`

Two functions.

`translate_rule` sends the sentence to `https://api.x.ai/v1` using the Responses API, with a JSON schema so the model is asked to fill the checklist rather than chat. The text that comes back is parsed as JSON and then run through the checker. If the checker says no, the engine never sees it. Tests pass a fake client, so this path is tested with no key and no network.

`explain_results` sends the summary numbers and asks for plain language. The instructions tell the model to start with "This is a historical backtest, not financial advice." If the reply does not contain that, the function adds it.

The default model id is `grok-4.7`. That was the id in xAI's own text-generation docs when this file was written, checked in December 2026. It is not hard-coded as the only choice.

`store=False` is sent so the request is not kept on xAI's servers for the default 30 days. The key still has to be valid for the call to succeed. That part is xAI's service, not something this app can promise beyond sending the flag.

### `backtester/engine.py`

The loop. Read the comment at the top of the file if you want the fill rules in one place. They are the ones in the "A trade, from signal to result" section above.

The engine does not know about RSI or Bollinger bands. It asks the strategy. That split is what keeps a new rule from reinventing fees, stops, and the no-same-day rule.

It also builds the buy-and-hold line: same starting cash, buy on the first day of the window, hold to the last day, same fee schedule once in and once out.

### `backtester/metrics.py`

The definitions, so the number on the page and the number in a test are the same number.

- **Win.** A closed trade with net R above zero, after costs. A scratch trade is not a win.
- **EV per trade.** The average net R of the closed trades.
- **Profit factor.** The sum of the winning trades' net R, divided by the absolute sum of the other trades' net R. Each trade counts once. A run with no losses is reported as infinite.
- **Max drawdown in R.** Line the closed trades up in the order they were closed, keep a running sum of R, and find the deepest drop from a peak. With one position at a time, that order is just the order they happened.
- **Max drawdown in percent.** The same idea on the daily account value.
- **CAGR.** The compound growth from the starting cash to the last point on the curve. The last point is what you would receive if you sold.
- **Exposure.** The fraction of days the account was in a trade. This is the sentence that explains a tiny CAGR next to a non-terrible average R: the rule was in cash most of the time.

Open trades are left out of the win rate, the average R, and the profit factor.

### `backtester/money.py`

The Beginner-mode numbers, as pure functions of the engine's equity curve and closed trades: final value, total return, CAGR, max drawdown percent, win count, average trade in currency and percent (profit over entry price times shares), time invested, and the Beat / Lost verdict. It also builds the money-only payload for Grok's Beginner explanation, whose prompt in `ai.py` asks for plain money language and bans R jargon. `tests/test_money.py` covers all of it with made-up prices.

### `backtester/charts.py`

Plotly figures. Equity against buy-and-hold. The close, with the averages the rule used, and a marker at each fill (buy, and then signal, stop, time, or calendar). The rolling profit factor with a horizontal line at 1.15. The rolling win rate with the full-period win rate and a line 10 points below it.

### `backtester/batch.py`

The list runner. It splits the paste, turns `2330` into `2330.TW`, drops duplicates, and keeps the first 50. Then, for each name, it asks for the prices (the page passes the cached download) and calls `run_backtest` once per selected rule. The presets live here, with the date they were copied, so you can say where the list came from.

`pooled_from_trades` is the stacked-trade math. The tests check that one win plus three losses is a 25% win rate, not 50%, and that a made-up missing ticker does not stop the next name.

### `tests/`

`pytest` runs these. They do not download prices and they do not call xAI.

Worth knowing about three of them if someone asks "how do you know it does not cheat":

- A finished trade is unchanged when the bars after it are rewritten to a crash.
- A signal before the test window is ignored.
- A scan of `backtester/` fails the build if any file calls `eval` or `exec`.

## The early-warning lights

Added by the Lab on 5 December 2026 for mean-reversion rules, because those rules win often and lose big, so they can look fine and then give it back.

The page copies the rule as closely as a single backtest can.

- The profit-factor light uses the last 25 closed trades, and only turns on once 25 exist. Below 1.15, it lights.
- The win-rate light compares that same 25-trade window with the win rate of the whole run. The Lab compares live trades with a previous backtest. This page has only one run, so the "previous backtest" is the full sample. It lights when the recent window is more than 10 percentage points worse. Exactly 10 does not light. The example in the Lab note is a 70% backtest lighting below 60%, which is the same line.
- The hold-time light is the Lab's extra flag: the recent average hold is more than 50% longer than the full-run average.

A light is a review, not an automatic retirement. The page says that in the panel.

## What you should not claim

- Do not say the rule has an edge because the win rate is above 50%. On the 0050 run the win rate is 56.7% and the average trade still loses 0.05 R after costs. Win rate without the size of the wins and losses is the wrong summary. The Lab asked for both.
- Do not compare the win rate with a blog's 73%. Those tests had no stop and a longer time limit, and they were on indexes. The theory note says to judge this rule against our own numbers.
- Do not say buy-and-hold "lost" to the rule, or the reverse, without saying how often the rule was in the market. A rule that sits in cash cannot match a market that compounded for ten years, even if each trade it did take was fine.
- Do not say Grok picked the trades. Grok either is not called (built-in rules) or it fills in a checklist that a checker accepts. The engine is the thing that simulates the orders.
- Do not say this is advice, a forecast, or a reason to place an order.

## How to run the tests and the page

From the project folder, with the dependencies installed:

```bash
pytest
streamlit run app.py
```

`pytest` should finish with every test passing. Open the page and the first thing is "What do you want to test?". Tap T-RSI2b and the page should show a result for `0050.TW` without any key set. Example rule should show the bullets without contacting xAI. A new sentence, with no key, shows where to add one.
