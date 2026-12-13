#!/usr/bin/env python3
"""Launch, check, drive, and stop a local grok-backtester.

Run this with the project virtualenv (it imports Playwright and starts
Streamlit with the same interpreter):

  python .cursor/skills/verify-grok-backtester/scripts/verify.py launch
  python .cursor/skills/verify-grok-backtester/scripts/verify.py doctor
  python .cursor/skills/verify-grok-backtester/scripts/verify.py drive builtin-rsi2b
  python .cursor/skills/verify-grok-backtester/scripts/verify.py cleanup

Evidence is written under .verify-evidence/ and is left in place by cleanup.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

CHROME = "/usr/local/bin/google-chrome"
DEFAULT_PORT = 8765
HEADING = "What do you want to test?"
IDLE = "Nothing running yet. Type a rule or tap one of the choices above."
DISCLAIMER = "Historical backtest, not financial advice."
VERDICTS = ("Beat buy-and-hold", "Lost to buy-and-hold", "Same as buy-and-hold")


class VerifyError(RuntimeError):
    pass


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "app.py").is_file() and (parent / "backtester").is_dir():
            return parent
    raise VerifyError("Could not find the grok-backtester checkout from " + str(here))


def evidence_root(root: Path) -> Path:
    path = root / ".verify-evidence"
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_file(root: Path, port: int) -> Path:
    directory = evidence_root(root) / "runs"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{port}.json"


def log_file(root: Path, port: int) -> Path:
    return evidence_root(root) / "runs" / f"{port}.log"


def read_run(root: Path, port: int) -> dict:
    path = run_file(root, port)
    if not path.is_file():
        raise VerifyError(f"No instance record at {path}. Run launch first.")
    return load_run_record(path)


def load_run_record(path: Path) -> dict:
    """Return a run record, or raise VerifyError when the file is not usable.

    doctor and cleanup both use this so a corrupt file exits 1 with a
    ``verify:`` message instead of a traceback. The message tells the
    operator to delete the corrupt record or run cleanup.
    """
    advice = "Delete the corrupt record or run cleanup."
    try:
        parsed = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise VerifyError(f"Run record {path} is corrupt. {advice}") from exc
    pid = parsed.get("pid") if isinstance(parsed, dict) else None
    # bool is a subclass of int; a JSON true is not a pid.
    if not isinstance(parsed, dict) or isinstance(pid, bool) or not isinstance(pid, int):
        raise VerifyError(f"Run record {path} is corrupt. {advice}")
    return parsed


def starttime_from_stat(text: str) -> int | None:
    """Field 22 (starttime) of a ``/proc/<pid>/stat`` line.

    ``comm`` sits in parentheses and may contain spaces and more parentheses,
    so indexing starts after the final ``)``. starttime is then the 20th field.
    """
    end = text.rfind(")")
    if end < 0:
        return None
    fields = text[end + 1 :].split()
    if len(fields) < 20:
        return None
    try:
        return int(fields[19])
    except ValueError:
        return None


def proc_starttime(pid: int) -> int | None:
    try:
        text = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None
    return starttime_from_stat(text)


def proc_cmdline(pid: int) -> str | None:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None
    return raw.replace(b"\x00", b" ").decode(errors="replace")


def cmdline_is_streamlit(cmdline: str) -> bool:
    return "streamlit" in cmdline.lower()


def process_identity(pid: int, record: dict) -> str:
    """``match``, ``mismatch``, or ``unknown``.

    ``unknown`` means the record has no starttime, or ``/proc`` could not be
    read. Callers must not kill a pid they could not verify.
    """
    recorded = record.get("starttime")
    if isinstance(recorded, bool) or not isinstance(recorded, int):
        return "unknown"
    current = proc_starttime(pid)
    if current is None:
        return "unknown"
    if current != recorded:
        return "mismatch"
    cmdline = proc_cmdline(pid)
    if cmdline is None:
        return "unknown"
    if not cmdline_is_streamlit(cmdline):
        return "mismatch"
    return "match"


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def listener_pid(port: int) -> int | None:
    """Return the pid listening on 127.0.0.1:port, or None.

    Reads /proc/net/tcp and the socket inodes under /proc/<pid>/fd. This
    checkout's doctor does not depend on ss or lsof.
    """
    inode = _listen_inode(port)
    if inode is None:
        return None
    needle = f"socket:[{inode}]"
    owner: int | None = None
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        fd_dir = entry / "fd"
        try:
            fds = list(fd_dir.iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target == needle:
                owner = int(entry.name)
                break
        if owner is not None:
            break
    if owner is None:
        raise VerifyError(
            f"Port {port} is listening (socket inode {inode}) but its pid was not visible in /proc."
        )
    return owner


def _listen_inode(port: int) -> str | None:
    hex_port = f"{port:04X}"
    try:
        lines = Path("/proc/net/tcp").read_text().splitlines()[1:]
    except OSError as exc:
        raise VerifyError(f"Could not read /proc/net/tcp to see who owns port {port}: {exc}") from exc
    for line in lines:
        parts = line.split()
        if len(parts) < 10:
            continue
        local, state, inode = parts[1], parts[3], parts[9]
        address, _, local_port = local.partition(":")
        if local_port.upper() != hex_port or state != "0A":
            continue
        # 0100007F is 127.0.0.1. 00000000 is INADDR_ANY.
        if address.upper() not in {"0100007F", "00000000"}:
            continue
        return inode
    return None


def health_body(port: int) -> str:
    url = f"http://127.0.0.1:{port}/_stcore/health"
    try:
        with urllib.request.urlopen(url, timeout=3) as response:
            return response.read().decode().strip()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise VerifyError(f"Health check failed for {url}: {exc}") from exc


def doctor(root: Path, port: int) -> dict:
    record = read_run(root, port)
    pid = int(record["pid"])
    if not pid_alive(pid):
        raise VerifyError(f"Recorded pid {pid} is not running. Run launch again.")
    # Same identity check as cleanup: a reused pid number is not this launch.
    # Missing starttime or an unreadable /proc stays on the pid-alive result.
    if process_identity(pid, record) == "mismatch":
        raise VerifyError(
            f"Recorded pid {pid} is not the process launch started. Run launch again."
        )
    owner = listener_pid(port)
    if owner != pid:
        raise VerifyError(
            f"Port {port} is owned by pid {owner}, not the launched pid {pid}. "
            "Refusing to drive a process this run did not start."
        )
    body = health_body(port)
    if body != "ok":
        raise VerifyError(f"Streamlit health returned {body!r}, expected 'ok'.")
    log_path = Path(record["log"])
    log_text = log_path.read_text(errors="replace") if log_path.is_file() else ""
    if "You can now view your Streamlit app" not in log_text:
        raise VerifyError(f"Log {log_path} does not yet contain the Streamlit ready line.")
    print(f"doctor ok http://127.0.0.1:{port} pid={pid}")
    return record


def chrome_browser(playwright):
    if not Path(CHROME).is_file():
        raise VerifyError(f"System Chrome is not at {CHROME}.")
    return playwright.chromium.launch(
        executable_path=CHROME,
        headless=True,
        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
    )


def open_app(playwright, port: int):
    browser = chrome_browser(playwright)
    context = browser.new_context(viewport={"width": 1400, "height": 1000}, accept_downloads=True)
    page = context.new_page()
    page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded", timeout=60_000)
    page.get_by_role("heading", name=HEADING).wait_for(state="visible", timeout=60_000)
    page.get_by_role("button", name="T-RSI2b", exact=True).wait_for(state="visible", timeout=30_000)
    return browser, page


def wait_until_usable(port: int) -> None:
    from playwright.sync_api import sync_playwright

    deadline = time.time() + 90
    last_error = "health never became ok"
    while time.time() < deadline:
        try:
            if health_body(port) == "ok":
                break
        except VerifyError as exc:
            last_error = str(exc)
        time.sleep(0.5)
    else:
        raise VerifyError(last_error)
    with sync_playwright() as playwright:
        browser, _page = open_app(playwright, port)
        browser.close()


def launch(root: Path, port: int) -> None:
    path = run_file(root, port)
    if path.is_file():
        try:
            existing = json.loads(path.read_text())
        except json.JSONDecodeError:
            existing = {}
        pid = int(existing.get("pid") or 0)
        if pid and pid_alive(pid):
            raise VerifyError(
                f"Port {port} already has a live instance pid={pid}. "
                "Run cleanup, or pass --port for a second instance."
            )
    owner = listener_pid(port)
    if owner is not None:
        raise VerifyError(
            f"Port {port} is already in use by pid {owner}. "
            "This helper will not kill a process it did not start. Pass --port."
        )
    log_path = log_file(root, port)
    log_handle = log_path.open("w", encoding="utf-8")
    cmd = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        "app.py",
        "--server.address",
        "127.0.0.1",
        "--server.port",
        str(port),
        "--server.headless",
        "true",
        "--browser.gatherUsageStats",
        "false",
        "--server.runOnSave",
        "false",
        "--server.fileWatcherType",
        "none",
    ]
    env = os.environ.copy()
    env["STREAMLIT_SERVER_HEADLESS"] = "true"
    env["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    process = subprocess.Popen(
        cmd,
        cwd=root,
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    record = {"pid": process.pid, "port": port, "log": str(log_path)}
    starttime = proc_starttime(process.pid)
    if starttime is not None:
        record["starttime"] = starttime
    path.write_text(json.dumps(record))
    try:
        wait_until_usable(port)
    except BaseException as exc:
        # KeyboardInterrupt and a signal handler's exception are BaseException,
        # so an interrupted launch must not leave the child running.
        stop_process(process.pid)
        path.unlink(missing_ok=True)
        if isinstance(exc, Exception):
            tail = log_path.read_text(errors="replace")[-2000:]
            raise VerifyError(f"Launch did not become usable.\n{tail}") from exc
        raise
    print(f"ready http://127.0.0.1:{port} pid={process.pid}")


def stop_process(pid: int) -> None:
    if not pid_alive(pid):
        return
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        os.kill(pid, signal.SIGTERM)
    deadline = time.time() + 8
    while time.time() < deadline and pid_alive(pid):
        time.sleep(0.2)
    if pid_alive(pid):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            os.kill(pid, signal.SIGKILL)


def cleanup(root: Path, port: int) -> None:
    path = run_file(root, port)
    if not path.is_file():
        print(f"cleanup nothing-to-stop port={port}")
        return
    record = load_run_record(path)
    pid = int(record["pid"])
    owner = listener_pid(port)
    if owner is not None and owner != pid:
        raise VerifyError(
            f"Port {port} is owned by pid {owner}, not recorded pid {pid}. "
            "Cleanup will not kill it."
        )
    # The port is free. A recycled pid, a record from before starttime was
    # stored, or an unreadable /proc must not be signalled.
    if owner is None and not (
        pid_alive(pid) and process_identity(pid, record) == "match"
    ):
        path.unlink(missing_ok=True)
        print(f"cleanup nothing-to-stop port={port}")
        return
    if pid:
        stop_process(pid)
    path.unlink(missing_ok=True)
    print(f"stopped pid={pid} port={port}")


def drive_builtin_rsi2b(root: Path, port: int) -> None:
    from playwright.sync_api import sync_playwright

    doctor(root, port)
    out = evidence_root(root) / "builtin-rsi2b"
    out.mkdir(parents=True, exist_ok=True)
    for stale in ("failure.txt", "failure.png"):
        (out / stale).unlink(missing_ok=True)
    with sync_playwright() as playwright:
        browser, page = open_app(playwright, port)
        try:
            ticker = page.get_by_role("textbox", name="Ticker")
            ticker_value = ticker.input_value()
            if ticker_value != "0050.TW":
                raise VerifyError(f"Ticker textbox is {ticker_value!r}, expected '0050.TW'.")
            before = page.locator("body").inner_text()
            if IDLE not in before:
                raise VerifyError("The idle prompt is missing. The page is not in its fresh state.")
            if "Using 0050.TW · Taiwan" not in before:
                raise VerifyError("Caption 'Using 0050.TW · Taiwan' is not on the fresh page.")
            (out / "before.txt").write_text(before)
            page.screenshot(path=str(out / "before.png"), full_page=True)
            page.get_by_role("button", name="T-RSI2b", exact=True).click()
            page.get_by_text("Total return", exact=True).wait_for(state="visible", timeout=180_000)
            page.get_by_text(DISCLAIMER).wait_for(state="visible", timeout=30_000)
            after = page.locator("body").inner_text()
            (out / "after.txt").write_text(after)
            page.screenshot(path=str(out / "after.png"), full_page=True)
            if IDLE in after:
                raise VerifyError("The idle prompt is still showing after T-RSI2b.")
            if "Test window" not in after or "daily bars loaded" not in after:
                raise VerifyError("The loaded-bars caption did not appear.")
            verdict = next((item for item in VERDICTS if item in after), "")
            if not verdict:
                raise VerifyError("No beginner verdict badge appeared. See after.txt.")
            if "Trades that made money" not in after:
                raise VerifyError("Beginner metric 'Trades that made money' did not appear.")
            if "grok-backtester" not in after:
                raise VerifyError("The page footer identifying grok-backtester is missing.")
            # Streamlit expanders are <summary> disclosures, not buttons.
            page.locator("summary").filter(has_text="Every trade").click()
            page.get_by_role("button", name="Download trades (CSV)").wait_for(state="visible", timeout=30_000)
            with page.expect_download(timeout=30_000) as download_info:
                page.get_by_role("button", name="Download trades (CSV)").click()
            download = download_info.value
            csv_path = out / "trades.csv"
            download.save_as(str(csv_path))
            with csv_path.open(newline="") as handle:
                rows = list(csv.reader(handle))
            if not rows or "signal_date" not in rows[0] or "net_r" not in rows[0]:
                raise VerifyError(f"Trade CSV header is unexpected: {rows[:1]}")
            data_rows = [row for row in rows[1:] if any(cell.strip() for cell in row)]
            if not data_rows:
                raise VerifyError("Trade CSV has a header but no trades.")
            summary = {
                "feature": "builtin-rsi2b",
                "url": f"http://127.0.0.1:{port}/",
                "ticker": ticker_value,
                "verdict": verdict,
                "trade_rows": len(data_rows),
                "disclaimer": DISCLAIMER,
            }
            (out / "result.json").write_text(json.dumps(summary, indent=2) + "\n")
            print(
                f"drove builtin-rsi2b verdict={verdict} trades={len(data_rows)} "
                f"evidence={out.relative_to(root)}"
            )
        except Exception:
            try:
                (out / "failure.txt").write_text(page.locator("body").inner_text())
                page.screenshot(path=str(out / "failure.png"), full_page=True)
            except Exception:
                pass
            raise
        finally:
            browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify grok-backtester in a local browser.")
    parser.add_argument("command", choices=("launch", "doctor", "drive", "cleanup"))
    parser.add_argument("feature", nargs="?", choices=("builtin-rsi2b",))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    root = repo_root()
    try:
        if args.command == "launch":
            launch(root, args.port)
        elif args.command == "doctor":
            doctor(root, args.port)
        elif args.command == "drive":
            if args.feature != "builtin-rsi2b":
                raise VerifyError("drive requires the feature name builtin-rsi2b.")
            drive_builtin_rsi2b(root, args.port)
        elif args.command == "cleanup":
            cleanup(root, args.port)
    except VerifyError as exc:
        print(f"verify: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
