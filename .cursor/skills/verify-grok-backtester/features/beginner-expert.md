# Beginner and Expert

The view switch changes how a finished run is explained. Beginner is the default and leads with simulated money. Expert leads with R multiples, profit factor, and the early-warning panel.

## Sub-features

- `view-beginner` shows the verdict badge, `Total return`, and `Trades that made money`.
- `view-expert` shows `Closed trades`, `EV / trade`, `Profit factor`, and the heading `Early warning`.
- `view-persist` keeps the same rule on screen when the radio changes. It does not clear the run.

## How to get to it (user POV)

- Run a built-in rule first, so a result is on the page. T-RSI2b is enough.
- Open `Advanced settings`.
- Choose `Expert` or `Beginner` under `View`.

## Driving it with Playwright

Preconditions:

- Doctor is ok.
- A fresh context has already completed the T-RSI2b journey, so `Total return` is visible and the verdict badge is one of the three money verdicts.

- **Open settings.** Click the summary `Advanced settings`. The radio group `View` is visible with `Beginner` selected.
- **Expert.** Click radio `Expert`. Wait until `EV / trade` and `Early warning` are visible. `Total return` and the verdict badge are no longer on the page. The ticker heading is still `0050.TW`.
- **Back to Beginner.** Click radio `Beginner`. `Total return` and the same verdict return. `Early warning` is not a visible heading. It sits inside the collapsed expander `Advanced numbers (R, profit factor, early warning, price chart)`.
- **Proof.** Save a screenshot of the Expert page and one of the restored Beginner page. Both still show the footer `grok-backtester`.

## Gotchas

- `Advanced settings` is a `<summary>`, not a button. The radio exists in the DOM while that expander is closed, but the user path opens it first. Do not click a hidden radio and call that the journey.
- Switching the view reruns the page. Wait for `EV / trade` or `Total return`. Do not click the strategy button again unless the result disappeared.
- The early-warning flag can be on or off depending on the last 25 trades. Either the red review text or the green "No flag" text proves the panel rendered. Do not require a specific flag.
