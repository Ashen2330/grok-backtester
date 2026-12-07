"""The four built-in Lab rules, plus a strategy built from a checked JSON spec.

Each class is the rule in code: what has to be true at the close, where
the stop sits, and when to get out. The engine (``engine.py``) does the
walking, the fills, and the fees. Nothing here looks at a future bar.

T-D7 and T-IBS were not adopted Lab theories on 2026-12-05. Their entry
and exit come from the large-cap backtest note of that date (the same
rules as ``bt_d7ibs.py``). The stop and the 5-session time stop are the
Lab defaults, and Advanced settings can turn them off to match the published
"no stop" variant.

T-TOM's 200-day filter is a v1 addition. The theory note does not have
it. It is on by default because the brief asked for it, and Advanced settings
can turn it off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

import pandas as pd

from backtester.engine import EngineError, EntryTiming, Strategy, Position
from backtester.indicators import (
    atr_wilder,
    average_range,
    bollinger,
    ibs,
    is_finite,
    rolling_highest,
    rolling_lowest,
    rsi_wilder,
    sma,
)
from backtester.rules_dsl import column_name, validate_rule_spec


def lab_stop_distance(
    atr: float,
    entry_price: float,
    market: str,
    *,
    atr_mult: float = 2.0,
    min_atr_mult: float = 1.0,
    floor_tw: float = 0.04,
    floor_us: float = 0.025,
    floor_pct: float | None = None,
) -> float | None:
    """Distance from the entry down to the Lab stop.

    The stop is ``atr_mult`` times ATR, and it is not allowed to be
    tighter than ``min_atr_mult`` times ATR or a percent of the entry
    (4% in Taiwan, 2.5% in the US, unless ``floor_pct`` overrides both).

    "Not tighter" means the distance is the largest of those numbers.
    A wider stop is fewer shakes-outs and a bigger loss when it hits.
    Returns None when the distance would be the whole price or more,
    which a daily bar cannot express as a long-only stop.
    """
    if not is_finite(atr) or atr < 0 or not is_finite(entry_price) or entry_price <= 0:
        return None
    if floor_pct is None:
        floor_pct = floor_tw if market == "TW" else floor_us
    distance = max(atr_mult * float(atr), min_atr_mult * float(atr), floor_pct * entry_price)
    if distance <= 0 or distance >= entry_price:
        return None
    return distance


def _check_period(name: str, value: int, low: int = 2, high: int = 400) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise EngineError(f"{name} has to be a whole number from {low} to {high}.")
    return value


def _check_time_stop(hold_sessions: int | None, *, allow_off: bool) -> None:
    """Reject a time stop outside 1..60.

    The two comparisons are the ones the call sites used before. ``allow_off``
    keeps None (no time stop). A required count that is missing still fails
    the comparison, which raises TypeError.
    """
    if allow_off:
        invalid = hold_sessions is not None and not 1 <= hold_sessions <= 60
    else:
        count = cast(int, hold_sessions)
        invalid = count < 1 or count > 60
    if invalid:
        raise EngineError("The time stop has to be between 1 and 60 sessions.")


@dataclass
class RSI2b(Strategy):
    """T-RSI2b. Strict Connors RSI(2) pullback, in an uptrend.

    Entry, at the close: close above the 200-day average, and Wilder
    RSI(2) below 5. The threshold was tightened from 10 to 5 on
    2026-12-05. There is no profit target.

    Exit, whichever comes first:
    * close back above the 5-day average
    * the Lab stop (2×ATR, no tighter than 1×ATR or 4% TW / 2.5% US)
    * 5 sessions after the entry day

    The order is a limit on the next session: the signal close in Taiwan,
    and 0.5% under the signal close in the US. No chasing.
    """

    rsi_period: int = 2
    rsi_below: float = 5.0
    trend_period: int = 200
    exit_period: int = 5
    atr_period: int = 14
    atr_mult: float = 2.0
    min_atr_mult: float = 1.0
    floor_pct_tw: float = 0.04
    floor_pct_us: float = 0.025
    hold_sessions: int = 5
    us_entry_discount: float = 0.005
    tw_entry_discount: float = 0.0

    def __post_init__(self) -> None:
        _check_period("RSI period", self.rsi_period)
        _check_period("trend average", self.trend_period)
        _check_period("exit average", self.exit_period)
        _check_period("ATR period", self.atr_period)
        if not 0 < self.rsi_below < 100:
            raise EngineError("The RSI threshold has to be between 0 and 100.")
        _check_time_stop(self.hold_sessions, allow_off=False)
        for label, value in (
            ("US entry discount", self.us_entry_discount),
            ("TW entry discount", self.tw_entry_discount),
        ):
            if not 0 <= value < 0.2:
                raise EngineError(f"{label} has to be between 0% and 20%.")

    name: str = "T-RSI2b"

    @property
    def entry_timing(self) -> EntryTiming:
        return "next_limit"

    def prepare(self, frame: pd.DataFrame) -> pd.DataFrame:
        out = frame.copy()
        out["sma_trend"] = sma(out["close"], self.trend_period)
        out["sma_exit"] = sma(out["close"], self.exit_period)
        out["rsi"] = rsi_wilder(out["close"], self.rsi_period)
        out["atr"] = atr_wilder(out["high"], out["low"], out["close"], self.atr_period)
        return out

    def entry_signal(self, frame: pd.DataFrame, i: int) -> bool:
        close = frame.at[i, "close"]
        trend = frame.at[i, "sma_trend"]
        rsi = frame.at[i, "rsi"]
        if not is_finite(close) or not is_finite(trend) or not is_finite(rsi):
            return False
        return float(close) > float(trend) and float(rsi) < self.rsi_below

    def signal_exit(self, frame: pd.DataFrame, i: int, position: Position) -> str | None:
        close = frame.at[i, "close"]
        exit_avg = frame.at[i, "sma_exit"]
        if is_finite(close) and is_finite(exit_avg) and float(close) > float(exit_avg):
            return "signal"
        return None

    def risk_distance(self, frame, signal_index, entry_price, market) -> float | None:
        return lab_stop_distance(
            float(frame.at[signal_index, "atr"]) if is_finite(frame.at[signal_index, "atr"]) else float("nan"),
            entry_price,
            market,
            atr_mult=self.atr_mult,
            min_atr_mult=self.min_atr_mult,
            floor_tw=self.floor_pct_tw,
            floor_us=self.floor_pct_us,
        )

    def time_stop_sessions(self) -> int | None:
        return self.hold_sessions

    def limit_price(self, frame, signal_index, market) -> float:
        close = float(frame.at[signal_index, "close"])
        discount = self.us_entry_discount if market == "US" else self.tw_entry_discount
        return close * (1.0 - discount)

    def fill_note(self) -> str:
        return (
            "Signal at the close. The next session is a limit buy at the signal "
            "close in Taiwan, and at 0.5% under the signal close in the US "
            "(both numbers are editable). A session that never trades down to "
            "the limit is a cancelled order, not a chase. The stop is the close "
            "in Taiwan and an intraday stop in the US. Nothing is sold on the "
            "entry day."
        )

    def describe(self) -> str:
        return (
            f"T-RSI2b. Buy after a close that is above the {self.trend_period}-day "
            f"average and whose Wilder RSI({self.rsi_period}) is below {self.rsi_below:g}. "
            f"Sell at the first of: the close back above the {self.exit_period}-day average, "
            f"a stop {self.atr_mult:g}×ATR below the entry "
            f"(no tighter than {self.min_atr_mult:g}×ATR, and at least "
            f"{self.floor_pct_tw:.1%} in Taiwan or {self.floor_pct_us:.1%} in the US), "
            f"or {self.hold_sessions} sessions. No profit target."
        )


@dataclass
class DoubleSeven(Strategy):
    """T-D7. Double Seven: the lowest close in a week, inside an uptrend.

    Entry: close above the 200-day average, and the close equals the lowest
    close of the last 7 sessions (today included).

    Exit: the close equals the highest close of the last 7 sessions.
    With the Lab exits on (the default): also the Lab stop, and a 5-session
    time stop. The published variant is the same entry and exit with both
    of those turned off.
    """

    trend_period: int = 200
    lookback: int = 7
    atr_period: int = 14
    atr_mult: float = 2.0
    min_atr_mult: float = 1.0
    floor_pct_tw: float = 0.04
    floor_pct_us: float = 0.025
    use_stop: bool = True
    hold_sessions: int | None = 5
    entry_at: EntryTiming = "next_open"

    def __post_init__(self) -> None:
        _check_period("trend average", self.trend_period)
        _check_period("lookback", self.lookback, low=2, high=60)
        _check_period("ATR period", self.atr_period)
        _check_time_stop(self.hold_sessions, allow_off=True)
        if self.entry_at not in {"next_open", "signal_close"}:
            raise EngineError("Double Seven fills at the next open, or at the signal close.")

    name: str = "T-D7"

    @property
    def entry_timing(self) -> EntryTiming:
        return self.entry_at

    def prepare(self, frame: pd.DataFrame) -> pd.DataFrame:
        out = frame.copy()
        out["sma_trend"] = sma(out["close"], self.trend_period)
        out["lowest_close"] = rolling_lowest(out["close"], self.lookback)
        out["highest_close"] = rolling_highest(out["close"], self.lookback)
        out["atr"] = atr_wilder(out["high"], out["low"], out["close"], self.atr_period)
        return out

    def entry_signal(self, frame: pd.DataFrame, i: int) -> bool:
        close = frame.at[i, "close"]
        trend = frame.at[i, "sma_trend"]
        lowest = frame.at[i, "lowest_close"]
        if not is_finite(close) or not is_finite(trend) or not is_finite(lowest):
            return False
        return float(close) > float(trend) and float(close) <= float(lowest)

    def signal_exit(self, frame: pd.DataFrame, i: int, position: Position) -> str | None:
        close = frame.at[i, "close"]
        highest = frame.at[i, "highest_close"]
        if is_finite(close) and is_finite(highest) and float(close) >= float(highest):
            return "signal"
        return None

    def risk_distance(self, frame, signal_index, entry_price, market) -> float | None:
        atr = frame.at[signal_index, "atr"]
        return lab_stop_distance(
            float(atr) if is_finite(atr) else float("nan"),
            entry_price,
            market,
            atr_mult=self.atr_mult,
            min_atr_mult=self.min_atr_mult,
            floor_tw=self.floor_pct_tw,
            floor_us=self.floor_pct_us,
        )

    def stops_enabled(self) -> bool:
        return self.use_stop

    def time_stop_sessions(self) -> int | None:
        return self.hold_sessions

    def fill_note(self) -> str:
        if self.entry_at == "signal_close":
            where = "This run fills at the signal close, which is the published assumption and not a fill you can count on."
        else:
            where = "This run buys at the next session's open, which is the fill the Lab can actually get."
        return where + " " + _exit_note(self.use_stop, self.hold_sessions, "a 7-day high")

    def describe(self) -> str:
        extra = _exit_sentence(self.use_stop, self.hold_sessions, self.atr_mult)
        return (
            f"T-D7, Double Seven. Buy when the close is above the {self.trend_period}-day "
            f"average and is the lowest close of the last {self.lookback} sessions. "
            f"Sell when the close is the highest close of the last {self.lookback} sessions. "
            f"{extra}"
        )


@dataclass
class FilteredIBS(Strategy):
    """T-IBS. A close near the low of the day, stretched below a range band.

    Entry, all of these at the close:
    * close above the 200-day average
    * close below (highest high of 10 days − 2.5 × the 25-day average range)
    * IBS below 0.30 (the close is in the bottom 30% of the day's range)

    Exit: the close is above the previous day's high.
    Lab stop and 5-session time stop are on by default, same as Double Seven.
    """

    trend_period: int = 200
    ibs_below: float = 0.30
    high_lookback: int = 10
    range_lookback: int = 25
    range_mult: float = 2.5
    atr_period: int = 14
    atr_mult: float = 2.0
    min_atr_mult: float = 1.0
    floor_pct_tw: float = 0.04
    floor_pct_us: float = 0.025
    use_stop: bool = True
    hold_sessions: int | None = 5
    entry_at: EntryTiming = "next_open"

    def __post_init__(self) -> None:
        _check_period("trend average", self.trend_period)
        _check_period("high lookback", self.high_lookback)
        _check_period("range lookback", self.range_lookback)
        _check_period("ATR period", self.atr_period)
        if not 0 < self.ibs_below <= 1:
            raise EngineError("The IBS threshold has to be between 0 and 1.")
        if self.range_mult <= 0:
            raise EngineError("The range multiple has to be positive.")
        if self.entry_at not in {"next_open", "signal_close"}:
            raise EngineError("IBS fills at the next open, or at the signal close.")
        _check_time_stop(self.hold_sessions, allow_off=True)

    name: str = "T-IBS"

    @property
    def entry_timing(self) -> EntryTiming:
        return self.entry_at

    def prepare(self, frame: pd.DataFrame) -> pd.DataFrame:
        out = frame.copy()
        out["sma_trend"] = sma(out["close"], self.trend_period)
        out["ibs"] = ibs(out["high"], out["low"], out["close"])
        out["prior_high"] = out["high"].shift(1)
        span = average_range(out["high"], out["low"], self.range_lookback)
        out["ibs_band"] = rolling_highest(out["high"], self.high_lookback) - self.range_mult * span
        out["atr"] = atr_wilder(out["high"], out["low"], out["close"], self.atr_period)
        return out

    def entry_signal(self, frame: pd.DataFrame, i: int) -> bool:
        close = frame.at[i, "close"]
        trend = frame.at[i, "sma_trend"]
        band = frame.at[i, "ibs_band"]
        strength = frame.at[i, "ibs"]
        if not all(is_finite(value) for value in (close, trend, band, strength)):
            return False
        return (
            float(close) > float(trend)
            and float(close) < float(band)
            and float(strength) < self.ibs_below
        )

    def signal_exit(self, frame: pd.DataFrame, i: int, position: Position) -> str | None:
        close = frame.at[i, "close"]
        prior = frame.at[i, "prior_high"]
        if is_finite(close) and is_finite(prior) and float(close) > float(prior):
            return "signal"
        return None

    def risk_distance(self, frame, signal_index, entry_price, market) -> float | None:
        atr = frame.at[signal_index, "atr"]
        return lab_stop_distance(
            float(atr) if is_finite(atr) else float("nan"),
            entry_price,
            market,
            atr_mult=self.atr_mult,
            min_atr_mult=self.min_atr_mult,
            floor_tw=self.floor_pct_tw,
            floor_us=self.floor_pct_us,
        )

    def stops_enabled(self) -> bool:
        return self.use_stop

    def time_stop_sessions(self) -> int | None:
        return self.hold_sessions

    def fill_note(self) -> str:
        if self.entry_at == "signal_close":
            where = "This run fills at the signal close (the published assumption)."
        else:
            where = "This run buys at the next session's open."
        return (
            where
            + " The average range in the entry band is the average of high minus low, "
            "not ATR. The stop is the close in Taiwan and an intraday stop in the US."
        )

    def describe(self) -> str:
        extra = _exit_sentence(self.use_stop, self.hold_sessions, self.atr_mult)
        return (
            f"T-IBS. Buy when the close is above the {self.trend_period}-day average, "
            f"below the highest high of {self.high_lookback} days minus "
            f"{self.range_mult:g} times the {self.range_lookback}-day average range, "
            f"and the close is in the bottom {self.ibs_below:.0%} of the day's range. "
            f"Sell when the close is above the previous day's high. {extra}"
        )


@dataclass
class TurnOfMonth(Strategy):
    """T-TOM. Long around the turn of the month, with a trend filter.

    Buy at the close of the second-to-last trading day of the month
    (day −2). Sell at the close of the third trading day of the next
    month (day +3), or on the Lab stop if that comes first.

    The days are counted on the bars in the file, not on a separate
    holiday calendar. A missing session (a holiday Yahoo did not return,
    or a gap in the download) shifts the count.

    The 200-day filter is on by default: no buy unless that day's close
    is above the average. The theory note does not have this filter.
    """

    trend_period: int = 200
    use_trend_filter: bool = True
    days_before: int = 2
    exit_day: int = 3
    atr_period: int = 14
    atr_mult: float = 2.0
    min_atr_mult: float = 1.0
    floor_pct_tw: float = 0.04
    floor_pct_us: float = 0.025
    use_stop: bool = True

    def __post_init__(self) -> None:
        _check_period("trend average", self.trend_period)
        if not 1 <= self.days_before <= 10:
            raise EngineError("Days before month-end has to be from 1 to 10.")
        if not 1 <= self.exit_day <= 10:
            raise EngineError("The exit day has to be from 1 to 10.")
        _check_period("ATR period", self.atr_period)
        self._exit_on: dict[int, int] = {}
        self._entry_rows: set[int] = set()

    name: str = "T-TOM"

    @property
    def entry_timing(self) -> EntryTiming:
        return "signal_close"

    def prepare(self, frame: pd.DataFrame) -> pd.DataFrame:
        out = frame.copy()
        out["sma_trend"] = sma(out["close"], self.trend_period)
        out["atr"] = atr_wilder(out["high"], out["low"], out["close"], self.atr_period)
        # Counted on the rows we actually have. Month boundaries follow
        # the calendar month of each bar's date.
        groups: dict[pd.Period, list[int]] = {}
        periods = pd.to_datetime(out["date"]).dt.to_period("M")
        for i, month in enumerate(periods):
            groups.setdefault(month, []).append(i)
        self._exit_on = {}
        self._entry_rows = set()
        ordered = sorted(groups)
        for month, nxt in zip(ordered, ordered[1:]):
            rows = groups[month]
            nxt_rows = groups[nxt]
            if len(rows) < self.days_before or not nxt_rows:
                continue
            entry_i = rows[-self.days_before]
            exit_i = nxt_rows[self.exit_day - 1] if len(nxt_rows) >= self.exit_day else nxt_rows[-1]
            self._entry_rows.add(entry_i)
            self._exit_on[entry_i] = exit_i
        return out

    def entry_signal(self, frame: pd.DataFrame, i: int) -> bool:
        if i not in self._entry_rows:
            return False
        if not self.use_trend_filter:
            return True
        close = frame.at[i, "close"]
        trend = frame.at[i, "sma_trend"]
        if not is_finite(close) or not is_finite(trend):
            return False
        return float(close) > float(trend)

    def signal_exit(self, frame: pd.DataFrame, i: int, position: Position) -> str | None:
        target = self._exit_on.get(position.signal_index)
        if target is not None and i == target:
            return "calendar"
        return None

    def risk_distance(self, frame, signal_index, entry_price, market) -> float | None:
        atr = frame.at[signal_index, "atr"]
        return lab_stop_distance(
            float(atr) if is_finite(atr) else float("nan"),
            entry_price,
            market,
            atr_mult=self.atr_mult,
            min_atr_mult=self.min_atr_mult,
            floor_tw=self.floor_pct_tw,
            floor_us=self.floor_pct_us,
        )

    def stops_enabled(self) -> bool:
        return self.use_stop

    def time_stop_sessions(self) -> int | None:
        # Day +3 is the time limit. A second, session-count stop would
        # fight the calendar, so there isn't one.
        return None

    def fill_note(self) -> str:
        return (
            "The turn-of-month dates are known before the session, so the "
            "buy is at the close of day −2 and the sell is at the close of "
            "day +3, counted on the trading days in this file. The stop is "
            "the close in Taiwan and an intraday stop in the US."
        )

    def describe(self) -> str:
        trend = (
            f"Only when that close is above the {self.trend_period}-day average "
            "(this filter is a v1 addition; the theory note does not have it)."
            if self.use_trend_filter
            else "The 200-day filter is off, matching the theory note."
        )
        stop = "The Lab stop is on." if self.use_stop else "The Lab stop is off."
        return (
            f"T-TOM. Buy at the close of the { _ordinal(self.days_before) }-to-last "
            f"trading day of the month. Sell at the close of trading day "
            f"{self.exit_day} of the next month, or on the stop. {trend} {stop}"
        )


def _exit_sentence(use_stop: bool, hold_sessions: int | None, atr_mult: float) -> str:
    """One sentence covering the Lab stop and the time stop, including when only one is on."""
    parts = []
    if use_stop:
        parts.append(f"a {atr_mult:g}×ATR Lab stop")
    if hold_sessions:
        parts.append(f"a time stop after {hold_sessions} sessions")
    if not parts:
        return (
            "No stop and no time stop (the published variant). "
            "R is still measured against the Lab stop distance."
        )
    return "Also exit on " + " and ".join(parts) + "."


def _exit_note(use_stop: bool, hold_sessions: int | None, only_exit: str) -> str:
    if use_stop and hold_sessions:
        return "The Lab stop and the time stop are on."
    if use_stop:
        return "The Lab stop is on. There is no time stop."
    if hold_sessions:
        return "The time stop is on. The price stop is off, and R still uses the Lab stop distance."
    return (
        f"The Lab stop and the time stop are off, so the only exit is {only_exit}. "
        "R is still measured against the Lab stop distance."
    )


def _ordinal(n: int) -> str:
    if n == 1:
        return "1st"
    if n == 2:
        return "2nd"
    if n == 3:
        return "3rd"
    return f"{n}th"


_OPS = {
    "<": lambda left, right: left < right,
    "<=": lambda left, right: left <= right,
    ">": lambda left, right: left > right,
    ">=": lambda left, right: left >= right,
}


class RuleStrategy(Strategy):
    """A rule the JSON checker has already accepted.

    The constructor runs the checker again, so a dict that skipped
    ``translate_rule`` still cannot smuggle in an unknown indicator.
    Comparisons read numbers out of columns. There is no expression
    language and no call to ``eval``.
    """

    def __init__(self, spec: dict):
        self.spec = validate_rule_spec(spec)
        if self.spec["entry_mode"] == "events":
            raise EngineError(
                "This rule buys on events. Add the event list and run it as an event rule. "
                "An indicator rule cannot do that."
            )
        self.name = str(self.spec["name"])

    @property
    def entry_timing(self) -> EntryTiming:
        return "next_limit"

    def prepare(self, frame: pd.DataFrame) -> pd.DataFrame:
        out = frame.copy()
        refs = []
        for comparison in self.spec["entry_all"] + self.spec["exit_any"]:
            refs.append(comparison["left"])
            refs.append(comparison["right"])
        stop = self.spec["stop"]
        if stop["mode"] == "atr":
            refs.append({"indicator": "atr", "period": stop["atr_period"]})
        for ref in refs:
            _ensure_column(out, ref)
        return out

    def entry_signal(self, frame: pd.DataFrame, i: int) -> bool:
        return all(_holds(frame, i, comparison) for comparison in self.spec["entry_all"])

    def signal_exit(self, frame: pd.DataFrame, i: int, position: Position) -> str | None:
        for comparison in self.spec["exit_any"]:
            if _holds(frame, i, comparison):
                return "signal"
        return None

    def risk_distance(self, frame, signal_index, entry_price, market) -> float | None:
        stop = self.spec["stop"]
        if stop["mode"] == "percent":
            distance = float(stop["percent"]) * entry_price
            if distance <= 0 or distance >= entry_price:
                return None
            return distance
        column = column_name({"indicator": "atr", "period": stop["atr_period"]})
        atr = frame.at[signal_index, column]
        if not is_finite(atr):
            return None
        floor = None
        if stop["use_lab_floor"]:
            floor = float(stop["floor_pct"]) if stop["floor_pct"] else None
        elif stop["floor_pct"]:
            floor = float(stop["floor_pct"])
        if floor is None and not stop["use_lab_floor"]:
            # No percent floor. lab_stop_distance always applies one, so
            # build the distance here from ATR alone.
            distance = max(stop["atr_mult"] * float(atr), stop["min_atr_mult"] * float(atr))
            if distance <= 0 or distance >= entry_price:
                return None
            return distance
        return lab_stop_distance(
            float(atr),
            entry_price,
            market,
            atr_mult=float(stop["atr_mult"]),
            min_atr_mult=float(stop["min_atr_mult"]),
            floor_pct=floor,
        )

    def time_stop_sessions(self) -> int | None:
        return int(self.spec["time_stop_sessions"])

    def profit_target(self, position: Position) -> float | None:
        percent = float(self.spec.get("take_profit_percent") or 0)
        if percent <= 0:
            return None
        return float(position.entry_price) * (1.0 + percent)

    def limit_price(self, frame, signal_index, market) -> float:
        # Same "no chasing" limit for every plain-English rule: the next
        # session, at the signal close. The market is unused on purpose;
        # the 0.5% US discount belongs to T-RSI2b, not to a sentence.
        del market
        return float(frame.at[signal_index, "close"])

    def fill_note(self) -> str:
        return (
            "This rule was checked against the list of allowed indicators "
            "and then run as data. The buy is a limit at the next session's "
            "open-or-better, priced at the signal close, and it is cancelled "
            "if that session never trades there. The engine does not run any "
            "code from the model."
        )

    def describe(self) -> str:
        from backtester.rules_dsl import explain_rule

        return explain_rule(self.spec)


def _ensure_column(frame: pd.DataFrame, ref: dict) -> None:
    """Add the column for one indicator reference, if it is not already there."""
    name = column_name(ref)
    if name is None or name in frame.columns:
        return
    kind = ref["indicator"]
    period = ref.get("period")
    if kind == "sma":
        frame[name] = sma(frame["close"], period)
    elif kind == "rsi":
        frame[name] = rsi_wilder(frame["close"], period)
    elif kind == "atr":
        frame[name] = atr_wilder(frame["high"], frame["low"], frame["close"], period)
    elif kind == "ibs":
        frame[name] = ibs(frame["high"], frame["low"], frame["close"])
    elif kind in {"bb_mid", "bb_upper", "bb_lower"}:
        mid, upper, lower = bollinger(frame["close"], period, float(ref["mult"]))
        frame[column_name({**ref, "indicator": "bb_mid"})] = mid
        frame[column_name({**ref, "indicator": "bb_upper"})] = upper
        frame[column_name({**ref, "indicator": "bb_lower"})] = lower
    elif kind == "highest_high":
        frame[name] = rolling_highest(frame["high"], period)
    elif kind == "lowest_low":
        frame[name] = rolling_lowest(frame["low"], period)
    elif kind == "highest_close":
        frame[name] = rolling_highest(frame["close"], period)
    elif kind == "lowest_close":
        frame[name] = rolling_lowest(frame["close"], period)
    elif kind == "avg_range":
        frame[name] = average_range(frame["high"], frame["low"], period)
    elif kind == "prior_high":
        frame[name] = frame["high"].shift(1)
    elif kind == "prior_low":
        frame[name] = frame["low"].shift(1)
    elif kind == "prior_close":
        frame[name] = frame["close"].shift(1)
    else:
        # validate_rule_spec would have rejected this. Raise rather than guess.
        raise EngineError(f"No column builder for {kind!r}.")


def _read(frame: pd.DataFrame, i: int, ref: dict) -> float | None:
    if ref["indicator"] == "number":
        return float(ref["value"])
    name = column_name(ref)
    if name is None or name not in frame.columns:
        return None
    value = frame.at[i, name]
    if not is_finite(value):
        return None
    return float(value)


def _holds(frame: pd.DataFrame, i: int, comparison: dict) -> bool:
    left = _read(frame, i, comparison["left"])
    right = _read(frame, i, comparison["right"])
    if left is None or right is None:
        return False
    return bool(_OPS[comparison["op"]](left, right))
