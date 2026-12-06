"""Event dates: session mapping, exits, fees, and the checked JSON path.

The timestamps and the posts in here are synthetic. Nothing in this file
is a real X post, and nothing calls X or Yahoo.
"""

import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pandas as pd
import pytest

from backtester.ai import TRANSLATE_SYSTEM, translate_rule
from backtester.charts import price_figure
from backtester.costs import tw_sell_tax, us_commission
from backtester.engine import EngineError, Sizing, run_backtest
from backtester.events import (
    EventError,
    EventStrategy,
    map_event,
    mapping_note,
    parse_events,
    resolve_zone_name,
    small_sample_note,
    trading_sessions,
)
from backtester.rules_dsl import (
    EVENT_EXAMPLE_SPEC,
    EVENT_EXAMPLE_TEXT,
    RuleError,
    explain_rule,
    validate_rule_spec,
)
from backtester.strategies import RuleStrategy
from tests.support import bars


ROOT = Path(__file__).resolve().parents[1]


def _sessions(*days):
    return trading_sessions(list(days))


def _week():
    # Tuesday 2024-01-02 through Monday 2024-01-08. The weekend is absent.
    return _sessions("2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08")


def _at(text):
    return pd.Timestamp(text)


def test_us_eastern_alias_is_america_new_york():
    assert resolve_zone_name("US/Eastern") == "America/New_York"
    assert resolve_zone_name("Asia/Taipei") == "Asia/Taipei"


def test_during_market_hours_enters_at_the_next_session_open():
    # 15:00 UTC on 2 Jan 2024 is 10:00 EST, inside 9:30–16:00.
    assert map_event(_at("2024-01-02T15:00:00Z"), _week(), "US") == _at("2024-01-03")
    # 02:00 UTC is 10:00 in Taipei, inside 9:00–13:30.
    assert map_event(_at("2024-01-02T02:00:00Z"), _week(), "TW") == _at("2024-01-03")


def test_after_the_close_rolls_forward_to_the_next_session():
    # 21:30 UTC is 16:30 EST, after the 16:00 close. 16:00 itself is already after the session.
    assert map_event(_at("2024-01-02T21:30:00Z"), _week(), "US") == _at("2024-01-03")
    assert map_event(_at("2024-01-02T21:00:00Z"), _week(), "US") == _at("2024-01-03")
    # 06:00 UTC is 14:00 in Taipei, after the 13:30 close.
    assert map_event(_at("2024-01-02T06:00:00Z"), _week(), "TW") == _at("2024-01-03")


def test_before_the_open_uses_that_session():
    # 14:00 UTC is 09:00 EST, before the 09:30 open.
    assert map_event(_at("2024-01-02T14:00:00Z"), _week(), "US") == _at("2024-01-02")
    # Exactly at the open is too late for that open.
    assert map_event(_at("2024-01-02T14:30:00Z"), _week(), "US") == _at("2024-01-03")
    # 00:30 UTC is 08:30 in Taipei, before the 09:00 open.
    assert map_event(_at("2024-01-02T00:30:00Z"), _week(), "TW") == _at("2024-01-02")


def test_a_weekend_rolls_forward_to_monday():
    # Saturday 10:00 EST, and Saturday 10:00 Taipei.
    assert map_event(_at("2024-01-06T15:00:00Z"), _week(), "US") == _at("2024-01-08")
    assert map_event(_at("2024-01-06T02:00:00Z"), _week(), "TW") == _at("2024-01-08")


def test_extra_delay_is_counted_after_the_mapped_open():
    # During the session on 2 Jan the mapped open is 3 Jan. One extra session is 4 Jan.
    assert map_event(_at("2024-01-02T15:00:00Z"), _week(), "US", delay=1) == _at("2024-01-04")


def test_a_missing_session_is_the_holiday_and_is_skipped():
    # Wednesday 3 Jan is not in the file. Tuesday's session and Thursday's are.
    sessions = _sessions("2024-01-02", "2024-01-04", "2024-01-05")
    during = map_event(_at("2024-01-02T15:00:00Z"), sessions, "US")
    after = map_event(_at("2024-01-02T21:30:00Z"), sessions, "US")
    assert during == _at("2024-01-04")
    assert after == _at("2024-01-04")


def test_daylight_time_and_a_holiday_use_the_exchange_clock():
    # 3 Jul 2024 is a Wednesday. 4 Jul is omitted. 18:00 UTC is 14:00 EDT, during the session.
    # 20:00 UTC is 16:00 EDT, which is already after the close.
    sessions = _sessions("2024-07-03", "2024-07-05")
    assert map_event(_at("2024-07-03T18:00:00Z"), sessions, "US") == _at("2024-07-05")
    assert map_event(_at("2024-07-03T20:00:00Z"), sessions, "US") == _at("2024-07-05")


def test_a_bare_date_is_midnight_utc_and_naive_timestamps_are_utc():
    sessions = _week()
    parsed, warnings = parse_events(pasted="2024-01-02\n2024-01-02 15:00")
    assert warnings == []
    assert map_event(parsed["time_utc"].iloc[0], sessions, "US") == _at("2024-01-02")
    assert map_event(parsed["time_utc"].iloc[0], sessions, "TW") == _at("2024-01-02")
    # 15:00 with no offset is 15:00 UTC, 10:00 EST, during the session.
    assert map_event(parsed["time_utc"].iloc[1], sessions, "US") == _at("2024-01-03")


def test_an_offset_or_a_timezone_column_is_not_read_as_utc():
    sessions = _week()
    stamped, warnings = parse_events(pasted="2024-01-02T10:00:00-05:00, during the session, 3")
    assert warnings == []
    assert map_event(stamped["time_utc"].iloc[0], sessions, "US") == _at("2024-01-03")
    csv_text = "date,timezone,label\n2024-01-02 10:00,US/Eastern,wall time\n"
    zoned, zoned_warnings = parse_events(csv_text=csv_text)
    assert zoned_warnings == []
    assert map_event(zoned["time_utc"].iloc[0], sessions, "US") == _at("2024-01-03")
    same = parse_events(csv_text="date,timezone\n2024-01-02 10:00,America/New_York\n")[0]
    assert zoned["time_utc"].iloc[0] == same["time_utc"].iloc[0]


def test_the_bundled_post_sample_parses_and_the_readme_names_the_gaps():
    """The committed file is the real 72-post sample. This only checks that it loads."""
    text = (ROOT / "data" / "events" / "elon_musk_100m_views.csv").read_text()
    events, warnings = parse_events(csv_text=text)
    assert warnings == []
    assert len(events) == 72
    assert events["time_utc"].iloc[0] == pd.Timestamp("2025-01-16T18:16:54Z")
    assert events["time_utc"].iloc[-1] == pd.Timestamp("2026-10-09T17:03:18Z")
    assert float(events["value"].min()) >= 100_000_000
    readme = (ROOT / "data" / "events" / "README.md").read_text().lower()
    assert "11,000" in readme or "11k" in readme
    assert "1–8 january 2025" in readme or "1-8 january 2025" in readme
    assert "overnight" in readme
    wider_text = (ROOT / "data" / "events" / "elon_musk_50m_views.csv").read_text()
    wider, wider_warnings = parse_events(csv_text=wider_text)
    assert wider_warnings == []
    assert len(wider) == 1027
    assert wider["time_utc"].iloc[0] == pd.Timestamp("2025-01-09T05:03:36Z")
    assert wider["time_utc"].iloc[-1] == pd.Timestamp("2026-11-11T18:28:46Z")
    assert float(wider["value"].min()) >= 50_000_000
    assert "50 million" in readme


def test_parser_skips_a_bad_row_and_rejects_a_file_with_no_date_column():
    frame, warnings = parse_events(pasted="not a date\n2024-01-02, kept, 1")
    assert len(frame) == 1
    assert frame["label"].iloc[0] == "kept"
    assert any("Skipped" in warning for warning in warnings)
    with pytest.raises(EventError):
        parse_events(csv_text="label,value\nhello,1\n")


def test_the_page_documents_the_clock_the_overlap_rule_and_the_defaults():
    note = mapping_note("US")
    assert "US/Eastern" in note
    assert "America/New_York" in note
    assert "during market hours" in note
    assert "weekend" in note
    assert "holiday" in note
    assert "ignored" in note
    assert "8%" in note and "15%" in note and "20" in note
    taipei = mapping_note("TW")
    assert "Asia/Taipei" in taipei
    assert small_sample_note(9) and "aren't statistically meaningful" in small_sample_note(9)
    assert small_sample_note(10) is None


def _run(frame, events_text, market="US", is_etf=False, hold=20, stop=0.08, take=0.15, delay=0, capital=100_000.0):
    events, warnings = parse_events(pasted=events_text)
    assert warnings == []
    strategy = EventStrategy(
        events,
        market,
        stop_pct=stop,
        take_profit_pct=take,
        hold_sessions=hold,
        delay_sessions=delay,
    )
    return run_backtest(
        frame,
        strategy,
        market=market,
        is_etf=is_etf,
        sizing=Sizing(mode="full", starting_capital=capital),
        trade_start=frame["date"].iloc[0],
        ticker="TEST",
    )


def _flat(n=40):
    return bars(n, start="2024-01-02", price=100, step=0)


def test_stop_take_profit_and_max_hold_and_the_stop_wins_a_tie():
    # During the session on 2 Jan, so the entry is the 3 Jan open at 100.
    hold = _flat()
    held = _run(hold, "2024-01-02T15:00:00Z", hold=20)
    trade = held.trades[0]
    assert trade.entry_date == _at("2024-01-03")
    assert trade.exit_reason == "time"
    assert trade.hold_sessions == 20
    assert trade.entry_date != trade.exit_date

    target = _flat()
    entry = target.index[target["date"] == _at("2024-01-03")][0]
    target.loc[entry + 1, ["open", "high", "low", "close"]] = [100, 120, 99, 110]
    targeted = _run(target, "2024-01-02T15:00:00Z", hold=20)
    hit = targeted.trades[0]
    assert hit.exit_reason == "take_profit"
    assert hit.exit_price == pytest.approx(hit.entry_price * 1.15)

    gap = _flat()
    gap.loc[entry + 1, ["open", "high", "low", "close"]] = [130, 131, 129, 130]
    gapped = _run(gap, "2024-01-02T15:00:00Z", hold=20)
    assert gapped.trades[0].exit_reason == "take_profit"
    assert gapped.trades[0].exit_price == pytest.approx(130)

    stopped = _flat()
    stopped.loc[entry + 1, ["open", "high", "low", "close"]] = [100, 101, 90, 96]
    stop_trade = _run(stopped, "2024-01-02T15:00:00Z", hold=20).trades[0]
    assert stop_trade.exit_reason == "stop"
    assert stop_trade.exit_price == pytest.approx(stop_trade.entry_price * 0.92)

    both = _flat()
    both.loc[entry + 1, ["open", "high", "low", "close"]] = [100, 130, 80, 100]
    tie = _run(both, "2024-01-02T15:00:00Z", hold=20).trades[0]
    assert tie.exit_reason == "stop"
    assert tie.exit_price == pytest.approx(tie.entry_price * 0.92)

    # The entry bar itself trades through the stop. That is not an exit.
    same_day = _flat()
    same_day.loc[entry, ["open", "high", "low", "close"]] = [100, 101, 50, 100]
    stayed = _run(same_day, "2024-01-02T15:00:00Z", hold=3).trades[0]
    assert stayed.entry_date != stayed.exit_date
    assert stayed.exit_reason == "time"


def test_taiwan_stop_and_target_use_the_close_and_ignore_a_wick():
    frame = _flat()
    entry = frame.index[frame["date"] == _at("2024-01-03")][0]
    # Wick through the 15% target, close below it. Not an exit.
    frame.loc[entry + 1, ["open", "high", "low", "close"]] = [100, 130, 99, 110]
    # Close through the target. Fill is the close, not the target price.
    frame.loc[entry + 2, ["open", "high", "low", "close"]] = [110, 120, 108, 116]
    trade = _run(frame, "2024-01-02T02:00:00Z", market="TW", hold=20).trades[0]
    assert trade.entry_date == _at("2024-01-03")
    assert trade.exit_reason == "take_profit"
    assert trade.exit_price == pytest.approx(116)

    stopped = _flat()
    stopped.loc[entry + 1, ["open", "high", "low", "close"]] = [100, 101, 80, 95]
    stopped.loc[entry + 2, ["open", "high", "low", "close"]] = [95, 96, 88, 90]
    tw_stop = _run(stopped, "2024-01-02T02:00:00Z", market="TW", hold=20).trades[0]
    assert tw_stop.exit_reason == "stop"
    assert tw_stop.exit_price == pytest.approx(90)
    assert tw_stop.exit_date == stopped.loc[entry + 2, "date"]


def test_event_round_trip_pays_the_usual_fees():
    frame = _flat()
    entry = frame.index[frame["date"] == _at("2024-01-03")][0]
    frame.loc[entry + 1, ["open", "high", "low", "close"]] = [100, 120, 99, 110]
    us = _run(frame, "2024-01-02T15:00:00Z", market="US").trades[0]
    assert us.buy_cost == pytest.approx(us_commission(us.shares * us.entry_price))
    assert us.sell_cost == pytest.approx(us_commission(us.shares * us.exit_price))
    assert us.gross_pnl == pytest.approx((us.exit_price - us.entry_price) * us.shares)
    assert us.net_pnl == pytest.approx(us.gross_pnl - us.buy_cost - us.sell_cost)
    assert us.net_pnl < us.gross_pnl

    flat = _flat()
    stock = _run(flat, "2024-01-02T02:00:00Z", market="TW", is_etf=False, hold=2).trades[0]
    etf = _run(flat, "2024-01-02T02:00:00Z", market="TW", is_etf=True, hold=2).trades[0]
    assert stock.gross_pnl == pytest.approx(0)
    assert stock.net_pnl < etf.net_pnl < 0
    # The only difference on a flat trade is the sell tax.
    assert stock.sell_cost - etf.sell_cost == pytest.approx(
        tw_sell_tax(stock.shares * stock.exit_price, is_etf=False)
        - tw_sell_tax(etf.shares * etf.exit_price, is_etf=True)
    )
    assert us.net_r < us.gross_r


def test_events_during_an_open_trade_are_ignored_and_the_same_session_keeps_the_earliest():
    # A enters 3 Jan. B would enter 4 Jan, while A is held for 5 sessions (exit 10 Jan).
    # C is after the 10 Jan close, so it enters 11 Jan. D lands on the same session as A.
    text = "\n".join(
        [
            "2024-01-02T15:00:00Z, first, 1",
            "2024-01-02T18:00:00Z, same session, 2",
            "2024-01-03T15:00:00Z, while open, 3",
            "2024-01-10T21:30:00Z, after the exit, 4",
        ]
    )
    result = _run(_flat(), text, hold=5)
    closed = [trade for trade in result.trades if trade.closed]
    assert [trade.entry_date for trade in closed] == [_at("2024-01-03"), _at("2024-01-11")]
    assert closed[0].event_label == "first"
    assert closed[0].event_value == pytest.approx(1)
    assert "2024-01-02T10:00" in closed[0].event_time
    statuses = dict(zip(result.events["label"], result.events["status"]))
    assert statuses["first"] == "taken"
    assert statuses["same session"] == "coalesced"
    assert statuses["while open"] == "ignored_while_open"
    assert statuses["after the exit"] == "taken"
    assert result.ignored == 1
    assert (result.events["status"] == "ignored_while_open").sum() == result.ignored


def test_buy_and_hold_stays_on_the_chart_and_events_are_marked():
    result = _run(_flat(), "2024-01-02T15:00:00Z", hold=3)
    assert result.event_driven
    assert "buy_hold" in result.equity.columns
    assert result.equity.iloc[0]["strategy"] == pytest.approx(100_000)
    assert result.equity.iloc[0]["buy_hold"] < 100_000
    names = [trace.name for trace in price_figure(result).data]
    assert "Event" in names
    assert "Buy" in names
    from backtester.metrics import trades_table

    table = trades_table(result.trades)
    assert {"event_time", "event_label", "event_value", "target_price"} <= set(table.columns)
    assert table["exit_reason"].iloc[0] == "time"


def test_future_prices_do_not_change_a_finished_event_trade():
    frame = _flat()
    first = _run(frame, "2024-01-02T15:00:00Z", hold=3)
    later = frame.copy()
    later.loc[20:, ["open", "high", "low", "close"]] = 1.0
    second = _run(later, "2024-01-02T15:00:00Z", hold=3)
    assert first.trades[0].entry_price == pytest.approx(second.trades[0].entry_price)
    assert first.trades[0].exit_price == pytest.approx(second.trades[0].exit_price)
    assert first.trades[0].exit_date == second.trades[0].exit_date


def test_event_spec_is_checked_json_and_the_indicator_path_refuses_it():
    once = validate_rule_spec(EVENT_EXAMPLE_SPEC)
    twice = validate_rule_spec(once)
    assert once == twice
    assert once["entry_mode"] == "events"
    assert once["stop"]["percent"] == pytest.approx(0.08)
    assert once["take_profit_percent"] == pytest.approx(0.15)
    assert once["time_stop_sessions"] == 20
    assert once["event_delay_sessions"] == 0
    text = explain_rule(once)
    assert "8.0%" in text and "15.0%" in text and "20" in text
    assert "ignored" in text
    assert "does not run any code" in text
    assert "US/Eastern" in text
    with pytest.raises(EngineError):
        RuleStrategy(EVENT_EXAMPLE_SPEC)
    with pytest.raises(RuleError):
        validate_rule_spec({**EVENT_EXAMPLE_SPEC, "code": "exec('print(1)')"})
    # A missing take-profit on an event rule becomes the 15% default. An indicator rule stays at 0.
    bare = json.loads(json.dumps(EVENT_EXAMPLE_SPEC))
    del bare["take_profit_percent"]
    assert validate_rule_spec(bare)["take_profit_percent"] == pytest.approx(0.15)
    from backtester.rules_dsl import EXAMPLE_SPEC

    assert validate_rule_spec(EXAMPLE_SPEC)["take_profit_percent"] == 0
    assert validate_rule_spec(EXAMPLE_SPEC)["entry_mode"] == "indicators"
    assert "the day after each event" in EVENT_EXAMPLE_TEXT
    assert "event_delay_sessions 0" in TRANSLATE_SYSTEM
    assert "0.08" in TRANSLATE_SYSTEM and "0.15" in TRANSLATE_SYSTEM and "20" in TRANSLATE_SYSTEM


def test_a_checked_event_sentence_runs_without_exec():
    client_text = json.dumps(EVENT_EXAMPLE_SPEC)

    class _Client:
        def __init__(self):
            self.calls = []
            self.responses = self

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return type("Reply", (), {"output_text": client_text})()

    client = _Client()
    checked = translate_rule(EVENT_EXAMPLE_TEXT, model="grok-4.7", client=client)
    assert client.calls[0]["text"]["format"]["schema"]["additionalProperties"] is False
    events, _ = parse_events(pasted="2024-01-02T15:00:00Z")
    result = run_backtest(
        _flat(30),
        EventStrategy.from_spec(checked, events, "US"),
        market="US",
        is_etf=False,
        sizing=Sizing(mode="full", starting_capital=100_000),
        trade_start=_at("2024-01-02"),
        ticker="TSLA",
    )
    assert result.trades
    assert result.trades[0].entry_date == _at("2024-01-03")
    assert result.trades[0].exit_reason == "time"
    assert result.trades[0].hold_sessions == 20


def test_the_app_and_the_engine_do_not_call_x():
    banned = ("api.x.com", "api.twitter.com", "X_BEARER_TOKEN")
    paths = [ROOT / "app.py", * (ROOT / "backtester").glob("*.py")]
    for path in paths:
        text = path.read_text()
        for token in banned:
            assert token not in text, f"{path.name} mentions {token}"
    script = (ROOT / "scripts" / "fetch_x_events.py").read_text()
    assert "X_BEARER_TOKEN" in script
    assert "os.environ" in script
    assert "api.x.com" in script
    assert 'f"Bearer {token}"' in script


def _load_fetch():
    path = ROOT / "scripts" / "fetch_x_events.py"
    spec = importlib.util.spec_from_file_location("fetch_x_events", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Body:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Opener:
    def __init__(self, pages):
        self.pages = list(pages)
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return _Body(page)


def test_fetch_script_filters_synthetic_posts_and_never_writes_the_token(tmp_path, monkeypatch, capsys):
    fetch = _load_fetch()
    token = "synthetic-token-not-a-real-key"
    monkeypatch.setenv("X_BEARER_TOKEN", token)
    opener = _Opener(
        [
            {"data": {"id": "100", "username": "example_user"}},
            {
                "data": [
                    {
                        "id": "1",
                        "text": "synthetic fixture, not a real post",
                        "created_at": "2024-01-06T15:00:00.000Z",
                        "public_metrics": {"impression_count": 100_000_000},
                    },
                    {
                        "id": "2",
                        "text": "below the line",
                        "created_at": "2024-01-07T15:00:00.000Z",
                        "public_metrics": {"impression_count": 10},
                    },
                    {
                        "id": "3",
                        "text": "no view count",
                        "created_at": "2024-01-08T15:00:00.000Z",
                        "public_metrics": {"like_count": 1},
                    },
                ],
                "meta": {},
            },
        ]
    )
    out = tmp_path / "events.csv"
    code = fetch.main(
        ["--user", "example_user", "--min-views", "100000000", "--start", "2024-01-01", "--end", "2024-01-31", "--out", str(out)],
        opener=opener,
    )
    assert code == 0
    text = out.read_text()
    assert token not in text
    assert token not in capsys.readouterr().out
    events, warnings = parse_events(csv_text=text)
    assert warnings == []
    assert len(events) == 1
    assert events["label"].iloc[0].startswith("synthetic fixture")
    assert events["value"].iloc[0] == pytest.approx(100_000_000)
    # The Saturday timestamp is stored as X sent it. The app, not the script, maps it to Monday.
    assert map_event(events["time_utc"].iloc[0], _week(), "US") == _at("2024-01-08")
    urls = [request.full_url for request in opener.requests]
    assert any("exclude=retweets" in url for url in urls)
    assert all(request.get_header("Authorization") == f"Bearer {token}" for request in opener.requests)


def test_fetch_script_refuses_to_run_without_a_token_and_scrubs_errors(tmp_path, monkeypatch, capsys):
    fetch = _load_fetch()
    monkeypatch.delenv("X_BEARER_TOKEN", raising=False)
    out = tmp_path / "missing.csv"
    code = fetch.main(
        ["--user", "example_user", "--min-views", "10", "--start", "2024-01-01", "--end", "2024-01-02", "--out", str(out)]
    )
    assert code == 2
    assert not out.exists()
    assert "X_BEARER_TOKEN" in capsys.readouterr().err

    token = "synthetic-token-that-must-not-leak"
    monkeypatch.setenv("X_BEARER_TOKEN", token)
    boom = urllib.error.HTTPError(
        "https://api.x.com/2/users/by/username/example_user",
        401,
        "Unauthorized",
        hdrs=None,
        fp=io.BytesIO(f"bad {token}".encode()),
    )
    opener = _Opener([boom])
    failed = fetch.main(
        ["--user", "example_user", "--min-views", "10", "--start", "2024-01-01", "--end", "2024-01-02", "--out", str(out)],
        opener=opener,
    )
    assert failed == 1
    assert token not in capsys.readouterr().err
    assert not out.exists()
