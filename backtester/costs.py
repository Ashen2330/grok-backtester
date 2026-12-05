"""Broker costs for one round trip.

Taiwan (the Lab fee model in theories-v1.md, section 0)
-------------------------------------------------------
* Commission: 0.1425% of the trade value, charged on the buy and again
  on the sell. The minimum is NT$20 per order. Rounded to the nearest
  dollar, halves rounded away from zero (a broker's half-up rule).
  The older Double Seven script used Python's bankers rounding, which
  differs by at most NT$1. This app uses half-up and says so.
* Sell tax (securities transaction tax), sell side only:
  0.3% for a stock, 0.1% for an ETF such as 0050.
  There is no tax on the buy.

United States (Ku's broker, from the v1 brief)
-----------------------------------------------
* 0.08% of the trade value per online order, buy and sell.
* No minimum, and no foreign-exchange add-on.
  The December 2025 Double Seven script also charged 0.05% FX each
  side. That add-on is not part of v1.

R, the risk unit, is computed in ``engine`` from the fill prices.
Costs only change the dollar profit that R is measured on.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP


# Stored as decimals so 0.1425% of a round number stays exact.
TW_COMMISSION_RATE = Decimal("0.001425")
TW_COMMISSION_MIN = Decimal("20")
TW_STOCK_TAX = Decimal("0.003")
TW_ETF_TAX = Decimal("0.001")
US_COMMISSION_RATE = Decimal("0.0008")


class CostError(ValueError):
    """A market or a price the cost model does not know what to do with."""


def _money(value: float | Decimal) -> Decimal:
    """Turn a trade value into Decimal without binary-float surprises."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CostError(f"Trade value must be a number, got {value!r}.")
    if isinstance(value, float):
        # str(100000.0) is "100000.0", which Decimal accepts exactly.
        return Decimal(str(value))
    return Decimal(value)


def _half_up(amount: Decimal) -> Decimal:
    """Nearest NT$1, with a trailing .5 rounded away from zero."""
    return amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def tw_commission(trade_value: float) -> tuple[float, bool]:
    """Taiwan commission for one order, and whether the NT$20 floor bound.

    Returns ``(fee, minimum_applied)``. ``minimum_applied`` is true when
    0.1425% of the trade was below NT$20, which is the usual case on the
    Lab's small positions and a rare case on a NT$100,000 account.
    """
    value = _money(trade_value)
    if value < 0:
        raise CostError("Trade value cannot be negative.")
    raw = _half_up(value * TW_COMMISSION_RATE)
    if raw < TW_COMMISSION_MIN:
        return float(TW_COMMISSION_MIN), True
    return float(raw), False


def tw_sell_tax(sell_value: float, is_etf: bool) -> float:
    """Taiwan securities transaction tax, charged only on the sell."""
    value = _money(sell_value)
    if value < 0:
        raise CostError("Trade value cannot be negative.")
    rate = TW_ETF_TAX if is_etf else TW_STOCK_TAX
    return float(_half_up(value * rate))


def us_commission(trade_value: float) -> float:
    """US online-order commission. No minimum, no rounding up to a cent."""
    value = _money(trade_value)
    if value < 0:
        raise CostError("Trade value cannot be negative.")
    return float(value * US_COMMISSION_RATE)


@dataclass(frozen=True)
class RoundTrip:
    """Every fee on one completed trade, in account currency (NT$ or US$)."""

    buy_commission: float
    sell_commission: float
    sell_tax: float
    buy_minimum_applied: bool
    sell_minimum_applied: bool

    @property
    def total(self) -> float:
        return self.buy_commission + self.sell_commission + self.sell_tax

    @property
    def minimum_applied(self) -> bool:
        return self.buy_minimum_applied or self.sell_minimum_applied


def round_trip_cost(
    buy_value: float, sell_value: float, market: str, is_etf: bool
) -> RoundTrip:
    """Fees for buying ``buy_value`` and later selling ``sell_value``.

    ``market`` is ``"TW"`` or ``"US"``. ``is_etf`` only changes the
    Taiwan sell tax. US trades have no sell tax in this model.
    """
    if market == "TW":
        buy, buy_min = tw_commission(buy_value)
        sell, sell_min = tw_commission(sell_value)
        tax = tw_sell_tax(sell_value, is_etf)
        return RoundTrip(buy, sell, tax, buy_min, sell_min)
    if market == "US":
        return RoundTrip(
            us_commission(buy_value),
            us_commission(sell_value),
            0.0,
            False,
            False,
        )
    raise CostError(f"Unknown market {market!r}. Use 'TW' or 'US'.")


def describe_costs(market: str, is_etf: bool) -> str:
    """One paragraph for the sidebar, in the words the fee schedule uses."""
    if market == "TW":
        tax = "0.1% ETF" if is_etf else "0.3% stock"
        kind = "an ETF" if is_etf else "a stock"
        return (
            f"Taiwan, treated as {kind}. Commission is 0.1425% of the trade "
            f"on the buy and again on the sell, with a NT$20 minimum per order. "
            f"Sell tax is {tax}. There is no tax on the buy."
        )
    if market == "US":
        return (
            "United States. Commission is 0.08% of the trade per online order, "
            "on the buy and again on the sell. No minimum and no foreign-exchange add-on."
        )
    raise CostError(f"Unknown market {market!r}.")
