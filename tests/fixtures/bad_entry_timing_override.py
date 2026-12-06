"""Reduced copy of the pre-fix entry_timing clash.

A writable class attribute overridden by a read-only property. The typecheck
must report ``[override]`` here. Production classes are properties on both sides.
"""


class Strategy:
    entry_timing: str = "next_open"


class Child(Strategy):
    @property
    def entry_timing(self) -> str:
        return "next_limit"
