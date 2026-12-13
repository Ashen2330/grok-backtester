---
name: verify-grok-backtester
description: "Drive the grok-backtester Streamlit page in a headless browser and prove a user-facing backtest. Use when changing the page, a built-in rule, beginner or expert results, event dates, the plain-English example, or the batch panel, and before calling that behavior done."
---

# Verify grok-backtester

grok-backtester is a one-page Streamlit app (`app.py`). A person opens it in a browser, leaves the ticker at `0050.TW` or types another, and taps a built-in rule, an example sentence, an event list, or the batch panel. The built-in rules, the example sentence, the bundled event lists, and batch do not need `XAI_API_KEY`. A new sentence that is not the example calls xAI and does need that variable. Prices come from Yahoo Finance. Do not mock Yahoo. Do not commit a key, a secrets file, or the proof files.

The helper is `.cursor/skills/verify-grok-backtester/scripts/verify.py`. Run it with the project virtualenv so Streamlit and Playwright share one interpreter. Playwright drives system Chrome at `/usr/local/bin/google-chrome`. Do not download a Playwright browser build.

Two servers can run at once on different `--port` values. Each port has its own pid file under `.verify-evidence/runs/`. The evidence directory for a feature is shared, so drive one feature at a time. Never drive a port this run did not launch.

## Launch

From a clean checkout:

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
pip install playwright
python .cursor/skills/verify-grok-backtester/scripts/verify.py launch
```

That starts `streamlit run app.py` on `127.0.0.1:8765` with headless mode, usage stats off, and file watching off. Pass `--port` to use another port. The command waits until `/_stcore/health` returns `ok`, the log contains `You can now view your Streamlit app`, and a browser can see the heading `What do you want to test?` plus the `T-RSI2b` button. It then prints `ready http://127.0.0.1:8765 pid=<pid>` and leaves the server up. The run file records that process's start time from `/proc/<pid>/stat`. If the page never becomes usable, or launch is interrupted, launch kills the process it started, deletes the run file, and exits non-zero.

No seed data and no migration. The default ticker `0050.TW` is set by the app. A `.streamlit/secrets.toml` is not required and must not be created for this path.

## Doctor

```bash
python .cursor/skills/verify-grok-backtester/scripts/verify.py doctor
```

Doctor is read-only. It passes only when the pid in `.verify-evidence/runs/8765.json` is alive and is still the process launch started (its start time matches the run file and its command line contains `streamlit`, when both are available), `/proc/net/tcp` shows that same pid listening on `127.0.0.1` and the port, `/_stcore/health` is exactly `ok`, and the log contains the Streamlit ready line. It prints `doctor ok http://127.0.0.1:8765 pid=<pid>`. If the port belongs to any other pid, doctor refuses. A corrupt run file exits with `verify:` on stderr instead of a traceback. Run doctor again after a failed drive before the next attempt. A wedged page on a healthy process is fixed by cleanup and a new launch, not by clicking further.

## Drive

Open `http://127.0.0.1:<port>/` with headless Chrome. Prefer these roles. The widget keys in `app.py` are not DOM ids.

| Handle | Role and name |
| --- | --- |
| Page title | heading `What do you want to test?` |
| Rule box | textbox `Rule` |
| Ticker | textbox `Ticker` (fresh value `0050.TW`) |
| Run a sentence | button `Test this rule` |
| Built-ins | button `T-RSI2b`, `T-D7`, `T-IBS`, `T-TOM` |
| Events | button `Event dates`, `Elon 100M`, `Elon 50M` |
| Offline examples | button `Example rule`, `Example event rule` |
| Fees and view | summary `Advanced settings`, then radio `Beginner` or `Expert` (group `View`) |
| Batch | summary `Batch: test many tickers`, then button `TW large caps`, `US large caps`, or `Run batch` |
| Trade file | summary `Every trade`, then button `Download trades (CSV)` |

`Advanced settings`, `Batch: test many tickers`, and `Every trade` are Streamlit expanders. In the accessibility tree they are `<summary>` elements inside `data-testid="stExpander"`, not buttons. `get_by_role("button", name="Every trade")` does not match. Use `locator("summary").filter(has_text="Every trade")`. The strategy taps, `Test this rule`, the presets, `Run batch`, and `Download trades (CSV)` are buttons.

The scripted drive covers the built-in T-RSI2b path:

```bash
python .cursor/skills/verify-grok-backtester/scripts/verify.py drive builtin-rsi2b
```

That command doctors the instance, checks the fresh page, clicks `T-RSI2b`, waits until `Total return` is visible, and downloads the trade CSV. Other features in `features/` use the same page and the same role names. Do not call a Python function in `backtester/` and treat that as the proof. Pytest is the engine check. This skill is the page check.

`XAI_API_KEY` is read only when a person presses `Test this rule` on a sentence the checker has not already stored. Leave it unset for the mapped paths. Yahoo is a production boundary. A failed download is a failed drive. Record it. Do not stub `load_bars`.

## Evidence

The helper writes `.verify-evidence/builtin-rsi2b/`:

- `before.txt` and `before.png` — the fresh page, including the idle line and `Using 0050.TW · Taiwan`, taken before the click
- `after.txt` and `after.png` — the page after T-RSI2b, including the verdict, `Total return`, the disclaimer, and the footer `grok-backtester`
- `trades.csv` — the file the `Download trades (CSV)` button returns, which is the trade table the page is showing
- `result.json` — ticker, verdict, and trade-row count

A passing drive shows a real run, not only a final screenshot: the idle prompt is gone, the bars-loaded caption is present (`Test window` and `daily bars loaded`), the verdict is one of `Beat buy-and-hold`, `Lost to buy-and-hold`, or `Same as buy-and-hold`, and the CSV header includes `signal_date` and `net_r` with at least one data row. Do not require a fixed trade count or a fixed return. Yahoo revises adjusted prices. The server log stays at `.verify-evidence/runs/<port>.log`.

`.verify-evidence/` is gitignored. Do not commit it. Do not put secrets in it.

## Cleanup

```bash
python .cursor/skills/verify-grok-backtester/scripts/verify.py cleanup
```

Cleanup deletes the port's run file. When the port is free, it sends SIGTERM, then SIGKILL, to that pid's process group only if the pid is still the process launch started: it is alive, its `/proc/<pid>/stat` start time matches the run file, and its command line contains `streamlit`. A reused pid, a run file with no start time, or an unreadable `/proc` is left alone; cleanup prints `nothing-to-stop` and only deletes the run file. When the recorded pid is the listener, cleanup stops that process group. It does not delete `.verify-evidence/builtin-rsi2b/` or the server log. It does not kill by searching for the name `streamlit`. If the port's listener is a different pid, it exits with an error and kills nothing. A corrupt run file exits with `verify:` on stderr instead of a traceback. After a failed launch or drive, run cleanup before retrying so the port is not left occupied. Then confirm the evidence directory is still there.

## Helpers

`scripts/verify.py` is the only helper. It is executable. From the repository root, with the virtualenv active:

```bash
python .cursor/skills/verify-grok-backtester/scripts/verify.py launch [--port 8765]
python .cursor/skills/verify-grok-backtester/scripts/verify.py doctor [--port 8765]
python .cursor/skills/verify-grok-backtester/scripts/verify.py drive builtin-rsi2b [--port 8765]
python .cursor/skills/verify-grok-backtester/scripts/verify.py cleanup [--port 8765]
```

`drive` exits non-zero when the fresh page, the result, or the CSV does not match the checks above. Feature recipes that are not `builtin-rsi2b` are driven with the role table in this file. They are not separate subcommands.
