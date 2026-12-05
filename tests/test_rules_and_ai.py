"""The JSON checker, and the AI path with a fake xAI client. No network, no key."""

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backtester.ai import AIError, EXPLAIN_SYSTEM, explain_results, get_api_key, translate_rule
from backtester.engine import Sizing, run_backtest
from backtester.rules_dsl import (
    EXAMPLE_SPEC,
    RuleError,
    explain_rule,
    validate_rule_spec,
)
from backtester.strategies import RuleStrategy
from tests.support import bars


ROOT = Path(__file__).resolve().parents[1]


def test_example_spec_is_stable_and_explains_itself_in_words():
    once = validate_rule_spec(EXAMPLE_SPEC)
    twice = validate_rule_spec(once)
    assert once == twice
    text = explain_rule(once)
    assert "Bollinger" in text
    assert "5.0%" in text
    assert "next session" in text
    # A blank line before the exit section, so the page does not glue it onto the last bullet.
    assert "\n\nThen sell at the first of:" in text
    assert "does not run any code" in text
    # 200-day average is one of the two entry lines.
    assert "200-day average" in text


def test_checker_rejects_code_and_unknown_indicators():
    with pytest.raises(RuleError):
        validate_rule_spec({"name": "nope", "code": "import os"})
    bad = json.loads(json.dumps(EXAMPLE_SPEC))
    bad["entry_all"][0]["left"]["indicator"] = "eval"
    with pytest.raises(RuleError):
        validate_rule_spec(bad)
    bad_op = json.loads(json.dumps(EXAMPLE_SPEC))
    bad_op["entry_all"][0]["op"] = "=="
    with pytest.raises(RuleError):
        validate_rule_spec(bad_op)
    bad_time = json.loads(json.dumps(EXAMPLE_SPEC))
    bad_time["time_stop_sessions"] = 0
    with pytest.raises(RuleError):
        validate_rule_spec(bad_time)
    bad_bool = json.loads(json.dumps(EXAMPLE_SPEC))
    bad_bool["entry_all"][1]["right"]["period"] = True
    with pytest.raises(RuleError):
        validate_rule_spec(bad_bool)


class _Client:
    def __init__(self, text, boom=None):
        self.text = text
        self.boom = boom
        self.calls = []
        self.responses = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.boom:
            raise RuntimeError(self.boom)
        return SimpleNamespace(output_text=self.text)


def test_translate_checks_the_model_and_the_engine_can_run_the_result():
    spec = {
        "name": "Above a short average",
        "summary": "Buy when the close is above the 3-day average. Stop 5%. Time stop 2. Defaults were not needed.",
        "mentioned_ticker": "",
        "entry_all": [
            {
                "left": {"indicator": "close", "period": 0, "mult": 0, "value": 0},
                "op": ">",
                "right": {"indicator": "sma", "period": 3, "mult": 0, "value": 0},
            }
        ],
        "exit_any": [],
        "stop": {
            "mode": "percent",
            "atr_period": 14,
            "atr_mult": 2,
            "min_atr_mult": 1,
            "floor_pct": 0,
            "percent": 0.05,
            "use_lab_floor": False,
        },
        "time_stop_sessions": 2,
    }
    client = _Client(json.dumps(spec))
    checked = translate_rule("buy when it closes above the 3-day average", model="grok-4.7", client=client)
    call = client.calls[0]
    assert call["model"] == "grok-4.7"
    assert call["store"] is False
    assert call["text"]["format"]["name"] == "rule_spec"
    assert call["text"]["format"]["schema"]["additionalProperties"] is False

    frame = bars(30, price=100, step=1)
    result = run_backtest(
        frame,
        RuleStrategy(checked),
        market="US",
        is_etf=False,
        sizing=Sizing(mode="full", starting_capital=100_000),
        trade_start=frame["date"].iloc[0],
        ticker="TEST",
    )
    closed = [trade for trade in result.trades if trade.closed]
    assert closed
    assert all(trade.exit_reason == "time" for trade in closed)
    assert all(trade.hold_sessions == 2 for trade in closed)
    assert all(trade.entry_date > trade.signal_date for trade in closed)


def test_a_bad_model_reply_never_reaches_the_engine():
    client = _Client(json.dumps({"name": "x", "code": "print(1)"}))
    with pytest.raises(AIError):
        translate_rule("do something", model="grok-4.7", client=client)


def test_explanation_is_labeled_even_when_the_model_forgets():
    client = _Client("The rule looked fine on this sample.")
    text = explain_results({"closed_trades": 3}, model="grok-4.7", client=client)
    assert text.lower().startswith("this is a historical backtest, not financial advice.")
    assert "historical backtest" in EXPLAIN_SYSTEM.lower()
    assert "not financial advice" in EXPLAIN_SYSTEM


def test_errors_do_not_echo_a_key_and_a_missing_key_is_a_clean_error(monkeypatch):
    client = _Client("", boom="rejected token xai-supersecretvalue")
    with pytest.raises(AIError) as caught:
        translate_rule("hello", model="grok-4.7", client=client)
    assert "supersecretvalue" not in str(caught.value)
    with pytest.raises(AIError):
        translate_rule("hello", model="grok-4.7", api_key=None, client=None)
    monkeypatch.setenv("XAI_API_KEY", "xai-real-test-key")
    assert get_api_key() == "xai-real-test-key"
    monkeypatch.setenv("XAI_API_KEY", "xai-REPLACE_ME")
    assert get_api_key() is None


def test_the_package_never_calls_eval_or_exec():
    banned = {"eval", "exec", "compile", "__import__"}
    for path in (ROOT / "backtester").glob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    # re.compile is a regex, not Python's compile(). Only a bare
                    # eval/exec/compile/__import__, or one reached through builtins, counts.
                    if isinstance(node.func, ast.Name):
                        assert node.func.id not in banned, f"{path.name} calls {node.func.id}"
                    elif isinstance(node.func, ast.Attribute) and node.func.attr in {"eval", "exec"}:
                        assert False, f"{path.name} calls {node.func.attr}"
