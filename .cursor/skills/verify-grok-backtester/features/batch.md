# Batch

Batch runs one or more rules on each ticker in a list. Each name is its own account. The pooled line says how many names beat buy-and-hold. It is not one combined portfolio.

## Sub-features

- `batch-paste` uses the names typed in `Tickers`.
- `batch-tw` fills the TW large-cap preset.
- `batch-us` fills the US large-cap preset.
- `batch-result` shows one row per name and rule, a pooled beat line, and a CSV download.

## How to get to it (user POV)

- Open `Batch: test many tickers`.
- Tap `TW large caps` or `US large caps`, or type names into `Tickers`.
- Leave the `Rules` selection or change it, then tap `Run batch`.
- Read the beat line and the table. Download `Download this table (CSV)` in Beginner mode.

## Driving it with Playwright

Preconditions:

- Doctor is ok.
- Fresh context. Dates and account size stay on the Advanced settings defaults.
- Expect many Yahoo downloads. A preset is a long run. A two-name paste is the smaller proof.

- **Open.** Click the summary `Batch: test many tickers`. The heading `Batch` is visible, along with the survivorship sentence that starts `These presets are today's large caps`.
- **Small list.** Fill the textbox `Tickers` with `0050 SPY`. Click button `Run batch`. Wait until a line containing `beat buy-and-hold on` is visible. Beginner mode also shows `Result` in the table and the button `Download this table (CSV)`.
- **Empty.** Clear `Tickers` and click `Run batch`. The page says `Paste at least one ticker, or use a preset.` and does not show a beat line.
- **Preset fill.** Click `TW large caps`. The `Tickers` box fills with the preset names, including `2330` and `0050`. Do not click `Run batch` unless you intend to download every name.
- **Proof.** For the two-name run, save the beat line text and the summary CSV. The CSV is the table on the page. A bad symbol, if you add one such as `NOTREAL123`, is a row with an error and does not remove the other names.

## Gotchas

- `Batch: test many tickers` is a `<summary>`, not a button. The preset note is the survivorship warning. A run that hides that sentence is not this panel.
- `0050` in the text area is normalized to `0050.TW` when the batch runs. The text area itself can still show `0050` before the run.
- The default rule selection includes T-RSI2b, T-D7, and T-IBS. A two-name run still executes three rules. That is several Yahoo requests. Wait for the beat line.
- The one-ticker tax checkbox does not apply inside batch. Do not assert the ETF-tax override here.
- Do not use a batch pass as proof that the single-ticker T-RSI2b button works. That button is a different feature.
