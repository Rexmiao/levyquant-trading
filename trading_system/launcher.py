"""One double-click for the everyday windows: starts what is not running yet and leaves the rest alone.

The four parts stay four separate programs, each in its own window, exactly as
their own start files run them: the collector, the watch loop, the quote
recorder and the panel. This module only looks whether each one is running and
opens the start file of those that are not. It reads the ledger read-only, it
changes no setting, and it has no way to record, confirm or send an order.

How each part is recognised:

- collector and quote recorder: the lock file their process holds;
- watch loop: its heartbeat in the ledger, which has not run out;
- panel: something answers on the panel's port on this computer.

A watch loop is never started twice from here. The panel is shown in a window
of its own, without address bar or tabs, when Edge or Chrome is installed, and
in the default browser otherwise.
"""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import socket
import sqlite3
import subprocess

from . import single
from .runtime import resolve_runtime_dir

PANEL_PORT = 8766
# name, start file, extra arguments, whether its window starts minimised
PARTS = (("collector", "start-collector.bat", (), True),
         ("watch", "start-watch.bat", (), False),          # stays visible: the first run on a computer asks a question
         ("quotes", "start-quotes.bat", (), True),
         ("panel", "start-panel.bat", ("--app-window",), True))
_BROWSERS = (("ProgramFiles(x86)", "Microsoft\\Edge\\Application\\msedge.exe"), ("ProgramFiles", "Microsoft\\Edge\\Application\\msedge.exe"),
             ("ProgramFiles", "Google\\Chrome\\Application\\chrome.exe"), ("ProgramFiles(x86)", "Google\\Chrome\\Application\\chrome.exe"),
             ("LOCALAPPDATA", "Google\\Chrome\\Application\\chrome.exe"))


def _locked(path):
    """Whether a living process holds the lock at ``path``."""
    if not path.exists():
        return False
    try:
        single.hold(path).close()
    except single.AlreadyRunning:
        return True
    except OSError:
        return False
    return False


def _watch_alive(folder, now):
    """Whether a watch loop's heartbeat in the ledger has not run out. None when the ledger cannot be read."""
    journal = folder / "journal.sqlite3"
    if not journal.is_file():
        return False
    try:
        connection = sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            row = connection.execute("SELECT expires FROM leases WHERE name='watch'").fetchone()
        finally:
            connection.close()
        if row is None:
            return False
        return datetime.fromisoformat(str(row[0]).replace("Z", "+00:00")).astimezone(timezone.utc) > now
    except (sqlite3.Error, ValueError, TypeError):
        return None


def _listening(port):
    # The same test the panel itself makes at its start: a port that cannot be taken is in use. Nothing is sent anywhere.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True


def state(runtime_dir, *, now=None, port=PANEL_PORT):
    """Which of the four parts run right now. The watch loop is None when the ledger could not be read."""
    folder = resolve_runtime_dir(runtime_dir)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    # A watch loop holds a lock of its own for as long as it lives. Where that lock file exists it is the answer: the heartbeat
    # of a loop that was killed stays fresh for two more minutes. A folder without the file is judged by the heartbeat.
    watch_lock = folder / "watch.lock"
    return {"collector": _locked(folder / "external" / "collector.lock"),
            "watch": _locked(watch_lock) if watch_lock.exists() else _watch_alive(folder, now),
            "quotes": _locked(folder / "quotes" / "recorder.lock"), "panel": _listening(port)}


def window_command(address, *, env=None, exists=os.path.isfile):
    """The command that shows ``address`` in a window of its own, or None when neither Edge nor Chrome is found."""
    env = os.environ if env is None else env
    for variable, tail in _BROWSERS:
        base = env.get(variable)
        if base and exists(os.path.join(base, tail)):
            return [os.path.join(base, tail), "--app=" + address]
    return None


def open_window(address, *, app=True, env=None, exists=os.path.isfile, popen=subprocess.Popen, fallback=None):
    """Show the panel: in its own window when possible, else in the default browser. Says which one was used."""
    command = window_command(address, env=env, exists=exists) if app else None
    if command is not None:
        try:
            popen(command)
            return "OWN_WINDOW"
        except OSError:
            pass
    if fallback is None:
        import webbrowser
        fallback = webbrowser.open
    fallback(address)
    return "DEFAULT_BROWSER"


def _spawn(script, arguments, minimised):
    # ``start`` gives each part a window of its own that outlives this command.
    command = ["cmd.exe", "/c", "start", "Levy Quant " + script.stem[len("start-"):]] + (["/min"] if minimised else []) + [str(script), *arguments]
    # Nothing of this command's own input or output is handed down: a caller that reads this command's output must not
    # be left waiting for windows that stay open for hours.
    subprocess.Popen(command, cwd=str(script.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start(runtime_dir, scripts, *, status_only=False, port=PANEL_PORT, running=None, spawn=_spawn, show=open_window):
    """Start every part that is not running. With ``status_only`` nothing is started."""
    scripts = Path(scripts)
    running = state(runtime_dir, port=port) if running is None else running
    answer = {"status": "PARTS_STATE" if status_only else "PARTS_STARTED", "running_before": running, "started": [], "left_alone": [],
              "not_started": {}, "orders_submitted": False}
    if status_only:
        return answer
    for name, file, arguments, minimised in PARTS:
        if running.get(name) is True:
            answer["left_alone"].append(name)
            continue
        if running.get(name) is None:
            answer["not_started"][name] = "The ledger could not be read, so it is not known whether one is running. Nothing was started."
            continue
        script = scripts / file
        if not script.is_file():
            answer["not_started"][name] = "Its start file is missing: " + file
            continue
        try:
            spawn(script, arguments, minimised)
            answer["started"].append(name)
        except OSError as error:
            answer["not_started"][name] = type(error).__name__
    if running.get("panel") is True:
        # A panel that already runs has no window of its own from this start: show it.
        answer["panel_shown_in"] = show(f"http://127.0.0.1:{port}/")
    return answer
