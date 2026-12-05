"""Fills, stops, costs, and the no-look-ahead check on a synthetic series."""

import pandas as pd
import pytest

from backtester.costs import us_commission
from backtester.engine import Sizing, run_backtest
from tests.support import Scripted, bars


def _run(frame, strategy, market="US", is_etf=False, capital=100_000.0, start=None):
    if start is None:
        start = frame["date"].iloc[0]
    return run_backtest(
        frame,
        strategy,
        market=market,
        is_etf=is_etf,
        sizing=Sizing(mode="full", starting_capital=capital),
        trade_start=start,
        ticker="TEST",
    )


def test_next_open_fill_is_not_the_signal_close():
    frame = bars(20, price=50, step=0)
    frame.loc[5, "close"] = 50
    frame.loc[6, "open"] = 80
    frame.loc[6, "high"] = 81
    frame.loc[6, "low"] = 79
    result = _run(frame, Scripted(signal_at=5, time_stop=2, stop_pct=0.5))
    trade = result.trades[0]
    assert trade.entry_price == pytest.approx(80)
    assert trade.entry_date == frame.loc[6, "date"]
    assert trade.signal_date == frame.loc[5, "date"]


def test_no_same_day_round_trip_even_if_the_low_hits_the_stop():
    frame = bars(15, price=100, step=0)
    # Entry is bar 5. Its low would hit a 5% stop. The engine must ignore that.
    frame.loc[5, ["open", "high", "low", "close"]] = [100, 101, 50, 100]
    frame.loc[6, ["open", "high", "low", "close"]] = [100, 101, 99, 100]
    result = _run(frame, Scripted(signal_at=4, time_stop=4, stop_pct=0.05), market="US")
    closed = [trade for trade in result.trades if trade.closed]
    assert closed
    assert all(trade.entry_date != trade.exit_date for trade in closed)
    assert closed[0].exit_reason == "time"
    assert closed[0].hold_sessions == 4


def test_taiwan_stop_uses_the_close_and_ignores_a_wick():
    frame = bars(15, price=100, step=0)
    frame.loc[5, ["open", "high", "low", "close"]] = [100, 101, 99, 100]
    # Wick through the stop, close holds. Not an exit in Taiwan.
    frame.loc[6, ["open", "high", "low", "close"]] = [100, 101, 80, 99]
    # Close through the stop. Exit at the close, not at the low.
    frame.loc[7, ["open", "high", "low", "close"]] = [99, 100, 88, 90]
    result = _run(frame, Scripted(signal_at=4, time_stop=20, stop_pct=0.05), market="TW")
    trade = [item for item in result.trades if item.closed][0]
    assert trade.exit_reason == "stop"
    assert trade.exit_price == pytest.approx(90)
    assert trade.exit_date == frame.loc[7, "date"]


def test_us_stop_fills_at_the_open_on_a_gap_and_at_the_stop_on_a_touch():
    gap = bars(12, price=100, step=0)
    gap.loc[5, ["open", "high", "low", "close"]] = [100, 101, 99, 100]
    gap.loc[6, ["open", "high", "low", "close"]] = [80, 90, 70, 85]
    gapped = _run(gap, Scripted(signal_at=4, time_stop=20, stop_pct=0.05), market="US")
    assert gapped.trades[0].exit_price == pytest.approx(80)
    assert gapped.trades[0].exit_reason == "stop"

    touch = bars(12, price=100, step=0)
    touch.loc[5, ["open", "high", "low", "close"]] = [100, 101, 99, 100]
    touch.loc[6, ["open", "high", "low", "close"]] = [100, 110, 90, 105]
    touched = _run(touch, Scripted(signal_at=4, time_stop=20, stop_pct=0.05), market="US")
    # Stop is 5% under the 100 fill, so 95. The low touched it; the open did not.
    assert touched.trades[0].exit_price == pytest.approx(95)


def test_limit_order_does_not_chase_and_fills_at_the_open_or_the_limit():
    missed = bars(10, price=100, step=0)
    missed.loc[4, "close"] = 100
    missed.loc[5, ["open", "high", "low", "close"]] = [110, 112, 105, 111]
    result = _run(missed, Scripted(signal_at=4, timing="next_limit", time_stop=3))
    assert result.trades == []
    assert result.unfilled == 1

    better = bars(10, price=100, step=0)
    better.loc[4, "close"] = 100
    better.loc[5, ["open", "high", "low", "close"]] = [90, 101, 89, 95]
    filled = _run(better, Scripted(signal_at=4, timing="next_limit", time_stop=2, stop_pct=0.5))
    assert filled.trades[0].entry_price == pytest.approx(90)

    touched = bars(10, price=100, step=0)
    touched.loc[4, "close"] = 100
    touched.loc[5, ["open", "high", "low", "close"]] = [110, 112, 95, 108]
    mid = _run(touched, Scripted(signal_at=4, timing="next_limit", time_stop=2, stop_pct=0.5))
    assert mid.trades[0].entry_price == pytest.approx(100)


def test_a_scratch_trade_loses_the_round_trip_cost():
    frame = bars(12, price=100, step=0)
    us = _run(frame, Scripted(signal_at=3, exit_at=6, stop_pct=0.1), market="US")
    trade = us.trades[0]
    assert trade.gross_pnl == pytest.approx(0)
    assert trade.net_pnl == pytest.approx(-(trade.buy_cost + trade.sell_cost))
    assert trade.net_r < 0
    assert trade.buy_cost == pytest.approx(us_commission(trade.shares * trade.entry_price))

    tw_stock = _run(frame, Scripted(signal_at=3, exit_at=6, stop_pct=0.1), market="TW", is_etf=False)
    tw_etf = _run(frame, Scripted(signal_at=3, exit_at=6, stop_pct=0.1), market="TW", is_etf=True)
    # Same prices, so the only difference is the sell tax. The stock pays more.
    assert tw_stock.trades[0].net_pnl < tw_etf.trades[0].net_pnl < 0


def test_future_bars_do_not_change_a_finished_trade():
    frame = bars(30, price=100, step=0)
    strategy = Scripted(signal_at=5, time_stop=3, stop_pct=0.5)
    first = _run(frame, strategy)
    later = frame.copy()
    later.loc[15:, ["open", "high", "low", "close"]] = 1.0
    second = _run(later, strategy)
    assert first.trades[0].entry_price == pytest.approx(second.trades[0].entry_price)
    assert first.trades[0].exit_price == pytest.approx(second.trades[0].exit_price)
    assert first.trades[0].exit_date == second.trades[0].exit_date
    assert first.trades[0].exit_reason == "time"


def test_signals_before_the_window_are_ignored():
    frame = bars(20, price=100, step=0)
    start = frame["date"].iloc[10]
    result = _run(frame, Scripted(signal_at=2, time_stop=2), start=start)
    assert result.trades == []


def test_buy_and_hold_and_the_rule_start_from_the_same_capital():
    frame = bars(20, price=100, step=1)
    result = _run(frame, Scripted(signal_at=2, time_stop=2, stop_pct=0.2))
    assert result.equity.iloc[0]["strategy"] == pytest.approx(100_000)
    # Buy and hold has already paid the entry commission on day one.
    assert result.equity.iloc[0]["buy_hold"] < 100_000
    assert result.equity.iloc[-1]["buy_hold"] > 0
