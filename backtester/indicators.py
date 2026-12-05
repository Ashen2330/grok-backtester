"""Price indicators used by the built-in rules and the JSON rule spec.

Everything here is a backward-looking function of the bars up to and
including today. Nothing reads a future row.

RSI and ATR use Welles Wilder's smoothing, which is the definition the
Lab rulebook asks for ("Wilder RSI"):

* the first value is a simple average of the first ``period`` inputs
* each later value is ``(previous * (period - 1) + today) / period``

The December 2025 Double Seven script used pandas' ``ewm`` instead.
After a 200-day warmup the two are very close; the SMA seed is the one
you can recompute by hand, so it is the one this app uses.

Bollinger bands use the population standard deviation (divide by N, not
N-1), which is what most charting screens do.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd


def sma(series: pd.Series, period: int) -> pd.Series:
    """Simple moving average. The first ``period - 1`` values are missing."""
    if period < 1:
        raise ValueError("SMA period must be at least 1.")
    return series.rolling(window=period, min_periods=period).mean()


def wilder_smooth(series: pd.Series, period: int) -> pd.Series:
    """Wilder smoothing. See the module docstring for the formula.

    Leading missing values are skipped, so an RSI change-series (whose
    first row is missing) still seeds on the first ``period`` real changes.
    """
    if period < 1:
        raise ValueError("Wilder period must be at least 1.")
    values = series.to_numpy(dtype=float)
    out = np.full(len(values), np.nan)
    finite = np.flatnonzero(np.isfinite(values))
    if len(finite) < period:
        return pd.Series(out, index=series.index)
    seed_at = finite[:period]
    prev = float(values[seed_at].mean())
    out[seed_at[-1]] = prev
    for i in range(int(seed_at[-1]) + 1, len(values)):
        current = values[i]
        if not np.isfinite(current):
            continue
        prev = (prev * (period - 1) + current) / period
        out[i] = prev
    return pd.Series(out, index=series.index)


def rsi_wilder(close: pd.Series, period: int = 2) -> pd.Series:
    """Wilder RSI.

    100 means every recent change was up, 0 means every recent change was
    down. A stretch of identical closes (no gain and no loss) is 50.
    """
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = wilder_smooth(gain, period)
    avg_loss = wilder_smooth(loss, period)
    rs = avg_gain / avg_loss
    rsi = 100.0 - (100.0 / (1.0 + rs))
    # A zero average loss with a positive average gain is a perfect rise.
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100.0)
    rsi = rsi.mask((avg_loss == 0) & (avg_gain == 0), 50.0)
    return rsi


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """True range: the widest of today's range and the two gaps from yesterday's close."""
    prev_close = close.shift(1)
    parts = pd.concat(
        [
            (high - low),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    )
    # skipna=True lets the first bar, which has no previous close, fall back
    # to high - low instead of becoming missing.
    return parts.max(axis=1, skipna=True)


def atr_wilder(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14
) -> pd.Series:
    """Wilder average true range."""
    return wilder_smooth(true_range(high, low, close), period)


def ibs(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """Internal bar strength: where the close sits inside the day's range.

    0 means the close is the low, 1 means the close is the high.
    A bar with no range (high == low) is missing, not zero, so a rule
    that wants a low IBS does not fire on a do-nothing bar.
    """
    span = high - low
    value = (close - low) / span.where(span > 0)
    return value


def bollinger(
    close: pd.Series, period: int = 20, mult: float = 2.0
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Middle, upper, and lower Bollinger bands.

    Middle is the simple average. The bands sit ``mult`` population
    standard deviations above and below it.
    """
    if period < 2:
        raise ValueError("Bollinger period must be at least 2.")
    mid = sma(close, period)
    std = close.rolling(window=period, min_periods=period).std(ddof=0)
    return mid, mid + mult * std, mid - mult * std


def rolling_highest(series: pd.Series, period: int) -> pd.Series:
    """Highest value of the last ``period`` bars, including today."""
    return series.rolling(window=period, min_periods=period).max()


def rolling_lowest(series: pd.Series, period: int) -> pd.Series:
    """Lowest value of the last ``period`` bars, including today."""
    return series.rolling(window=period, min_periods=period).min()


def average_range(high: pd.Series, low: pd.Series, period: int) -> pd.Series:
    """Average of (high - low) over the last ``period`` bars.

    This is the "25-day average range" in the filtered IBS rule. It is
    not ATR: gaps from the previous close are ignored, on purpose, so the
    number matches the December 2025 IBS backtest.
    """
    return (high - low).rolling(window=period, min_periods=period).mean()


def is_finite(value: object) -> bool:
    """True when ``value`` is a real number. Missing indicators are not."""
    if value is None or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
