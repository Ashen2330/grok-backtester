"""The batch runner and the pooled stats. Made-up prices, no network."""

import pandas as pd
import pytest

from backtester.batch import (
    MAX_TICKERS,
    clip_tickers,
    parse_tickers,
    pooled_from_trades,
    run_batch,
    summary_frame,
)
from backtester.data import DataError
from backtester.engine import Sizing, Strategy
from tests.support import Scripted, bars, make_trade


def test_parse_splits_on_commas_spaces_and_newlines_and_maps_taiwan_codes():
    symbols, rejected = parse_tickers("2330, 0050.TW\nSPY  spy")
    assert symbols == ["2330.TW", "0050.TW", "SPY"]
    assert rejected == []
    symbols, rejected = parse_tickers("SPY; !!!")
    assert symbols == ["SPY"]
    assert rejected and rejected[0][0] == "!!!"


def test_clip_keeps_the_first_fifty():
    names = [f"N{i}" for i in range(MAX_TICKERS + 3)]
    kept, dropped = clip_tickers(names)
    assert len(kept) == MAX_TICKERS
    assert dropped == 3
    assert kept[0] == "N0"


def test_pool_weights_trades_not_tickers():
    # One win and three losses. A per-ticker average would hide the 3-loss name.
    trades = [
        make_trade(1, day="2024-01-02"),
        make_trade(-1, day="2024-01-03"),
        make_trade(-1, day="2024-01-04"),
        make_trade(-1, day="2024-01-05"),
    ]
    stats = pooled_from_trades("T-RSI2b", trades)
    assert stats["trades"] == 4
    assert stats["win_rate"] == pytest.approx(0.25)
    assert stats["ev_r"] == pytest.approx(-0.5)
    assert stats["profit_factor"] == pytest.approx(1 / 3)


def test_a_bad_ticker_is_a_row_and_the_next_name_still_runs():
    def load(symbol, start, end):
        if symbol == "BAD.TW":
            raise DataError("Yahoo Finance returned no daily bars for BAD.TW.")
        frame = bars(30, price=100, step=1)
        frame["close"] = frame["close"] + (10 if symbol == "UP" else 0)
        return frame

    class Explodes(Strategy):
        name = "Explodes"

        def entry_signal(self, frame, i):
            raise RuntimeError("indicator blew up")

        def risk_distance(self, frame, signal_index, entry_price, market):
            return entry_price * 0.05

    report = run_batch(
        ["BAD.TW", "UP", "FLAT"],
        [Explodes(), Scripted(signal_at=5, time_stop=2, stop_pct=0.2)],
        load_bars=load,
        sizing=Sizing(mode="full", starting_capital=100_000),
        trade_start=pd.Timestamp("2020-01-02"),
        trade_end=pd.Timestamp("2020-06-01"),
        rejected=[("!!!", "not a ticker")],
    )
    errors = [row for row in report.rows if row.error]
    assert any(row.ticker == "BAD.TW" and "Yahoo" in row.error for row in errors)
    assert any(row.ticker == "!!!" for row in errors)
    assert any(row.strategy == "Explodes" and row.error for row in errors)
    good = [row for row in report.rows if row.summary is not None]
    assert {row.ticker for row in good} == {"UP", "FLAT"}
    assert all(row.strategy == "scripted" for row in good)
    pooled = next(item for item in report.pooled if item.strategy == "scripted")
    assert pooled.trades == sum(row.summary.trades for row in good)
    # The pool is the mean of the trades, and each of these names has one trade.
    manual = pooled_from_trades(
        "scripted",
        [trade for row in good for trade in row.result.trades],
    )
    assert pooled.ev_r == pytest.approx(manual["ev_r"])
    assert pooled.win_rate == pytest.approx(manual["win_rate"])
    frame = summary_frame(report)
    assert "pooled" in set(frame["row"])
    assert (frame["error"] != "").any()


def test_progress_counts_every_name_and_the_cap_is_reported():
    seen = []

    def load(symbol, start, end):
        return bars(25, price=50, step=0)

    symbols = [f"S{i}" for i in range(MAX_TICKERS + 2)]
    report = run_batch(
        symbols,
        [Scripted(signal_at=4, time_stop=2, stop_pct=0.1)],
        load_bars=load,
        sizing=Sizing(),
        trade_start=pd.Timestamp("2020-01-02"),
        trade_end=pd.Timestamp("2020-06-01"),
        on_progress=lambda done, total, label: seen.append((done, total, label)),
        limit=MAX_TICKERS,
    )
    assert report.dropped == 2
    assert "left 2 off" in report.warning
    assert seen[0] == (0, MAX_TICKERS, "S0")
    assert seen[-1][0] == MAX_TICKERS
    assert len([row for row in report.rows if row.summary]) == MAX_TICKERS
