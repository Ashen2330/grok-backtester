"""Daily bars from Yahoo Finance, plus the small amount of ticker logic.

Taiwan symbols on Yahoo end in ``.TW`` (listed) or ``.TWO`` (Taipei OTC).
A bare number such as ``2330`` is read as ``2330.TW``. Typing ``6488.TWO``
still works; the app does not guess the OTC suffix, because most of the
Lab's names (0050, 2330) are on the TWSE.

The download itself is not cached here. ``app.py`` wraps
:func:`fetch_daily_bars` in ``st.cache_data``. Tests call this module
directly and never have to talk to Streamlit.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime

import pandas as pd

# Yahoo's library is chatty on a normal download. The page shows its own errors.
logging.getLogger("yfinance").setLevel(logging.ERROR)


class DataError(ValueError):
    """A ticker or a download the app should show as a message, not a traceback."""


# Letters, digits, a single dot, and a dash (BRK-B). Nothing else, so a
# pasted sentence cannot be sent on to Yahoo as a symbol.
_TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,14}$")

# Columns the engine is allowed to assume, in this order.
PRICE_COLUMNS = ("date", "open", "high", "low", "close", "volume")


def normalize_ticker(raw: str) -> str:
    """Return the Yahoo symbol for something a person typed.

    ``2330`` and ``2330.tw`` both become ``2330.TW``. ``spy`` becomes ``SPY``.
    """
    if raw is None:
        raise DataError("Enter a ticker, for example 0050.TW, 2330, or SPY.")
    text = str(raw).strip().upper()
    # A space in the middle is a sentence, not a symbol. Leading and trailing
    # spaces are already gone. "BRK B" is not how Yahoo writes BRK-B.
    if any(character.isspace() for character in text):
        raise DataError(
            f"'{raw}' is not a ticker this app can request. Try 0050.TW, 2330, or SPY."
        )
    if text.isdigit() and 4 <= len(text) <= 6:
        text = text + ".TW"
    if not text or not _TICKER.match(text) or ".." in text or text.endswith("."):
        raise DataError(
            f"'{raw}' is not a ticker this app can request. "
            "Try 0050.TW, 2330, or SPY."
        )
    return text


def detect_market(ticker: str) -> str:
    """``TW`` for a Taiwan symbol, ``US`` for everything else.

    The cost model and the stop rule both depend on this. A US stock is
    the default because Yahoo's US symbols have no country suffix.
    """
    symbol = normalize_ticker(ticker)
    if symbol.endswith(".TW") or symbol.endswith(".TWO"):
        return "TW"
    return "US"


def is_tw_etf(ticker: str) -> bool:
    """True when the code looks like a Taiwan ETF (0050, 0056, 00878, ...).

    TWSE and TPEx ETF codes start with ``00``. A normal stock code does
    not (2330, 2317). This is a convention, not a lookup table, and the
    sidebar can override it when it is wrong.
    """
    symbol = normalize_ticker(ticker)
    if detect_market(symbol) != "TW":
        return False
    code = symbol.split(".", 1)[0]
    return code.startswith("00")


def warmup_calendar_days(longest_period: int) -> int:
    """How many calendar days to load before the test window.

    A 200-day average needs 200 trading sessions, which is roughly
    200 * 7/5 calendar days, plus a cushion for holidays. The extra bars
    are used only to warm the indicators. They are not part of the test.
    """
    period = max(int(longest_period), 1)
    return int(period * 7 / 5) + 45


def standardize_bars(frame: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """Turn a Yahoo table into ``date, open, high, low, close, volume``.

    Rows with missing prices, a high below the low, or a non-positive
    price are dropped. Dates are timezone-naive midnights in the exchange's
    own calendar date (we do not convert Taiwan midnight to the previous
    UTC date).
    """
    if frame is None or len(frame) == 0:
        raise DataError(
            f"Yahoo Finance returned no daily bars for {ticker}. "
            "Check the symbol. Taiwan stocks need .TW "
            "(a bare number like 2330 is completed for you)."
        )
    out = frame.copy()
    if isinstance(out.columns, pd.MultiIndex):
        flattened = None
        for level in range(out.columns.nlevels):
            names = [str(value).strip().lower() for value in out.columns.get_level_values(level)]
            if "open" in names and "close" in names:
                flattened = out.columns.get_level_values(level)
                break
        out.columns = flattened if flattened is not None else out.columns.get_level_values(0)
    out.columns = [str(column).strip().lower() for column in out.columns]
    out = out.loc[:, ~pd.Index(out.columns).duplicated()]
    needed = ("open", "high", "low", "close")
    missing = [name for name in needed if name not in out.columns]
    if missing:
        raise DataError(
            f"The download for {ticker} has no {', '.join(missing)} column."
        )
    if "volume" not in out.columns:
        out["volume"] = 0.0
    out = out.loc[:, ["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="coerce")
    out["date"] = _index_dates(frame.index)
    out = out.dropna(subset=["date", "open", "high", "low", "close"])
    ok = (
        (out["high"] >= out["low"])
        & (out["open"] > 0)
        & (out["high"] > 0)
        & (out["low"] > 0)
        & (out["close"] > 0)
    )
    out = out.loc[ok, ["date", "open", "high", "low", "close", "volume"]]
    out = out.sort_values("date").drop_duplicates("date", keep="last").reset_index(drop=True)
    if out.empty:
        raise DataError(
            f"Yahoo Finance had rows for {ticker}, but none of them were usable prices."
        )
    return out


def _index_dates(index: pd.Index) -> pd.Series:
    """Calendar dates from a Yahoo index, keeping the exchange-local day."""
    stamps = pd.to_datetime(index)
    if getattr(stamps, "tz", None) is not None:
        # Stay in the timezone Yahoo already used, then drop it. Converting
        # to UTC first would move a Taiwan midnight back to the previous day.
        stamps = stamps.tz_localize(None)
    normalized = pd.DatetimeIndex(stamps).normalize()
    return pd.Series(normalized, index=index)


def fetch_daily_bars(
    ticker: str,
    start: date | datetime | str,
    end: date | datetime | str,
) -> pd.DataFrame:
    """Download daily bars from Yahoo Finance.

    ``end`` is inclusive here (the last day you want). Yahoo's own API
    treats the end date as exclusive, so this function adds one day
    before asking.

    Prices are split- and dividend-adjusted (``auto_adjust=True``). A
    split then does not look like a crash. Cash dividends are not a
    separate credit; they are baked into the price path. That matters
    for a high-dividend ETF and is listed under limitations in the README.
    """
    symbol = normalize_ticker(ticker)
    start_ts = pd.Timestamp(start)
    # Yahoo's `end` is exclusive. Adding a day makes the user's end date count.
    end_ts = pd.Timestamp(end) + pd.Timedelta(days=1)
    if end_ts <= start_ts:
        raise DataError("The end date has to be after the start date.")

    import yfinance as yf

    last_error: Exception | None = None
    history = None
    for attempt in range(2):
        try:
            history = yf.Ticker(symbol).history(
                start=start_ts.strftime("%Y-%m-%d"),
                end=end_ts.strftime("%Y-%m-%d"),
                interval="1d",
                auto_adjust=True,
                actions=False,
                # repair=True pulls in SciPy. Liquid names (0050, 2330, SPY)
                # do not need that pass, and skipping it keeps the install smaller.
                repair=False,
            )
            break
        except Exception as exc:  # yfinance raises several different types
            last_error = exc
            if attempt == 0:
                time.sleep(1.2)
    if history is None:
        raise DataError(f"Could not download {symbol} from Yahoo Finance ({last_error}).")
    try:
        return standardize_bars(history, symbol)
    except DataError:
        raise
    except Exception as exc:
        raise DataError(f"Could not read the download for {symbol} ({exc}).") from exc
