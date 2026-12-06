"""Small frames and trades shared by the tests. Not collected by pytest."""

from __future__ import annotations

import pandas as pd

from backtester.engine import EntryTiming, Strategy, Trade


def bars(n: int = 40, start: str = "2020-01-02", price: float = 100.0, step: float = 0.0) -> pd.DataFrame:
    """Business days. Open is the previous close, so a limit at yesterday's close can fill."""
    dates = pd.bdate_range(start, periods=n)
    close = [price + step * i for i in range(n)]
    open_ = [price] + close[:-1]
    return pd.DataFrame(
        {
            "date": dates,
            "open": open_,
            "high": [max(o, c) + 1 for o, c in zip(open_, close)],
            "low": [min(o, c) - 1 for o, c in zip(open_, close)],
            "close": close,
            "volume": [1_000] * n,
        }
    )


class Scripted(Strategy):
    """Fires on one bar, so the engine tests don't depend on an indicator."""

    def __init__(
        self,
        signal_at,
        exit_at=None,
        stop_pct=0.05,
        time_stop=None,
        timing: EntryTiming = "next_open",
    ):
        self.signal_at = signal_at
        self.exit_at = exit_at
        self.stop_pct = stop_pct
        self._time = time_stop
        self._timing: EntryTiming = timing
        self.name = "scripted"

    @property
    def entry_timing(self) -> EntryTiming:
        return self._timing

    def entry_signal(self, frame, i) -> bool:
        return i == self.signal_at

    def signal_exit(self, frame, i, position):
        if self.exit_at is not None and i == self.exit_at:
            return "signal"
        return None

    def risk_distance(self, frame, signal_index, entry_price, market):
        return self.stop_pct * entry_price

    def time_stop_sessions(self):
        return self._time

    def describe(self) -> str:
        return "scripted"

    def fill_note(self) -> str:
        return "scripted"


def make_trade(net_r: float, hold: int = 3, day: str = "2024-01-02", reason: str = "signal") -> Trade:
    stamp = pd.Timestamp(day)
    return Trade(
        signal_date=stamp,
        entry_date=stamp,
        exit_date=None if reason == "open" else stamp,
        entry_price=100.0,
        exit_price=100.0,
        shares=10,
        stop_price=95.0,
        risk_distance=5.0,
        stop_was_armed=True,
        exit_reason=reason,
        hold_sessions=hold,
        buy_cost=1.0,
        sell_cost=1.0,
        gross_pnl=net_r * 50,
        net_pnl=net_r * 50,
        gross_r=net_r,
        net_r=net_r,
        minimum_commission_applied=False,
    )
