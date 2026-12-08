# Built-in strategy

A built-in strategy runs one of the four Lab rules on the ticker in the box and shows the beginner result under the question. The default ticker is `0050.TW`. No API key is used.

## Sub-features

- `builtin-rsi2b` runs T-RSI2b (close above the 200-day average, RSI(2) below 5) and lists the trades.
- `builtin-d7` runs T-D7, Double Seven.
- `builtin-ibs` runs T-IBS, filtered IBS.
- `builtin-tom` runs T-TOM, turn of the month.
- `builtin-ticker` keeps whatever symbol is in the Ticker box. A bare `2330` is shown back as `2330.TW`.

## How to get to it (user POV)

- Open the page. The heading is `What do you want to test?`.
- Leave the ticker, or replace the text in `Ticker`.
- Tap `T-RSI2b`, `T-D7`, `T-IBS`, or `T-TOM` under `Built-in strategies`.
- The result renders below. Open `Every trade` and tap `Download trades (CSV)` for the table.

## Driving it with Playwright

Preconditions:

- `verify.py doctor` prints `doctor ok` for the port you are about to open.
- The browser context is new, so the idle line `Nothing running yet. Type a rule or tap one of the choices above.` is visible.
- The Ticker textbox reads `0050.TW` and the caption reads `Using 0050.TW · Taiwan`.

- **Scripted path.** Run `python .cursor/skills/verify-grok-backtester/scripts/verify.py drive builtin-rsi2b`. Exit code 0, and stdout names a verdict and a trade count. This is the proved journey.
- **Fresh page.** Read the textbox `Ticker` and the body text. The value is `0050.TW`, the idle line is present, and `Using 0050.TW · Taiwan` is present. Save this as the before snapshot.
- **Run T-RSI2b.** Click button `T-RSI2b`. Wait until the text `Total return` is visible. The idle line is gone. The body contains `Test window`, `daily bars loaded`, `Historical backtest, not financial advice.`, `Trades that made money`, and one of `Beat buy-and-hold`, `Lost to buy-and-hold`, or `Same as buy-and-hold`.
- **Trade file.** Click the summary `Every trade` (an expander, not a button), then button `Download trades (CSV)`. The file's header contains `signal_date` and `net_r`, and there is at least one data row. That row is a trade the result panel is already showing.
- **Other three rules.** In a new context, click `T-D7`, `T-IBS`, or `T-TOM` the same way. Each one replaces the result. Do not treat a T-RSI2b pass as a pass for the other three.
- **Other ticker.** Fill textbox `Ticker` with `SPY`, then click `T-RSI2b`. The caption reads `Using SPY · United States` before the result, and the result heading is SPY. This hits Yahoo a second time.

## Gotchas

- Yahoo revises adjusted prices. Assert the verdict and that trades exist. Do not assert the trade count or the return printed in the README.
- The first paint can take a while because the app imports Streamlit and then downloads ten years of bars. Wait for `Total return`, not for a fixed sleep. A data error on the page is a failed drive.
- `T-RSI2b` is also a choice inside the batch `Rules` multiselect. Click the button named `T-RSI2b` on the fresh page, not a multiselect option inside `Batch: test many tickers`.
- Beginner mode is the default. `Total return` is the beginner proof. Expert mode shows `EV / trade` instead and is a different feature.
- `Every trade` is a `<summary>` disclosure. A button role lookup will time out even when the label is on the page. The same is true of `Advanced settings` and `Batch: test many tickers`.
- The script writes `.verify-evidence/builtin-rsi2b/`. Cleanup must leave that directory in place.
