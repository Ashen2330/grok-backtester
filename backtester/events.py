"""Event dates as a buy signal.

A price rule looks at the close. An event rule looks at a list of moments
that happened outside the price file: a post, a filing, a date the user
typed. Each moment is turned into one session open, and the engine buys
that open with the usual fees.

Calendar
--------
Timestamps are UTC unless they carry an offset or the row names a
timezone. They are then read in the exchange zone: US/Eastern
(``America/New_York``) for a US ticker, ``Asia/Taipei`` for ``.TW`` and
``.TWO``. ``US/Eastern`` is accepted as a name even on systems whose
timezone database only ships the modern key.

The buy is the first session open strictly after that moment, plus any
extra delay the user asked for (the default delay is zero).

* During the cash session the open has already happened, so the first
  later open is the next session. US cash hours are 9:30 to 16:00 New
  York time. Taiwan cash hours are 9:00 to 13:30 Taipei time. The close
  itself is not inside the session: an event at 16:00 or at 13:30 rolls
  forward.
* Before the open, the first later open is that same session.
* After the close, on a weekend, or on a date with no bar, the next open
  in the file is the one that is used. This app does not keep a holiday
  calendar. A holiday is a weekday the price file does not contain.

A date with no time is midnight UTC. Midnight UTC is still before the
cash open in both New York and Taipei, so a trading-day date enters that
session.

One position at a time. A new event is ignored while a trade is open and
on the session that trade exits. Several events that map to the same
session become one entry, and the earliest event is kept. Nothing is
queued for after the exit.

The default exit, used by the Event dates controls and by a plain-English
event rule that does not name its own numbers, is an 8% stop-loss, a 15%
take-profit, and a maximum hold of 20 trading days. A trade cannot stay
open past that hold. On a US bar where the stop and the target both
trade, the stop is filled. Taiwan checks both on the close.

Fewer than 10 closed trades is not a statistically meaningful sample.
The page says so.

This module does not call X, Yahoo, or any other network. The script
``scripts/fetch_x_events.py`` is the only piece that talks to X, and only
when someone runs it.
"""

from __future__ import annotations

import bisect
import csv
import io
import math
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd

from backtester.engine import EngineError, EntryTiming, Strategy, Position


class EventError(ValueError):
    """A date list the page can show as a message."""


# Cash session [open, close). The close clock time is not inside the session.
_OPEN = {"US": (9, 30), "TW": (9, 0)}
_CLOSE = {"US": (16, 0), "TW": (13, 30)}

# Legacy names that some timezone databases omit (Ubuntu ships them in
# tzdata-legacy). America/New_York is US/Eastern, including daylight time.
_ZONE_ALIASES = {
    "US/EASTERN": "America/New_York",
    "US/EAST": "America/New_York",
    "EASTERN": "America/New_York",
    "AMERICA/NEW_YORK": "America/New_York",
    "ASIA/TAIPEI": "Asia/Taipei",
    "TAIPEI": "Asia/Taipei",
    "UTC": "UTC",
    "GMT": "UTC",
    "Z": "UTC",
}

DEFAULT_STOP_PCT = 0.08
DEFAULT_TAKE_PROFIT_PCT = 0.15
DEFAULT_HOLD_SESSIONS = 20
SMALL_SAMPLE_TRADES = 10
MAX_EVENTS = 5000
MAX_LABEL = 200

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_STAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?$",
    re.IGNORECASE,
)

_DATE_COLUMNS = ("date", "timestamp", "timestamp_utc", "datetime", "time", "created_at", "event_time")
_LABEL_COLUMNS = ("label", "text", "name", "title")
_VALUE_COLUMNS = ("value", "views", "impressions", "impression_count")
_TZ_COLUMNS = ("timezone", "tz", "time_zone")


def exchange_zone_name(market: str) -> str:
    """IANA zone for a market. US/Eastern is ``America/New_York``."""
    if market == "TW":
        return "Asia/Taipei"
    if market == "US":
        return "America/New_York"
    raise EventError(f"No exchange timezone for market {market!r}.")


def exchange_zone(market: str) -> ZoneInfo:
    return ZoneInfo(exchange_zone_name(market))


def resolve_zone_name(name: str) -> str:
    """Return an IANA name, accepting ``US/Eastern`` as ``America/New_York``."""
    text = str(name).strip()
    if not text:
        raise EventError("A timezone name is empty.")
    key = _ZONE_ALIASES.get(text.upper(), text)
    try:
        ZoneInfo(key)
    except ZoneInfoNotFoundError as exc:
        raise EventError(
            f"Unknown timezone {text!r}. Use an IANA name such as America/New_York "
            "or Asia/Taipei, or put an offset on the timestamp."
        ) from exc
    return key


def session_open(day, market: str) -> pd.Timestamp:
    """The cash open of one exchange session, timezone-aware."""
    hours, minutes = _OPEN[market]
    stamp = pd.Timestamp(day)
    if stamp.tzinfo is not None:
        stamp = stamp.tz_localize(None)
    clock = stamp.normalize() + pd.Timedelta(hours=hours, minutes=minutes)
    return clock.tz_localize(exchange_zone(market))


def trading_sessions(dates) -> pd.DatetimeIndex:
    """Unique exchange calendar dates from a price file, naive midnights, sorted."""
    stamps = pd.to_datetime(pd.Index(list(dates) if not isinstance(dates, pd.Index) else dates))
    if getattr(stamps, "tz", None) is not None:
        stamps = stamps.tz_convert("UTC").tz_localize(None)
    normalized = pd.DatetimeIndex(pd.DatetimeIndex(stamps).normalize())
    return pd.DatetimeIndex(sorted(set(normalized)))


def map_event(event_time, sessions: pd.DatetimeIndex, market: str, delay: int = 0) -> pd.Timestamp | None:
    """Entry session for one event, or None if the file has no open left.

    The entry is the first session whose open is strictly after the event,
    then ``delay`` further sessions. See the module note for how that lines
    up with market hours, weekends, and holidays.
    """
    if delay < 0:
        raise EventError("The extra delay cannot be negative.")
    if len(sessions) == 0:
        return None
    event = _as_utc(event_time)
    local = event.tz_convert(exchange_zone(market))
    opens = [session_open(day, market).value for day in sessions]
    index = bisect.bisect_right(opens, local.value)
    index += int(delay)
    if index >= len(sessions):
        return None
    return pd.Timestamp(sessions[index]).normalize()


def mapping_note(market: str) -> str:
    """The calendar rule, in the words the page shows."""
    if market == "TW":
        clock = "Asia/Taipei"
        hours = "9:00 to 13:30 Taipei time"
        close_at = "13:30"
    else:
        clock = "US/Eastern (America/New_York)"
        hours = "9:30 to 16:00 New York time"
        close_at = "16:00"
    return (
        f"Timestamps are read as UTC unless they include an offset (or a Z) or the row names a timezone. "
        f"They are converted to {clock}. "
        f"The cash session is {hours}. An event at {close_at} is already after the session. "
        f"You buy the first session open strictly after the event. "
        f"An event during market hours therefore enters at the next session's open. "
        f"An event before the open enters at that session's open. "
        f"An event after the close, on a weekend, or on a holiday rolls forward to the next session's open. "
        f"A holiday here is a date with no bar in the file. "
        f"A date with no time is midnight UTC, which is still before the cash open in both New York and Taipei, "
        f"so that calendar date is used when it is a trading day. "
        f"One position at a time. A new event is ignored while a trade is open and on the session that trade exits. "
        f"If several events map to the same session, the earliest is kept and the others are dropped. "
        f"The default exit is an 8% stop-loss, a 15% take-profit, and a maximum hold of 20 trading days. "
        f"All three are adjustable. "
        f"Fees are the usual schedule for this market. "
        f"The fill is the session open, not the price at the moment of the event, "
        f"and there is no extra slippage percentage on top of that."
    )


def small_sample_note(trades: int) -> str | None:
    """A warning when an event study has fewer than 10 closed trades."""
    count = int(trades)
    if count >= SMALL_SAMPLE_TRADES:
        return None
    noun = "trade" if count == 1 else "trades"
    return (
        f"{count} closed {noun} from these events. "
        "Fewer than 10 trades: the results aren't statistically meaningful."
    )


def preview_frame(events: pd.DataFrame, market: str) -> pd.DataFrame:
    """Parsed events in UTC and in the exchange zone, for the page."""
    if events is None or len(events) == 0:
        return pd.DataFrame(columns=["time_utc", "time_exchange", "label", "value"])
    local = events["time_utc"].dt.tz_convert(exchange_zone(market))
    return pd.DataFrame(
        {
            "time_utc": events["time_utc"].map(lambda stamp: stamp.strftime("%Y-%m-%d %H:%M")),
            "time_exchange": local.map(lambda stamp: stamp.strftime("%Y-%m-%d %H:%M")),
            "label": events["label"].astype(str),
            "value": events["value"],
        }
    )


def empty_events() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "time_utc": pd.Series(dtype="datetime64[ns, UTC]"),
            "label": pd.Series(dtype="object"),
            "value": pd.Series(dtype="float64"),
        }
    )


def parse_events(*, csv_text: str | None = None, pasted: str | None = None) -> tuple[pd.DataFrame, list[str]]:
    """Read a CSV and a paste box into ``time_utc``, ``label``, ``value``.

    The same timestamp is kept once. CSV rows win over a pasted duplicate.
    A bad row is a warning, not a failed upload, unless the CSV has no
    date column at all.
    """
    warnings: list[str] = []
    frames: list[pd.DataFrame] = []
    if csv_text and str(csv_text).strip():
        frames.append(_parse_csv(str(csv_text).lstrip("\ufeff"), warnings))
    if pasted and str(pasted).strip():
        frames.append(_parse_paste(str(pasted), warnings))
    if not frames:
        return empty_events(), warnings
    combined = pd.concat(frames, ignore_index=True)
    combined = combined.dropna(subset=["time_utc"]).sort_values("time_utc", kind="mergesort")
    before = len(combined)
    combined = combined.drop_duplicates("time_utc", keep="first")
    dropped = before - len(combined)
    if dropped:
        warnings.append(f"{dropped} duplicate timestamp(s) were dropped. The earliest row in the file is kept.")
    combined = combined.reset_index(drop=True)
    if len(combined) > MAX_EVENTS:
        raise EventError(
            f"This app reads at most {MAX_EVENTS} events at once. This list has {len(combined)}."
        )
    if combined.empty and csv_text and str(csv_text).strip() and not any("Skipped" in item for item in warnings):
        warnings.append("The CSV has headers but no event rows.")
    return combined, warnings


class EventStrategy(Strategy):
    """Buy the mapped session open after each event. One position at a time.

    Exits are a percent stop, an optional percent take-profit, and a
    maximum hold. There is no indicator exit. ``prepare`` only reads the
    calendar of dates already in the file. It does not read future prices.
    """

    event_driven = True
    events: pd.DataFrame
    market: str
    stop_pct: float
    take_profit_pct: float | None
    hold_sessions: int
    delay_sessions: int
    name: str

    def __init__(
        self,
        events: pd.DataFrame,
        market: str,
        stop_pct: float = DEFAULT_STOP_PCT,
        take_profit_pct: float | None = DEFAULT_TAKE_PROFIT_PCT,
        hold_sessions: int = DEFAULT_HOLD_SESSIONS,
        delay_sessions: int = 0,
        name: str = "Event dates",
    ):
        self.events = _require_event_frame(events)
        self.market = market
        self.stop_pct = float(stop_pct)
        self.take_profit_pct = None if take_profit_pct in (None, 0, 0.0) else float(take_profit_pct)
        self.hold_sessions = int(hold_sessions)
        self.delay_sessions = int(delay_sessions)
        self.name = name or "Event dates"
        self._by_session: dict[pd.Timestamp, dict] = {}
        self.event_log: pd.DataFrame | None = None
        self._check()

    @classmethod
    def from_spec(cls, spec: dict, events: pd.DataFrame, market: str) -> EventStrategy:
        """Build the strategy from a spec the JSON checker has already accepted."""
        from backtester.rules_dsl import validate_rule_spec

        checked = validate_rule_spec(spec)
        if checked["entry_mode"] != "events":
            raise EngineError("This rule is not an event rule.")
        if checked["stop"]["mode"] != "percent":
            raise EngineError("An event rule uses a percent stop.")
        take_profit = float(checked["take_profit_percent"])
        return cls(
            events=events,
            market=market,
            stop_pct=float(checked["stop"]["percent"]),
            take_profit_pct=take_profit if take_profit > 0 else None,
            hold_sessions=int(checked["time_stop_sessions"]),
            delay_sessions=int(checked["event_delay_sessions"]),
            name=str(checked["name"]),
        )

    def _check(self) -> None:
        if self.market not in {"TW", "US"}:
            raise EngineError("Market must be TW or US.")
        if isinstance(self.hold_sessions, bool) or not 1 <= self.hold_sessions <= 252:
            raise EngineError("The maximum hold has to be between 1 and 252 trading days.")
        if isinstance(self.delay_sessions, bool) or not 0 <= self.delay_sessions <= 20:
            raise EngineError("The extra delay has to be between 0 and 20 sessions.")
        if not 0.005 <= self.stop_pct <= 0.5:
            raise EngineError("The stop has to be between 0.5% and 50%.")
        if self.take_profit_pct is not None and not 0.005 <= self.take_profit_pct <= 2:
            raise EngineError("The take-profit has to be between 0.5% and 200%, or off.")

    @property
    def entry_timing(self) -> EntryTiming:
        return "this_open"

    def prepare(self, frame: pd.DataFrame) -> pd.DataFrame:
        sessions = trading_sessions(frame["date"])
        zone = exchange_zone(self.market)
        claimed: dict[pd.Timestamp, dict] = {}
        rows: list[dict] = []
        ordered = self.events.sort_values("time_utc", kind="mergesort")
        for record in ordered.itertuples(index=False):
            when = pd.Timestamp(record.time_utc)
            entry = map_event(when, sessions, self.market, self.delay_sessions)
            local = when.tz_convert(zone)
            label = str(record.label or "")
            value = _clean_value(record.value)
            status = "scheduled"
            if entry is None:
                status = "no_session"
            elif entry in claimed:
                status = "coalesced"
            else:
                claimed[entry] = {
                    "event_time": local.isoformat(timespec="minutes"),
                    "event_label": label,
                    "event_value": value,
                }
            rows.append(
                {
                    "time_utc": when.tz_convert("UTC").isoformat(timespec="minutes"),
                    "time_local": local.isoformat(timespec="minutes"),
                    "label": label,
                    "value": value if value is not None else float("nan"),
                    "entry_session": entry if entry is not None else pd.NaT,
                    "status": status,
                }
            )
        self._by_session = claimed
        self.event_log = pd.DataFrame(rows)
        return frame

    def entry_signal(self, frame: pd.DataFrame, i: int) -> bool:
        return _session_day(frame.at[i, "date"]) in self._by_session

    def entry_note(self, frame, signal_index) -> dict:
        return dict(self._by_session.get(_session_day(frame.at[signal_index, "date"]), {}))

    def risk_distance(self, frame, signal_index, entry_price, market) -> float | None:
        del frame, signal_index, market
        distance = self.stop_pct * float(entry_price)
        if distance <= 0 or distance >= float(entry_price):
            return None
        return distance

    def profit_target(self, position: Position) -> float | None:
        if not self.take_profit_pct:
            return None
        return float(position.entry_price) * (1.0 + self.take_profit_pct)

    def time_stop_sessions(self) -> int | None:
        return self.hold_sessions

    def signal_exit(self, frame, i, position):
        del frame, i, position
        return None

    def finalize(self, trades, trade_start, last_date) -> None:
        """Label each scheduled event taken, ignored, or outside the window.

        Called after the engine has the trades. The engine already refused
        the entries; this only describes them for the table and the chart.
        """
        log = self.event_log
        if log is None or log.empty:
            return
        start = _session_day(trade_start)
        last = _session_day(last_date)
        taken: set[pd.Timestamp] = set()
        intervals: list[tuple[pd.Timestamp, pd.Timestamp]] = []
        for trade in trades:
            entry = _session_day(trade.entry_date)
            taken.add(entry)
            end = last if trade.exit_date is None else _session_day(trade.exit_date)
            intervals.append((entry, end))
        statuses: list[str] = []
        for record in log.itertuples(index=False):
            status = record.status
            if status == "scheduled":
                day = _session_day(record.entry_session)
                if day in taken:
                    status = "taken"
                elif day < start:
                    status = "outside_window"
                elif any(left <= day <= right for left, right in intervals):
                    status = "ignored_while_open"
                else:
                    status = "not_filled"
            statuses.append(status)
        updated = log.copy()
        updated["status"] = statuses
        self.event_log = updated

    def fill_note(self) -> str:
        return (
            "The order is the open of the mapped session. Nothing is sold on that day. "
            "In the US the stop and the take-profit can fill during a later session, "
            "at that price, or at the open if the session gaps through it. "
            "In Taiwan they are checked on the close, and a wick does not count. "
            "If the stop and the take-profit are both touched on the same US bar, the stop is filled. "
            "Fees are the usual schedule for this market. "
            "There is no extra slippage percentage: the fill is the session open, "
            "not the price at the moment of the event."
        )

    def describe(self) -> str:
        if self.delay_sessions == 0:
            when = "Buy at the first session open after each event."
        else:
            when = (
                f"Buy {self.delay_sessions} trading session(s) after the first open that follows each event."
            )
        target = (
            "no take-profit"
            if not self.take_profit_pct
            else f"a take-profit {self.take_profit_pct:.1%} above the entry"
        )
        return (
            f"{self.name}. {when} "
            f"Sell at the first of: a stop {self.stop_pct:.1%} below the entry, {target}, "
            f"or {self.hold_sessions} trading sessions. "
            "One position at a time. A new event is ignored while a trade is open and on the session that trade exits. "
            "If several events map to the same session, the earliest is kept. "
            "Timestamps are UTC unless a timezone is given, then converted to the exchange timezone "
            "(US/Eastern for a US ticker, Asia/Taipei for .TW)."
        )


def _parse_csv(text: str, warnings: list[str]) -> pd.DataFrame:
    try:
        raw = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
    except pd.errors.ParserError as exc:
        raise EventError(f"That CSV could not be read. {exc}") from exc
    if raw.shape[1] == 0:
        raise EventError("That CSV is empty.")
    lookup = {_column_key(column): column for column in raw.columns}
    date_column = _first(lookup, _DATE_COLUMNS)
    if date_column is None:
        known = ", ".join(_DATE_COLUMNS)
        raise EventError(f"The CSV needs a date column. Use one of: {known}.")
    label_column = _first(lookup, _LABEL_COLUMNS)
    value_column = _first(lookup, _VALUE_COLUMNS)
    zone_column = _first(lookup, _TZ_COLUMNS)
    rows: list[dict] = []
    for number, row in enumerate(raw.itertuples(index=False), start=2):
        by_name = dict(zip(raw.columns, row))
        try:
            parsed = _row_from_strings(
                by_name.get(date_column, ""),
                by_name.get(label_column, "") if label_column else "",
                by_name.get(value_column, "") if value_column else "",
                by_name.get(zone_column, "") if zone_column else "",
            )
        except EventError as exc:
            warnings.append(f"Skipped CSV row {number}: {exc}")
            continue
        if parsed is not None:
            rows.append(parsed)
    return _frame_from_rows(rows)


def _parse_paste(text: str, warnings: list[str]) -> pd.DataFrame:
    rows: list[dict] = []
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        try:
            fields = next(csv.reader([stripped]))
        except csv.Error as exc:
            warnings.append(f"Skipped pasted line {number}: {exc}")
            continue
        fields = [field.strip() for field in fields]
        if not any(fields):
            continue
        if len(fields) > 3:
            warnings.append(
                f"Skipped pasted line {number}: use date, or date, label, or date, label, value."
            )
            continue
        while len(fields) < 3:
            fields.append("")
        try:
            parsed = _row_from_strings(fields[0], fields[1], fields[2], "")
        except EventError as exc:
            warnings.append(f"Skipped pasted line {number}: {exc}")
            continue
        if parsed is not None:
            rows.append(parsed)
    return _frame_from_rows(rows)


def _row_from_strings(when: str, label: str, value: str, zone: str) -> dict | None:
    when_text = str(when).strip()
    if not when_text:
        return None
    label_text = " ".join(str(label).split())
    if len(label_text) > MAX_LABEL:
        label_text = label_text[: MAX_LABEL - 3] + "..."
    zone_text = str(zone).strip()
    return {
        "time_utc": _parse_time(when_text, zone_text or None),
        "label": label_text,
        "value": _parse_value(str(value)),
    }


def _parse_time(text: str, zone_hint: str | None) -> pd.Timestamp:
    if not (_DATE_RE.match(text) or _STAMP_RE.match(text)):
        raise EventError(
            f"{text!r} is not a date this app reads. Use YYYY-MM-DD or an ISO timestamp such as 2024-06-13T20:15:00Z."
        )
    stamp = pd.to_datetime(text, utc=False)
    if not isinstance(stamp, pd.Timestamp):
        stamp = pd.Timestamp(stamp)
    if stamp.tzinfo is None:
        if zone_hint:
            stamp = stamp.tz_localize(resolve_zone_name(zone_hint))
        else:
            stamp = stamp.tz_localize("UTC")
    return stamp.tz_convert("UTC")


def _parse_value(text: str) -> float:
    cleaned = text.strip()
    if not cleaned:
        return float("nan")
    cleaned = cleaned.replace(",", "").replace("_", "")
    try:
        number = float(cleaned)
    except ValueError as exc:
        raise EventError(f"the value {text!r} is not a number.") from exc
    if not math.isfinite(number):
        raise EventError(f"the value {text!r} is not a finite number.")
    return number


def _frame_from_rows(rows: list[dict]) -> pd.DataFrame:
    if not rows:
        return empty_events()
    frame = pd.DataFrame(rows)
    frame["time_utc"] = pd.to_datetime(frame["time_utc"], utc=True)
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
    return frame.loc[:, ["time_utc", "label", "value"]].reset_index(drop=True)


def _require_event_frame(events: pd.DataFrame) -> pd.DataFrame:
    if events is None:
        return empty_events()
    if not isinstance(events, pd.DataFrame):
        raise EngineError("Events have to be a table with time_utc, label, and value.")
    missing = {"time_utc", "label", "value"} - set(events.columns)
    if missing:
        raise EngineError(f"Events are missing {', '.join(sorted(missing))}.")
    frame = events.loc[:, ["time_utc", "label", "value"]].copy()
    frame["time_utc"] = pd.to_datetime(frame["time_utc"], utc=True)
    frame["label"] = frame["label"].fillna("").astype(str)
    frame["value"] = pd.to_numeric(frame["value"], errors="coerce")
    return frame.reset_index(drop=True)


def _as_utc(value) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        return stamp.tz_localize("UTC")
    return stamp.tz_convert("UTC")


def _session_day(value) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is not None:
        stamp = stamp.tz_localize(None)
    return stamp.normalize()


def _clean_value(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _column_key(name: str) -> str:
    return str(name).strip().lower().replace(" ", "_")


def _first(lookup: dict[str, str], names: tuple[str, ...]) -> str | None:
    for name in names:
        if name in lookup:
            return lookup[name]
    return None
