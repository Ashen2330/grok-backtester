"""grok-backtester, the page.

The page opens on "What do you want to test?": a plain-English rule box,
a ticker, and one tap for a built-in rule, your own event dates, or an
Elon post preset. The result is drawn under that step. Dates, fees, the
stop or take-profit, and starting capital sit in a collapsed expander.
Their defaults are already filled in.

Four paths share one engine:

* One ticker, built-in rule. Tap T-RSI2b, T-D7, T-IBS, or T-TOM. The Lab
  numbers can be edited in Advanced settings. No API key.
* One ticker, plain English. Grok turns a sentence into a JSON spec, the
  checker in ``rules_dsl`` accepts or rejects it, and you see the rule in
  words. Test this rule runs that checked spec. With no key, this path
  explains how to add one and can still run a built-in example that never
  calls the API. A sentence about events uses the same checker. The dates
  still come from you.
* One ticker, event dates. A CSV, a paste, or an Elon preset is the buy
  signal. The app does not call X.
* Batch. The same engine, once per name, for a pasted list or a large-cap
  preset. A bad name is a row with a message.

``streamlit run app.py`` is the entry point Streamlit Community Cloud uses.
"""

from __future__ import annotations

import html
import json
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

from backtester.batch import (
    MAX_TICKERS,
    PRESET_NOTE,
    PRESET_TW_LARGE_CAPS,
    PRESET_US_LARGE_CAPS,
    parse_tickers,
    money_frame,
    run_batch,
    summary_frame,
    trades_frame,
)
from backtester.ai import (
    AIError,
    explain_results,
    get_api_key,
    get_model,
    translate_rule,
)
from backtester.charts import (
    equity_figure,
    money_figure,
    price_figure,
    profit_factor_figure,
    win_rate_figure,
)
from backtester.costs import describe_costs
from backtester.data import (
    DataError,
    detect_market,
    fetch_daily_bars,
    is_tw_etf,
    normalize_ticker,
    warmup_calendar_days,
)
from backtester.engine import EngineError, Sizing, Strategy, run_backtest
from backtester.events import (
    DEFAULT_HOLD_SESSIONS,
    DEFAULT_STOP_PCT,
    DEFAULT_TAKE_PROFIT_PCT,
    EventError,
    EventStrategy,
    mapping_note,
    parse_events,
    preview_frame,
    small_sample_note,
)
from backtester.metrics import Summary, summarize, trades_table
from backtester.money import (
    DISCLAIMER,
    MoneySummary,
    ai_payload as money_ai_payload,
    default_capital,
    format_money,
    headline,
    money_summary,
    pct,
)
from backtester.rules_dsl import (
    EVENT_EXAMPLE_SPEC,
    EVENT_EXAMPLE_TEXT,
    EXAMPLE_SPEC,
    EXAMPLE_TEXT,
    RuleError,
    explain_rule,
    longest_period,
)
from backtester.strategies import DoubleSeven, FilteredIBS, RSI2b, RuleStrategy, TurnOfMonth


_EVENTS_DIR = Path(__file__).resolve().parent / "data" / "events"
_COVERAGE_NOTE = (
    "From a scan of about 11,000 original posts, 8 January 2025 through 6 December 2026. "
    "Small gaps remain: mainly 1–8 January 2025, 31 January–19 February 2025, "
    "28 February–8 March 2025, and scattered overnight hours."
)
_EXAMPLE_EVENT_FILES = (
    (
        _EVENTS_DIR / "elon_musk_100m_views.csv",
        "Load example: Elon Musk posts over 100M views",
        "72 @elonmusk posts over 100 million views, 16 January 2025 through 9 October 2026. " + _COVERAGE_NOTE,
    ),
    (
        _EVENTS_DIR / "elon_musk_50m_views.csv",
        "Load example: Elon Musk posts over 50M views",
        "1,027 @elonmusk posts over 50 million views, 9 January 2025 through 11 November 2026. "
        "Includes the 100 million posts. " + _COVERAGE_NOTE,
    ),
)


st.set_page_config(
    page_title="grok-backtester",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed",
)

_NO_KEY = (
    "Add an xAI key to turn a new sentence into a rule. "
    "The strategy buttons, the event lists, and the example buttons already work without one.\n\n"
    "Locally: set the environment variable `XAI_API_KEY`, or copy "
    "`.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and paste the key.\n\n"
    "On Streamlit Community Cloud: open the app's Settings → Secrets and add a line "
    '`XAI_API_KEY = "xai-..."` (and optionally `XAI_MODEL = "grok-4.7"`).'
)

_BUILTINS = (
    ("T-RSI2b", "Close above the 200-day average and RSI(2) below 5."),
    ("T-D7", "Double Seven: lowest close of 7 days, while above the long average."),
    ("T-IBS", "Filtered IBS: close in the bottom of the day's range."),
    ("T-TOM", "Turn of the month."),
)


@st.cache_data(ttl=60 * 60 * 12, show_spinner=False)
def load_bars(ticker: str, start_iso: str, end_iso: str) -> pd.DataFrame:
    """Cached download. The cache key is the ticker and the dates, nothing else.

    Twelve hours is long enough that a classroom demo does not hammer Yahoo,
    and short enough that a bad day of data does not stick around forever.
    """
    return fetch_daily_bars(ticker, start_iso, end_iso)


def _beginner() -> bool:
    """Beginner is the default. The switch is inside Advanced settings."""
    return st.session_state.get("view_mode", "Beginner") == "Beginner"


def _load_event_file(path: Path) -> None:
    """Remember a CSV for the event widgets. Called before those widgets are built."""
    token = int(st.session_state.get("event_csv_token", 0))
    st.session_state["event_csv_bytes"] = path.read_bytes()
    st.session_state["event_csv_name"] = path.name
    st.session_state["event_text"] = ""
    st.session_state["event_csv_token"] = token + 1


def _remember_event_file(filename: str) -> None:
    """Load a bundled CSV without leaving the test that is already selected."""
    path = _EVENTS_DIR / filename
    if path.is_file():
        _load_event_file(path)


def _clear_event_file() -> None:
    token = int(st.session_state.get("event_csv_token", 0))
    st.session_state.pop("event_csv_bytes", None)
    st.session_state.pop("event_csv_name", None)
    st.session_state["event_csv_token"] = token + 1


def _use_example(kind: str) -> None:
    """Fill the rule box with a sentence the checker already accepts. No API call."""
    if kind == "event":
        text, spec = EVENT_EXAMPLE_TEXT, EVENT_EXAMPLE_SPEC
    else:
        text, spec = EXAMPLE_TEXT, EXAMPLE_SPEC
    st.session_state.rule_text = text
    st.session_state.parsed_spec = spec
    st.session_state.parsed_for_text = text
    st.session_state.explanation = None
    st.session_state.explained_for = None
    st.session_state.active_test = "plain"
    st.session_state.plain_force = False
    st.session_state.elon_set_ticker = False


def _pick_plain() -> None:
    st.session_state.active_test = "plain"
    st.session_state.plain_force = True
    st.session_state.elon_set_ticker = False


def _pick_builtin(name: str) -> None:
    st.session_state.active_test = "builtin"
    st.session_state.builtin_choice = name
    st.session_state.elon_set_ticker = False


def _pick_events() -> None:
    """Own dates. A preset file loaded earlier is cleared so the box starts empty."""
    previous = st.session_state.get("event_source")
    st.session_state.active_test = "events"
    st.session_state.event_source = "custom"
    st.session_state.elon_set_ticker = False
    st.session_state.event_file_missing = ""
    if previous in {"elon100", "elon50"}:
        _clear_event_file()


def _pick_elon(source: str, filename: str) -> None:
    """One tap: load that post list, and use TSLA when the ticker is still the default."""
    path = _EVENTS_DIR / filename
    if path.is_file():
        _load_event_file(path)
        st.session_state.event_file_missing = ""
    else:
        st.session_state.event_file_missing = filename
    st.session_state.active_test = "events"
    st.session_state.event_source = source
    current = str(st.session_state.get("ticker_input", "0050.TW")).strip().upper()
    if current in {"", "0050.TW", "0050"}:
        st.session_state.ticker_input = "TSLA"
        st.session_state.elon_set_ticker = True
    else:
        st.session_state.elon_set_ticker = False


def _tap(col, label: str, key: str, help_text: str, selected: bool, callback, args: tuple = ()) -> None:
    col.button(
        label,
        help=help_text,
        width="stretch",
        key=key,
        type="primary" if selected else "secondary",
        wrap=True,
        on_click=callback,
        args=args,
    )


def main() -> None:
    _css()
    symbol = _start_step()
    if symbol is None:
        st.stop()
    market = detect_market(symbol)
    start, end, sizing, is_etf, strategy, event_cfg, model = _advanced(symbol, market)
    if start is None or end is None or start >= end:
        st.error("The start date has to be before the end date.")
    else:
        _show_active(symbol, market, is_etf, start, end, sizing, strategy, event_cfg, model)
        with st.expander("Batch: test many tickers"):
            _batch_panel(start, end, sizing)
    st.divider()
    st.caption(
        "grok-backtester · MIT License · Copyright 2026 Ashen2330 · "
        "Built with Grok · Historical backtest, not financial advice · Prices from Yahoo Finance"
    )


def _start_step() -> str | None:
    """The first block on the page. Returns the normalized ticker, or None."""
    active = st.session_state.get("active_test")
    source = st.session_state.get("event_source")
    builtin = st.session_state.get("builtin_choice")
    if "ticker_input" not in st.session_state:
        st.session_state.ticker_input = "0050.TW"
    if "rule_text" not in st.session_state:
        st.session_state.rule_text = ""

    with st.container(border=True):
        st.markdown('<h1 class="ask">What do you want to test?</h1>', unsafe_allow_html=True)
        st.caption(
            "Type a rule and a ticker, or tap a starting point. "
            "It runs right away, and the result shows up below. "
            "A typed rule is checked as data. Nothing the model returns is executed as code."
        )
        st.text_area(
            "Rule",
            key="rule_text",
            height=110,
            placeholder="Buy TSLA when RSI(2) < 10, sell when it closes above the 5-day average",
        )
        ticker_col, run_col = st.columns([2, 1], vertical_alignment="bottom")
        with ticker_col:
            raw = st.text_input("Ticker", key="ticker_input")
        with run_col:
            _tap(
                run_col,
                "Test this rule",
                "test_rule",
                "Check the sentence, then run it on this ticker.",
                active in (None, "plain"),
                _pick_plain,
            )
        symbol = None
        try:
            symbol = normalize_ticker(raw)
        except DataError as exc:
            st.error(str(exc))
        if symbol is not None:
            where = "Taiwan" if detect_market(symbol) == "TW" else "United States"
            st.caption(f"Using {symbol} · {where}")
            if (
                st.session_state.get("elon_set_ticker")
                and symbol == "TSLA"
                and active == "events"
                and source in {"elon100", "elon50"}
            ):
                st.caption(
                    "Ticker set to TSLA, the usual name for these posts. "
                    "Change it above to test another symbol."
                )

        st.caption("Built-in strategies")
        builtin_cols = st.columns(4)
        for col, (name, help_text) in zip(builtin_cols, _BUILTINS):
            _tap(
                col,
                name,
                f"pick_{name}",
                help_text,
                active == "builtin" and builtin == name,
                _pick_builtin,
                (name,),
            )

        st.caption("Event dates — upload, paste, or an Elon preset")
        event_cols = st.columns(3)
        _tap(
            event_cols[0],
            "Event dates",
            "pick_events",
            "Upload a CSV or paste dates. This page does not call X.",
            active == "events" and source == "custom",
            _pick_events,
        )
        for col, source_id, (path, _label, note) in zip(
            event_cols[1:],
            ("elon100", "elon50"),
            _EXAMPLE_EVENT_FILES,
        ):
            _tap(
                col,
                "Elon 100M" if source_id == "elon100" else "Elon 50M",
                f"pick_{source_id}",
                note,
                active == "events" and source == source_id,
                _pick_elon,
                (source_id, path.name),
            )

        st.caption("Examples the checker already accepts. No API call.")
        example_cols = st.columns(2)
        _tap(
            example_cols[0],
            "Example rule",
            "load_example_rule",
            EXAMPLE_TEXT,
            False,
            _use_example,
            ("price",),
        )
        _tap(
            example_cols[1],
            "Example event rule",
            "load_example_event",
            EVENT_EXAMPLE_TEXT,
            False,
            _use_example,
            ("event",),
        )
    return symbol


def _advanced(symbol: str, market: str):
    """Fees, dates, stops, and capital. The widgets exist while the expander is closed."""
    with st.expander("Advanced settings"):
        st.caption(
            "Dates, fees, stop or take-profit, and starting capital. "
            "Beginner is the simulated-money view. Defaults are already set."
        )
        st.radio(
            "View",
            ["Beginner", "Expert"],
            index=0,
            horizontal=True,
            key="view_mode",
            help="Beginner shows simulated money: what your account would have grown to. "
            "Expert shows R-multiples, profit factor and the early-warning panel.",
        )
        today = date.today()
        start = st.date_input("Start", value=today - timedelta(days=365 * 10), key="start_date")
        end = st.date_input("End", value=today, key="end_date")
        sizing = _sizing_controls(market, st)
        is_etf = _etf_choice(symbol, market, st)
        strategy = None
        event_cfg = None
        if st.session_state.get("active_test") == "builtin":
            st.markdown("**Rule numbers**")
            try:
                strategy = _builtin_controls(market, st)
            except EngineError as exc:
                st.error(str(exc))
        if st.session_state.get("active_test") == "events":
            st.markdown("**Stop, take-profit, and hold**")
            st.caption(
                "Used by Event dates and the Elon presets. "
                "A typed event rule uses the stop and target named in the sentence."
            )
            event_cfg = _event_controls(st)
        if "xai_model" not in st.session_state:
            st.session_state.xai_model = get_model()
        model = st.text_input(
            "Model",
            key="xai_model",
            help="xAI's docs recommended grok-4.7 for text when this app was written. The id is yours to change.",
        )
    return start, end, sizing, is_etf, strategy, event_cfg, model


def _show_active(symbol, market, is_etf, start, end, sizing, strategy, event_cfg, model) -> None:
    active = st.session_state.get("active_test")
    if active == "builtin":
        if strategy is None:
            return
        _run_and_show(symbol, market, is_etf, start, end, sizing, strategy, _warmup_for(strategy))
        return
    if active == "events":
        if event_cfg is None:
            return
        _event_panel(symbol, market, is_etf, start, end, sizing, event_cfg)
        return
    if active == "plain":
        _plain_english(symbol, market, is_etf, start, end, sizing, model)
        return
    st.caption("Nothing running yet. Type a rule or tap one of the choices above.")


def _run_and_show(symbol, market, is_etf, start, end, sizing, strategy: Strategy, warmup_days: int) -> None:
    """Download, simulate, and draw. Shared by the built-in rules and a checked JSON rule."""
    download_start = pd.Timestamp(start) - pd.Timedelta(days=warmup_days)
    try:
        with st.spinner(f"Downloading {symbol}…"):
            bars = load_bars(symbol, download_start.strftime("%Y-%m-%d"), pd.Timestamp(end).strftime("%Y-%m-%d"))
    except DataError as exc:
        st.error(str(exc))
        return None
    st.caption(
        f"Test window {pd.Timestamp(start).date()} to {pd.Timestamp(end).date()}. "
        f"{len(bars)} daily bars loaded, including earlier days so the long averages exist "
        "on the first day of the window. Those earlier days are not part of the score. "
        "Prices are split- and dividend-adjusted by Yahoo."
    )
    try:
        result = run_backtest(
            bars,
            strategy,
            market=market,
            is_etf=is_etf,
            sizing=sizing,
            trade_start=start,
            ticker=symbol,
        )
    except EngineError as exc:
        st.error(str(exc))
        return None
    summary = summarize(result)
    _render_results(result, summary)
    return result, summary


def _render_results(result, summary: Summary) -> None:
    if getattr(result, "event_driven", False):
        note = small_sample_note(summary.trades)
        if note:
            st.warning(note)
    if _beginner():
        _render_beginner(result, summary)
        return
    st.subheader(result.ticker)
    st.write(summary.plain)
    with st.expander("The rule, in one paragraph"):
        st.write(result.rule_text)
        st.write(result.fill_note)

    _metric_row(summary)
    _second_metric_row(summary, result)

    left, right = st.columns(2)
    left.plotly_chart(equity_figure(result), width="stretch")
    right.plotly_chart(price_figure(result), width="stretch")
    st.caption(
        "The last point of each line is what you would receive if you sold that close, after fees. "
        "Buy and hold pays the same commission schedule once, on the way in and on the way out."
    )

    _early_warning(summary)
    _trades(result, summary)


def _render_beginner(result, summary: Summary) -> None:
    """Simulated money first. Everything in R sits in a collapsed expander."""
    money = money_summary(result)
    st.subheader(result.ticker)
    _verdict_badge(money)
    for paragraph in headline(money).split("\n\n"):
        st.markdown(f"##### {paragraph}")
    costs = "after fees and Taiwan sell tax" if result.market == "TW" else "after fees"
    st.caption(
        f"{DISCLAIMER} It assumes your starting money followed the rule, {costs}, "
        "and that you sold on the last day. Past results do not predict future ones."
    )
    st.plotly_chart(money_figure(result), width="stretch")
    st.caption(
        "The last point of each line is what you would receive if you sold that close, after fees. "
        "Dips in the green line are the rule losing money; flat stretches are the rule sitting in cash."
    )
    _money_metrics(money)
    event_sample = bool(getattr(result, "event_driven", False)) and money.trades < 10
    if money.trades < 30 and not event_sample:
        st.info(
            f"Only {money.trades} closed trades. That is a small sample, so luck could explain a lot of this result."
        )
    with st.expander("The rule, in one paragraph"):
        st.write(result.rule_text)
        st.write(result.fill_note)
    with st.expander("Advanced numbers (R, profit factor, early warning, price chart)"):
        st.write(summary.plain)
        _metric_row(summary)
        _second_metric_row(summary, result)
        st.plotly_chart(price_figure(result), width="stretch")
        _early_warning(summary)
    with st.expander("Every trade"):
        _trades(result, summary)


def _verdict_badge(money: MoneySummary) -> None:
    colors = {
        "Beat buy-and-hold": ("#1F4B3A", "#DDEBE3"),
        "Lost to buy-and-hold": ("#9B3A2F", "#F4DEDA"),
    }
    ink, fill = colors.get(money.verdict, ("#6B6459", "#EFEAE2"))
    st.markdown(
        f'<span style="display:inline-block;padding:0.3rem 0.9rem;border-radius:999px;'
        f'background:{fill};color:{ink};font-weight:650;font-size:1.05rem">{html.escape(money.verdict)}</span>',
        unsafe_allow_html=True,
    )


def _money_metrics(money: MoneySummary) -> None:
    market = money.market
    first = st.columns(3)
    first[0].metric(
        "Total return",
        pct(money.rule_return, signed=True),
        help="How much your starting money grew or shrank by the last day, after fees.",
    )
    first[1].metric(
        "Yearly growth",
        pct(money.rule_cagr, signed=True),
        help="The steady yearly rate that would turn your starting money into the final amount.",
    )
    first[2].metric(
        "Worst drop from a peak",
        pct(money.max_drop),
        help="The biggest fall your account value had from its highest point so far. Smaller is smoother.",
    )
    st.caption(
        f"Just buying and holding, for comparison: {pct(money.hold_return, signed=True)} total return, "
        f"{pct(money.hold_cagr, signed=True)} yearly growth, worst drop {pct(money.hold_max_drop)}."
    )
    second = st.columns(3)
    second[0].metric(
        "Trades that made money",
        f"{money.wins} of {money.trades}",
        help="Closed trades that finished with a profit after fees. Winning often does not guarantee winning overall.",
    )
    avg = "—"
    if money.avg_trade_pnl is not None:
        avg = f"{format_money(money.avg_trade_pnl, market, signed=True)} ({pct(money.avg_trade_pct, signed=True)})"
    second[1].metric(
        "Average per trade",
        avg,
        help="The typical gain or loss of one trade, in money and as a percent of what you put into that trade.",
    )
    second[2].metric(
        "Time invested",
        pct(money.invested),
        help="Share of days your money was in the stock. The rest of the time it sat in cash.",
    )


def _metric_row(summary: Summary) -> None:
    cols = st.columns(4)
    cols[0].metric("Closed trades", f"{summary.trades}")
    cols[1].metric("Win rate", _pct(summary.win_rate), help="Closed trades with a profit after costs.")
    cols[2].metric(
        "EV / trade",
        _r(summary.ev_r),
        help="Average net R after costs. R is the distance from the entry to the initial stop.",
    )
    cols[3].metric(
        "Profit factor",
        _pf(summary.profit_factor),
        help="Winning net R divided by the absolute value of the other trades' net R. The review line is 1.15.",
    )


def _second_metric_row(summary: Summary, result) -> None:
    cols = st.columns(4)
    cols[0].metric("Max drawdown (R)", _r(summary.max_dd_r, signed=True))
    cols[1].metric("Max drawdown", _pct(summary.max_dd_pct))
    cols[2].metric("CAGR", _pct(summary.cagr), help="Compound growth of the account over the test window.")
    cols[3].metric(
        "Buy & hold CAGR",
        _pct(summary.buy_hold_cagr),
        help=f"Buying {result.ticker} on the first day of the window and selling on the last.",
    )


def _early_warning(summary: Summary) -> None:
    warning = summary.warning
    st.subheader("Early warning")
    st.caption(
        "From the Lab-wide rule of 2026-12-05, for mean-reversion rules. "
        "A flag means review, not an automatic stop. "
        "Profit factor uses the last 25 closed trades. "
        "Win-rate drift compares that same window with the win rate of this whole run "
        "(the Lab compares live trades with an earlier backtest; this screen only has the one run)."
    )
    if not warning.ready:
        st.info(
            f"The flags turn on at {warning.window} closed trades. This run has {warning.trades}. "
            "Until then the lines at 1.15 and at 10 points below the full-period win rate are not drawn, "
            "because a shorter window would flicker."
        )
        return
    notes = []
    if warning.pf_flag:
        notes.append(
            f"Profit factor of the last {warning.window} trades is {_pf(warning.pf_value)}, below the 1.15 line."
        )
    if warning.win_flag:
        notes.append(
            f"Win rate of the last {warning.window} trades is {_pct(warning.win_recent)}, "
            f"more than 10 points below the full-period win rate of {_pct(warning.win_full)}."
        )
    if warning.hold_flag:
        notes.append(
            f"Average hold of the last {warning.window} trades is {warning.hold_recent:.1f} sessions, "
            f"more than 50% longer than the full-period average of {warning.hold_full:.1f}."
        )
    if notes:
        st.error("Review — a flag is on.\n\n" + "\n\n".join(notes))
    else:
        st.success(
            f"No flag on the last {warning.window} trades. "
            f"Profit factor {_pf(warning.pf_value)}, "
            f"win rate {_pct(warning.win_recent)} against {_pct(warning.win_full)} for the whole run."
        )
    left, right = st.columns(2)
    pf_fig = profit_factor_figure(summary)
    wr_fig = win_rate_figure(summary)
    if pf_fig is not None:
        left.plotly_chart(pf_fig, width="stretch")
    if wr_fig is not None:
        right.plotly_chart(wr_fig, width="stretch")


def _trades(result, summary: Summary) -> None:
    _event_log(result)
    st.subheader("Trades")
    if result.unfilled:
        st.caption(
            f"{result.unfilled} signal(s) did not fill. A limit that the next session never trades "
            "is cancelled. The app does not chase it."
        )
    if result.skipped:
        st.caption(
            f"{result.skipped} signal(s) were skipped because one share did not fit in the account, "
            "or the stop distance was not usable."
        )
    if summary.minimum_commission_trades:
        st.caption(
            f"The NT$20 minimum commission bound on {summary.minimum_commission_trades} closed trade(s). "
            "It shows up on small positions. Whole-account sizing on a large balance usually clears it."
        )
    open_trades = [trade for trade in result.trades if not trade.closed]
    if open_trades:
        st.caption(
            "One trade was still open on the last bar. It is marked to that close, after the sell fee, "
            "so the equity curve is realizable. It is not counted in win rate, EV, or profit factor."
        )
    table = trades_table(result.trades)
    st.dataframe(table, width="stretch", hide_index=True)
    st.download_button(
        "Download trades (CSV)",
        data=table.to_csv(index=False).encode("utf-8"),
        file_name=f"{result.ticker}_trades.csv",
        mime="text/csv",
    )


def _plain_english(symbol, market, is_etf, start, end, sizing, model) -> None:
    """Run the sentence in the rule box. The example path never calls the API."""
    api_key = get_api_key()
    raw = st.session_state.get("rule_text") or ""
    text = raw.strip()
    submit = bool(st.session_state.get("plain_force"))
    if submit:
        st.session_state.plain_force = False
    if not text:
        st.info("Type a rule in the box above, then press Test this rule. Or tap a strategy.")
        return
    already = (
        st.session_state.get("parsed_spec") is not None
        and st.session_state.get("parsed_for_text") == raw
    )
    if submit and not already:
        if not _store_spec(raw, text, api_key, model):
            return
    spec = st.session_state.get("parsed_spec")
    if spec is None or st.session_state.get("parsed_for_text") != raw:
        if not submit:
            st.caption("Press Test this rule to run this sentence.")
        return

    st.markdown("**What will actually run**")
    st.caption("The checker accepted this as data. Nothing in it is executed as code.")
    _show_rule(explain_rule(spec))
    if spec.get("summary"):
        st.caption("Grok's restatement")
        st.text(spec["summary"])
    mentioned = spec.get("mentioned_ticker") or ""
    if mentioned and mentioned != symbol:
        st.warning(
            f"The sentence mentions {mentioned}. This run uses the ticker {symbol}. "
            "Change the ticker above if you want the other symbol. The model cannot switch it."
        )
    with st.expander("JSON the engine will run"):
        st.json(spec)
        if spec.get("entry_mode") == "events":
            st.caption(
                "This is data. The checker accepted an event rule: a stop, a take-profit, and a maximum hold. "
                "It did not accept code, and it did not invent the dates."
            )
        else:
            st.caption("This is data. The checker rejected anything that is not on the indicator list.")

    events = None
    if spec.get("entry_mode") == "events":
        st.markdown("**Event dates this rule will buy**")
        st.caption(
            "The sentence does not include the dates. Upload, paste, or use a post list. "
            "Grok does not invent them. The stop and target are the ones in the sentence."
        )
        try:
            events, event_warnings = _event_inputs(show_examples=True)
        except EventError as exc:
            st.error(str(exc))
            return
        for warning in event_warnings:
            st.warning(warning)
        if events is None or events.empty:
            st.error("This rule buys on events. Upload a CSV or paste dates above, then it runs.")
            return
        zone = "Asia/Taipei" if market == "TW" else "US/Eastern"
        st.caption(f"{len(events)} event(s). Times below are UTC and {zone}.")
        st.dataframe(preview_frame(events, market), width="stretch", hide_index=True)

    try:
        if spec.get("entry_mode") == "events":
            strategy = EventStrategy.from_spec(spec, events, market)
            warmup = 0
        else:
            strategy = RuleStrategy(spec)
            warmup = warmup_calendar_days(longest_period(spec))
    except (EngineError, EventError, RuleError) as exc:
        st.error(f"The checker rejected this rule: {exc}")
        return
    shown = _run_and_show(
        symbol, market, is_etf, start, end, sizing, strategy, warmup
    )
    if shown is None:
        return
    result, summary = shown
    _explanation(api_key, model, symbol, market, is_etf, start, end, sizing, strategy, summary, result)


def _store_spec(raw: str, text: str, api_key, model) -> bool:
    """Turn the sentence into a checked spec. Returns False when there is nothing to run."""
    if text == EXAMPLE_TEXT:
        spec = EXAMPLE_SPEC
    elif text == EVENT_EXAMPLE_TEXT:
        spec = EVENT_EXAMPLE_SPEC
    elif not api_key:
        st.info(_NO_KEY)
        return False
    else:
        with st.spinner("Asking Grok for a rule spec…"):
            try:
                spec = translate_rule(text, model=(model or "").strip() or get_model(), api_key=api_key)
            except AIError as exc:
                st.error(str(exc))
                return False
    st.session_state.parsed_spec = spec
    st.session_state.parsed_for_text = raw
    st.session_state.explanation = None
    st.session_state.explained_for = None
    return True


def _explanation(api_key, model, symbol, market, is_etf, start, end, sizing, strategy, summary, result) -> None:
    """Second Grok call. Skipped entirely when there is no key."""
    st.subheader("What Grok makes of this")
    st.caption("This is a historical backtest, not financial advice. The paragraph below has to say so too.")
    if not api_key:
        st.info("Add an xAI key to have Grok explain the result. The numbers above are already complete without it.")
        return
    beginner = _beginner()
    # Enough to know whether this is the same run as the explanation we already stored.
    token = json.dumps(
        {
            "ticker": symbol,
            "start": str(start),
            "end": str(end),
            "plain": summary.plain,
            "trades": summary.trades,
            "ev": summary.ev_r,
            "model": model,
            "view": "beginner" if beginner else "expert",
        },
        default=str,
    )
    if st.session_state.get("explained_for") != token:
        payload = {
            "ticker": symbol,
            "market": market,
            "rule": strategy.describe(),
            "window_start": str(start),
            "window_end": str(end),
            "closed_trades": summary.trades,
            "win_rate": summary.win_rate,
            "ev_per_trade_r": summary.ev_r,
            "avg_win_r": summary.avg_win_r,
            "avg_loss_r": summary.avg_loss_r,
            "profit_factor": None if summary.profit_factor is not None and summary.profit_factor == float("inf") else summary.profit_factor,
            "max_drawdown_r": summary.max_dd_r,
            "max_drawdown_pct": summary.max_dd_pct,
            "cagr": summary.cagr,
            "buy_and_hold_cagr": summary.buy_hold_cagr,
            "fraction_of_days_in_the_market": summary.exposure,
            "avg_hold_sessions": summary.avg_hold,
            "exit_reasons": summary.exit_mix,
            "early_warning_ready": summary.warning.ready,
            "rolling_profit_factor": summary.warning.pf_value if summary.warning.pf_value != float("inf") else None,
            "profit_factor_flag": summary.warning.pf_flag,
            "rolling_win_rate": summary.warning.win_recent,
            "full_sample_win_rate": summary.warning.win_full,
            "win_rate_flag": summary.warning.win_flag,
            "hold_time_flag": summary.warning.hold_flag,
            "reminder": "These figures are a historical backtest. They are not a forecast and not advice.",
        }
        if beginner:
            payload = money_ai_payload(result, money_summary(result))
            payload["rule"] = strategy.describe()
        with st.spinner("Grok is reading the results…"):
            try:
                text = explain_results(
                    payload, model=model.strip() or get_model(), api_key=api_key, beginner=beginner
                )
            except AIError as exc:
                st.error(str(exc))
                return
        st.session_state.explanation = text
        st.session_state.explained_for = token
    if st.session_state.get("explanation"):
        st.markdown(st.session_state.explanation)


def _event_controls(ui) -> dict:
    """Stop, target, and hold for Event dates and the Elon presets."""
    ui.caption(
        "One position at a time. A new event is ignored while a trade is open and on the exit session. "
        f"Defaults: {DEFAULT_STOP_PCT:.0%} stop, {DEFAULT_TAKE_PROFIT_PCT:.0%} take-profit, "
        f"{DEFAULT_HOLD_SESSIONS} trading days."
    )
    stop = ui.number_input(
        "Stop-loss (%)",
        min_value=0.5,
        max_value=50.0,
        value=DEFAULT_STOP_PCT * 100,
        step=0.5,
        key="event_stop",
        help="Default 8%. The distance from the entry down to the stop is also 1 R.",
    )
    take_profit = ui.number_input(
        "Take-profit (%)",
        min_value=0.0,
        max_value=200.0,
        value=DEFAULT_TAKE_PROFIT_PCT * 100,
        step=0.5,
        key="event_take_profit",
        help="Default 15%. Set this to 0 to turn the target off. The maximum hold still closes the trade.",
    )
    hold = int(
        ui.number_input(
            "Max hold (trading days)",
            min_value=1,
            max_value=252,
            value=DEFAULT_HOLD_SESSIONS,
            step=1,
            key="event_hold",
            help="Default 20 trading days. A trade cannot stay open longer than this.",
        )
    )
    delay = int(
        ui.number_input(
            "Extra sessions to wait",
            min_value=0,
            max_value=20,
            value=0,
            step=1,
            key="event_delay",
            help="0 buys the first open after the event. 1 waits one more trading session.",
        )
    )
    return {
        "stop": float(stop) / 100,
        "take_profit": None if float(take_profit) == 0 else float(take_profit) / 100,
        "hold": hold,
        "delay": delay,
    }


def _loaded_event_note() -> str | None:
    name = st.session_state.get("event_csv_name")
    for path, _label, note in _EXAMPLE_EVENT_FILES:
        if name == path.name:
            return note
    return None


def _event_panel(symbol, market, is_etf, start, end, sizing, cfg: dict) -> None:
    """CSV, pasted dates, or an Elon preset, then the same engine as every other rule."""
    missing = st.session_state.get("event_file_missing")
    if missing:
        st.error(f"Could not find {missing}.")
        return
    source = st.session_state.get("event_source", "custom")
    note = _loaded_event_note()
    if source == "custom":
        st.subheader("Event dates")
        st.caption(
            "Buy on dates you supply, instead of a price indicator. "
            "A CSV of posts is the usual input. This page does not call X. "
            "To build the CSV from posts, run scripts/fetch_x_events.py yourself. "
            "The token stays in that script's environment. This page does not read it."
        )
    elif note:
        st.caption(f"Using {st.session_state.get('event_csv_name', 'this list')}.")
        with st.expander("About this event list", expanded=False):
            st.write(note)
    with st.expander("How a date becomes a trade", expanded=False):
        st.write(mapping_note(market))
    box = st.container() if source == "custom" else st.expander("Upload or paste different dates", expanded=False)
    with box:
        try:
            events, warnings = _event_inputs(show_examples=False)
        except EventError as exc:
            st.error(str(exc))
            return
    for warning in warnings:
        st.warning(warning)
    if events.empty:
        st.info("Upload a CSV or paste at least one date. Nothing runs until then.")
        return
    zone = "Asia/Taipei" if market == "TW" else "US/Eastern"
    st.caption(f"{len(events)} event(s). Times below are UTC and {zone}. The entry session is chosen after the prices load.")
    st.dataframe(preview_frame(events, market), width="stretch", hide_index=True)
    try:
        strategy = EventStrategy(
            events=events,
            market=market,
            stop_pct=cfg["stop"],
            take_profit_pct=cfg["take_profit"],
            hold_sessions=cfg["hold"],
            delay_sessions=cfg["delay"],
        )
    except (EngineError, EventError) as exc:
        st.error(str(exc))
        return
    _run_and_show(symbol, market, is_etf, start, end, sizing, strategy, 0)


def _event_inputs(show_examples: bool = False):
    """Shared by Event dates mode and a plain-English event rule. Widget keys match, so a paste survives a mode switch."""
    token = int(st.session_state.get("event_csv_token", 0))
    if show_examples:
        for path, _label, note in _EXAMPLE_EVENT_FILES:
            short = "Use the 100M post list" if "100m" in path.name else "Use the 50M post list"
            if path.is_file():
                st.button(
                    short,
                    help=note,
                    key=f"load_{path.name}",
                    width="stretch",
                    on_click=_remember_event_file,
                    args=(path.name,),
                )
    uploaded = st.file_uploader(
        "CSV of events",
        type=["csv"],
        key=f"event_csv_{token}",
        help="Columns: date (or a timestamp), and optionally label and value. "
        "A date with no time is midnight UTC. A timestamp with no timezone is UTC. "
        "See data/events/README.md.",
    )
    if uploaded is not None:
        st.session_state["event_csv_bytes"] = uploaded.getvalue()
        st.session_state["event_csv_name"] = uploaded.name
    raw = st.session_state.get("event_csv_bytes")
    if raw:
        loaded_name = st.session_state.get("event_csv_name", "the uploaded CSV")
        st.caption(f"Using {loaded_name}.")
        for path, _label, note in _EXAMPLE_EVENT_FILES:
            if loaded_name == path.name:
                st.caption(note)
        st.button("Remove uploaded CSV", key="event_csv_clear", on_click=_clear_event_file)
    pasted = st.text_area(
        "Or paste dates",
        key="event_text",
        height=140,
        placeholder="2024-06-13T20:15:00Z, example post, 120000000\n2024-07-01",
        help="One date per line. Optional label and value, separated by commas. "
        "The same timestamp in the CSV and in this box is kept once.",
    )
    csv_text = raw.decode("utf-8-sig", errors="replace") if raw else None
    return parse_events(csv_text=csv_text, pasted=pasted)


def _event_log(result) -> None:
    """Which events became trades, and which were ignored."""
    log = getattr(result, "events", None)
    if log is None or getattr(log, "empty", True):
        return
    st.subheader("Events")
    view = log.copy()
    if "entry_session" in view.columns:
        view["entry_session"] = [
            "" if pd.isna(value) else pd.Timestamp(value).strftime("%Y-%m-%d")
            for value in view["entry_session"]
        ]
    st.dataframe(view, width="stretch", hide_index=True)
    counts = log["status"].value_counts().to_dict() if "status" in log.columns else {}
    notes = []
    if counts.get("ignored_while_open"):
        notes.append(
            f"{int(counts['ignored_while_open'])} event(s) were ignored because a position was already open, "
            "or because that session was the exit."
        )
    if counts.get("coalesced"):
        notes.append(
            f"{int(counts['coalesced'])} event(s) landed on a session an earlier event had already claimed, "
            "so only the earliest was kept."
        )
    if counts.get("no_session"):
        notes.append(f"{int(counts['no_session'])} event(s) had no trading session left in this file.")
    if counts.get("outside_window"):
        notes.append(f"{int(counts['outside_window'])} event(s) mapped to a session before the test window.")
    if counts.get("not_filled"):
        notes.append(f"{int(counts['not_filled'])} event(s) did not become a trade.")
    for note in notes:
        st.caption(note)
    st.download_button(
        "Download events (CSV)",
        data=view.to_csv(index=False).encode("utf-8"),
        file_name=f"{result.ticker}_events.csv",
        mime="text/csv",
        key="download_events",
    )


def _builtin_controls(market: str, ui) -> Strategy:
    """Lab numbers for the strategy button that is selected. Defaults match the Lab."""
    choice = st.session_state.get("builtin_choice", "T-RSI2b")
    if choice == "T-D7":
        return _d7_controls(ui)
    if choice == "T-IBS":
        return _ibs_controls(ui)
    if choice == "T-TOM":
        return _tom_controls(ui)
    return _rsi_controls(market, ui)


def _rsi_controls(market: str, ui) -> RSI2b:
    ui.caption("Close above the long average, RSI(2) below 5. No profit target.")
    rsi_below = ui.number_input(
        "RSI(2) below", min_value=0.5, max_value=50.0, value=5.0, step=0.5, key="rsi_below"
    )
    trend = int(ui.number_input(
        "Trend average (days)", min_value=2, max_value=400, value=200, step=1, key="rsi_trend"
    ))
    exit_avg = int(ui.number_input(
        "Exit average (days)", min_value=2, max_value=100, value=5, step=1, key="rsi_exit"
    ))
    with ui.expander("Stop, time limit, fill"):
        atr_mult = st.number_input("ATR multiple", min_value=0.5, max_value=10.0, value=2.0, step=0.5, key="rsi_atr")
        min_atr = st.number_input(
            "Minimum ATR multiple", min_value=0.0, max_value=10.0, value=1.0, step=0.5, key="rsi_min_atr"
        )
        floor_tw = st.number_input(
            "Taiwan floor (%)", min_value=0.0, max_value=30.0, value=4.0, step=0.5, key="rsi_floor_tw"
        ) / 100
        floor_us = st.number_input(
            "US floor (%)", min_value=0.0, max_value=30.0, value=2.5, step=0.5, key="rsi_floor_us"
        ) / 100
        hold = int(st.number_input("Time stop (sessions)", min_value=1, max_value=60, value=5, step=1, key="rsi_hold"))
        default_discount = 0.5 if market == "US" else 0.0
        # Keyed by market so switching from 0050.TW to SPY picks up the 0.5% US default
        # instead of keeping the 0% Taiwan value.
        discount = st.number_input(
            "Limit, percent below the signal close",
            min_value=0.0,
            max_value=5.0,
            value=default_discount,
            step=0.1,
            key=f"rsi_discount_{market}",
            help="Lab default is 0% in Taiwan and 0.5% in the US. A session that never reaches the limit is cancelled.",
        ) / 100
    kwargs = dict(
        rsi_below=float(rsi_below),
        trend_period=trend,
        exit_period=exit_avg,
        atr_mult=float(atr_mult),
        min_atr_mult=float(min_atr),
        floor_pct_tw=float(floor_tw),
        floor_pct_us=float(floor_us),
        hold_sessions=hold,
    )
    if market == "US":
        kwargs["us_entry_discount"] = float(discount)
    else:
        kwargs["tw_entry_discount"] = float(discount)
    return RSI2b(**kwargs)


def _d7_controls(ui) -> DoubleSeven:
    ui.caption("Lowest close of 7 days, while above the long average.")
    trend = int(ui.number_input("Trend average (days)", min_value=2, max_value=400, value=200, step=1, key="d7_trend"))
    lookback = int(ui.number_input("Lookback (days)", min_value=2, max_value=30, value=7, step=1, key="d7_lookback"))
    use_stop, hold, entry_at, atr_mult = _lab_exit_controls("d7", ui)
    return DoubleSeven(
        trend_period=trend,
        lookback=lookback,
        use_stop=use_stop,
        hold_sessions=hold,
        entry_at=entry_at,
        atr_mult=atr_mult,
    )


def _ibs_controls(ui) -> FilteredIBS:
    ui.caption("Close in the bottom of the day's range, stretched under a band.")
    trend = int(ui.number_input("Trend average (days)", min_value=2, max_value=400, value=200, step=1, key="ibs_trend"))
    ibs_below = ui.number_input("IBS below", min_value=0.05, max_value=1.0, value=0.30, step=0.05, key="ibs_below")
    high_n = int(ui.number_input("High lookback (days)", min_value=2, max_value=60, value=10, step=1, key="ibs_high"))
    range_n = int(ui.number_input("Range lookback (days)", min_value=2, max_value=60, value=25, step=1, key="ibs_range"))
    range_mult = ui.number_input("Range multiple", min_value=0.5, max_value=6.0, value=2.5, step=0.5, key="ibs_mult")
    use_stop, hold, entry_at, atr_mult = _lab_exit_controls("ibs", ui)
    return FilteredIBS(
        trend_period=trend,
        ibs_below=float(ibs_below),
        high_lookback=high_n,
        range_lookback=range_n,
        range_mult=float(range_mult),
        use_stop=use_stop,
        hold_sessions=hold,
        entry_at=entry_at,
        atr_mult=atr_mult,
    )


def _tom_controls(ui) -> TurnOfMonth:
    ui.caption("Buy the close of day −2, sell the close of day +3.")
    trend = int(ui.number_input("Trend average (days)", min_value=2, max_value=400, value=200, step=1, key="tom_trend"))
    use_trend = ui.checkbox("Require a close above that average", value=True, key="tom_trend_on")
    days_before = int(ui.number_input(
        "Trading days before month-end", min_value=1, max_value=8, value=2, step=1, key="tom_before"
    ))
    exit_day = int(ui.number_input(
        "Exit on trading day N of the new month", min_value=1, max_value=8, value=3, step=1, key="tom_exit_day"
    ))
    use_stop = ui.checkbox("Lab stop", value=True, key="tom_stop")
    return TurnOfMonth(
        trend_period=trend,
        use_trend_filter=use_trend,
        days_before=days_before,
        exit_day=exit_day,
        use_stop=use_stop,
    )


def _lab_exit_controls(prefix: str, ui):
    """Stop, time stop, and fill, shared by Double Seven and IBS."""
    use_stop = ui.checkbox("Lab stop", value=True, key=f"{prefix}_stop")
    use_time = ui.checkbox("Time stop", value=True, key=f"{prefix}_time")
    hold = int(ui.number_input("Time stop (sessions)", min_value=1, max_value=60, value=5, step=1, key=f"{prefix}_hold"))
    published = ui.checkbox(
        "Fill at the signal close (published blogs; not a fill you can get)",
        value=False,
        key=f"{prefix}_fill",
    )
    atr_mult = ui.number_input("ATR multiple", min_value=0.5, max_value=10.0, value=2.0, step=0.5, key=f"{prefix}_atr")
    return use_stop, (hold if use_time else None), ("signal_close" if published else "next_open"), float(atr_mult)


def _sizing_controls(market: str, ui) -> Sizing:
    # Keyed by market so switching from 0050.TW to SPY picks up US$10,000 instead of NT$100,000.
    capital = float(
        ui.number_input(
            "Starting capital",
            min_value=1000.0,
            value=default_capital(market),
            step=1000.0,
            key=f"capital_{market}",
            help="Default NT$100,000 for Taiwan tickers and US$10,000 for US tickers. "
            "Beginner mode shows what this money would have grown to.",
        )
    )
    label = ui.selectbox(
        "Position size",
        ["Whole account when in a trade", "Fixed risk (Lab-style)", "Percent of account at risk"],
        key="position_size",
    )
    risk_amount = 500.0
    cap = 12_500.0
    risk_pct = 0.02
    if label.startswith("Fixed"):
        risk_amount = float(ui.number_input(
            "Risk per trade (1 R, in currency)", min_value=1.0, value=500.0, step=50.0, key="risk_amount"
        ))
        cap = float(ui.number_input("Position cap", min_value=1.0, value=12_500.0, step=500.0, key="position_cap"))
        mode = "fixed_risk"
    elif label.startswith("Percent"):
        risk_pct = float(ui.number_input(
            "Percent of account risked", min_value=0.1, max_value=100.0, value=2.0, step=0.5, key="risk_pct"
        )) / 100
        mode = "percent_risk"
    else:
        mode = "full"
        ui.caption(
            "The whole account is invested on each trade and sits in cash when the rule is flat. "
            "This is the fair comparison with buy-and-hold."
        )
    return Sizing(
        mode=mode,
        starting_capital=capital,
        risk_amount=risk_amount,
        cap=cap,
        risk_pct=risk_pct,
    )


def _etf_choice(symbol: str, market: str, ui) -> bool:
    """Taiwan ETF codes start with 00. The box is there for the day that guess is wrong."""
    if market != "TW":
        ui.caption(describe_costs("US", False))
        return False
    auto = is_tw_etf(symbol)
    ui.caption(describe_costs("TW", auto))
    if auto:
        if ui.checkbox("Charge the 0.3% stock tax instead", key="tw_stock_tax"):
            return False
        return True
    if ui.checkbox("Charge the 0.1% ETF tax instead", key="tw_etf_tax"):
        return True
    return False


def _warmup_for(strategy: Strategy) -> int:
    periods = []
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
    return warmup_calendar_days(max(periods) if periods else 200)


def _batch_panel(start, end, sizing: Sizing) -> None:
    """Many names, same rules, same account settings as Advanced settings.

    Each name is its own account. The pooled row stacks the trades. It does
    not add the cash together into one portfolio.
    """
    st.subheader("Batch")
    st.caption(
        "Paste names separated by commas, spaces, or new lines. A bare number such as "
        "2330 is read as 2330.TW. Dates, account size, and the fee schedule come from "
        "Advanced settings. Each selected rule runs at the Lab defaults. The one-ticker tax override "
        "does not apply here: a Taiwan code starting with 00 pays the ETF tax, and every "
        "other Taiwan code pays the stock tax."
    )
    st.caption(PRESET_NOTE)
    if "batch_text" not in st.session_state:
        st.session_state.batch_text = ""
    preset_tw, preset_us = st.columns(2)
    if preset_tw.button("TW large caps", width="stretch"):
        st.session_state.batch_text = " ".join(PRESET_TW_LARGE_CAPS)
    if preset_us.button("US large caps", width="stretch"):
        st.session_state.batch_text = " ".join(PRESET_US_LARGE_CAPS)
    st.text_area(
        "Tickers",
        key="batch_text",
        height=110,
        placeholder="2330 2454 0050\nor SPY, QQQ, AAPL",
    )
    chosen = st.multiselect(
        "Rules",
        ["T-RSI2b", "T-D7", "T-IBS", "T-TOM"],
        default=["T-RSI2b", "T-D7", "T-IBS"],
        help="Lab defaults: RSI(2) below 5, Double Seven, filtered IBS, turn of the month.",
    )
    spec = st.session_state.get("parsed_spec")
    spec_ready = bool(spec) and st.session_state.get("parsed_for_text") == st.session_state.get("rule_text")
    spec_is_event = bool(spec_ready and spec.get("entry_mode") == "events")
    use_custom = st.checkbox(
        "Also run the checked plain-English rule"
        if spec_ready and not spec_is_event
        else (
            "A typed event rule runs above (each market has its own calendar)"
            if spec_is_event
            else "Also run the checked plain-English rule (test one in the rule box first)"
        ),
        value=False,
        disabled=not spec_ready or spec_is_event,
    )
    run = st.button("Run batch", type="primary")
    if run:
        symbols, rejected = parse_tickers(st.session_state.batch_text)
        custom = spec if use_custom and spec_ready and not spec_is_event else None
        strategies = _batch_strategies(chosen, custom)
        if not symbols and not rejected:
            st.warning("Paste at least one ticker, or use a preset.")
        elif not strategies:
            st.warning("Pick at least one rule.")
        else:
            progress = st.progress(0, text="Starting…")

            def _tick(done, total, label):
                progress.progress(min(done / total, 1.0) if total else 1.0, text=f"{label} · {done} of {total}")

            report = run_batch(
                symbols,
                strategies,
                load_bars=load_bars,
                sizing=sizing,
                trade_start=start,
                trade_end=end,
                rejected=rejected,
                on_progress=_tick,
            )
            progress.progress(1.0, text="Done")
            st.session_state.batch_report = report
    report = st.session_state.get("batch_report")
    if report is None:
        return
    if report.warning:
        st.warning(report.warning)
    if _beginner():
        _batch_beginner(report, sizing)
        return
    st.caption(
        f"At most {MAX_TICKERS} names per run. Each name is its own account of "
        f"{sizing.starting_capital:,.0f}. The pooled row stacks every closed trade. "
        "It is not the growth of one combined account, so it has no CAGR."
    )
    for pooled in report.pooled:
        st.write(pooled.beat_line)
    frame = summary_frame(report)
    if frame.empty:
        st.info("Nothing to show yet.")
        return
    st.dataframe(
        frame,
        width="stretch",
        hide_index=True,
        column_config={
            "row": st.column_config.TextColumn("Row"),
            "ticker": st.column_config.TextColumn("Ticker"),
            "strategy": st.column_config.TextColumn("Rule"),
            "trades": st.column_config.NumberColumn("Trades"),
            "win_rate": st.column_config.NumberColumn("Win rate", format="percent"),
            "ev_r": st.column_config.NumberColumn("EV / trade (R)", format="%+.3f"),
            "profit_factor": st.column_config.NumberColumn("Profit factor", format="%.2f"),
            "max_dd_r": st.column_config.NumberColumn("Max DD (R)", format="%.2f"),
            "max_dd_pct": st.column_config.NumberColumn("Max DD", format="percent"),
            "cagr": st.column_config.NumberColumn("CAGR", format="percent"),
            "buy_hold_cagr": st.column_config.NumberColumn("Buy & hold CAGR", format="percent"),
            "beats_buy_hold": st.column_config.TextColumn("Beats buy & hold"),
            "early_warning": st.column_config.TextColumn("Early warning"),
            "error": st.column_config.TextColumn("Error"),
        },
    )
    st.caption(
        "Click a column heading to sort. In the CSV, a win rate of 0.567 means 56.7%. "
        "The table shows that as a percent."
    )
    summary_csv = frame.to_csv(index=False).encode("utf-8")
    trades = trades_frame(report)
    left, right = st.columns(2)
    left.download_button("Download summary (CSV)", data=summary_csv, file_name="batch_summary.csv", mime="text/csv")
    right.download_button(
        "Download all trades (CSV)",
        data=trades.to_csv(index=False).encode("utf-8") if not trades.empty else b"",
        file_name="batch_trades.csv",
        mime="text/csv",
        disabled=trades.empty,
    )


def _batch_beginner(report, sizing: Sizing) -> None:
    """Per name: what the money became, against buy-and-hold. No R."""
    st.caption(
        f"At most {MAX_TICKERS} names per run. Each name is its own account that starts with "
        f"{sizing.starting_capital:,.0f} in its own currency (NT$ for Taiwan names, US$ for US names). "
        f"{DISCLAIMER}"
    )
    for pooled in report.pooled:
        st.markdown(f"**{pooled.beat_line}**")
    frame = money_frame(report)
    if frame.empty:
        st.info("Nothing to show yet.")
        return
    st.dataframe(
        frame,
        width="stretch",
        hide_index=True,
        column_config={
            "Rule total return": st.column_config.NumberColumn("Rule total return", format="percent"),
            "Buy and hold total return": st.column_config.NumberColumn("Buy and hold total return", format="percent"),
        },
    )
    st.caption(
        "Result says whether the rule ended with more money than just buying and holding that name. "
        "Switch to Expert for win rate in R, profit factor and the early-warning flags."
    )
    st.download_button(
        "Download this table (CSV)",
        data=frame.to_csv(index=False).encode("utf-8"),
        file_name="batch_money_summary.csv",
        mime="text/csv",
    )


def _batch_strategies(chosen: list[str], spec: dict | None) -> list[Strategy]:
    """Fresh Lab-default rules. One instance is reused across names; prepare() rewrites its own columns."""
    built = {
        "T-RSI2b": RSI2b,
        "T-D7": DoubleSeven,
        "T-IBS": FilteredIBS,
        "T-TOM": TurnOfMonth,
    }
    strategies: list[Strategy] = [built[name]() for name in chosen if name in built]
    if spec is not None and spec.get("entry_mode") != "events":
        strategies.append(RuleStrategy(spec))
    return strategies


def _css() -> None:
    st.markdown(
        """
        <style>
          .block-container {padding-top: 0.7rem; padding-bottom: 2rem; max-width: 1180px;}
          h1.ask {margin: 0 0 0.35rem 0; font-size: 1.7rem; font-weight: 650; line-height: 1.2;}
          div[data-testid="stMetric"] {
            background: #EFEAE2;
            border-radius: 10px;
            padding: 0.55rem 0.75rem;
          }
          div[data-testid="stButton"] > button {min-height: 2.6rem;}
          [data-testid="stSidebar"],
          [data-testid="stSidebarCollapsed"],
          [data-testid="stSidebarCollapseButton"] {display: none;}
          @media (max-width: 640px) {
            .block-container {padding-left: 0.75rem; padding-right: 0.75rem;}
            h1.ask {font-size: 1.4rem;}
          }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _show_rule(text: str) -> None:
    """Render the checker's sentences as real paragraphs and bullets.

    One Markdown blob glues the sentence after a list onto the last bullet.
    Building the tags ourselves keeps "then sell" on its own line. The text
    is the checker's, and it is escaped before it is shown.
    """
    parts: list[str] = []
    items: list[str] = []

    def flush() -> None:
        if items:
            lis = "".join(f"<li>{html.escape(item)}</li>" for item in items)
            parts.append(f"<ul>{lis}</ul>")
            items.clear()

    for line in text.split("\n"):
        if line.startswith("- "):
            items.append(line[2:])
        else:
            flush()
            if line.strip():
                parts.append(f"<p>{html.escape(line)}</p>")
    flush()
    st.markdown("".join(parts), unsafe_allow_html=True)


def _pct(value) -> str:
    if value is None:
        return "—"
    return f"{value:.1%}"


def _r(value, signed: bool = False) -> str:
    if value is None:
        return "—"
    if signed:
        return f"{value:.2f} R"
    return f"{value:+.2f} R"


def _pf(value) -> str:
    if value is None:
        return "—"
    if value == float("inf"):
        return "∞"
    return f"{value:.2f}"


if __name__ == "__main__":
    main()
