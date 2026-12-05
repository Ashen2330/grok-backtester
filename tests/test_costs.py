"""The fee schedule: Taiwan minimum and tax, US 0.08% with no minimum."""

import pytest

from backtester.costs import (
    describe_costs,
    round_trip_cost,
    tw_commission,
    tw_sell_tax,
    us_commission,
)


def test_taiwan_minimum_binds_on_a_small_order():
    # 5,000 * 0.1425% = 7.125, which rounds half-up to 7, then the NT$20 floor binds.
    fee, minimum = tw_commission(5_000)
    assert fee == 20
    assert minimum is True


def test_taiwan_commission_rounds_half_up():
    # 20,000 * 0.001425 = 28.5 → 29. Python's bankers round would have given 28.
    fee, minimum = tw_commission(20_000)
    assert fee == 29
    assert minimum is False
    # 100,000 * 0.001425 = 142.5 → 143.
    fee, minimum = tw_commission(100_000)
    assert fee == 143
    assert minimum is False


def test_taiwan_sell_tax_stock_versus_etf():
    assert tw_sell_tax(10_000, is_etf=False) == 30  # 0.3%
    assert tw_sell_tax(10_000, is_etf=True) == 10  # 0.1%
    # 3,333 * 0.003 = 9.999 → 10.
    assert tw_sell_tax(3_333, is_etf=False) == 10


def test_us_commission_has_no_minimum():
    assert us_commission(10_000) == pytest.approx(8.0)
    assert us_commission(50) == pytest.approx(0.04)


def test_round_trip_uses_the_market():
    tw = round_trip_cost(5_000, 5_000, "TW", is_etf=False)
    etf = round_trip_cost(5_000, 5_000, "TW", is_etf=True)
    us = round_trip_cost(5_000, 5_000, "US", is_etf=False)
    # Both Taiwan orders hit the NT$20 floor. The stock pays more tax than the ETF.
    assert tw.total == 20 + 20 + 15
    assert etf.total == 20 + 20 + 5
    assert us.total == pytest.approx(5_000 * 0.0008 * 2)
    assert us.sell_tax == 0
    assert "0.08%" in describe_costs("US", False)
    assert "0.1%" in describe_costs("TW", True)
    assert "0.3%" in describe_costs("TW", False)
