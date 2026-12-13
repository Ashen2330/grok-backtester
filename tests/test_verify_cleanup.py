"""Offline checks for verify.py process identity, launch interrupts, and corrupt records.

No browser and no network. The helper is loaded by path, and the corrupt-record
cases invoke it as a subprocess so the exit code and stderr are the real CLI.
"""

from __future__ import annotations

import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".cursor" / "skills" / "verify-grok-backtester" / "scripts" / "verify.py"


def _load_verify():
    spec = importlib.util.spec_from_file_location("verify_grok_backtester", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def verify():
    return _load_verify()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _reap(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()
    proc.wait(timeout=5)


def _popen_sleep(argv: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(argv, start_new_session=True)


def test_starttime_from_stat_ignores_spaces_and_parentheses_in_comm(verify):
    tail = " ".join(["S", *[str(number) for number in range(1, 19)], "424242"])
    text = "9 (python (worker) a b) " + tail
    assert verify.starttime_from_stat(text) == 424242
    assert verify.starttime_from_stat("no parentheses here") is None
    live = Path("/proc/self/stat").read_text(encoding="utf-8")
    assert verify.starttime_from_stat(live) == verify.proc_starttime(os.getpid())


@pytest.mark.parametrize("starttime_mode", ["wrong", "missing"])
def test_cleanup_leaves_a_reused_pid_alive(verify, tmp_path, capsys, starttime_mode):
    port = _free_port()
    proc = _popen_sleep(["sleep", "120"])
    try:
        record = {"pid": proc.pid, "port": port, "log": str(tmp_path / "server.log")}
        if starttime_mode == "wrong":
            current = verify.proc_starttime(proc.pid)
            assert current is not None
            record["starttime"] = current + 1
        path = verify.run_file(tmp_path, port)
        path.write_text(json.dumps(record), encoding="utf-8")
        verify.cleanup(tmp_path, port)
        captured = capsys.readouterr()
        assert "nothing-to-stop" in captured.out
        assert "stopped pid=" not in captured.out
        assert proc.poll() is None
        assert not path.is_file()
    finally:
        _reap(proc)


def test_cleanup_does_not_kill_unverified_streamlit_cmdline(verify, tmp_path, capsys):
    """A streamlit-looking command still lives when starttime was never recorded."""
    port = _free_port()
    proc = _popen_sleep([sys.executable, "-c", "import time; time.sleep(120)", "streamlit"])
    try:
        assert verify.proc_cmdline(proc.pid)
        assert verify.cmdline_is_streamlit(verify.proc_cmdline(proc.pid))
        path = verify.run_file(tmp_path, port)
        path.write_text(
            json.dumps({"pid": proc.pid, "port": port, "log": str(tmp_path / "server.log")}),
            encoding="utf-8",
        )
        verify.cleanup(tmp_path, port)
        captured = capsys.readouterr()
        assert "nothing-to-stop" in captured.out
        assert proc.poll() is None
        assert not path.is_file()
    finally:
        _reap(proc)


def test_cleanup_stops_the_recorded_streamlit_process(verify, tmp_path, capsys):
    port = _free_port()
    proc = _popen_sleep([sys.executable, "-c", "import time; time.sleep(120)", "streamlit"])
    try:
        starttime = verify.proc_starttime(proc.pid)
        assert starttime is not None
        path = verify.run_file(tmp_path, port)
        path.write_text(
            json.dumps(
                {
                    "pid": proc.pid,
                    "port": port,
                    "log": str(tmp_path / "server.log"),
                    "starttime": starttime,
                }
            ),
            encoding="utf-8",
        )
        verify.cleanup(tmp_path, port)
        captured = capsys.readouterr()
        assert f"stopped pid={proc.pid}" in captured.out
        proc.wait(timeout=5)
        assert not path.is_file()
    finally:
        _reap(proc)


def test_doctor_rejects_a_reused_pid(verify, tmp_path):
    port = _free_port()
    proc = _popen_sleep(["sleep", "120"])
    try:
        starttime = verify.proc_starttime(proc.pid)
        assert starttime is not None
        path = verify.run_file(tmp_path, port)
        path.write_text(
            json.dumps(
                {
                    "pid": proc.pid,
                    "port": port,
                    "log": str(tmp_path / "server.log"),
                    "starttime": starttime,
                }
            ),
            encoding="utf-8",
        )
        with pytest.raises(verify.VerifyError, match="not the process launch started"):
            verify.doctor(tmp_path, port)
        assert proc.poll() is None
        assert path.is_file()
    finally:
        _reap(proc)


def test_keyboard_interrupt_during_launch_stops_the_child(verify, tmp_path, monkeypatch):
    port = _free_port()
    holder: dict[str, subprocess.Popen[bytes]] = {}
    seen: dict[str, object] = {}
    real_popen = subprocess.Popen

    def fake_popen(cmd, **kwargs):
        proc = real_popen(["sleep", "120"], **kwargs)
        holder["proc"] = proc
        return proc

    def interrupt(_port: int) -> None:
        path = verify.run_file(tmp_path, port)
        seen["record"] = json.loads(path.read_text(encoding="utf-8"))
        seen["starttime"] = verify.proc_starttime(holder["proc"].pid)
        raise KeyboardInterrupt

    monkeypatch.setattr(verify.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(verify, "wait_until_usable", interrupt)
    path = verify.run_file(tmp_path, port)
    try:
        with pytest.raises(KeyboardInterrupt):
            verify.launch(tmp_path, port)
        proc = holder["proc"]
        assert seen["record"]["pid"] == proc.pid
        assert seen["record"]["starttime"] == seen["starttime"]
        proc.wait(timeout=5)
        assert not path.is_file()
    finally:
        _reap(holder.get("proc"))


def test_launch_failure_chains_the_cause_and_stops_the_child(verify, tmp_path, monkeypatch):
    port = _free_port()
    holder: dict[str, subprocess.Popen[bytes]] = {}
    real_popen = subprocess.Popen

    def fake_popen(cmd, **kwargs):
        proc = real_popen(["sleep", "120"], **kwargs)
        holder["proc"] = proc
        return proc

    def boom(_port: int) -> None:
        raise RuntimeError("health down")

    monkeypatch.setattr(verify.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(verify, "wait_until_usable", boom)
    path = verify.run_file(tmp_path, port)
    try:
        with pytest.raises(verify.VerifyError) as caught:
            verify.launch(tmp_path, port)
        assert isinstance(caught.value.__cause__, RuntimeError)
        assert str(caught.value.__cause__) == "health down"
        holder["proc"].wait(timeout=5)
        assert not path.is_file()
    finally:
        _reap(holder.get("proc"))


@pytest.mark.parametrize(
    "payload",
    ["{bad", "[]", "{}", '{"pid": "nope"}', '{"pid": true}'],
)
def test_corrupt_run_record_exits_without_a_traceback(payload):
    port = _free_port()
    path = ROOT / ".verify-evidence" / "runs" / f"{port}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        for command in ("doctor", "cleanup"):
            path.write_text(payload, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), command, "--port", str(port)],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
            assert result.returncode == 1
            assert result.stderr.startswith("verify:")
            assert "Delete the corrupt record or run cleanup." in result.stderr
            assert "Traceback" not in result.stderr
            assert "Traceback" not in result.stdout
            assert path.is_file()
    finally:
        path.unlink(missing_ok=True)
