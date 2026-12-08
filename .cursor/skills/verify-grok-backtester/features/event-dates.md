# Event dates

Event dates buy the ticker on sessions that follow a list of timestamps. The list is a pasted text, an uploaded CSV, or one of the two bundled Elon files. The page never calls X. `X_BEARER_TOKEN` is only for `scripts/fetch_x_events.py`, which this map does not run.

## Sub-features

- `events-custom` opens an empty upload and paste box.
- `events-elon-100` loads `elon_musk_100m_views.csv` and, when the ticker is still the default, switches it to `TSLA`.
- `events-elon-50` does the same with the 50 million view file.
- `events-run` shows the event table, then the beginner result, and offers `Download trades (CSV)`.

## How to get to it (user POV)

- Tap `Event dates`, `Elon 100M`, or `Elon 50M`.
- For your own dates, upload a CSV or paste dates into the event box.
- Read the result below. A sample under 10 closed trades shows a warning that it is not statistically meaningful.

## Driving it with Playwright

Preconditions:

- Doctor is ok.
- Fresh context, ticker still `0050.TW`.
- The files `data/events/elon_musk_100m_views.csv` and `data/events/elon_musk_50m_views.csv` are in the checkout.

- **Elon 100M.** Click button `Elon 100M`. The Ticker textbox becomes `TSLA`. The caption `Ticker set to TSLA, the usual name for these posts.` is visible, and so is `Using elon_musk_100m_views.csv`. Wait for `Total return`. The body contains `Historical backtest, not financial advice.`
- **Trade file.** Click the summary `Every trade`, then button `Download trades (CSV)`. The header contains `signal_date` and `net_r`.
- **Keep a different ticker.** In a new context, fill `Ticker` with `SPY`, then click `Elon 100M`. The ticker stays `SPY` and the TSLA caption is absent. The events still load.
- **Custom.** In a new context, click `Event dates`. The page asks for a CSV or pasted dates and does not download prices until some dates are present.
- **Proof.** Screenshot the TSLA result after Elon 100M, with the ticker caption and the verdict visible.

## Gotchas

- Elon 100M rewrites the ticker only when it is empty, `0050`, or `0050.TW`. A context that already changed the ticker will not switch to TSLA. Start from a fresh context for that assertion.
- The bundled CSVs are the dates. Do not run `scripts/fetch_x_events.py` as part of this proof, and do not set `X_BEARER_TOKEN` for it.
- A short list can finish with fewer than 10 trades. The warning is an honest result. Do not add dates to hide it.
- `Elon 50M` is a much larger download and a longer run than `Elon 100M`. Prove 100M before using 50M as a second sample.
