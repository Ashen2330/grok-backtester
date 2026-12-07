"""CI secret scan: a realistic xAI key fails, and this tree does not."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".gitleaks.toml"


def _gitleaks() -> str:
    binary = shutil.which("gitleaks")
    if binary is None:
        pytest.fail("gitleaks is not on PATH. CI installs v8.30.1 before the tests.")
    return binary


def _scan(source: Path, report: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            _gitleaks(),
            "detect",
            "--source",
            str(source),
            "--no-git",
            "--no-banner",
            "--redact",
            "--config",
            str(CONFIG),
            "--report-format",
            "json",
            "--report-path",
            str(report),
            "--exit-code",
            "1",
            "--log-level",
            "error",
        ],
        capture_output=True,
        text=True,
    )


def test_the_tree_has_no_secrets(tmp_path):
    report = tmp_path / "report.json"
    result = _scan(ROOT, report)
    assert result.returncode == 0, result.stderr
    assert json.loads(report.read_text()) == []


def test_a_realistic_xai_key_is_caught(tmp_path):
    # Built in pieces so this source file is not itself a finding.
    key = "xai-" + "".join("Ab3Xk9"[i % 6] for i in range(36))
    (tmp_path / "secrets.toml").write_text(f'XAI_API_KEY = "{key}"\n')
    report = tmp_path / "report.json"
    result = _scan(tmp_path, report)
    assert result.returncode == 1
    findings = json.loads(report.read_text())
    assert findings
    assert {item["RuleID"] for item in findings} == {"xai-key"}
    assert all(item.get("Secret") == "REDACTED" for item in findings)
    blob = result.stdout + result.stderr + report.read_text()
    assert key not in blob
