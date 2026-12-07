"""Built-in rules on small series, and the early-warning arithmetic."""

import pandas as pd
import pytest

from backtester.engine import EngineError, Sizing, run_backtest
from backtester.metrics import early_warning, max_drawdown_r, profit_factor
from backtester.strategies import DoubleSeven, FilteredIBS, RSI2b, TurnOfMonth, lab_stop_distance
from tests.support import make_trade


def test_time_stop_must_be_between_1_and_60_sessions():
    message = "The time stop has to be between 1 and 60 sessions."
    for make in (RSI2b, DoubleSeven, FilteredIBS):
        for sessions in (0, 61):
            with pytest.raises(EngineError) as caught:
                make(hold_sessions=sessions)
            assert str(caught.value) == message
        make(hold_sessions=1)
        make(hold_sessions=60)
    DoubleSeven(hold_sessions=None)
    FilteredIBS(hold_sessions=None)


def test_lab_stop_is_the_widest_of_the_three_floors():
    # 2×ATR = 2, 1×ATR = 1, 4% of 100 = 4. The floor wins.
    assert lab_stop_distance(1, 100, "TW") == pytest.approx(4)
    # 2×ATR = 20, which is wider than both floors.
    assert lab_stop_distance(10, 100, "TW") == pytest.approx(20)
    # US floor is 2.5%. Here ATR is the wide one anyway.
    assert lab_stop_distance(0.5, 100, "US") == pytest.approx(2.5)


def test_double_seven_buys_the_lowest_close_only_in_an_uptrend():
    # A long rise, then a shallow 7-day dip that stays above the 30-day average.
    closes = [100 + i for i in range(40)] + [138.5, 138, 137.5, 137, 136.5, 136]
    frame = _ohlc(closes)
    rule = DoubleSeven(trend_period=30, lookback=7, use_stop=False, hold_sessions=None)
    prepared = rule.prepare(frame)
    assert rule.entry_signal(prepared, len(prepared) - 1) is True
    assert rule.entry_signal(prepared, 20) is False


def test_ibs_needs_a_close_near_the_low_and_under_the_band():
    # Quiet bars, then one session that closes on its low, under a band we can see.
    rows = []
    for i in range(20):
        rows.append((100 + i, 101 + i, 99 + i, 100.8 + i))  # close near the high
    rows.append((120, 121, 110, 111))  # IBS = (111-110)/(121-110) ≈ 0.09
    frame = pd.DataFrame(rows, columns=["open", "high", "low", "close"])
    frame["date"] = pd.bdate_range("2021-01-04", periods=len(frame))
    frame["volume"] = 1
    rule = FilteredIBS(
        trend_period=20,
        ibs_below=0.30,
        high_lookback=5,
        range_lookback=5,
        range_mult=0.5,
        use_stop=False,
        hold_sessions=None,
    )
    prepared = rule.prepare(frame)
    assert rule.entry_signal(prepared, len(prepared) - 1) is True
    assert rule.entry_signal(prepared, 10) is False


def test_rsi2b_needs_the_dip_and_the_uptrend_together():
    # A long rise of 1 point a day, then three 5-point down days. Three losses
    # that large pull Wilder RSI(2) under 5. The 50-day average still sits
    # under the close, because it contains the much lower prices from the
    # start of the rise. A 30-day average would not; that is why the Lab
    # uses 200.
    closes = [100 + i for i in range(60)]
    closes += [closes[-1] - 5, closes[-1] - 10, closes[-1] - 15]
    frame = _ohlc(closes)
    rule = RSI2b(trend_period=50, rsi_below=5, exit_period=3, hold_sessions=5)
    prepared = rule.prepare(frame)
    last = len(prepared) - 1
    assert prepared["rsi"].iloc[last] < 5
    assert prepared["close"].iloc[last] > prepared["sma_trend"].iloc[last]
    assert rule.entry_signal(prepared, last) is True
    # Still in the rise: above the average, RSI near 100, so no buy.
    assert rule.entry_signal(prepared, 55) is False
    # US limit is 0.5% under the signal close. Taiwan's is the close itself.
    assert rule.limit_price(prepared, last, "US") == pytest.approx(float(prepared.at[last, "close"]) * 0.995)
    assert rule.limit_price(prepared, last, "TW") == pytest.approx(float(prepared.at[last, "close"]))


def test_turn_of_month_buys_day_minus_two_and_sells_day_plus_three():
    # January's bars and February's bars, spelled out so the count does not
    # depend on a holiday calendar. Second-to-last of January is Jan 30.
    # Third session of February is Feb 5.
    dates = pd.to_datetime(
        [
            "2024-01-25",
            "2024-01-26",
            "2024-01-29",
            "2024-01-30",
            "2024-01-31",
            "2024-02-01",
            "2024-02-02",
            "2024-02-05",
            "2024-02-06",
        ]
    )
    # Warm the short average with a rise, then keep climbing so the stop never hits.
    close = [100 + i for i in range(len(dates))]
    frame = _ohlc(close)
    frame["date"] = dates
    rule = TurnOfMonth(trend_period=3, use_trend_filter=True, use_stop=True, atr_mult=2, atr_period=3)
    result = run_backtest(
        frame,
        rule,
        market="US",
        is_etf=False,
        sizing=Sizing(mode="full", starting_capital=100_000),
        trade_start=dates[0],
        ticker="SPY",
    )
    closed = [trade for trade in result.trades if trade.closed]
    assert len(closed) == 1
    assert str(closed[0].entry_date.date()) == "2024-01-30"
    assert str(closed[0].exit_date.date()) == "2024-02-05"
    assert closed[0].exit_reason == "calendar"
    # The buy is at the signal close, which is the rule, not the next open.
    assert closed[0].entry_price == pytest.approx(float(frame.loc[frame["date"] == "2024-01-30", "close"].iloc[0]))


def test_profit_factor_drawdown_and_the_review_flags():
    assert profit_factor([1, 1, -1, -1, 1]) == pytest.approx(1.5)
    assert max_drawdown_r([1, 1, -1, -1, 1]) == pytest.approx(-2)
    assert profit_factor([1, 1]) == float("inf")

    # Last two trades are losses. Full win rate is 50%, so the gap is 50 points.
    flags = early_warning(
        [make_trade(1, day="2024-01-02"), make_trade(1, day="2024-01-03"),
         make_trade(-1, day="2024-01-04"), make_trade(-1, day="2024-01-05")],
        window=2,
    )
    assert flags.ready
    assert flags.pf_flag
    assert flags.win_flag
    assert flags.pf_value == pytest.approx(0)

    # A window that is the whole sample is not below itself.
    even = early_warning(
        [
            make_trade(1, day="2024-02-01"),
            make_trade(1, day="2024-02-02"),
            make_trade(-1, day="2024-02-05"),
            make_trade(1, day="2024-02-06"),
        ],
        window=4,
    )
    assert even.win_flag is False

    # Exactly 10 points under the full-sample win rate is not a flag.
    # 20 trades, 10 wins (50%). The last 10 contain 4 wins (40%).
    days = pd.bdate_range("2024-04-01", periods=20)
    sample = []
    for i, day in enumerate(days):
        if i < 10:
            net = 1 if i < 6 else -1  # 6 wins, 4 losses
        else:
            net = 1 if i < 14 else -1  # 4 wins, 6 losses
        sample.append(make_trade(net, day=str(day.date())))
    boundary = early_warning(sample, window=10)
    assert boundary.win_full == pytest.approx(0.5)
    assert boundary.win_recent == pytest.approx(0.4)
    assert boundary.win_flag is False

    stretched = early_warning(
        [make_trade(1, hold=2, day=f"2024-03-{day:02d}") for day in (1, 4)]
        + [make_trade(1, hold=10, day=f"2024-03-{day:02d}") for day in (5, 6)],
        window=2,
    )
    assert stretched.hold_flag is True


def _ohlc(closes):
    frame = pd.DataFrame(
        {
            "date": pd.bdate_range("2020-01-02", periods=len(closes)),
            "close": closes,
        }
    )
    frame["open"] = frame["close"].shift(1).fillna(frame["close"])
    frame["high"] = frame[["open", "close"]].max(axis=1) + 0.5
    frame["low"] = frame[["open", "close"]].min(axis=1) - 0.5
    frame["volume"] = 1_000
    return frame
