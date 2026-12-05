"""RSI, ATR, SMA, and IBS against values computed by hand."""

import math

import pandas as pd
import pytest

from backtester.indicators import atr_wilder, ibs, rsi_wilder, sma


def test_sma_is_the_mean_of_the_window():
    result = sma(pd.Series([1.0, 2.0, 3.0, 4.0]), 3)
    assert math.isnan(result.iloc[0]) and math.isnan(result.iloc[1])
    assert result.iloc[2] == pytest.approx(2.0)
    assert result.iloc[3] == pytest.approx(3.0)


def test_ibs_sits_inside_the_day_and_is_missing_on_a_flat_bar():
    strength = ibs(pd.Series([10.0, 5.0]), pd.Series([8.0, 5.0]), pd.Series([8.2, 5.0]))
    # (8.2 - 8) / (10 - 8) = 0.1. A bar with no range is missing, not zero.
    assert strength.iloc[0] == pytest.approx(0.1)
    assert math.isnan(strength.iloc[1])


def test_wilder_rsi_matches_a_hand_update():
    # Changes: +1 five times, then -3, -3, -3.
    # Seed at the second change (period 2) is a pure rise, RSI 100.
    # The last three losses pull RSI under 5. The arithmetic is in the comment.
    close = pd.Series([10, 11, 12, 13, 14, 15, 12, 9, 6], dtype=float)
    result = rsi_wilder(close, 2)
    assert result.iloc[2] == pytest.approx(100.0)
    # After the last bar: avg gain 0.125, avg loss 2.625, RS = 1/21, RSI = 100 * (1 - 1/1.047619) ≈ 4.545.
    assert result.iloc[-1] == pytest.approx(100.0 * (1.0 - 1.0 / (1.0 + 0.125 / 2.625)))
    assert result.iloc[-1] < 5


def test_rsi_does_not_look_ahead():
    close = pd.Series([float(v) for v in range(40, 80)])
    original = rsi_wilder(close, 2)
    bumped = close.copy()
    bumped.iloc[-8:] = 1.0
    changed = rsi_wilder(bumped, 2)
    # Bars before the edit keep the same RSI. The edit starts at index -8.
    pd.testing.assert_series_equal(original.iloc[:-8], changed.iloc[:-8])


def test_atr_seed_is_a_simple_average_then_wilder():
    high = pd.Series([10.0, 11.0, 12.0])
    low = pd.Series([8.0, 9.0, 10.0])
    close = pd.Series([9.0, 10.0, 11.0])
    # Each true range is 2. Period 2: first ATR is the mean of the first two, at index 1.
    result = atr_wilder(high, low, close, 2)
    assert math.isnan(result.iloc[0])
    assert result.iloc[1] == pytest.approx(2.0)
    assert result.iloc[2] == pytest.approx(2.0)
