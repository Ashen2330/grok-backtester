"""Run one or more rules across a list of tickers.

This is the Lab's large-cap study, using the same engine as the one-ticker
page. Nothing here reimplements a fill, a fee, or a stop. Each name is its
own account. The pooled row stacks those trades. It does not merge the cash
into one portfolio.

The preset lists are today's large caps. A name that fell out of the index
is not in the list, so a study on a preset is flattered. That is survivorship
bias, and the page says so.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pandas as pd

from backtester.data import DataError, detect_market, is_tw_etf, normalize_ticker, warmup_calendar_days
from backtester.engine import BacktestResult, Sizing, Strategy, Trade, run_backtest
from backtester.metrics import Summary, early_warning, profit_factor, summarize
from backtester.money import format_money, money_summary


# Community Cloud gets unhappy if one click downloads hundreds of names.
MAX_TICKERS = 50

# TWSE listed-company market-cap ranking, 4 December 2026 (ROC 115/12/04).
# 0050 is on that ranking. Bare numbers are completed to .TW at parse time.
PRESET_TW_LARGE_CAPS: tuple[str, ...] = (
    "2330",
    "2454",
    "2317",
    "2308",
    "3711",
    "0050",
    "1303",
    "2881",
    "2383",
    "2882",
    "3037",
    "2891",
    "2412",
    "2303",
    "3017",
    "2408",
    "2382",
    "3443",
    "2885",
    "2345",
)

# Largest S&P 100 names in December 2026, one share class (GOOGL, not also
# GOOG), plus the two ETFs the Lab actually trades.
PRESET_US_LARGE_CAPS: tuple[str, ...] = (
    "SPY",
    "QQQ",
    "AAPL",
    "NVDA",
    "MSFT",
    "AMZN",
    "GOOGL",
    "AVGO",
    "TSLA",
    "META",
    "LLY",
    "WMT",
    "JPM",
    "BRK-B",
    "AMD",
    "V",
    "XOM",
    "JNJ",
    "COST",
    "MA",
    "PG",
    "KO",
)

PRESET_NOTE = (
    "These presets are today's large caps: the TWSE market-cap ranking of "
    "4 December 2026, including 0050, and a December 2026 slice of the S&P 100 "
    "plus SPY and QQQ. Names that dropped out of the list are missing, so the "
    "results are flattered. That is survivorship bias."
)


@dataclass
class BatchRow:
    """One ticker and one rule, or a download that failed for every rule."""

    ticker: str
    strategy: str
    error: str = ""
    summary: Summary | None = None
    result: BacktestResult | None = None


@dataclass
class Pooled:
    """Every closed trade of one rule, stacked. Not one combined account."""

    strategy: str
    trades: int
    win_rate: float | None
    ev_r: float | None
    profit_factor: float | None
    flag: str
    beat_line: str
    tickers_beat: int
    tickers_compared: int


@dataclass
class BatchReport:
    rows: list[BatchRow] = field(default_factory=list)
    pooled: list[Pooled] = field(default_factory=list)
    dropped: int = 0
    warning: str = ""


def parse_tickers(text: str) -> tuple[list[str], list[tuple[str, str]]]:
    """Split a paste into Yahoo symbols, in the order typed, without duplicates.

    Commas, spaces, and newlines all separate names. ``2330`` becomes
    ``2330.TW``. A token that is not a symbol comes back in the second list
    as ``(token, message)`` so the page can show it instead of crashing.
    """
    symbols: list[str] = []
    rejected: list[tuple[str, str]] = []
    seen: set[str] = set()
    for token in re.split(r"[\s,;]+", text.strip()):
        if not token:
            continue
        try:
            symbol = normalize_ticker(token)
        except DataError as exc:
            rejected.append((token, str(exc)))
            continue
        if symbol not in seen:
            seen.add(symbol)
            symbols.append(symbol)
    return symbols, rejected


def clip_tickers(symbols: list[str], limit: int = MAX_TICKERS) -> tuple[list[str], int]:
    """Keep the first ``limit`` names. The integer is how many were left off."""
    if len(symbols) <= limit:
        return list(symbols), 0
    return list(symbols[:limit]), len(symbols) - limit


def warmup_for(strategies: list[Strategy]) -> int:
    """Calendar days of extra history so the longest average is ready on day one."""
    periods = [200]
    for strategy in strategies:
        for attr in (
            "trend_period",
            "exit_period",
            "atr_period",
            "lookback",
            "high_lookback",
            "range_lookback",
            "rsi_period",
        ):
            value = getattr(strategy, attr, None)
            if isinstance(value, int):
                periods.append(value)
        spec = getattr(strategy, "spec", None)
        if isinstance(spec, dict):
            from backtester.rules_dsl import longest_period

            periods.append(longest_period(spec))
    return warmup_calendar_days(max(periods))


def pooled_from_trades(strategy: str, trades: list[Trade]) -> dict:
    """Win rate, EV, and profit factor of one stacked list of trades.

    A ticker with three losses counts three times. A ticker with one win
    counts once. The pool is not an average of the per-ticker averages.
    """
    closed = [trade for trade in trades if trade.closed and trade.net_r is not None]
    closed.sort(key=lambda trade: (pd.Timestamp(trade.exit_date), pd.Timestamp(trade.entry_date), id(trade)))
    net = [float(trade.net_r) for trade in closed]
    wins = sum(value > 0 for value in net)
    warning = early_warning(closed)
    return {
        "strategy": strategy,
        "trades": len(closed),
        "win_rate": (wins / len(closed)) if closed else None,
        "ev_r": (sum(net) / len(net)) if net else None,
        "profit_factor": profit_factor(net),
        "flag": flag_label(warning),
    }


def flag_label(warning) -> str:
    """One cell of text for the early-warning column."""
    if not warning.ready:
        return f"not yet ({warning.trades} trades)"
    flags = []
    if warning.pf_flag:
        flags.append("PF")
    if warning.win_flag:
        flags.append("win rate")
    if warning.hold_flag:
        flags.append("hold")
    if not flags:
        return "none"
    return "review: " + ", ".join(flags)


def beat_counts(summaries: list[Summary]) -> tuple[int, int]:
    """How many names beat buy-and-hold, and how many could be compared.

    A name with no CAGR (the window was too short, or the account went to
    zero) is left out of both numbers. Beating means a strictly higher CAGR.
    """
    compared = [
        summary
        for summary in summaries
        if summary.cagr is not None and summary.buy_hold_cagr is not None
    ]
    beats = sum(1 for summary in compared if summary.cagr > summary.buy_hold_cagr)
    return beats, len(compared)


def beat_line(strategy: str, summaries: list[Summary]) -> str:
    beats, compared = beat_counts(summaries)
    noun = "ticker" if compared == 1 else "tickers"
    return f"{strategy} beat buy-and-hold on {beats} of {compared} {noun}."


def run_batch(
    symbols: list[str],
    strategies: list[Strategy],
    *,
    load_bars,
    sizing: Sizing,
    trade_start,
    trade_end,
    rejected: list[tuple[str, str]] | None = None,
    on_progress=None,
    limit: int = MAX_TICKERS,
) -> BatchReport:
    """Backtest every rule on every name. A bad name becomes a row, not a crash.

    ``load_bars(symbol, start, end)`` is the download. The page passes its
    cached Yahoo function. Tests pass a function that returns made-up bars.

    ``on_progress(done, total, label)`` is called after each name so the
    page can move a progress bar. It is optional.
    """
    kept, dropped = clip_tickers(symbols, limit)
    report = BatchReport(dropped=dropped)
    if dropped:
        report.warning = (
            f"The list had {len(symbols)} names. This run kept the first {limit} "
            f"and left {dropped} off, so one click stays within a small server."
        )
    warmup_days = warmup_for(strategies) if strategies else 0
    download_start = (pd.Timestamp(trade_start) - pd.Timedelta(days=warmup_days)).strftime("%Y-%m-%d")
    download_end = pd.Timestamp(trade_end).strftime("%Y-%m-%d")
    total = max(len(kept), 1)

    for token, message in rejected or []:
        report.rows.append(BatchRow(ticker=token, strategy="", error=message))

    for index, symbol in enumerate(kept, start=1):
        if on_progress is not None:
            on_progress(index - 1, total, symbol)
        try:
            market = detect_market(symbol)
            etf = is_tw_etf(symbol)
            bars = load_bars(symbol, download_start, download_end)
        except DataError as exc:
            report.rows.append(BatchRow(ticker=symbol, strategy="", error=str(exc)))
            continue
        except Exception as exc:
            report.rows.append(BatchRow(ticker=symbol, strategy="", error=_short(exc)))
            continue
        if not strategies:
            report.rows.append(BatchRow(ticker=symbol, strategy="", error="No rule was selected."))
            continue
        for strategy in strategies:
            name = getattr(strategy, "name", None) or strategy.__class__.__name__
            try:
                result = run_backtest(
                    bars,
                    strategy,
                    market=market,
                    is_etf=etf,
                    sizing=sizing,
                    trade_start=trade_start,
                    ticker=symbol,
                )
            except Exception as exc:
                report.rows.append(BatchRow(ticker=symbol, strategy=str(name), error=_short(exc)))
                continue
            report.rows.append(
                BatchRow(ticker=symbol, strategy=str(name), summary=summarize(result), result=result)
            )
    if on_progress is not None:
        on_progress(total, total, "Done")

    by_strategy: dict[str, list[BatchRow]] = {}
    for row in report.rows:
        if row.summary is None or not row.strategy:
            continue
        by_strategy.setdefault(row.strategy, []).append(row)
    for strategy, rows in by_strategy.items():
        trades: list[Trade] = []
        for row in rows:
            if row.result is not None:
                trades.extend(row.result.trades)
        stats = pooled_from_trades(strategy, trades)
        summaries = [row.summary for row in rows if row.summary is not None]
        beats, compared = beat_counts(summaries)
        report.pooled.append(
            Pooled(
                strategy=strategy,
                trades=stats["trades"],
                win_rate=stats["win_rate"],
                ev_r=stats["ev_r"],
                profit_factor=stats["profit_factor"],
                flag=stats["flag"],
                beat_line=beat_line(strategy, summaries),
                tickers_beat=beats,
                tickers_compared=compared,
            )
        )
    return report


def summary_frame(report: BatchReport) -> pd.DataFrame:
    """Per-name rows, then one pooled row per rule. Numbers stay numbers so a click sorts them."""
    records = []
    for row in report.rows:
        records.append(_row_record(row))
    for pooled in report.pooled:
        records.append(
            {
                "row": "pooled",
                "ticker": "(all names)",
                "strategy": pooled.strategy,
                "trades": pooled.trades,
                "win_rate": pooled.win_rate,
                "ev_r": pooled.ev_r,
                "profit_factor": pooled.profit_factor,
                "max_dd_r": None,
                "max_dd_pct": None,
                "cagr": None,
                "buy_hold_cagr": None,
                "beats_buy_hold": pooled.beat_line,
                "early_warning": pooled.flag,
                "error": "",
            }
        )
    return pd.DataFrame.from_records(records)


def money_frame(report: BatchReport) -> pd.DataFrame:
    """Beginner view: one row per name and rule, final money against buy-and-hold."""
    rows = []
    for row in report.rows:
        if row.summary is None or row.result is None:
            rows.append(
                {
                    "Ticker": row.ticker,
                    "Rule": row.strategy,
                    "Started with": "",
                    "Rule ended with": "",
                    "Buy and hold ended with": "",
                    "Result": "",
                    "Rule total return": None,
                    "Buy and hold total return": None,
                    "Trades that made money": "",
                    "Note": row.error,
                }
            )
            continue
        money = money_summary(row.result)
        rows.append(
            {
                "Ticker": row.ticker,
                "Rule": row.strategy,
                "Started with": format_money(money.start_value, money.market),
                "Rule ended with": format_money(money.rule_final, money.market),
                "Buy and hold ended with": format_money(money.hold_final, money.market),
                "Result": money.verdict,
                "Rule total return": money.rule_return,
                "Buy and hold total return": money.hold_return,
                "Trades that made money": f"{money.wins} of {money.trades}",
                "Note": "",
            }
        )
    return pd.DataFrame(rows)


def trades_frame(report: BatchReport) -> pd.DataFrame:
    """Every trade from every successful cell, with the name and the rule in front."""
    from backtester.metrics import trades_table

    frames = []
    for row in report.rows:
        if row.result is None:
            continue
        table = trades_table(row.result.trades)
        if table.empty:
            continue
        table.insert(0, "strategy", row.strategy)
        table.insert(0, "ticker", row.ticker)
        frames.append(table)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def _row_record(row: BatchRow) -> dict:
    summary = row.summary
    if summary is None:
        return {
            "row": "ticker",
            "ticker": row.ticker,
            "strategy": row.strategy,
            "trades": None,
            "win_rate": None,
            "ev_r": None,
            "profit_factor": None,
            "max_dd_r": None,
            "max_dd_pct": None,
            "cagr": None,
            "buy_hold_cagr": None,
            "beats_buy_hold": "",
            "early_warning": "",
            "error": row.error,
        }
    beats = ""
    if summary.cagr is not None and summary.buy_hold_cagr is not None:
        beats = "yes" if summary.cagr > summary.buy_hold_cagr else "no"
    return {
        "row": "ticker",
        "ticker": row.ticker,
        "strategy": row.strategy,
        "trades": summary.trades,
        "win_rate": summary.win_rate,
        "ev_r": summary.ev_r,
        "profit_factor": summary.profit_factor if summary.profit_factor != float("inf") else None,
        "max_dd_r": summary.max_dd_r,
        "max_dd_pct": summary.max_dd_pct,
        "cagr": summary.cagr,
        "buy_hold_cagr": summary.buy_hold_cagr,
        "beats_buy_hold": beats,
        "early_warning": flag_label(summary.warning),
        "error": "",
    }


def _short(exc: Exception) -> str:
    text = str(exc).strip() or exc.__class__.__name__
    if len(text) > 240:
        text = text[:240] + "…"
    return text
