"""grok-backtester: daily-bar backtests for Taiwan and US stocks.

A trading rule is data (a built-in strategy, a JSON spec that
``rules_dsl`` has checked, or a list of event dates). The engine walks
forward one session at a time and never calls ``eval`` or ``exec`` on
anything the model wrote.

Read ``docs/HOW_IT_WORKS.md`` for a plain-language tour of each file.
"""

__version__ = "1.0.0"
