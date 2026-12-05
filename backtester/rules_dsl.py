"""The JSON rule spec: a small list of allowed comparisons, not a programming language.

Grok is asked to fill this shape. Before anything is backtested, every
field is checked by :func:`validate_rule_spec`. Unknown indicators,
unknown operators, and extra fields are rejected. The engine then reads
the checked numbers. It never calls ``eval`` or ``exec``, and it never
treats a string from the model as code.

A rule is:

* ``entry_all`` — comparisons that must all be true at the close
* ``exit_any`` — comparisons where any one true comparison sells at that close
* ``stop`` — a percent stop, or an ATR stop
* ``time_stop_sessions`` — sell at the close this many sessions after entry

Indicators you can name: close, open, high, low, sma, rsi, atr, ibs,
bb_lower, bb_upper, bb_mid, highest_high, lowest_low, highest_close,
lowest_close, avg_range, prior_high, prior_low, prior_close, and number.

``mentioned_ticker`` is displayed only. The sidebar chooses the symbol
that is actually downloaded. The model cannot change it.
"""

from __future__ import annotations

import math
from typing import Any


class RuleError(ValueError):
    """The JSON is not a rule this app will run. The message is safe to show."""


# Order is the order shown to the model. Keep it stable.
INDICATORS = (
    "close",
    "open",
    "high",
    "low",
    "sma",
    "rsi",
    "atr",
    "ibs",
    "bb_lower",
    "bb_upper",
    "bb_mid",
    "highest_high",
    "lowest_low",
    "highest_close",
    "lowest_close",
    "avg_range",
    "prior_high",
    "prior_low",
    "prior_close",
    "number",
)

_BARE = {"close", "open", "high", "low", "ibs", "prior_high", "prior_low", "prior_close"}
_PERIOD = {
    "sma",
    "rsi",
    "atr",
    "bb_lower",
    "bb_upper",
    "bb_mid",
    "highest_high",
    "lowest_low",
    "highest_close",
    "lowest_close",
    "avg_range",
}
_BANDS = {"bb_lower", "bb_upper", "bb_mid"}
_OPS = ("<", "<=", ">", ">=")

_OP_WORDS = {
    "<": "is below",
    "<=": "is at or below",
    ">": "is above",
    ">=": "is at or above",
}


def _ref_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "description": "One side of a comparison. Use 0 for period, mult, and value when that indicator does not use them.",
        "required": ["indicator", "period", "mult", "value"],
        "properties": {
            "indicator": {"type": "string", "enum": list(INDICATORS)},
            "period": {"type": "integer", "description": "Lookback in sessions. 0 if unused. sma/rsi/bands: usually 2 to 400."},
            "mult": {"type": "number", "description": "Bollinger standard deviations, usually 2. 0 if unused."},
            "value": {"type": "number", "description": "Only for indicator 'number', for example 5 or 0.05. 0 if unused."},
        },
    }


def _comparison_schema() -> dict:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["left", "op", "right"],
        "properties": {
            "left": _ref_schema(),
            "op": {"type": "string", "enum": list(_OPS)},
            "right": _ref_schema(),
        },
    }


RULE_JSON_SCHEMA: dict = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "name",
        "summary",
        "mentioned_ticker",
        "entry_all",
        "exit_any",
        "stop",
        "time_stop_sessions",
    ],
    "properties": {
        "name": {"type": "string", "description": "Short name, at most 80 characters."},
        "summary": {
            "type": "string",
            "description": "Plain restatement of the rule, including any default you filled in. Not code.",
        },
        "mentioned_ticker": {
            "type": "string",
            "description": "Ticker the user named, or an empty string. Yahoo form if obvious (2330 -> 2330.TW). Display only.",
        },
        "entry_all": {
            "type": "array",
            "minItems": 1,
            "maxItems": 5,
            "items": _comparison_schema(),
            "description": "All of these must be true at the close to buy.",
        },
        "exit_any": {
            "type": "array",
            "minItems": 0,
            "maxItems": 4,
            "items": _comparison_schema(),
            "description": "Sell at the close if any one of these is true. Do not put the stop or the time stop here.",
        },
        "stop": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "mode",
                "atr_period",
                "atr_mult",
                "min_atr_mult",
                "floor_pct",
                "percent",
                "use_lab_floor",
            ],
            "properties": {
                "mode": {"type": "string", "enum": ["atr", "percent"]},
                "atr_period": {"type": "integer"},
                "atr_mult": {"type": "number"},
                "min_atr_mult": {"type": "number"},
                "floor_pct": {
                    "type": "number",
                    "description": "Extra percent floor as a fraction (0.04 = 4%). 0 means the market default when use_lab_floor is true.",
                },
                "percent": {
                    "type": "number",
                    "description": "Percent stop as a fraction (0.05 = 5%). 0 when mode is atr.",
                },
                "use_lab_floor": {
                    "type": "boolean",
                    "description": "For an ATR stop, also apply the Lab floor (4% Taiwan, 2.5% US) unless floor_pct is set.",
                },
            },
        },
        "time_stop_sessions": {
            "type": "integer",
            "description": "Sell this many sessions after the entry day. Lab default is 5.",
        },
    },
}


# The sentence from the brief, so the AI tab can show the checker without a key.
EXAMPLE_TEXT = (
    "Buy 2330 when it closes below the lower Bollinger band while above its "
    "200-day average, sell after 3 days or a 5% stop."
)

EXAMPLE_SPEC: dict = {
    "name": "Bollinger pullback",
    "summary": (
        "Buy when the close is below the lower Bollinger band (20 days, 2 standard "
        "deviations — you did not name the length, so this uses the usual one) and "
        "still above the 200-day average. Sell after 3 sessions or a 5% stop, "
        "whichever comes first."
    ),
    "mentioned_ticker": "2330.TW",
    "entry_all": [
        {
            "left": {"indicator": "close", "period": 0, "mult": 0, "value": 0},
            "op": "<",
            "right": {"indicator": "bb_lower", "period": 20, "mult": 2, "value": 0},
        },
        {
            "left": {"indicator": "close", "period": 0, "mult": 0, "value": 0},
            "op": ">",
            "right": {"indicator": "sma", "period": 200, "mult": 0, "value": 0},
        },
    ],
    "exit_any": [],
    "stop": {
        "mode": "percent",
        "atr_period": 14,
        "atr_mult": 2,
        "min_atr_mult": 1,
        "floor_pct": 0,
        "percent": 0.05,
        "use_lab_floor": False,
    },
    "time_stop_sessions": 3,
}


def validate_rule_spec(data: Any) -> dict:
    """Return a normalized spec, or raise RuleError.

    Normalization fills defaults (a missing ATR period becomes 14) and
    drops nothing the engine needs. Calling this twice gives the same dict.
    """
    if not isinstance(data, dict):
        raise RuleError("A rule has to be a JSON object.")
    extra = set(data) - set(RULE_JSON_SCHEMA["required"])
    if extra:
        raise RuleError(
            "The rule has fields this app does not use "
            f"({', '.join(sorted(extra))}). It only accepts the listed indicators, "
            "a stop, and a time stop."
        )
    name = _string(data.get("name"), "name", 80)
    summary = _string(data.get("summary"), "summary", 800)
    ticker = _ticker(data.get("mentioned_ticker", ""))
    entry = _comparisons(data.get("entry_all"), "entry", minimum=1, maximum=5)
    exit_ = _comparisons(data.get("exit_any"), "exit", minimum=0, maximum=4)
    stop = _stop(data.get("stop"))
    sessions = _int(data.get("time_stop_sessions"), "time stop", 1, 60)
    return {
        "name": name,
        "summary": summary,
        "mentioned_ticker": ticker,
        "entry_all": entry,
        "exit_any": exit_,
        "stop": stop,
        "time_stop_sessions": sessions,
    }


def column_name(ref: dict) -> str | None:
    """Dataframe column for one indicator reference. None for a plain number."""
    kind = ref["indicator"]
    if kind == "number":
        return None
    if kind in _BARE:
        return kind
    period = int(ref["period"])
    if kind in _BANDS:
        return f"{kind}_{period}_{_tag(float(ref['mult']))}"
    if kind in _PERIOD:
        return f"{kind}_{period}"
    raise RuleError(f"Unknown indicator {kind!r}.")


def explain_rule(spec: dict) -> str:
    """Plain sentences for a spec that has already been validated.

    Built only from the checker's own phrases and the numbers in the spec,
    so it describes what will run even if the model's summary says something else.
    """
    spec = validate_rule_spec(spec)
    # Blank lines between the blocks. Without them, Markdown glues the
    # "then sell" sentence onto the last bullet.
    buy = [
        "Buy at the next session, and only if price trades at or below the signal day's close, when all of these are true at the close:",
    ]
    buy += [f"- {_comparison_text(comparison)}" for comparison in spec["entry_all"]]
    sell = ["Then sell at the first of:"]
    if spec["exit_any"]:
        sell += [
            f"- {_comparison_text(comparison)} (checked at that close)"
            for comparison in spec["exit_any"]
        ]
    else:
        sell.append("- no separate price exit (only the stop and the time stop below)")
    sell.append(f"- {_stop_text(spec['stop'])}")
    sell.append(f"- {spec['time_stop_sessions']} sessions after the entry day, at that close")
    tail = (
        "One position at a time, long only. R is the distance from the entry price down to this stop. "
        "The engine runs these comparisons as data. It does not run any code."
    )
    return "\n\n".join(["\n".join(buy), "\n".join(sell), tail])


def longest_period(spec: dict) -> int:
    """The longest lookback in the spec, so the download can warm it up."""
    spec = validate_rule_spec(spec)
    periods = [2]
    for comparison in spec["entry_all"] + spec["exit_any"]:
        for side in ("left", "right"):
            period = comparison[side].get("period")
            if isinstance(period, int) and period > 1:
                periods.append(period)
    if spec["stop"]["mode"] == "atr":
        periods.append(int(spec["stop"]["atr_period"]))
    return max(periods)


def _comparisons(value: Any, label: str, minimum: int, maximum: int) -> list[dict]:
    if not isinstance(value, list):
        raise RuleError(f"The {label} conditions have to be a list.")
    if not minimum <= len(value) <= maximum:
        raise RuleError(
            f"The {label} side needs between {minimum} and {maximum} comparisons "
            f"(this one has {len(value)})."
        )
    return [_comparison(item, label) for item in value]


def _comparison(value: Any, label: str) -> dict:
    if not isinstance(value, dict):
        raise RuleError(f"Each {label} condition has to be a comparison.")
    extra = set(value) - {"left", "op", "right"}
    if extra:
        raise RuleError(f"A comparison cannot include {', '.join(sorted(extra))}.")
    op = value.get("op")
    if op not in _OPS:
        raise RuleError(f"A comparison operator has to be one of {', '.join(_OPS)}.")
    return {
        "left": _reference(value.get("left")),
        "op": op,
        "right": _reference(value.get("right")),
    }


def _reference(value: Any) -> dict:
    if not isinstance(value, dict):
        raise RuleError("Each side of a comparison has to name an indicator.")
    extra = set(value) - {"indicator", "period", "mult", "value"}
    if extra:
        raise RuleError(f"An indicator cannot include {', '.join(sorted(extra))}.")
    kind = value.get("indicator")
    if kind not in INDICATORS:
        raise RuleError(
            f"Unknown indicator {kind!r}. The allowed list is: {', '.join(INDICATORS)}."
        )
    if kind == "number":
        return {"indicator": "number", "value": _float(value.get("value"), "number", -1_000_000, 1_000_000)}
    if kind in _BARE:
        return {"indicator": kind}
    period = _int(value.get("period"), f"{kind} period", 2, 400)
    if kind in _BANDS:
        mult = value.get("mult", 2)
        # A model that leaves mult at 0 meant "unused". Bands need a width.
        if mult in (0, 0.0, None):
            mult = 2
        return {
            "indicator": kind,
            "period": period,
            "mult": _float(mult, f"{kind} width", 0.1, 5),
        }
    return {"indicator": kind, "period": period}


def _stop(value: Any) -> dict:
    if not isinstance(value, dict):
        raise RuleError("The rule needs a stop object.")
    extra = set(value) - {
        "mode",
        "atr_period",
        "atr_mult",
        "min_atr_mult",
        "floor_pct",
        "percent",
        "use_lab_floor",
    }
    if extra:
        raise RuleError(f"The stop cannot include {', '.join(sorted(extra))}.")
    mode = value.get("mode")
    if mode not in {"atr", "percent"}:
        raise RuleError("The stop mode has to be 'atr' or 'percent'.")
    atr_period = _int(value.get("atr_period", 14), "ATR period", 2, 100)
    atr_mult = _float(value.get("atr_mult", 2), "ATR multiple", 0.1, 10)
    min_atr = _float(value.get("min_atr_mult", 1), "minimum ATR multiple", 0, 10)
    floor = _float(value.get("floor_pct", 0), "stop floor", 0, 0.5)
    percent = _float(value.get("percent", 0), "percent stop", 0, 0.5)
    use_floor = value.get("use_lab_floor", mode == "atr")
    if not isinstance(use_floor, bool):
        raise RuleError("use_lab_floor has to be true or false.")
    if mode == "percent":
        if not 0.005 <= percent <= 0.5:
            raise RuleError("A percent stop has to be between 0.5% and 50% (as a fraction, 5% is 0.05).")
    return {
        "mode": mode,
        "atr_period": atr_period,
        "atr_mult": atr_mult,
        "min_atr_mult": min_atr,
        "floor_pct": floor,
        "percent": percent,
        "use_lab_floor": use_floor,
    }


def _string(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RuleError(f"The rule needs a {label}.")
    text = " ".join(value.split())
    if len(text) > limit:
        raise RuleError(f"The {label} has to be {limit} characters or fewer.")
    return text


def _ticker(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise RuleError("mentioned_ticker has to be text.")
    text = value.strip().upper().replace(" ", "")
    if not text:
        return ""
    if len(text) > 24 or not all(ch.isalnum() or ch in ".-" for ch in text):
        raise RuleError("mentioned_ticker is not a symbol this app can display.")
    return text


def _int(value: Any, label: str, low: int, high: int) -> int:
    if isinstance(value, bool):
        raise RuleError(f"{label} has to be a whole number.")
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool) and low <= value <= high:
        return value
    raise RuleError(f"{label} has to be a whole number from {low} to {high}.")


def _float(value: Any, label: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RuleError(f"{label} has to be a number.")
    number = float(value)
    if not math.isfinite(number) or not low <= number <= high:
        raise RuleError(f"{label} has to be between {low:g} and {high:g}.")
    return number


def _tag(value: float) -> str:
    return format(value, "g").replace("-", "m").replace(".", "p")


def _ref_text(ref: dict) -> str:
    kind = ref["indicator"]
    if kind == "number":
        value = ref["value"]
        if float(value).is_integer():
            return str(int(value))
        return format(float(value), "g")
    if kind == "close":
        return "the close"
    if kind == "open":
        return "the open"
    if kind == "high":
        return "the high"
    if kind == "low":
        return "the low"
    if kind == "sma":
        return f"the {ref['period']}-day average"
    if kind == "rsi":
        return f"RSI({ref['period']})"
    if kind == "atr":
        return f"ATR({ref['period']})"
    if kind == "ibs":
        return "IBS (0 at the day's low, 1 at the day's high)"
    if kind == "bb_lower":
        return f"the lower Bollinger band ({ref['period']} days, {ref['mult']:g} standard deviations)"
    if kind == "bb_upper":
        return f"the upper Bollinger band ({ref['period']} days, {ref['mult']:g} standard deviations)"
    if kind == "bb_mid":
        return f"the middle Bollinger band ({ref['period']}-day average)"
    if kind == "highest_high":
        return f"the highest high of the last {ref['period']} days"
    if kind == "lowest_low":
        return f"the lowest low of the last {ref['period']} days"
    if kind == "highest_close":
        return f"the highest close of the last {ref['period']} days"
    if kind == "lowest_close":
        return f"the lowest close of the last {ref['period']} days"
    if kind == "avg_range":
        return f"the {ref['period']}-day average of high minus low"
    if kind == "prior_high":
        return "the previous day's high"
    if kind == "prior_low":
        return "the previous day's low"
    if kind == "prior_close":
        return "the previous day's close"
    return kind


def _comparison_text(comparison: dict) -> str:
    return (
        f"{_ref_text(comparison['left'])} {_OP_WORDS[comparison['op']]} "
        f"{_ref_text(comparison['right'])}"
    )


def _stop_text(stop: dict) -> str:
    if stop["mode"] == "percent":
        return f"a stop {stop['percent']:.1%} below the entry"
    parts = [f"a stop {stop['atr_mult']:g}×ATR({stop['atr_period']}) below the entry"]
    if stop["min_atr_mult"] > 0:
        parts.append(f"no tighter than {stop['min_atr_mult']:g}×ATR")
    if stop["use_lab_floor"] and not stop["floor_pct"]:
        parts.append("and no tighter than 4% in Taiwan or 2.5% in the US")
    elif stop["floor_pct"]:
        parts.append(f"and no tighter than {stop['floor_pct']:.1%} of the entry")
    return ", ".join(parts)
