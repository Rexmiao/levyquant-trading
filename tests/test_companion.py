"""The collector's two side jobs: noticing a watch loop that died, and the brief before the open."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy

import pytest

from trading_system import companion, external_store
from trading_system.runtime import RuntimeConfig, TradingRuntime

HELPERS = runpy.run_path(str(Path(__file__).with_name("test_cli_runtime_integration.py")))["HELPERS"]
NOW = datetime(2024, 3, 11, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def ledger(tmp_path):
    folder = tmp_path / "runtime"
    with TradingRuntime(RuntimeConfig(runtime_dir=folder, symbols=("NVDA",)), market_state=HELPERS["market_state"], next_capture_at=lambda now: now):
        pass

    def beat(expires):
        import sqlite3
        connection = sqlite3.connect(folder / "journal.sqlite3")
        with connection:
            connection.execute("DELETE FROM leases WHERE name='watch'")
            if expires is not None:
                connection.execute("INSERT INTO leases VALUES('watch','paper',?)", (expires.isoformat().replace("+00:00", "Z"),))
        connection.close()
    return folder, beat


class Phone:
    def __init__(self):
        self.messages, self.fail = [], False

    def __call__(self, text, urgent):
        if self.fail:
            raise RuntimeError("telegram is away")
        self.messages.append((text, urgent))


def test_a_loop_that_never_ran_or_stopped_in_order_or_still_beats_rings_nothing(ledger, tmp_path):
    folder, beat = ledger
    phone = Phone()
    assert companion.watchdog(tmp_path / "nothing-here", now=NOW, send=phone) == {"status": "NO_LEDGER"}
    assert not (tmp_path / "nothing-here").exists()                                       # looking never creates a ledger
    assert companion.watchdog(folder, now=NOW, send=phone) == {"status": "WATCH_NOT_RUNNING"}
    beat(NOW + timedelta(seconds=90))
    assert companion.watchdog(folder, now=NOW, send=phone) == {"status": "WATCH_ALIVE"}
    beat(NOW - timedelta(seconds=companion.GRACE_SECONDS))                                # late, not yet gone
    assert companion.watchdog(folder, now=NOW, send=phone) == {"status": "WATCH_ALIVE"}
    assert phone.messages == []
    with pytest.raises(ValueError):
        companion.watchdog(folder, now=datetime(2024, 3, 11, 15, 0), send=phone)


def test_a_loop_that_died_rings_once_and_again_only_for_a_new_death(ledger):
    folder, beat = ledger
    phone = Phone()
    beat(NOW - timedelta(minutes=10))
    before = (folder / "journal.sqlite3").read_bytes()
    told = companion.watchdog(folder, now=NOW, send=phone)
    assert told["status"] == "WATCH_DIED_TOLD" and len(phone.messages) == 1
    text, urgent = phone.messages[0]
    assert urgent is True and "10:50" in text and "止损不在保护" in text and "account" not in text       # New York time of the last beat
    assert companion.watchdog(folder, now=NOW + timedelta(minutes=5), send=phone)["status"] == "ALREADY_TOLD" and len(phone.messages) == 1
    assert (folder / "journal.sqlite3").read_bytes() == before                           # the ledger was only read
    beat(NOW + timedelta(hours=2))                                                        # restarted ...
    assert companion.watchdog(folder, now=NOW + timedelta(hours=1), send=phone)["status"] == "WATCH_ALIVE"
    beat(NOW + timedelta(hours=2))
    assert companion.watchdog(folder, now=NOW + timedelta(hours=3), send=phone)["status"] == "WATCH_DIED_TOLD"   # ... and died again
    assert len(phone.messages) == 2


def test_a_notice_that_could_not_be_sent_is_tried_again_next_round(ledger):
    folder, beat = ledger
    phone = Phone()
    beat(NOW - timedelta(minutes=10))
    assert companion.watchdog(folder, now=NOW, send=None)["status"] == "WATCH_DIED_NOT_TOLD"
    phone.fail = True
    with pytest.raises(RuntimeError):
        companion.watchdog(folder, now=NOW, send=phone)
    phone.fail = False
    assert companion.watchdog(folder, now=NOW, send=phone)["status"] == "WATCH_DIED_TOLD" and len(phone.messages) == 1


OPEN = datetime(2024, 3, 11, 13, 30, tzinfo=timezone.utc)
before_open = lambda now: (OPEN - timedelta(hours=65), OPEN, False)


def test_the_brief_goes_out_once_in_the_hour_before_the_open_and_is_silent(tmp_path):
    phone = Phone()
    sections = [lambda: "系统：只提醒", lambda: 1 / 0, lambda: "   ", lambda: "持仓：没有"]
    early = companion.morning_brief(tmp_path, now=OPEN - timedelta(hours=2), send=phone, sections=sections, closed_period=before_open)
    assert early == {"status": "BRIEF_NOT_DUE"} and phone.messages == []
    sent = companion.morning_brief(tmp_path, now=OPEN - timedelta(minutes=40), send=phone, sections=sections, closed_period=before_open)
    assert sent["status"] == "BRIEF_SENT" and sent["sections"] == 2
    text, urgent = phone.messages[0]
    assert urgent is False and "开盘前简报 · 03-11" in text and "40 分钟后开盘" in text and "系统：只提醒" in text and "持仓：没有" in text
    again = companion.morning_brief(tmp_path, now=OPEN - timedelta(minutes=35), send=phone, sections=sections, closed_period=before_open)
    assert again["status"] == "BRIEF_ALREADY_SENT" and len(phone.messages) == 1
    during = lambda now: (OPEN - timedelta(hours=65), OPEN + timedelta(days=1), True)
    assert companion.morning_brief(tmp_path, now=OPEN + timedelta(minutes=5), send=phone, sections=sections, closed_period=during) == {"status": "BRIEF_NOT_DUE"}
    tomorrow = lambda now: (OPEN + timedelta(hours=6.5), OPEN + timedelta(days=1), False)
    next_day = companion.morning_brief(tmp_path, now=OPEN + timedelta(days=1) - timedelta(minutes=10), send=phone, sections=sections, closed_period=tomorrow)
    assert next_day["status"] == "BRIEF_SENT" and len(phone.messages) == 2


def test_a_brief_with_nothing_to_say_or_nobody_to_tell_is_not_marked_as_sent(tmp_path):
    phone = Phone()
    now = OPEN - timedelta(minutes=30)
    assert companion.morning_brief(tmp_path, now=now, send=None, sections=[lambda: "x"], closed_period=before_open)["status"] == "BRIEF_NOT_SENT"
    assert companion.morning_brief(tmp_path, now=now, send=phone, sections=[lambda: 1 / 0], closed_period=before_open)["status"] == "BRIEF_NOTHING_TO_SAY"
    long = companion.morning_brief(tmp_path, now=now, send=phone, sections=[lambda: "长" * 9000], closed_period=before_open)
    assert long["status"] == "BRIEF_SENT" and len(phone.messages[0][0]) <= companion.MAX_TEXT


def test_the_brief_uses_the_real_calendar_when_none_is_given(tmp_path):
    phone = Phone()
    monday = datetime(2024, 3, 11, 13, 0, tzinfo=timezone.utc)                # 09:00 in New York, a session day; the open is 09:30
    assert companion.morning_brief(tmp_path, now=monday, send=phone, sections=[lambda: "x"])["status"] == "BRIEF_SENT"
    sunday = datetime(2024, 3, 10, 13, 0, tzinfo=timezone.utc)
    assert companion.morning_brief(tmp_path / "other", now=sunday, send=phone, sections=[lambda: "x"]) == {"status": "BRIEF_NOT_DUE"}


def test_the_collector_runs_its_side_jobs_each_round_and_survives_their_failure(tmp_path, capsys):
    from tests.test_external_markets import reader
    calls = []

    def side_jobs():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the ledger is locked")
    result = external_store.collect(tmp_path, every=60, rounds=2, markets=reader()[0], sleeper=lambda seconds: None, each_round=side_jobs)
    assert result["rounds"] == 2 and len(calls) == 2
    assert '"side_job_failed": "RuntimeError"' in capsys.readouterr().out


def test_neither_job_can_reach_an_order(tmp_path):
    source = Path(companion.__file__).read_text(encoding="utf-8")
    for word in ("desk", "adapter", "dispatcher", ".submit(", ".confirm(", ".cancel(", "TradingRuntime"):
        assert word not in source, word
    assert "mode=ro" in source                                          # the ledger is opened read-only


def test_the_autostart_scripts_only_add_or_remove_one_shortcut():
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    on, off = (scripts / "autostart-on.bat").read_text(encoding="ascii"), (scripts / "autostart-off.bat").read_text(encoding="ascii")
    assert "Programs\\Startup\\Levy Quant collector.lnk" in on and "start-collector.bat" in on and "Programs\\Startup\\Levy Quant collector.lnk" in off
    for text in (on, off):
        for forbidden in ("schtasks", "reg add", "HKLM", "HKCU", "sc create", "runas", "paper-accept", "watch"):
            assert forbidden not in text, forbidden
