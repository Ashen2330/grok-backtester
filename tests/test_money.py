"""Beginner-mode money numbers. Made-up prices and trades, no network, no API."""

import json

import pandas as pd
import pytest

from backtester import money
from backtester.ai import EXPLAIN_SYSTEM_BEGINNER, explain_results
from backtester.batch import money_frame, run_batch
from backtester.engine import Sizing, run_backtest
from tests.support import Scripted, bars, make_trade


def test_final_value_total_return_and_cagr():
    equity = pd.DataFrame({"strategy": [100.0, 110.0, 121.0], "buy_hold": [100.0, 90.0, 80.0]})
    assert money.final_value(equity) == pytest.approx(121.0)
    assert money.final_value(equity, "buy_hold") == pytest.approx(80.0)
    assert money.final_value(equity.iloc[0:0]) is None
    assert money.total_return(100.0, 121.0) == pytest.approx(0.21)
    assert money.total_return(0.0, 121.0) is None
    # 100 to 121 over two years is 10% a year.
    assert money.cagr(100.0, 121.0, 2 * 365.25) == pytest.approx(0.10)
    assert money.cagr(100.0, 121.0, 0) is None
    assert money.cagr(100.0, 0.0, 365) is None


def test_max_drawdown_pct_is_the_deepest_fall_from_a_peak():
    assert money.max_drawdown_pct([100, 120, 90, 150, 135]) == pytest.approx(-0.25)
    assert money.max_drawdown_pct([100, 101, 102]) == pytest.approx(0.0)
    assert money.max_drawdown_pct([]) is None


def test_win_count_and_average_trade_ignore_open_trades():
    # make_trade: 10 shares at 100, so each trade puts in 1,000. net_pnl is net_r * 50.
    trades = [
        make_trade(1.0),    # +50
        make_trade(-0.5),   # -25
        make_trade(2.0),    # +100
        make_trade(9.0, reason="open"),
    ]
    assert money.win_count(trades) == (2, 3)
    avg_pnl, avg_pct = money.average_trade(trades)
    assert avg_pnl == pytest.approx(125 / 3)
    assert avg_pct == pytest.approx((0.05 - 0.025 + 0.10) / 3)
    assert money.average_trade([]) == (None, None)
    assert money.win_count([]) == (0, 0)


def test_a_zero_profit_trade_is_not_a_win():
    assert money.win_count([make_trade(0.0), make_trade(0.2)]) == (1, 2)


def test_time_invested_is_the_share_of_days_in_a_position():
    equity = pd.DataFrame({"in_market": [0, 1, 1, 0]})
    assert money.time_invested(equity) == pytest.approx(0.5)
    assert money.time_invested(pd.DataFrame({"x": []})) is None


def test_verdict_wording():
    assert money.verdict(120.0, 110.0) == "Beat buy-and-hold"
    assert money.verdict(100.0, 110.0) == "Lost to buy-and-hold"
    assert money.verdict(110.001, 110.0) == "Same as buy-and-hold"
    assert money.verdict(None, 110.0) == "Not comparable"


def test_currency_helpers():
    assert money.currency_symbol("TW") == "NT$"
    assert money.currency_symbol("US") == "US$"
    assert money.default_capital("TW") == 100_000.0
    assert money.default_capital("US") == 10_000.0
    assert money.format_money(123456.6, "TW") == "NT$123,457"
    assert money.format_money(-1203.2, "US") == "-US$1,203"
    assert money.format_money(50.0, "US", signed=True) == "+US$50"
    assert money.format_money(None, "US") == "—"


def _result(market="US", capital=10_000.0):
    return run_backtest(
        bars(40, price=50, step=0.5),
        Scripted(signal_at=4, time_stop=5, stop_pct=0.2),
        market=market,
        is_etf=False,
        sizing=Sizing(mode="full", starting_capital=capital),
        trade_start=pd.Timestamp("2020-01-02"),
        ticker="TEST",
    )


def test_money_summary_reads_the_engines_own_curve():
    result = _result()
    summary = money.money_summary(result)
    assert summary.start_value == 10_000.0
    assert summary.rule_final == pytest.approx(float(result.equity["strategy"].iloc[-1]))
    assert summary.hold_final == pytest.approx(float(result.equity["buy_hold"].iloc[-1]))
    assert summary.trades == 1
    assert summary.wins == 1
    assert summary.verdict == money.verdict(summary.rule_final, summary.hold_final)
    assert summary.start_date == "2020-01-02"
    text = money.headline(summary)
    assert "US$10,000" in text and "Just buying and holding" in text
    assert summary.end_date in text


def test_headline_uses_new_taiwan_dollars_for_taiwan_names():
    text = money.headline(money.money_summary(_result("TW", 100_000.0)))
    assert text.startswith("If you had put NT$100,000 into this rule")


def test_beginner_payload_has_money_and_no_r_jargon():
    result = _result()
    payload = money.ai_payload(result, money.money_summary(result))
    blob = json.dumps(payload).lower()
    assert not [key for key in payload if key.endswith("_r") or "_r_" in key]
    for banned in ("profit_factor", "early_warning", "rolling", "ev_per_trade", "flag"):
        assert banned not in blob
    assert payload["currency"] == "US$"
    assert payload["started_with"] == 10_000
    assert payload["trades_that_made_money"] == 1


class _Client:
    def __init__(self, text):
        self.text = text
        self.calls = []
        self.responses = self

    def create(self, **kwargs):
        self.calls.append(kwargs)

        class _R:
            output_text = self.text

        return _R()


def test_beginner_explanation_uses_the_money_prompt():
    client = _Client("Your US$10,000 became more.")
    text = explain_results({"started_with": 10_000}, model="m", client=client, beginner=True)
    system = client.calls[0]["input"][0]["content"]
    assert system == EXPLAIN_SYSTEM_BEGINNER
    assert text.lower().startswith("this is a historical backtest, not financial advice.")
    assert "R-multiples" in system and "Never use the words R" in system
    assert "not financial advice" in EXPLAIN_SYSTEM_BEGINNER


def test_expert_explanation_prompt_is_unchanged_by_default():
    client = _Client("This is a historical backtest, not financial advice.\n\nok")
    explain_results({"closed_trades": 3}, model="m", client=client)
    assert "average R" in client.calls[0]["input"][0]["content"]


def test_batch_money_frame_has_one_row_per_name_and_a_note_for_bad_ones():
    def load(symbol, start, end):
        return bars(40, price=50, step=0.5)

    report = run_batch(
        ["UP", "SPY"],
        [Scripted(signal_at=4, time_stop=5, stop_pct=0.2)],
        load_bars=load,
        sizing=Sizing(mode="full", starting_capital=10_000.0),
        trade_start=pd.Timestamp("2020-01-02"),
        trade_end=pd.Timestamp("2020-06-01"),
        rejected=[("!!!", "not a ticker")],
    )
    frame = money_frame(report)
    assert list(frame["Ticker"]) == ["!!!", "UP", "SPY"]
    good = frame[frame["Ticker"] == "UP"].iloc[0]
    assert good["Started with"] == "US$10,000"
    assert good["Rule ended with"].startswith("US$")
    assert good["Result"] in {"Beat buy-and-hold", "Lost to buy-and-hold", "Same as buy-and-hold"}
    assert good["Trades that made money"] == "1 of 1"
    bad = frame[frame["Ticker"] == "!!!"].iloc[0]
    assert bad["Note"] == "not a ticker" and bad["Rule ended with"] == ""
