"""Keep the entry_timing override clash visible to the type checker."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "bad_entry_timing_override.py"


def _mypy(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mypy", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_entry_timing_modules_typecheck():
    result = _mypy()
    assert result.returncode == 0, result.stdout + result.stderr


def test_old_attribute_versus_property_override_is_rejected():
    result = _mypy(str(FIXTURE))
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "Cannot override writeable attribute with read-only property" in output
    assert "[override]" in output


def test_no_override_type_ignore_under_backtester_or_tests():
    needle = "type: ignore" + "[override]"
    hits = [
        str(path.relative_to(ROOT))
        for root in (ROOT / "backtester", ROOT / "tests")
        for path in root.rglob("*.py")
        if needle in path.read_text()
    ]
    assert hits == []
