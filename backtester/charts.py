"""Plotly figures for the equity curve, the price, and the early-warning lines.

The figures are ordinary Plotly objects. ``app.py`` is what puts them
on the page. Colors are the same greens and reds as the rest of the app
so a screenshot reads as one document.
"""

from __future__ import annotations

import math

import pandas as pd
import plotly.graph_objects as go

from backtester.engine import BacktestResult
from backtester.metrics import PF_REVIEW_LINE, Summary


_GREEN = "#1F4B3A"
_RED = "#9B3A2F"
_BLUE = "#2C6E9B"
_SAND = "#B08968"
_INK = "#1C1917"
_GRID = "#E4DDD2"

_EXIT_COLOR = {
    "signal": _BLUE,
    "calendar": _BLUE,
    "stop": _RED,
    "take_profit": "#1D6A6A",
    "time": _SAND,
    "open": _SAND,
}


def equity_figure(result: BacktestResult) -> go.Figure:
    """Account value against buy-and-hold of the same ticker."""
    equity = result.equity
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=equity["date"],
            y=equity["strategy"],
            name="This rule",
            line=dict(color=_GREEN, width=2),
        )
    )
    fig.add_trace(
        go.Scatter(
            x=equity["date"],
            y=equity["buy_hold"],
            name="Buy and hold",
            line=dict(color=_SAND, width=1.6, dash="dash"),
        )
    )
    _polish(fig, "Account value")
    fig.update_yaxes(title="Account value", gridcolor=_GRID)
    return fig


def money_figure(result: BacktestResult) -> go.Figure:
    """Beginner view: account value in currency, the rule against buy-and-hold, drawn large."""
    from backtester.money import currency_symbol

    symbol = currency_symbol(result.market)
    equity = result.equity
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=equity["date"],
            y=equity["strategy"],
            name="This rule",
            line=dict(color=_GREEN, width=3),
            hovertemplate=symbol + "%{y:,.0f}",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=equity["date"],
            y=equity["buy_hold"],
            name="Just buying and holding",
            line=dict(color=_SAND, width=3, dash="dash"),
            hovertemplate=symbol + "%{y:,.0f}",
        )
    )
    _polish(fig, f"What your {symbol}{result.starting_capital:,.0f} would have become")
    fig.update_layout(height=520, margin=dict(l=16, r=16, t=96, b=16))
    fig.update_layout(legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0))
    fig.update_yaxes(title=f"Account value ({symbol})", gridcolor=_GRID, tickprefix=symbol, separatethousands=True)
    return fig


def price_figure(result: BacktestResult) -> go.Figure:
    """Close, the averages the rule used, and a marker for every fill."""
    prices = result.prices
    if len(result.equity):
        start = result.equity["date"].iloc[0]
        end = result.equity["date"].iloc[-1]
        prices = prices[(prices["date"] >= start) & (prices["date"] <= end)]
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=prices["date"],
            y=prices["close"],
            name="Close",
            line=dict(color=_INK, width=1.3),
        )
    )
    if "sma_trend" in prices.columns:
        fig.add_trace(
            go.Scatter(
                x=prices["date"],
                y=prices["sma_trend"],
                name="Trend average",
                line=dict(color=_GREEN, width=1.2),
            )
        )
    if "sma_exit" in prices.columns:
        fig.add_trace(
            go.Scatter(
                x=prices["date"],
                y=prices["sma_exit"],
                name="Exit average",
                line=dict(color=_BLUE, width=1, dash="dot"),
            )
        )
    _markers(fig, result, "Buy", "entry")
    _event_markers(fig, result, prices)
    for reason, color in _EXIT_COLOR.items():
        subset = [trade for trade in result.trades if trade.exit_reason == reason and trade.exit_date is not None]
        if not subset:
            continue
        label = {"open": "Still open", "take_profit": "Take profit"}.get(reason, reason.capitalize())
        fig.add_trace(
            go.Scatter(
                x=[trade.exit_date for trade in subset],
                y=[trade.exit_price for trade in subset],
                mode="markers",
                name=label,
                marker=dict(symbol="triangle-down", size=9, color=color),
            )
        )
    _polish(fig, result.ticker or "Price")
    fig.update_yaxes(title="Price", gridcolor=_GRID)
    return fig


def profit_factor_figure(summary: Summary) -> go.Figure | None:
    """Rolling 25-trade profit factor, with the Lab's 1.15 line."""
    rolling = summary.warning.rolling
    if rolling is None or len(rolling) == 0:
        return None
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=rolling["exit_date"],
            y=rolling["profit_factor"].replace([math.inf, -math.inf], pd.NA),
            name="Profit factor",
            line=dict(color=_GREEN, width=2),
        )
    )
    fig.add_hline(
        y=PF_REVIEW_LINE,
        line_dash="dash",
        line_color=_RED,
        annotation_text="1.15 review line",
        annotation_position="top left",
    )
    _polish(fig, f"Rolling {summary.warning.window}-trade profit factor")
    fig.update_yaxes(title="Profit factor", gridcolor=_GRID, range=[0, _pf_top(rolling)])
    return fig


def win_rate_figure(summary: Summary) -> go.Figure | None:
    """Rolling win rate against the full-sample win rate and the 10-point line."""
    rolling = summary.warning.rolling
    full = summary.warning.win_full
    if rolling is None or len(rolling) == 0 or full is None:
        return None
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=rolling["exit_date"],
            y=rolling["win_rate"],
            name="Rolling win rate",
            line=dict(color=_GREEN, width=2),
        )
    )
    fig.add_hline(
        y=full,
        line_color=_INK,
        annotation_text="Full-period win rate",
        annotation_position="top left",
    )
    fig.add_hline(
        y=max(0.0, full - 0.10),
        line_dash="dash",
        line_color=_RED,
        annotation_text="10 points below",
        annotation_position="bottom left",
    )
    _polish(fig, f"Rolling {summary.warning.window}-trade win rate")
    fig.update_yaxes(title="Win rate", tickformat=".0%", gridcolor=_GRID, range=[0, 1])
    return fig


def _event_markers(fig: go.Figure, result: BacktestResult, prices: pd.DataFrame) -> None:
    """Diamonds on the sessions events mapped to. Taken entries are green."""
    log = getattr(result, "events", None)
    if log is None or len(log) == 0 or "entry_session" not in getattr(log, "columns", []):
        return
    if len(prices) == 0:
        return
    lookup = {
        pd.Timestamp(day).tz_localize(None).normalize(): float(price)
        for day, price in zip(prices["date"], prices["close"])
    }
    xs = []
    ys = []
    colors = []
    texts = []
    for record in log.itertuples(index=False):
        raw_day = getattr(record, "entry_session", None)
        if raw_day is None or pd.isna(raw_day):
            continue
        day = pd.Timestamp(raw_day).tz_localize(None).normalize()
        price = lookup.get(day)
        if price is None:
            continue
        status = str(getattr(record, "status", ""))
        label = str(getattr(record, "label", "") or "")
        when = str(getattr(record, "time_local", "") or "")
        value = getattr(record, "value", None)
        bits = [bit for bit in (status, when, label) if bit]
        if value is not None and isinstance(value, (int, float)) and math.isfinite(float(value)):
            bits.append(f"value {float(value):g}")
        xs.append(day)
        ys.append(price)
        colors.append(_GREEN if status == "taken" else _SAND)
        texts.append(" · ".join(bits))
    if not xs:
        return
    fig.add_trace(
        go.Scatter(
            x=xs,
            y=ys,
            mode="markers",
            name="Event",
            text=texts,
            hoverinfo="text",
            marker=dict(symbol="diamond", size=11, color=colors, line=dict(width=1, color=_INK)),
        )
    )


def _markers(fig: go.Figure, result: BacktestResult, name: str, side: str) -> None:
    trades = [trade for trade in result.trades if trade.entry_date is not None]
    if not trades or side != "entry":
        return
    fig.add_trace(
        go.Scatter(
            x=[trade.entry_date for trade in trades],
            y=[trade.entry_price for trade in trades],
            mode="markers",
            name=name,
            marker=dict(symbol="triangle-up", size=10, color=_GREEN),
        )
    )


def _pf_top(rolling: pd.DataFrame) -> float:
    finite = [float(value) for value in rolling["profit_factor"] if value is not None and math.isfinite(float(value))]
    if not finite:
        return 3
    return max(3.0, min(8.0, max(finite) * 1.1))


def _polish(fig: go.Figure, title: str) -> None:
    fig.update_layout(
        title=dict(text=title, font=dict(size=16, color=_INK)),
        template="plotly_white",
        height=420,
        margin=dict(l=16, r=16, t=56, b=16),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        hovermode="x unified",
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=_INK, size=13),
    )
    fig.update_xaxes(gridcolor=_GRID)
