"""Offline-only: recording quotes every few seconds into a local file. A fake process runner, no market."""
import csv
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from trading_system import quote_recorder

STATUS = {"permissions": {"quote": True, "trade": False}, "quote_permissions": ["quote:read", "quote:write"]}
START = datetime(2024, 3, 11, 14, 0, tzinfo=timezone.utc)


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "moomoo.exe"
    path.write_bytes(b"offline placeholder, never executed")
    return path


class Clock:
    def __init__(self):
        self.value = START

    def __call__(self):
        return self.value


class Cli:
    def __init__(self):
        self.calls, self.prices, self.status, self.fail = [], {"NVDA": 100.0, "SPY": 500.0}, dict(STATUS), False

    def __call__(self, argv, timeout):
        args = tuple(argv[1:-2])
        self.calls.append(args)
        if args == ("auth", "status"):
            return 0, json.dumps(self.status).encode()
        if self.fail:
            return 1, b""
        return 0, json.dumps([{"code": code, "last_price": self.prices[code[3:]], "data_time": 1710165600000, "volume": 10, "turnover": 1000.5,
                               "overnight": {"price": 99.5, "volume": 3}} for code in args[1:]]).encode()


def run(tmp_path, exe, cli, clock, rounds, **changes):
    waits = []

    def sleeper(seconds):
        waits.append(seconds)
        clock.value += timedelta(seconds=seconds)
        for step in changes.get("script", {}).get(len(waits), []):
            step()
    result = quote_recorder.record(tmp_path / "runtime", exe, symbols=lambda: ["NVDA", "SPY", "NVDA", "bad one"], every=5, rounds=rounds,
                                   runner=cli, clock=clock, sleeper=sleeper, report=changes.get("report"))
    path = tmp_path / "runtime" / "quotes" / "2024-03-11.csv"
    rows = list(csv.DictReader(open(path, encoding="utf-8", newline=""))) if path.exists() else []
    return result, rows, waits


def test_a_line_is_written_only_when_a_quote_changed(tmp_path, exe):
    cli, clock = Cli(), Clock()
    script = {2: [lambda: cli.prices.update(NVDA=100.25)]}
    result, rows, waits = run(tmp_path, exe, cli, clock, 4, script=script)
    assert [(row["symbol"], row["last_price"]) for row in rows] == [("NVDA", "100.0"), ("SPY", "500.0"), ("NVDA", "100.25")]
    assert rows[0]["observed_at"] == "2024-03-11T14:00:00.000Z" and rows[2]["observed_at"] == "2024-03-11T14:00:10.000Z"
    assert rows[0]["data_time"] == "2024-03-11T14:00:00.000Z" and rows[0]["volume"] == "10" and rows[0]["overnight_price"] == "99.5"
    assert rows[0]["pre_price"] == "" and tuple(rows[0]) == quote_recorder.COLUMNS
    assert waits == [5, 5, 5] and result["lines_written"] == 3 and result["orders_submitted"] is False
    assert [call for call in cli.calls if call[0] == "quote"] == [("quote", "US.NVDA", "US.SPY")] * 4      # one command per round
    assert cli.calls.count(("auth", "status")) == 1                                                       # the token: once per ten minutes
    shown = quote_recorder.describe(tmp_path / "runtime", now=clock())
    assert shown["lines_today"] == {"NVDA": 2, "SPY": 1} and shown["newest_line_age_seconds"] == 5


def test_a_failed_read_waits_longer_checks_the_token_again_and_fills_nothing_in(tmp_path, exe):
    cli, clock, notes = Cli(), Clock(), []
    script = {1: [lambda: setattr(cli, "fail", True)], 2: [lambda: setattr(cli, "fail", False)]}
    result, rows, waits = run(tmp_path, exe, cli, clock, 3, script=script, report=notes.append)
    assert waits == [5, 30] and result["failed_reads"] == 1 and notes == [{"quote_read_failed": "CLI_COMMAND_FAILED", "next_try_in_seconds": 30}]
    assert len(rows) == 2 and cli.calls.count(("auth", "status")) == 2          # nothing new after the failure: the quotes did not change


def test_a_token_that_can_trade_is_refused_and_nothing_is_read(tmp_path, exe):
    cli, clock, notes = Cli(), Clock(), []
    cli.status = {**STATUS, "permissions": {"quote": True, "trade": True}}
    result, rows, waits = run(tmp_path, exe, cli, clock, 2, report=notes.append)
    assert rows == [] and result["failed_reads"] == 2 and notes[0]["quote_read_failed"] == "TRADE_PERMISSION_PRESENT"
    assert not any(call[0] == "quote" for call in cli.calls)


def test_running_is_told_from_the_lock_not_guessed(tmp_path):
    from trading_system import single
    folder = tmp_path / "runtime"
    assert quote_recorder.running(folder) is False
    with single.hold(folder / "quotes" / "recorder.lock"):
        assert quote_recorder.running(folder) is True
        assert quote_recorder.main(folder, None, every=5)["status"] == "FAILED"          # a second one does not start
    assert quote_recorder.running(folder) is False
    assert quote_recorder.main(folder, None, every=5, status_only=True)["running"] is False


def test_the_interval_has_a_floor_and_the_module_has_no_way_to_an_order(tmp_path, exe):
    with pytest.raises(ValueError):
        quote_recorder.record(tmp_path, exe, symbols=lambda: ["NVDA"], every=1, rounds=1)
    assert quote_recorder.describe(tmp_path / "empty")["lines_today"] == {}
    source = Path(quote_recorder.__file__).read_text(encoding="utf-8")
    for word in (".submit(", ".confirm(", ".cancel(", "place_order", "dispatcher", "paper_adapter", "sim\", \"order"):
        assert word not in source
    assert "quote-record --every 5" in (Path(__file__).parents[1] / "scripts" / "start-quotes.bat").read_text(encoding="ascii")
