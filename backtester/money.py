"""Plain-money numbers for Beginner mode.

Everything here is a pure function of numbers the engine already produced:
the daily equity curve (``strategy`` and ``buy_hold`` columns) and the closed
trades. There is no second backtester. R, profit factor and the early-warning
lights stay in ``metrics.py`` for Expert mode.

Definitions, so the page and the tests agree:

* Final value is the last point of the equity curve, which is what you would
  receive if you sold on the last close, after fees.
* Total return is final value over starting value, minus one.
* Yearly growth (CAGR) compounds that return over the calendar days between
  the first and last point of the curve.
* Worst drop from a peak is the deepest fall of the curve below its running
  high, as a negative fraction.
* Average per trade is the mean net profit or loss of the closed trades, in
  currency and as a fraction of what each trade put in (entry price times
  shares). Open trades are left out.
* Time invested is the share of days the account held a position.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from backtester.engine import BacktestResult, Trade


DISCLAIMER = "Historical backtest, not financial advice."


def currency_symbol(market: str) -> str:
    return "NT$" if market == "TW" else "US$"


def default_capital(market: str) -> float:
    """NT$100,000 for Taiwan names, US$10,000 for US names."""
    return 100_000.0 if market == "TW" else 10_000.0


def format_money(value: float | None, market: str, signed: bool = False) -> str:
    """Whole currency units, e.g. ``NT$123,457`` or ``-US$1,203``."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    amount = int(round(abs(value)))
    sign = "-" if value < 0 and amount != 0 else ("+" if signed and amount != 0 else "")
    return f"{sign}{currency_symbol(market)}{amount:,}"


def final_value(equity: pd.DataFrame, column: str = "strategy") -> float | None:
    if equity is None or len(equity) == 0:
        return None
    return float(equity[column].iloc[-1])


def total_return(start_value: float, end_value: float | None) -> float | None:
    if end_value is None or start_value <= 0:
        return None
    return end_value / start_value - 1


def cagr(start_value: float, end_value: float | None, days: float) -> float | None:
    """Compound yearly growth. None if the window is under a day or a value is not positive."""
    if end_value is None or start_value <= 0 or end_value <= 0 or days < 1:
        return None
    return (end_value / start_value) ** (365.25 / days) - 1


def max_drawdown_pct(values) -> float | None:
    """Deepest fall from a running peak, as a fraction (-0.25 means down 25%)."""
    series = pd.Series(values, dtype=float)
    if series.empty:
        return None
    peak = series.cummax()
    if (peak <= 0).any():
        return None
    return float((series / peak - 1).min())


def win_count(trades: list[Trade]) -> tuple[int, int]:
    """(closed trades that made money after costs, closed trades)."""
    closed = [t for t in trades if t.closed and t.net_pnl is not None]
    return sum(1 for t in closed if t.net_pnl > 0), len(closed)


def average_trade(trades: list[Trade]) -> tuple[float | None, float | None]:
    """Average net profit per closed trade, in currency and as a fraction of the money put in."""
    closed = [t for t in trades if t.closed and t.net_pnl is not None]
    if not closed:
        return None, None
    avg_pnl = sum(float(t.net_pnl) for t in closed) / len(closed)
    fractions = [
        float(t.net_pnl) / (float(t.entry_price) * float(t.shares))
        for t in closed
        if float(t.entry_price) * float(t.shares) > 0
    ]
    avg_pct = (sum(fractions) / len(fractions)) if fractions else None
    return avg_pnl, avg_pct


def time_invested(equity: pd.DataFrame) -> float | None:
    if equity is None or len(equity) == 0 or "in_market" not in equity.columns:
        return None
    return float(equity["in_market"].mean())


def verdict(rule_final: float | None, hold_final: float | None) -> str:
    """The badge text. Compared to the cent, so a rounding wobble is not a win."""
    if rule_final is None or hold_final is None:
        return "Not comparable"
    if round(rule_final, 2) > round(hold_final, 2):
        return "Beat buy-and-hold"
    if round(rule_final, 2) < round(hold_final, 2):
        return "Lost to buy-and-hold"
    return "Same as buy-and-hold"


@dataclass
class MoneySummary:
    """Beginner-mode numbers for one run."""

    market: str
    start_date: str
    end_date: str
    start_value: float
    rule_final: float | None
    hold_final: float | None
    rule_return: float | None
    hold_return: float | None
    rule_cagr: float | None
    hold_cagr: float | None
    max_drop: float | None
    hold_max_drop: float | None
    wins: int
    trades: int
    avg_trade_pnl: float | None
    avg_trade_pct: float | None
    invested: float | None
    verdict: str


def money_summary(result: BacktestResult) -> MoneySummary:
    equity = result.equity
    start_value = float(result.starting_capital)
    rule_final = final_value(equity, "strategy")
    hold_final = final_value(equity, "buy_hold")
    first = pd.Timestamp(equity["date"].iloc[0]) if len(equity) else None
    last = pd.Timestamp(equity["date"].iloc[-1]) if len(equity) else None
    days = (last - first).days if first is not None else 0
    wins, closed = win_count(result.trades)
    avg_pnl, avg_pct = average_trade(result.trades)
    return MoneySummary(
        market=result.market,
        start_date=first.strftime("%Y-%m-%d") if first is not None else "",
        end_date=last.strftime("%Y-%m-%d") if last is not None else "",
        start_value=start_value,
        rule_final=rule_final,
        hold_final=hold_final,
        rule_return=total_return(start_value, rule_final),
        hold_return=total_return(start_value, hold_final),
        rule_cagr=cagr(start_value, rule_final, days),
        hold_cagr=cagr(start_value, hold_final, days),
        max_drop=max_drawdown_pct(equity["strategy"]) if len(equity) else None,
        hold_max_drop=max_drawdown_pct(equity["buy_hold"]) if len(equity) else None,
        wins=wins,
        trades=closed,
        avg_trade_pnl=avg_pnl,
        avg_trade_pct=avg_pct,
        invested=time_invested(equity),
        verdict=verdict(rule_final, hold_final),
    )


def headline(money: MoneySummary) -> str:
    """The two-line story: what the rule turned the money into, and what holding did."""
    put_in = format_money(money.start_value, money.market)
    if money.rule_final is None or money.hold_final is None:
        return "There is not enough data in this window to simulate an account."
    return (
        f"If you had put {put_in} into this rule on {money.start_date}, "
        f"you'd have about {format_money(money.rule_final, money.market)} by {money.end_date}.\n\n"
        f"Just buying and holding would have given {format_money(money.hold_final, money.market)}."
    )


def pct(value: float | None, signed: bool = False) -> str:
    if value is None:
        return "—"
    return f"{value:+.1%}" if signed else f"{value:.1%}"


def ai_payload(result: BacktestResult, money: MoneySummary) -> dict:
    """What the Beginner explanation may talk about: money only, no R, no flags."""
    return {
        "ticker": result.ticker,
        "market": result.market,
        "currency": currency_symbol(result.market),
        "rule": result.rule_text,
        "window_start": money.start_date,
        "window_end": money.end_date,
        "started_with": round(money.start_value),
        "rule_ended_with": None if money.rule_final is None else round(money.rule_final),
        "buy_and_hold_ended_with": None if money.hold_final is None else round(money.hold_final),
        "verdict": money.verdict,
        "rule_total_return": _round(money.rule_return),
        "buy_and_hold_total_return": _round(money.hold_return),
        "rule_yearly_growth": _round(money.rule_cagr),
        "buy_and_hold_yearly_growth": _round(money.hold_cagr),
        "worst_drop_from_a_peak": _round(money.max_drop),
        "buy_and_hold_worst_drop": _round(money.hold_max_drop),
        "trades": money.trades,
        "trades_that_made_money": money.wins,
        "average_per_trade": None if money.avg_trade_pnl is None else round(money.avg_trade_pnl),
        "average_per_trade_percent": _round(money.avg_trade_pct),
        "share_of_days_invested": _round(money.invested),
        "reminder": "These figures are a historical backtest. They are not a forecast and not advice.",
    }


def _round(value: float | None) -> float | None:
    if value is None or math.isinf(value) or math.isnan(value):
        return None
    return round(float(value), 4)
