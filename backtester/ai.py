"""Calls the xAI API. Two jobs, and only these two.

1. Turn one plain-English sentence into a JSON rule spec.
2. Explain a finished backtest in plain language.

The key is read from the environment variable ``XAI_API_KEY`` or from
Streamlit secrets of the same name. It is never written to disk by this
module and never sent anywhere except ``https://api.x.ai/v1``.

The model id defaults to ``grok-4.7``, which is the model xAI's own docs
were recommending for text when this app was written (docs checked
2026-12). Override it with the secret or environment variable
``XAI_MODEL``, or with the model box in Advanced settings.

Structured output (a JSON schema on the Responses API) is how the
translation is requested. The reply is still parsed and checked by
``rules_dsl.validate_rule_spec`` before it can be run. Checking it here
is the boundary: a mocked or hostile reply cannot become code.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from backtester.rules_dsl import RULE_JSON_SCHEMA, RuleError, validate_rule_spec


DEFAULT_MODEL = "grok-4.7"
BASE_URL = "https://api.x.ai/v1"

# A key-shaped token in an error string is scrubbed before the UI shows it.
_SECRET = re.compile(r"xai-[A-Za-z0-9_\-]{6,}", re.IGNORECASE)

TRANSLATE_SYSTEM = """You translate one plain-English trading rule into the JSON schema you were given.
You do not give financial advice. You do not write code, Python, or formulas to execute. You only fill the schema.

Follow these rules:
- Long only. One comparison list for the entry (AND) and one for the exit (OR). Both are checked at the daily close.
- Do not put the stop, the take-profit, or the time stop inside exit_any. They have their own fields.
- Every rule needs entry_mode, a stop, take_profit_percent, time_stop_sessions, and event_delay_sessions.
- Indicator rules (entry_mode "indicators"):
  - entry_all has at least one comparison. event_delay_sessions is 0.
  - If the user does not mention a stop, use the Lab default and say so in the summary: mode "atr", atr_period 14, atr_mult 2, min_atr_mult 1, floor_pct 0, percent 0, use_lab_floor true.
  - If the user gives a percent stop, mode is "percent", percent is a fraction (5% is 0.05), use_lab_floor false, and the ATR fields can stay at the defaults.
  - If the user does not mention a time stop, use 5 sessions and say so in the summary.
  - If the user does not mention a profit target, take_profit_percent is 0. If they name one, it is a fraction (15% is 0.15) and it is not also an exit_any comparison.
- If the user says "Bollinger" but no length, use 20 days and 2 standard deviations and say so in the summary.
- Event rules (entry_mode "events"): use this when the user buys on events, posts, dates, or an outside list.
  - entry_all and exit_any are empty. Do not invent indicator conditions and do not invent dates. The app supplies the dates.
  - event_delay_sessions is extra trading sessions after the mapped open. The mapping already buys the first session open strictly after the event: during the session that is the next session's open, and after the close, on a weekend, or on a holiday it rolls forward to the next session. "the day after each event", "on each event", and "the next open after each event" are event_delay_sessions 0. Use 1 only when they clearly ask to wait one more trading day beyond that open.
  - The stop is always mode "percent". If they do not name a stop, percent is 0.08 (8%) and the summary says so. use_lab_floor is false.
  - If they do not name a profit target, take_profit_percent is 0.15. "sell at -8% or +15%" means percent 0.08 and take_profit_percent 0.15.
  - If they do not name a maximum hold, time_stop_sessions is 20, and the summary says so.
  - Never use an ATR stop for an event rule.
- RSI is Wilder RSI. "RSI(2) below 5" is indicator rsi, period 2, compared with number value 5.
- Use 0 for period, mult, or value when that indicator does not use the field.
- mentioned_ticker is display-only. If the user names a Taiwan code with no suffix (2330, 0050), write it as 2330.TW or 0050.TW. If they name none, use an empty string. You cannot choose what gets downloaded.
- summary is one to three plain sentences restating the rule, including any default you filled in.
- Never output code.

Example. User: "Buy when it closes below the lower Bollinger band while above its 200-day average, sell after 3 days or a 5% stop."
summary mentions the 20-day, 2-standard-deviation default.
entry_all: close < bb_lower (period 20, mult 2); close > sma (period 200).
exit_any: empty.
stop: mode percent, percent 0.05, use_lab_floor false.
time_stop_sessions: 3.
"""

EXPLAIN_SYSTEM = """You explain a stock-rule backtest to someone who does not write code.
Use only the numbers in the JSON. Do not invent trades, causes, win rates, or news.
Do not tell the reader to buy or sell anything. Do not predict the future.
Start with this sentence, exactly: "This is a historical backtest, not financial advice."
Then a few short paragraphs: what the rule did, how it compared with buy-and-hold, what the average R and the win rate say together, what the drawdown says, and what the early-warning flags say.
If closed_trades is under 30, say the sample is small.
If a flag is true, say it is a reason to look, not an automatic decision to stop.
"""

EXPLAIN_SYSTEM_BEGINNER = """You explain a stock-rule backtest to an ordinary investor who has never heard of R-multiples, profit factor or drawdown tables.
Use only the numbers in the JSON. Do not invent trades, causes, win rates, or news.
Talk in plain money language, using the currency in the JSON: what the starting money turned into, what buying and holding turned it into, and the yearly growth of each.
Never use the words R, R-multiple, profit factor, expectancy or early warning.
Do not tell the reader to buy or sell anything. Do not predict the future.
Start with this sentence, exactly: "This is a historical backtest, not financial advice."
Then two or three short paragraphs: did the rule beat buy-and-hold and by how much in money, how bumpy the ride was (the worst drop from a peak), and what the share of trades that made money and the average gain or loss per trade say.
If trades is under 30, say the sample is small, so luck could explain a lot.
"""


class AIError(Exception):
    """A failure the page can show. The message has already had any key scrubbed out."""


def get_api_key() -> str | None:
    """The xAI key, or None when a typed rule should stay in its explanation-only state.

    Environment wins over Streamlit secrets so a local shell can override
    a file. A placeholder such as ``xai-REPLACE_ME`` counts as missing.
    """
    env = os.environ.get("XAI_API_KEY", "").strip()
    if _usable(env):
        return env
    try:
        import streamlit as st

        secret = st.secrets.get("XAI_API_KEY", "")
    except Exception:
        return None
    text = str(secret).strip() if secret is not None else ""
    return text if _usable(text) else None


def get_model() -> str:
    """Model id from the environment, then secrets, then the documented default."""
    env = os.environ.get("XAI_MODEL", "").strip()
    if env:
        return env
    try:
        import streamlit as st

        secret = str(st.secrets.get("XAI_MODEL", "")).strip()
    except Exception:
        secret = ""
    return secret or DEFAULT_MODEL


def translate_rule(text: str, *, model: str, api_key: str | None = None, client: Any = None) -> dict:
    """Ask Grok for a rule spec and return it only after the checker accepts it.

    Pass ``client`` in tests. A client is any object with
    ``responses.create(...)`` returning something that has ``output_text``.
    """
    if not text or not str(text).strip():
        raise AIError("Type a rule first.")
    if client is None:
        if not api_key:
            raise AIError("Add an xAI key to translate a rule.")
        client = make_client(api_key)
    try:
        response = client.responses.create(
            model=model,
            store=False,
            input=[
                {"role": "system", "content": TRANSLATE_SYSTEM},
                {"role": "user", "content": str(text).strip()},
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "rule_spec",
                    "strict": True,
                    "schema": RULE_JSON_SCHEMA,
                }
            },
        )
    except AIError:
        raise
    except Exception as exc:
        raise AIError(f"The xAI API did not translate that rule. {_scrub(exc)}") from exc
    raw = _output_text(response)
    if not raw.strip():
        raise AIError("Grok returned an empty response.")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AIError("Grok did not return JSON this app can read.") from exc
    try:
        return validate_rule_spec(data)
    except RuleError as exc:
        raise AIError(f"The rule did not pass the checker: {exc}") from exc


def explain_results(
    payload: dict, *, model: str, api_key: str | None = None, client: Any = None, beginner: bool = False
) -> str:
    """Plain-language notes on a finished run. Always labeled as a backtest.

    ``beginner=True`` uses the money-only prompt, with no R jargon.
    """
    if client is None:
        if not api_key:
            raise AIError("Add an xAI key to ask Grok about these results.")
        client = make_client(api_key)
    try:
        response = client.responses.create(
            model=model,
            store=False,
            input=[
                {"role": "system", "content": EXPLAIN_SYSTEM_BEGINNER if beginner else EXPLAIN_SYSTEM},
                {"role": "user", "content": json.dumps(payload)},
            ],
        )
    except Exception as exc:
        raise AIError(f"The xAI API did not explain these results. {_scrub(exc)}") from exc
    text = _output_text(response).strip()
    if not text:
        raise AIError("Grok returned an empty explanation.")
    if "historical backtest" not in text.lower():
        text = "This is a historical backtest, not financial advice.\n\n" + text
    return text


def make_client(api_key: str):
    """An OpenAI-compatible client pointed at the xAI API."""
    from openai import OpenAI

    return OpenAI(api_key=api_key, base_url=BASE_URL, timeout=90.0)


def _usable(value: str) -> bool:
    if not value:
        return False
    upper = value.upper()
    if "REPLACE" in upper or value.endswith("..."):
        return False
    return True


def _scrub(exc: Exception) -> str:
    text = _SECRET.sub("xai-…", str(exc))
    if len(text) > 400:
        text = text[:400] + "…"
    return text


def _output_text(response: Any) -> str:
    text = getattr(response, "output_text", None)
    if isinstance(text, str) and text.strip():
        return text
    chunks: list[str] = []
    for item in getattr(response, "output", None) or []:
        content = item.get("content") if isinstance(item, dict) else getattr(item, "content", None)
        for part in content or []:
            value = part.get("text") if isinstance(part, dict) else getattr(part, "text", None)
            if isinstance(value, str):
                chunks.append(value)
    return "".join(chunks)
