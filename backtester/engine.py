"""A one-position, long-only backtest on daily bars.

The loop below is the whole simulator. It is written as a straight walk
forward so you can read it next to the rulebook.

Fill convention
---------------
Signals are decided at the close, using only that bar and earlier bars.

What happens next depends on the strategy's ``entry_timing``:

* ``next_open`` — buy at the next session's open. This is the default for
  Double Seven and IBS: the published write-ups fill at the signal close,
  which you cannot actually get, and the Lab's own script treats the next
  open as the fill you can get.
* ``next_limit`` — a limit buy on the next session, at a price the strategy
  names (for T-RSI2b: the signal close in Taiwan, and 0.5% under it in the
  US). If the next open is already at or below the limit, you are filled
  at the open. If the low later touches the limit, you are filled at the
  limit. If the whole session stays above the limit, there is no fill and
  the order is cancelled. The rulebook calls this "no chasing".
* ``signal_close`` — buy at the signal bar's own close. Turn-of-month uses
  this because the calendar is known ahead of time and the note says to
  buy that close.
* ``this_open`` — buy at this session's open. Event dates use it: the
  event list has already named the session, so there is no extra
  one-day lag and no limit.

Exits are never taken on the entry session. Taiwan settlement in the
rulebook is explicit about this (entry day is day 0, the earliest exit
is day 1), and the same rule is used for US so the two markets stay
comparable.

On each later session the engine checks, in this order:

1. Stop. Taiwan: the close, standing in for the Lab's 1:10 PM check.
   A wick through the stop does not count — that was the panic-day lesson.
   US: a resting stop. If the low touches it, the fill is the stop price,
   unless the open already gapped through it, in which case the fill is
   the open.
2. Take-profit, when the strategy names one. Taiwan: the close, and a
   wick does not count. US: a resting limit. If the high touches it, the
   fill is the target, unless the open already gapped through it, in
   which case the fill is the open.
3. The strategy's own exit (close back above the 5-day average, a 7-day
   high, day +3 of the new month, ...), filled at that close.
4. The time stop, filled at that close. "5 sessions after the entry day"
   means the exit bar is five bars after the entry bar, which is how the
   December 2025 script counted (``k - j >= 5``).

A stop on the same bar as another exit wins, including a take-profit,
because the stop would have been the order that was already resting.

One position at a time. The session you exit on is not reused as a new
signal; the next bar is the first one that can signal again.

R
-
R is the distance from the entry fill to the initial stop:
``shares * (entry - stop)``. A result of -1 R means the stop was hit and
costs made it a little worse than the planned risk. When a run turns the
stop off (the published Double Seven / IBS variant), R is still measured
against the Lab stop distance, so the number can be compared with a run
that uses the stop. The trade list says when that is happening.

An open trade at the last bar is marked to that close, including the
sell fee you would pay if you sold it, so the equity curve ends at a
realizable value. It is not counted in win rate, EV, or profit factor.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import pandas as pd

from backtester.costs import round_trip_cost


class EngineError(ValueError):
    """The bars or the strategy cannot be simulated."""


# The four timings ``run_backtest`` already understands. Anything else raises.
EntryTiming = Literal["next_open", "next_limit", "signal_close", "this_open"]


@dataclass
class Sizing:
    """How many shares one signal turns into.

    ``full`` puts the whole account into the trade. Cash sits idle while
    the rule is flat, so the CAGR is what this one rule would have done
    to the account, and it is comparable to buy-and-hold.

    ``fixed_risk`` risks a fixed amount of currency per trade (the Lab
    uses NT$500) and refuses a position bigger than ``cap`` (the Lab uses
    NT$12,500). This is where the NT$20 commission floor shows up.

    ``percent_risk`` risks ``risk_pct`` of the current account value and
    never spends more than the cash on hand.

    In every mode, R uses the shares you actually got times the stop
    distance. The rulebook is explicit that R is actual risk, not the
    NT$500 you meant to risk, when the cap gets in the way.
    """

    mode: str = "full"
    starting_capital: float = 100_000.0
    risk_amount: float = 500.0
    cap: float = 12_500.0
    risk_pct: float = 0.02

    def __post_init__(self) -> None:
        if self.mode not in {"full", "fixed_risk", "percent_risk"}:
            raise EngineError("Sizing mode must be full, fixed_risk, or percent_risk.")
        if self.starting_capital <= 0:
            raise EngineError("Starting capital has to be positive.")
        if self.risk_amount <= 0 or self.cap <= 0:
            raise EngineError("Risk amount and the position cap have to be positive.")
        if not 0 < self.risk_pct <= 1:
            raise EngineError("Risk percent has to be between 0 and 100%.")


@dataclass
class Trade:
    """One position, closed or still open at the end of the data."""

    signal_date: pd.Timestamp
    entry_date: pd.Timestamp
    exit_date: pd.Timestamp | None
    entry_price: float
    exit_price: float | None
    shares: float
    stop_price: float | None
    risk_distance: float
    stop_was_armed: bool
    exit_reason: str
    hold_sessions: int | None
    buy_cost: float
    sell_cost: float
    gross_pnl: float | None
    net_pnl: float | None
    gross_r: float | None
    net_r: float | None
    minimum_commission_applied: bool
    event_time: str = ""
    event_label: str = ""
    event_value: float | None = None
    target_price: float | None = None

    @property
    def closed(self) -> bool:
        return self.exit_reason != "open"


@dataclass
class BacktestResult:
    """Everything the charts and the statistics read. No hidden state."""

    ticker: str
    market: str
    is_etf: bool
    trades: list[Trade]
    equity: pd.DataFrame
    prices: pd.DataFrame
    starting_capital: float
    unfilled: int
    skipped: int
    fill_note: str
    rule_text: str
    ignored: int = 0
    event_driven: bool = False
    events: pd.DataFrame | None = None


@dataclass
class _Pending:
    signal_index: int
    execute_index: int
    limit_price: float | None


@dataclass
class Position:
    """Live position handed to ``signal_exit`` and ``profit_target``.

    ``Trade`` is the record written when that position closes or the data ends.
    """

    signal_index: int
    entry_index: int
    entry_price: float
    shares: float
    stop_price: float | None
    risk_distance: float
    stop_was_armed: bool
    buy_cost: float
    buy_minimum: bool
    event_time: str = ""
    event_label: str = ""
    event_value: float | None = None
    target_price: float | None = None


class Strategy:
    """Interface every rule implements. Subclass this and fill in the methods.

    ``prepare`` may add columns. It must keep the same rows in the same
    order. ``entry_signal`` and ``signal_exit`` may only read row ``i``
    and earlier rows.
    """

    name: str = "strategy"
    event_driven: bool = False

    @property
    def entry_timing(self) -> EntryTiming:
        return "next_open"

    def prepare(self, frame: pd.DataFrame) -> pd.DataFrame:
        return frame

    def entry_note(self, frame: pd.DataFrame, signal_index: int) -> dict:
        """Optional label stored on the trade. Event rules fill this in."""
        del frame, signal_index
        return {}

    def profit_target(self, position: Position) -> float | None:
        """A take-profit price, or None when the rule has no target."""
        del position
        return None

    def finalize(self, trades, trade_start, last_date) -> None:
        """Hook after the last bar. Event rules label which dates were used."""
        del trades, trade_start, last_date

    def entry_signal(self, frame: pd.DataFrame, i: int) -> bool:
        raise NotImplementedError

    def signal_exit(self, frame: pd.DataFrame, i: int, position: Position) -> str | None:
        """An exit label such as ``"signal"`` or ``"calendar"``, or None to hold."""
        return None

    def risk_distance(
        self, frame: pd.DataFrame, signal_index: int, entry_price: float, market: str
    ) -> float | None:
        """How far the stop sits from the entry. Also the size of 1 R.

        Return None to skip the trade (the indicator was not ready).
        """
        raise NotImplementedError

    def stops_enabled(self) -> bool:
        return True

    def time_stop_sessions(self) -> int | None:
        return None

    def limit_price(self, frame: pd.DataFrame, signal_index: int, market: str) -> float:
        return float(frame.at[signal_index, "close"])

    def fill_note(self) -> str:
        return ""

    def describe(self) -> str:
        return self.name


def run_backtest(
    frame: pd.DataFrame,
    strategy: Strategy,
    *,
    market: str,
    is_etf: bool,
    sizing: Sizing,
    trade_start,
    ticker: str = "",
) -> BacktestResult:
    """Run ``strategy`` on ``frame`` and return trades plus the equity curve.

    ``frame`` must already contain every warmup bar. Signals are ignored
    before ``trade_start``; those earlier bars exist so a 200-day average
    is ready on the first day of the test. ``market`` is ``"TW"`` or ``"US"``.
    """
    if market not in {"TW", "US"}:
        raise EngineError("Market must be TW or US.")
    prices = _prepare(frame, strategy)
    start = pd.Timestamp(trade_start)
    if getattr(start, "tzinfo", None) is not None:
        start = start.tz_localize(None)
    start = start.normalize()

    cash = float(sizing.starting_capital)
    position: Position | None = None
    pending: _Pending | None = None
    trades: list[Trade] = []
    unfilled = 0
    skipped = 0
    ignored = 0
    equity_rows: list[dict] = []

    window_indexes = [i for i in range(len(prices)) if prices.at[i, "date"] >= start]
    if not window_indexes:
        raise EngineError("No bars on or after the start date.")
    first = window_indexes[0]
    last = window_indexes[-1]
    bh_shares, bh_cash = _buy_and_hold_position(
        sizing.starting_capital, float(prices.at[first, "close"]), market, is_etf
    )

    for i in range(len(prices)):
        exited_today = False
        if position is not None and i > position.entry_index:
            fill = _exit_fill(prices, i, position, strategy, market)
            if fill is not None:
                exit_price, reason = fill
                cash = _close_trade(prices, position, i, exit_price, reason, market, is_etf, cash, trades)
                position = None
                exited_today = True

        if position is None and pending is not None and pending.execute_index == i and not exited_today:
            filled = _match_buy(prices.iloc[i], pending.limit_price)
            signal_index = pending.signal_index
            pending = None
            if filled is None:
                unfilled += 1
            else:
                opened = _try_open(
                    prices, strategy, signal_index, i, filled, market, is_etf, sizing, cash
                )
                if opened is None:
                    skipped += 1
                else:
                    position, cash = opened

        # A signal is a close-of-day decision. Skipping the exit bar matches
        # the Lab script, which resumes the search on the bar after the exit.
        # Event entries are already a session open, so the same rule ignores
        # an event on a day a position is open and on the day it exits.
        in_window = prices.at[i, "date"] >= start
        if (
            in_window
            and strategy.entry_timing == "this_open"
            and (position is not None or exited_today)
            and strategy.entry_signal(prices, i)
        ):
            ignored += 1

        if position is None and pending is None and not exited_today and in_window:
            if bool(strategy.entry_signal(prices, i)):
                if strategy.entry_timing == "signal_close":
                    opened = _try_open(
                        prices,
                        strategy,
                        i,
                        i,
                        float(prices.at[i, "close"]),
                        market,
                        is_etf,
                        sizing,
                        cash,
                    )
                    if opened is None:
                        skipped += 1
                    else:
                        position, cash = opened
                elif strategy.entry_timing == "this_open":
                    opened = _try_open(
                        prices,
                        strategy,
                        i,
                        i,
                        float(prices.at[i, "open"]),
                        market,
                        is_etf,
                        sizing,
                        cash,
                    )
                    if opened is None:
                        skipped += 1
                    else:
                        position, cash = opened
                elif i + 1 < len(prices):
                    limit = None
                    if strategy.entry_timing == "next_limit":
                        limit = float(strategy.limit_price(prices, i, market))
                    elif strategy.entry_timing != "next_open":
                        raise EngineError(
                            f"Unknown entry timing {strategy.entry_timing!r}."
                        )
                    pending = _Pending(i, i + 1, limit)
                else:
                    unfilled += 1

        if in_window:
            mark = cash
            if position is not None:
                mark += position.shares * float(prices.at[i, "close"])
            close = float(prices.at[i, "close"])
            bh_value = bh_cash + bh_shares * close
            if i == last and bh_shares > 0:
                bh_value -= _sell_fee(bh_shares * close, market, is_etf)
            equity_rows.append(
                {
                    "date": prices.at[i, "date"],
                    "strategy": mark,
                    "buy_hold": bh_value,
                    "close": close,
                    "in_market": 1 if position is not None else 0,
                }
            )

    if position is not None:
        # The last chart point is what you would receive if you sold the close.
        last_close = float(prices.at[last, "close"])
        hypothetical_sell, _ = _sell_fee_parts(position.shares * last_close, market, is_etf)
        if equity_rows:
            equity_rows[-1]["strategy"] -= hypothetical_sell
        _record_open(prices, position, last, last_close, market, is_etf, trades)

    strategy.finalize(trades, start, prices.at[last, "date"])
    event_log = getattr(strategy, "event_log", None)
    equity = pd.DataFrame(equity_rows)
    return BacktestResult(
        ticker=ticker,
        market=market,
        is_etf=is_etf,
        trades=trades,
        equity=equity,
        prices=prices,
        starting_capital=float(sizing.starting_capital),
        unfilled=unfilled,
        skipped=skipped,
        fill_note=strategy.fill_note(),
        rule_text=strategy.describe(),
        ignored=ignored,
        event_driven=bool(getattr(strategy, "event_driven", False)),
        events=None if event_log is None else event_log.copy(),
    )


def _prepare(frame: pd.DataFrame, strategy: Strategy) -> pd.DataFrame:
    required = {"date", "open", "high", "low", "close"}
    missing = required - set(frame.columns)
    if missing:
        raise EngineError(f"Price history is missing {', '.join(sorted(missing))}.")
    prices = frame.copy()
    prices["date"] = pd.to_datetime(prices["date"]).dt.tz_localize(None).dt.normalize()
    prices = prices.sort_values("date").reset_index(drop=True)
    if prices["date"].duplicated().any():
        raise EngineError("Price history has two rows on the same date.")
    prepared = strategy.prepare(prices)
    if len(prepared) != len(prices):
        raise EngineError("A strategy's prepare() must keep every row.")
    prepared = prepared.reset_index(drop=True)
    return prepared


def _match_buy(bar: pd.Series, limit: float | None) -> float | None:
    """Fill price for a buy on this bar, or None if a limit was not touched."""
    open_ = float(bar["open"])
    if open_ <= 0:
        return None
    if limit is None:
        return open_
    if open_ <= limit:
        # The session opened through the limit, so the fill is the open.
        return open_
    if float(bar["low"]) <= limit:
        return float(limit)
    return None


def _stop_fill(bar: pd.Series, stop: float, market: str) -> float | None:
    """Fill price if the stop triggers on this bar, else None. See the module note."""
    if market == "TW":
        if float(bar["close"]) <= stop:
            return float(bar["close"])
        return None
    if float(bar["low"]) <= stop:
        if float(bar["open"]) <= stop:
            return float(bar["open"])
        return float(stop)
    return None


def _exit_fill(frame, i: int, position: Position, strategy: Strategy, market: str):
    bar = frame.iloc[i]
    if strategy.stops_enabled() and position.stop_price is not None:
        stopped = _stop_fill(bar, position.stop_price, market)
        if stopped is not None:
            return stopped, "stop"
    target = strategy.profit_target(position)
    filled_target = _target_fill(bar, target, market)
    if filled_target is not None:
        return filled_target, "take_profit"
    label = strategy.signal_exit(frame, i, position)
    if label:
        return float(bar["close"]), label
    sessions = strategy.time_stop_sessions()
    if sessions is not None and (i - position.entry_index) >= sessions:
        return float(bar["close"]), "time"
    return None


def _target_fill(bar: pd.Series, target: float | None, market: str) -> float | None:
    """Fill price if the take-profit triggers on this bar, else None.

    Same convention as the stop: Taiwan uses the close, the US can fill
    during the session. A gap through the target fills at the open.
    """
    if target is None or not math.isfinite(target) or target <= 0:
        return None
    if market == "TW":
        if float(bar["close"]) >= target:
            return float(bar["close"])
        return None
    if float(bar["high"]) >= target:
        if float(bar["open"]) >= target:
            return float(bar["open"])
        return float(target)
    return None


def _try_open(
    frame,
    strategy: Strategy,
    signal_index: int,
    entry_index: int,
    entry_price: float,
    market: str,
    is_etf: bool,
    sizing: Sizing,
    cash: float,
) -> tuple[Position, float] | None:
    if entry_price <= 0 or cash <= 0:
        return None
    distance = strategy.risk_distance(frame, signal_index, entry_price, market)
    if distance is None or not math.isfinite(distance) or distance <= 0 or distance >= entry_price:
        return None
    shares = _shares_for(cash, entry_price, distance, market, sizing)
    if shares <= 0:
        return None
    notional = shares * entry_price
    buy_cost, buy_min = _buy_fee_parts(notional, market)
    if notional + buy_cost > cash + 1e-6:
        return None
    stop = entry_price - distance if strategy.stops_enabled() else None
    note = strategy.entry_note(frame, signal_index) or {}
    opened = Position(
        signal_index=signal_index,
        entry_index=entry_index,
        entry_price=entry_price,
        shares=shares,
        stop_price=stop,
        risk_distance=distance,
        stop_was_armed=strategy.stops_enabled(),
        buy_cost=buy_cost,
        buy_minimum=buy_min,
        event_time=str(note.get("event_time") or ""),
        event_label=str(note.get("event_label") or ""),
        event_value=_event_value(note.get("event_value")),
    )
    opened.target_price = strategy.profit_target(opened)
    return opened, cash - notional - buy_cost


def _event_value(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _close_trade(
    frame, position: Position, exit_index: int, exit_price: float, reason: str,
    market: str, is_etf: bool, cash: float, trades: list[Trade],
) -> float:
    sell_value = position.shares * exit_price
    sell_cost, sell_min = _sell_fee_parts(sell_value, market, is_etf)
    cash_after = cash + sell_value - sell_cost
    trades.append(_make_trade(frame, position, exit_index, exit_price, reason, sell_cost, sell_min))
    return cash_after


def _record_open(
    frame, position: Position, last_index: int, last_close: float,
    market: str, is_etf: bool, trades: list[Trade],
) -> None:
    sell_cost, sell_minimum = _sell_fee_parts(position.shares * last_close, market, is_etf)
    trades.append(
        _make_trade(frame, position, last_index, last_close, "open", sell_cost, sell_minimum)
    )


def _make_trade(
    frame, position: Position, exit_index: int, exit_price: float, reason: str,
    sell_cost: float, sell_minimum: bool,
) -> Trade:
    gross = (exit_price - position.entry_price) * position.shares
    net = gross - position.buy_cost - sell_cost
    risk_cash = position.shares * position.risk_distance
    gross_r = gross / risk_cash
    net_r = net / risk_cash
    return Trade(
        signal_date=frame.at[position.signal_index, "date"],
        entry_date=frame.at[position.entry_index, "date"],
        exit_date=None if reason == "open" else frame.at[exit_index, "date"],
        entry_price=position.entry_price,
        exit_price=exit_price,
        shares=position.shares,
        stop_price=position.stop_price,
        risk_distance=position.risk_distance,
        stop_was_armed=position.stop_was_armed,
        exit_reason=reason,
        hold_sessions=int(exit_index - position.entry_index),
        buy_cost=position.buy_cost,
        sell_cost=sell_cost,
        gross_pnl=gross,
        net_pnl=net,
        gross_r=gross_r,
        net_r=net_r,
        minimum_commission_applied=position.buy_minimum or sell_minimum,
        event_time=position.event_time,
        event_label=position.event_label,
        event_value=position.event_value,
        target_price=position.target_price,
    )


def _shares_for(cash: float, entry: float, distance: float, market: str, sizing: Sizing) -> float:
    affordable = _max_affordable(cash, entry, market)
    if sizing.mode == "full":
        raw = affordable
    elif sizing.mode == "fixed_risk":
        by_risk = sizing.risk_amount / distance
        by_cap = sizing.cap / entry
        raw = min(by_risk, by_cap, affordable)
    else:
        by_risk = (cash * sizing.risk_pct) / distance
        raw = min(by_risk, affordable)
    shares = _round_shares_down(raw, market)
    while shares > 0:
        fee, _ = _buy_fee_parts(shares * entry, market)
        if shares * entry + fee <= cash + 1e-6:
            return shares
        shares = _step_down(shares, market)
    return 0.0


def _max_affordable(cash: float, entry: float, market: str) -> float:
    if market == "US":
        return cash / (entry * 1.0008)
    # Taiwan: either the percentage commission or the NT$20 floor will bind.
    after_minimum = (cash - 20.0) / entry
    after_percent = cash / (entry * (1.0 + 0.001425))
    if after_minimum <= 0:
        return 0.0
    return min(after_minimum, after_percent)


def _round_shares_down(raw: float, market: str) -> float:
    if raw <= 0:
        return 0.0
    if market == "TW":
        # Odd lots are allowed. Whole shares only; we round down so the
        # order cannot cost more than the cash we reserved.
        return float(math.floor(raw + 1e-9))
    return math.floor(raw * 10000 + 1e-9) / 10000


def _step_down(shares: float, market: str) -> float:
    if market == "TW":
        return shares - 1
    return math.floor((shares - 0.0001) * 10000 + 1e-9) / 10000


def _buy_fee_parts(notional: float, market: str) -> tuple[float, bool]:
    cost = round_trip_cost(notional, 0.0, market, is_etf=False)
    # round_trip_cost on a zero sell still charges a Taiwan minimum
    # commission and a zero tax. For sizing we want the buy side only.
    if market == "TW":
        from backtester.costs import tw_commission

        return tw_commission(notional)
    return cost.buy_commission, False


def _sell_fee_parts(notional: float, market: str, is_etf: bool) -> tuple[float, bool]:
    if market == "TW":
        from backtester.costs import tw_commission, tw_sell_tax

        commission, minimum = tw_commission(notional)
        return commission + tw_sell_tax(notional, is_etf), minimum
    from backtester.costs import us_commission

    return us_commission(notional), False


def _sell_fee(notional: float, market: str, is_etf: bool) -> float:
    fee, _ = _sell_fee_parts(notional, market, is_etf)
    return fee


def _buy_and_hold_position(capital: float, price: float, market: str, is_etf: bool) -> tuple[float, float]:
    """Shares and leftover cash for buying and holding ``price`` with ``capital``.

    ``is_etf`` does not change the buy (there is no buy-side tax). It is
    accepted so the call site reads the same as a strategy buy.
    """
    del is_etf
    if price <= 0 or capital <= 0:
        return 0.0, capital
    shares = _shares_for(
        capital,
        price,
        distance=price,  # unused when mode is full
        market=market,
        sizing=Sizing(mode="full", starting_capital=capital),
    )
    if shares <= 0:
        return 0.0, capital
    fee, _ = _buy_fee_parts(shares * price, market)
    return shares, capital - shares * price - fee
