"""Win rate, R, drawdown, CAGR, and the Lab's early-warning checks.

Definitions, so the numbers on the page and the numbers in the tests
are the same ones:

* A win is a closed trade with net R above zero, after costs.
* EV per trade is the average net R of the closed trades.
* Profit factor is the sum of winning net R divided by the absolute sum
  of the other trades' net R. A trade that nets exactly zero counts as
  not-a-win and adds nothing to either side. Open trades are left out.
* Max drawdown in R is the deepest drop of the running sum of net R,
  in the order the trades were closed. One position at a time, so that
  order is just the order they happened.
* Max drawdown in percent is the deepest drop of account equity from a
  peak, on the daily equity curve.
* CAGR is the compound growth from starting capital to the last point
  of that curve. The last point is what you would receive if you sold.

Early warning (Lab-wide rule, 2026-12-05), applied to this backtest:

* Profit-factor flag: the last 25 closed trades have a profit factor
  below 1.15. It stays quiet until 25 trades exist.
* Win-rate flag: the win rate of those same 25 trades is more than 10
  percentage points below the win rate of the whole run. The Lab compares
  live trades with a previous backtest; here the "previous backtest" is
  the full sample of this run, which is the comparison the screen can
  actually make.
* Hold-time flag: the average hold of those 25 trades is more than 50%
  longer than the average hold of the whole run.

A flag means "look at this", not "turn the rule off".
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from backtester.engine import BacktestResult, Trade


PF_REVIEW_LINE = 1.15
WIN_RATE_GAP = 0.10
HOLD_STRETCH = 1.5
EARLY_WINDOW = 25


@dataclass
class EarlyWarning:
    """The latest window, plus the series the charts draw."""

    ready: bool
    trades: int
    window: int
    pf_flag: bool
    pf_value: float | None
    win_flag: bool
    win_recent: float | None
    win_full: float | None
    hold_flag: bool
    hold_recent: float | None
    hold_full: float | None
    rolling: pd.DataFrame


@dataclass
class Summary:
    """The headline numbers for one run."""

    trades: int
    wins: int
    win_rate: float | None
    ev_r: float | None
    avg_win_r: float | None
    avg_loss_r: float | None
    profit_factor: float | None
    max_dd_r: float | None
    max_dd_pct: float | None
    cagr: float | None
    buy_hold_cagr: float | None
    total_return: float | None
    buy_hold_return: float | None
    avg_hold: float | None
    exposure: float | None
    exit_mix: dict[str, int]
    minimum_commission_trades: int
    warning: EarlyWarning
    plain: str


def summarize(result: BacktestResult) -> Summary:
    """Compute every headline number from a finished backtest."""
    closed = _closed(result.trades)
    net = [float(trade.net_r) for trade in closed]
    wins = [value for value in net if value > 0]
    losses = [value for value in net if value <= 0]
    holds = [trade.hold_sessions for trade in closed if trade.hold_sessions is not None]
    warning = early_warning(closed)
    equity = result.equity
    total_return = _return(result.starting_capital, _last(equity, "strategy"))
    bh_return = _return(result.starting_capital, _last(equity, "buy_hold"))
    cagr = _cagr(result.starting_capital, _last(equity, "strategy"), equity)
    bh_cagr = _cagr(result.starting_capital, _last(equity, "buy_hold"), equity)
    summary = Summary(
        trades=len(closed),
        wins=len(wins),
        win_rate=(len(wins) / len(closed)) if closed else None,
        ev_r=(sum(net) / len(net)) if net else None,
        avg_win_r=(sum(wins) / len(wins)) if wins else None,
        avg_loss_r=(sum(losses) / len(losses)) if losses else None,
        profit_factor=profit_factor(net),
        max_dd_r=max_drawdown_r(net) if net else None,
        max_dd_pct=_max_drawdown_pct(equity),
        cagr=cagr,
        buy_hold_cagr=bh_cagr,
        total_return=total_return,
        buy_hold_return=bh_return,
        avg_hold=(sum(holds) / len(holds)) if holds else None,
        exposure=float(equity["in_market"].mean()) if len(equity) else None,
        exit_mix=_exit_mix(closed),
        minimum_commission_trades=sum(1 for trade in closed if trade.minimum_commission_applied),
        warning=warning,
        plain="",
    )
    summary.plain = _plain(summary, result)
    return summary


def profit_factor(net_r: list[float]) -> float | None:
    """Sum of winning R over the absolute sum of the rest. None if there are no trades."""
    if not net_r:
        return None
    won = sum(value for value in net_r if value > 0)
    lost = sum(value for value in net_r if value <= 0)
    if lost == 0:
        return math.inf if won > 0 else None
    return won / abs(lost)


def max_drawdown_r(net_r: list[float]) -> float:
    """Deepest drop of cumulative R. Zero if the curve never falls. Negative when it does."""
    cumulative = 0.0
    peak = 0.0
    worst = 0.0
    for value in net_r:
        cumulative += value
        peak = max(peak, cumulative)
        worst = min(worst, cumulative - peak)
    return worst


def early_warning(trades: list[Trade], window: int = EARLY_WINDOW) -> EarlyWarning:
    """Flags for the last ``window`` closed trades, and the rolling series."""
    ordered = _closed(trades)
    net = [float(trade.net_r) for trade in ordered]
    holds = [int(trade.hold_sessions or 0) for trade in ordered]
    full_wr = (sum(value > 0 for value in net) / len(net)) if net else None
    full_hold = (sum(holds) / len(holds)) if holds else None
    rows = []
    for end in range(window, len(ordered) + 1):
        chunk = net[end - window : end]
        hold_chunk = holds[end - window : end]
        rows.append(
            {
                "trade_number": end,
                "exit_date": ordered[end - 1].exit_date,
                "profit_factor": profit_factor(chunk),
                "win_rate": sum(value > 0 for value in chunk) / window,
                "avg_hold": sum(hold_chunk) / window,
            }
        )
    rolling = pd.DataFrame(rows)
    ready = len(ordered) >= window
    pf_value = win_recent = hold_recent = None
    pf_flag = win_flag = hold_flag = False
    if ready:
        last = rolling.iloc[-1]
        raw_pf = last["profit_factor"]
        if raw_pf is None or (isinstance(raw_pf, float) and math.isnan(raw_pf)):
            pf_value = None
        elif math.isinf(float(raw_pf)):
            pf_value = math.inf
        else:
            pf_value = float(raw_pf)
        win_recent = float(last["win_rate"])
        hold_recent = float(last["avg_hold"])
        pf_flag = pf_value is not None and math.isfinite(pf_value) and pf_value < PF_REVIEW_LINE
        if full_wr is not None:
            win_flag = (full_wr - win_recent) * 100 > 10
        if full_hold is not None and full_hold > 0:
            hold_flag = hold_recent > full_hold * HOLD_STRETCH
    return EarlyWarning(
        ready=ready,
        trades=len(ordered),
        window=window,
        pf_flag=pf_flag,
        pf_value=pf_value,
        win_flag=win_flag,
        win_recent=win_recent,
        win_full=full_wr,
        hold_flag=hold_flag,
        hold_recent=hold_recent,
        hold_full=full_hold,
        rolling=rolling,
    )


def trades_table(trades: list[Trade]) -> pd.DataFrame:
    """One row per trade, including a still-open trade marked as not counted."""
    rows = []
    for trade in trades:
        rows.append(
            {
                "signal_date": _day(trade.signal_date),
                "entry_date": _day(trade.entry_date),
                "exit_date": _day(trade.exit_date) if trade.exit_date is not None else "",
                "entry_price": trade.entry_price,
                "exit_price": trade.exit_price,
                "shares": trade.shares,
                "stop_price": trade.stop_price,
                "risk_per_share": trade.risk_distance,
                "exit_reason": trade.exit_reason,
                "counted_in_statistics": trade.closed,
                "hold_sessions": trade.hold_sessions,
                "buy_cost": trade.buy_cost,
                "sell_cost": trade.sell_cost,
                "gross_pnl": trade.gross_pnl,
                "net_pnl": trade.net_pnl,
                "gross_r": trade.gross_r,
                "net_r": trade.net_r,
                "minimum_commission_applied": trade.minimum_commission_applied,
                "stop_was_armed": trade.stop_was_armed,
            }
        )
        if _trade_has_event_fields(trade):
            rows[-1]["event_time"] = trade.event_time
            rows[-1]["event_label"] = trade.event_label
            rows[-1]["event_value"] = trade.event_value
            rows[-1]["target_price"] = trade.target_price
    return pd.DataFrame(rows)


def _trade_has_event_fields(trade: Trade) -> bool:
    if getattr(trade, "event_time", "") or getattr(trade, "event_label", ""):
        return True
    if getattr(trade, "event_value", None) is not None:
        return True
    return getattr(trade, "target_price", None) is not None


def ai_payload(result: BacktestResult, summary: Summary) -> dict:
    """The only numbers the explanation prompt is allowed to talk about."""
    warning = summary.warning
    return {
        "ticker": result.ticker,
        "market": result.market,
        "is_etf": result.is_etf,
        "rule": result.rule_text,
        "window_start": _day(result.equity["date"].iloc[0]) if len(result.equity) else "",
        "window_end": _day(result.equity["date"].iloc[-1]) if len(result.equity) else "",
        "closed_trades": summary.trades,
        "win_rate": _round(summary.win_rate),
        "ev_per_trade_r": _round(summary.ev_r),
        "avg_win_r": _round(summary.avg_win_r),
        "avg_loss_r": _round(summary.avg_loss_r),
        "profit_factor": _round(summary.profit_factor),
        "max_drawdown_r": _round(summary.max_dd_r),
        "max_drawdown_pct": _round(summary.max_dd_pct),
        "cagr": _round(summary.cagr),
        "buy_and_hold_cagr": _round(summary.buy_hold_cagr),
        "total_return": _round(summary.total_return),
        "buy_and_hold_total_return": _round(summary.buy_hold_return),
        "fraction_of_days_in_the_market": _round(summary.exposure),
        "avg_hold_sessions": _round(summary.avg_hold),
        "exit_reasons": summary.exit_mix,
        "trades_where_the_minimum_commission_bound": summary.minimum_commission_trades,
        "signals_not_filled": result.unfilled,
        "signals_skipped": result.skipped,
        "early_warning_ready": warning.ready,
        "early_warning_window": warning.window,
        "rolling_profit_factor": _round(warning.pf_value),
        "profit_factor_flag": warning.pf_flag,
        "rolling_win_rate": _round(warning.win_recent),
        "full_sample_win_rate": _round(warning.win_full),
        "win_rate_flag": warning.win_flag,
        "rolling_avg_hold": _round(warning.hold_recent),
        "full_sample_avg_hold": _round(warning.hold_full),
        "hold_time_flag": warning.hold_flag,
        "reminder": "These figures are a historical backtest. They are not a forecast and not advice.",
    }


def _closed(trades: list[Trade]) -> list[Trade]:
    closed = [trade for trade in trades if trade.closed and trade.net_r is not None]
    return sorted(closed, key=lambda trade: (pd.Timestamp(trade.exit_date), pd.Timestamp(trade.entry_date)))


def _exit_mix(trades: list[Trade]) -> dict[str, int]:
    mix: dict[str, int] = {}
    for trade in trades:
        mix[trade.exit_reason] = mix.get(trade.exit_reason, 0) + 1
    return mix


def _last(equity: pd.DataFrame, column: str) -> float | None:
    if equity is None or len(equity) == 0:
        return None
    return float(equity[column].iloc[-1])


def _return(start: float, end: float | None) -> float | None:
    if end is None or start <= 0:
        return None
    return end / start - 1


def _cagr(start_value: float, end_value: float | None, equity: pd.DataFrame) -> float | None:
    if end_value is None or start_value <= 0 or end_value <= 0 or len(equity) < 2:
        return None
    days = (pd.Timestamp(equity["date"].iloc[-1]) - pd.Timestamp(equity["date"].iloc[0])).days
    if days < 1:
        return None
    years = days / 365.25
    return (end_value / start_value) ** (1 / years) - 1


def _max_drawdown_pct(equity: pd.DataFrame) -> float | None:
    if equity is None or len(equity) == 0:
        return None
    values = equity["strategy"].astype(float)
    peak = values.cummax()
    if (peak <= 0).any():
        return None
    return float((values / peak - 1).min())


def _plain(summary: Summary, result: BacktestResult) -> str:
    if summary.trades == 0:
        return (
            f"No closed trades for {result.ticker or 'this ticker'} in this window. "
            "A strict filter (a close above a long average, plus a rare dip) can stay quiet for years. "
            "Unfilled limit orders, if any, were cancelled rather than chased."
        )
    ev = summary.ev_r or 0.0
    if ev > 0.005:
        edge = f"the average closed trade made {ev:.2f} R after costs"
    elif ev < -0.005:
        edge = f"the average closed trade lost {abs(ev):.2f} R after costs"
    else:
        edge = "the average closed trade was about flat after costs"
    beat = "The compound growth is not comparable yet."
    if summary.cagr is not None and summary.buy_hold_cagr is not None:
        if summary.cagr > summary.buy_hold_cagr:
            beat = (
                f"Compound growth was {_pct(summary.cagr)} a year, "
                f"against {_pct(summary.buy_hold_cagr)} for buying and holding the same ticker."
            )
        else:
            beat = (
                f"Compound growth was {_pct(summary.cagr)} a year, "
                f"against {_pct(summary.buy_hold_cagr)} for buying and holding the same ticker."
            )
    exposure = ""
    if summary.exposure is not None:
        exposure = (
            f" The account was in the trade on {_pct(summary.exposure)} of days, "
            "and in cash the rest, which is why the growth rate and the average R answer different questions."
        )
    sample = ""
    if summary.trades < 30:
        sample = f" {summary.trades} trades is a small sample; the Lab does not judge a rule before about 30."
    return (
        f"{summary.trades} closed trades, win rate {_pct(summary.win_rate or 0)}. {edge[:1].upper()}{edge[1:]}. "
        f"{beat}{exposure}{sample}"
    )


def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.1%}"


def _round(value: float | None) -> float | None:
    if value is None:
        return None
    if math.isinf(value):
        return None
    return round(float(value), 4)


def _day(value) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return pd.Timestamp(value).strftime("%Y-%m-%d")
