"""Offline-only: the one start file that opens what is not running yet."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import socket
import sqlite3

from trading_system import launcher, single

NOW = datetime(2026, 11, 30, 19, 0, tzinfo=timezone.utc)
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
IDLE = {"collector": False, "watch": False, "quotes": False, "panel": False}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def ledger(folder, expires):
    connection = sqlite3.connect(folder / "journal.sqlite3")
    connection.execute("CREATE TABLE leases(name TEXT PRIMARY KEY, owner TEXT, expires TEXT)")
    if expires is not None:
        connection.execute("INSERT INTO leases VALUES('watch','x',?)", (expires.isoformat().replace("+00:00", "Z"),))
    connection.commit()
    connection.close()


def test_an_empty_folder_has_nothing_running_and_each_part_is_recognised_by_its_own_sign(tmp_path):
    port = free_port()
    assert launcher.state(tmp_path, now=NOW, port=port) == IDLE
    ledger(tmp_path, NOW + timedelta(seconds=60))
    with single.hold(tmp_path / "external" / "collector.lock"), single.hold(tmp_path / "quotes" / "recorder.lock"), socket.socket() as panel:
        panel.bind(("127.0.0.1", port))
        panel.listen(1)
        assert launcher.state(tmp_path, now=NOW, port=port) == {"collector": True, "watch": True, "quotes": True, "panel": True}
    # The locks are gone with their holders, and a heartbeat that ran out is not a running loop.
    assert launcher.state(tmp_path, now=NOW + timedelta(seconds=61), port=port) == IDLE
    # A loop that holds its own lock is running whatever the heartbeat says; one that was killed is not, although its heartbeat is still fresh.
    with single.hold(tmp_path / "watch.lock"):
        assert launcher.state(tmp_path, now=NOW + timedelta(seconds=61), port=port)["watch"] is True
    assert launcher.state(tmp_path, now=NOW, port=port)["watch"] is False


def test_a_ledger_that_cannot_be_read_never_leads_to_a_second_watch_loop(tmp_path):
    (tmp_path / "journal.sqlite3").write_bytes(b"not a ledger")
    running = launcher.state(tmp_path, now=NOW, port=free_port())
    assert running["watch"] is None
    spawned = []
    answer = launcher.start(tmp_path, SCRIPTS, running=running, spawn=lambda script, arguments, minimised: spawned.append(script.name))
    assert "watch" in answer["not_started"] and "start-watch.bat" not in spawned and "watch" not in answer["started"]


def test_only_what_is_missing_is_started_and_a_running_panel_is_shown(tmp_path):
    spawned, shown = [], []
    spawn = lambda script, arguments, minimised: spawned.append((script.name, arguments, minimised))
    answer = launcher.start(tmp_path, SCRIPTS, running={**IDLE, "watch": True, "panel": True}, spawn=spawn,
                            show=lambda address: shown.append(address) or "OWN_WINDOW")
    assert spawned == [("start-collector.bat", (), True), ("start-quotes.bat", (), True)]
    assert answer["started"] == ["collector", "quotes"] and answer["left_alone"] == ["watch", "panel"]
    assert shown == [f"http://127.0.0.1:{launcher.PANEL_PORT}/"] and answer["panel_shown_in"] == "OWN_WINDOW"
    spawned.clear()
    answer = launcher.start(tmp_path, SCRIPTS, running=IDLE, spawn=spawn, show=lambda address: 1 / 0)
    assert [name for name, _, _ in spawned] == ["start-collector.bat", "start-watch.bat", "start-quotes.bat", "start-panel.bat"]
    assert spawned[1][2] is False and spawned[3][1] == ("--app-window",) and answer["orders_submitted"] is False
    spawned.clear()
    assert launcher.start(tmp_path, SCRIPTS, status_only=True, running=IDLE, spawn=spawn)["status"] == "PARTS_STATE" and spawned == []
    assert launcher.start(tmp_path, tmp_path, running=IDLE, spawn=spawn)["not_started"]["panel"].startswith("Its start file is missing")


def test_the_panel_gets_a_window_of_its_own_when_a_browser_for_it_is_found():
    env = {"ProgramFiles(x86)": "C:\\PF86", "ProgramFiles": "C:\\PF", "LOCALAPPDATA": "C:\\Local"}
    edge = "C:\\PF86\\Microsoft\\Edge\\Application\\msedge.exe"
    address = "http://127.0.0.1:8766/"
    assert launcher.window_command(address, env=env, exists=lambda path: path == edge) == [edge, "--app=" + address]
    assert launcher.window_command(address, env=env, exists=lambda path: path.endswith("chrome.exe"))[0].startswith("C:\\PF\\Google")
    assert launcher.window_command(address, env=env, exists=lambda path: False) is None
    started, opened = [], []
    assert launcher.open_window(address, env=env, exists=lambda path: path == edge, popen=started.append, fallback=opened.append) == "OWN_WINDOW"
    assert started == [[edge, "--app=" + address]] and opened == []
    assert launcher.open_window(address, env=env, exists=lambda path: False, popen=started.append, fallback=opened.append) == "DEFAULT_BROWSER"
    assert launcher.open_window(address, app=False, env=env, exists=lambda path: True, popen=started.append, fallback=opened.append) == "DEFAULT_BROWSER"

    def broken(command):
        raise OSError
    assert launcher.open_window(address, env=env, exists=lambda path: True, popen=broken, fallback=opened.append) == "DEFAULT_BROWSER"
    assert len(started) == 1 and opened == [address] * 3


def test_the_launcher_cannot_reach_an_order_and_its_files_start_nothing_else():
    source = Path(launcher.__file__).read_text(encoding="utf-8")
    for word in ("desk", "adapter", "dispatcher", ".submit(", ".confirm(", ".cancel(", "TradingRuntime", "paper-accept"):
        assert word not in source, word
    assert "mode=ro" in source                                          # the ledger is opened read-only
    every = (SCRIPTS / "start-all.bat").read_text(encoding="ascii")
    assert "start-all" in every and b"\r\n" in (SCRIPTS / "start-all.bat").read_bytes()
    link = (SCRIPTS / "desktop-shortcut.bat").read_text(encoding="ascii")
    assert "Levy Quant.lnk" in link and "start-all.bat" in link
    for text in (every, link):
        for forbidden in ("schtasks", "reg add", "HKLM", "HKCU", "sc create", "runas", "paper-accept", "ticket", "--mode"):
            assert forbidden not in text, forbidden
    assert {file for _, file, _, _ in launcher.PARTS} <= {path.name for path in SCRIPTS.glob("start-*.bat")}
