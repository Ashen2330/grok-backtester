"""Ticker cleanup and Yahoo-shaped tables. No network."""

import pandas as pd
import pytest

from backtester.data import DataError, detect_market, is_tw_etf, normalize_ticker, standardize_bars


def test_bare_taiwan_codes_gain_the_suffix():
    assert normalize_ticker("2330") == "2330.TW"
    assert normalize_ticker("0050.tw") == "0050.TW"
    assert normalize_ticker(" spy ") == "SPY"
    assert normalize_ticker("brk-b") == "BRK-B"
    assert normalize_ticker("6488.TWO") == "6488.TWO"


def test_bad_tickers_are_refused_before_any_download():
    with pytest.raises(DataError):
        normalize_ticker("")
    with pytest.raises(DataError):
        normalize_ticker("SPY; rm -rf")
    with pytest.raises(DataError):
        normalize_ticker("hello world")


def test_market_and_etf_detection():
    assert detect_market("2330") == "TW"
    assert detect_market("0050.TW") == "TW"
    assert detect_market("SPY") == "US"
    assert is_tw_etf("0050") is True
    assert is_tw_etf("00878.TW") is True
    assert is_tw_etf("2330.TW") is False
    assert is_tw_etf("SPY") is False


def test_standardize_flattens_a_yahoo_multiindex_and_drops_bad_rows():
    index = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    columns = pd.MultiIndex.from_product([["Open", "High", "Low", "Close", "Volume"], ["2330.TW"]])
    frame = pd.DataFrame(
        [
            [100, 101, 99, 100.5, 10],
            [100, 90, 95, 94, 10],  # high below low
            [0, 1, 1, 1, 10],  # non-positive open
        ],
        index=index,
        columns=columns,
    )
    clean = standardize_bars(frame, "2330.TW")
    assert list(clean.columns) == ["date", "open", "high", "low", "close", "volume"]
    assert len(clean) == 1
    assert clean.loc[0, "close"] == pytest.approx(100.5)
    assert str(clean.loc[0, "date"].date()) == "2024-01-02"
