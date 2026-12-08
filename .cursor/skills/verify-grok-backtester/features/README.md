# grok-backtester verification map

This directory is the maintained source for verifying the user-facing behavior of grok-backtester. Read this index, then use the matching feature file.

## Baseline preconditions

- Launch with `python .cursor/skills/verify-grok-backtester/scripts/verify.py launch` so the app is at `http://127.0.0.1:8765`.
- Run `python .cursor/skills/verify-grok-backtester/scripts/verify.py doctor` and require `doctor ok` for that port and pid.
- Use a new browser context. Streamlit session state (the selected test, the ticker, a checked sentence) lives in that context. A new context starts at ticker `0050.TW` with nothing running.
- Leave `XAI_API_KEY` unset. Do not create `.streamlit/secrets.toml` for these journeys.
- Yahoo Finance must be reachable. The page loads daily bars from there. There is no offline price fixture on the page.
- Never drive an instance that was not started by this verification run.

## Driving conventions

- Start every recipe from a fresh browser context unless its preconditions say otherwise.
- Prefer ARIA roles and accessible names from the skill's Drive table.
- The one scripted journey is `verify.py drive builtin-rsi2b`. The other recipes use those same roles in Playwright against the launched URL.
- A passing `pytest` run is not a substitute for a recipe. The tests do not open the page.
- Do not remove `.verify-evidence/` during cleanup.

## Proof and skip reporting

- Capture the page before the action and after the result.
- UI proof is the visible text plus a screenshot that still shows `grok-backtester`.
- Where the page offers a CSV download, save that file and check its header. That file is the side effect.
- Record the feature id with the artifact.
- If a path cannot be reached, write the command that failed and the missing precondition in that feature's Gotchas. Do not swap in a different button and call the original path verified.

## Features

- [Built-in strategy](./builtin-strategy.md) runs T-RSI2b, T-D7, T-IBS, or T-TOM on the ticker in the box. No API key.
- [Beginner and Expert](./beginner-expert.md) switches the result between simulated money and R multiples.
- [Plain-English rule](./plain-english.md) runs the checked example sentence with no API call, and says how a new sentence needs a key.
- [Event dates](./event-dates.md) buys a pasted list or an Elon preset. The page does not call X.
- [Batch](./batch.md) runs the selected rules across a pasted ticker list or a large-cap preset.
