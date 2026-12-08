# Plain-English rule

The rule box takes a sentence. `Example rule` fills the sentence from the brief and runs the checker's stored spec. That path does not call xAI. A different sentence is sent to Grok only when `XAI_API_KEY` is set, and the checker still has to accept the reply before anything runs.

## Sub-features

- `example-rule` loads the Bollinger sentence and runs it on the ticker in the box.
- `example-event-rule` loads `Buy TSLA the day after each event, sell at -8% or +15%.` and shows the checked exits. Dates still have to come from an event list.
- `no-key` tells the reader how to set `XAI_API_KEY` when `Test this rule` is pressed on a sentence that is not already checked.
- `ticker-stays` warns when the sentence names `2330.TW` but the ticker box is still `0050.TW`.

## How to get to it (user POV)

- Type in the `Rule` box, or tap `Example rule` or `Example event rule`.
- Tap `Test this rule` to run a sentence that is not already the checked example.
- Read `What will actually run` under the question.

## Driving it with Playwright

Preconditions:

- Doctor is ok.
- Fresh context, ticker `0050.TW`, `XAI_API_KEY` unset, no `.streamlit/secrets.toml`.

- **Example rule.** Click button `Example rule`. The `Rule` textbox becomes `Buy 2330 when it closes below the lower Bollinger band while above its 200-day average, sell after 3 days or a 5% stop.` Wait until `What will actually run` is visible. The body also contains `The checker accepted this as data. Nothing in it is executed as code.` and a warning that the sentence mentions `2330.TW` while the run uses `0050.TW`.
- **Result.** Wait until `Total return` is visible. The verdict and `Historical backtest, not financial advice.` are present. This download is Yahoo, same as a built-in rule.
- **No key.** In a new context, fill `Rule` with `Buy when RSI(2) is below 10 and sell above the 5-day average.` and click `Test this rule`. The page shows `Add an xAI key to turn a new sentence into a rule.` and does not show `What will actually run`. No request to `api.x.ai` is required for this result.
- **Proof.** Screenshot the example result, including the ticker warning and the verdict.

## Gotchas

- Do not put a real key in the repo, in `.verify-evidence/`, or in a fixture. The operator may export `XAI_API_KEY` in their own shell to try a live sentence. That journey is outside this map until the example path and the no-key path both pass.
- `Example rule` already stores the checked spec, so the button both fills the box and starts the run. You do not also press `Test this rule` for the example.
- The model is not allowed to change the ticker. The warning is the proof. Do not "fix" the journey by typing `2330` unless you are testing the ticker box itself.
- `Example event rule` checks the exits. Without an event list the run has no dates to buy. That is the event-dates feature, not a failed example.
