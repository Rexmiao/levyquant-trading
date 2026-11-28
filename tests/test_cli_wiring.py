"""Offline-only: the gated factory, the supervised acceptance routine and the new commands."""
from datetime import datetime, timezone
import json
from pathlib import Path
import runpy

import pytest

from trading_system import cli, cli_paper_exec
from trading_system.cli_paper_exec import build_cli_paper_adapter, supervised_acceptance

FAKE = runpy.run_path(str(Path(__file__).with_name("test_cli_paper_exec.py")))
ACCOUNT, STATUS = FAKE["ACCOUNT"], FAKE["STATUS"]
AT = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "moomoo.exe"
    path.write_bytes(b"offline placeholder, never executed")
    return path


def accept(exe, broker, **kwargs):
    return supervised_acceptance(exe, runner=broker, clock=lambda: AT, sleeper=lambda seconds: None, **kwargs)


def test_without_a_record_of_acceptance_on_this_computer_the_gate_is_closed_and_nothing_is_read(exe, monkeypatch, acceptance_folder):
    record = acceptance_folder / cli_paper_exec.ACCEPTANCE_FILE
    good = record.read_text(encoding="utf-8")
    for name in ("TRADING_PAPER_ACCEPTED", "TRADING_ACCEPTANCE"):
        monkeypatch.setenv(name, "true")                 # no flag or variable opens it
    for content in (None, "not json", "[]", json.dumps({"schema": 1, "status": "ACCEPTED"}),
                    good.replace("ACCEPTED", "CHECKS_FAILED"), good.replace("CLI_sim_trade", "REST_sim_trade")):
        record.unlink(missing_ok=True)
        if content is not None:
            record.write_text(content, encoding="utf-8")
        broker = FAKE["FakeBroker"]()
        adapter = build_cli_paper_adapter(exe, runner=broker)
        assert adapter.status == "NOT_CONFIGURED" and "paper-accept" in adapter.reason and broker.calls == []
    monkeypatch.setattr(cli_paper_exec, "acceptance_dir", lambda: None)       # no local folder at all
    assert build_cli_paper_adapter(exe, runner=FAKE["FakeBroker"]()).status == "NOT_CONFIGURED"


def test_a_record_for_another_paper_account_does_not_open_the_gate(exe, acceptance_folder):
    record = acceptance_folder / cli_paper_exec.ACCEPTANCE_FILE
    record.write_text(json.dumps({"schema": 1, "status": "ACCEPTED", "backend": "CLI_sim_trade",
                                  "account_fingerprint": cli_paper_exec._account_fingerprint("1234567")}), encoding="utf-8")
    broker = FAKE["FakeBroker"]()
    adapter = build_cli_paper_adapter(exe, runner=broker, clock=lambda: AT)
    assert adapter.status == "NOT_CONFIGURED" and "different paper account" in adapter.reason and broker.writes() == []


def test_a_passed_acceptance_writes_the_record_that_opens_the_gate_and_a_failed_one_does_not(exe, acceptance_folder):
    record = acceptance_folder / cli_paper_exec.ACCEPTANCE_FILE
    record.unlink()
    failing = FAKE["FakeBroker"]()
    failing.status = {**STATUS, "permissions": {"quote": True, "trade": True}}
    assert accept(exe, failing)["acceptance_recorded"] is False and not record.exists()
    assert build_cli_paper_adapter(exe, runner=FAKE["FakeBroker"]()).status == "NOT_CONFIGURED"
    result = accept(exe, FAKE["FakeBroker"]())
    assert result["status"] == "ACCEPTED" and result["acceptance_recorded"] is True
    saved = record.read_text(encoding="utf-8")
    assert ACCOUNT not in saved and json.loads(saved)["status"] == "ACCEPTED"     # a fingerprint, never the account id
    assert build_cli_paper_adapter(exe, runner=FAKE["FakeBroker"](), clock=lambda: AT).status == "READY"


def test_the_real_record_location_is_local_and_fails_closed(exe, monkeypatch, tmp_path):
    real = cli_paper_exec.real_acceptance_dir
    for name in ("LOCALAPPDATA", "XDG_STATE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "local"))
    monkeypatch.setattr(cli_paper_exec.Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert real() is not None and real().name == "TradingSystem" and real().is_absolute()
    for bad in ("", "relative\\folder", str(tmp_path / "Dropbox" / "x"), str(tmp_path / "OneDrive - Work")):
        for name in ("LOCALAPPDATA", "XDG_STATE_HOME"):
            monkeypatch.setenv(name, bad)
        monkeypatch.setattr(cli_paper_exec.Path, "home", classmethod(lambda cls: tmp_path / "Dropbox" / "home"))
        assert real() is None                                 # empty, relative or cloud-synced: no record location
    monkeypatch.setattr(cli_paper_exec, "acceptance_dir", real)
    broker = FAKE["FakeBroker"]()
    assert build_cli_paper_adapter(exe, runner=broker).status == "NOT_CONFIGURED" and broker.calls == []
    # Without a place for the record, the acceptance itself sends nothing.
    result = accept(exe, broker)
    assert result["status"] == "FAILED" and result["orders_placed"] == 0 and broker.writes() == []


def test_once_the_gate_is_open_the_factory_selects_the_one_us_paper_account(exe):
    broker = FAKE["FakeBroker"]()
    adapter = build_cli_paper_adapter(exe, runner=broker, clock=lambda: AT)
    assert adapter.status == "READY" and adapter.account_id == ACCOUNT and adapter.backend == "CLI_sim_trade"
    assert broker.writes() == [] and adapter.expiry_managed_by_system is False      # only the runtime may enable orders
    assert build_cli_paper_adapter(None, runner=broker).status == "NOT_CONFIGURED"
    refused = FAKE["FakeBroker"]()
    refused.status = {**STATUS, "permissions": {"quote": True, "trade": True}}
    blocked = build_cli_paper_adapter(exe, runner=refused, clock=lambda: AT)
    assert blocked.status == "NOT_CONFIGURED" and "TRADE_PERMISSION_PRESENT" in blocked.reason
    assert refused.calls == [("auth", "status")]


def test_supervised_acceptance_places_one_unfillable_order_and_cleans_it_up(exe):
    broker = FAKE["FakeBroker"]()
    result = accept(exe, broker)
    assert result["status"] == "ACCEPTED" and result["orders_placed"] == 1 and all(result["checks"].values())
    assert set(result["checks"]) >= {"order_id_returned_as_digits", "own_order_listed_once", "remark_echoed_exactly",
        "type_is_limit", "price_is_one", "nothing_filled", "cancel_acknowledged", "final_state_cancelled"}
    writes = broker.writes()
    assert [write[2] for write in writes] == ["buy", "cancel"]
    assert writes[0][3:5] == ("US.SPY", "1") and writes[0][9:13] == ("--type", "limit", "--price", "1")
    assert result["final_status"] == "CANCELLED_ALL" and result["time_in_force_raw"] == "null" and result["session_raw"] == 1
    assert result["order_may_exist"] is False and "warning" not in result and result["cancel_attempted"] is True
    assert "sell orders" in result["not_validated"]
    kinds = result["own_order_field_kinds"][0]
    assert kinds["order_id"] == "digits_text" and kinds["symbol_has_market_prefix"] is False
    encoded = json.dumps(result)
    for private in (ACCOUNT, "7001", writes[0][16], "100000"):
        assert private not in encoded
    assert next(order for order in broker.orders if order["order_id"] == "5001")["status"] == 2      # manual order untouched


def test_acceptance_reports_a_cancel_that_never_completes_and_a_refused_token(exe):
    stuck = FAKE["FakeBroker"]()
    stuck.async_cancel = True
    result = accept(exe, stuck, polls=3)
    assert result["status"] == "CHECKS_FAILED" and result["checks"]["final_state_cancelled"] is False
    assert "may still be open" in result["warning"] and [write[2] for write in stuck.writes()] == ["buy", "cancel"]
    refused = FAKE["FakeBroker"]()
    refused.status = {**STATUS, "permissions": {"quote": True, "trade": True}}
    result = accept(exe, refused)
    assert result["status"] == "FAILED" and result["orders_placed"] == 0 and result["error"] == "TRADE_PERMISSION_PRESENT"
    assert refused.writes() == [] and "warning" not in result
    refused_symbol = FAKE["FakeBroker"]()
    result = accept(exe, refused_symbol, symbol="SNDL")
    assert result["status"] == "FAILED" and refused_symbol.calls == [] and result["order_may_exist"] is False


def test_acceptance_never_reports_a_clean_failure_when_an_order_may_exist(exe):
    # The order command ran and timed out; nothing is at the broker, but that cannot be known.
    unknown = FAKE["FakeBroker"]()
    unknown.fail_write = "timeout"
    result = accept(exe, unknown)
    assert result["status"] == "FAILED" and result["order_may_exist"] is True and len(unknown.writes()) == 1
    assert "cancel any 1-share buy at 1.00 USD by hand" in result["warning"]
    # The order was created and only the answer was lost: it is found by its remark and cancelled.
    lost = FAKE["FakeBroker"]()
    lost.fail_write = "lost"
    original = lost._place
    def place_once(args):
        try:
            return original(args)
        finally:
            lost.fail_write = None
    lost._place = place_once
    result = accept(exe, lost)
    assert result["status"] == "FAILED" and result["order_may_exist"] is False and "warning" not in result
    assert result["cleanup"] == "The test order was cancelled after the failure."
    assert [write[2] for write in lost.writes()] == ["buy", "cancel"]
    # The read-back cannot be parsed: the order is still cancelled and its field kinds are still recorded.
    odd = FAKE["FakeBroker"]()
    original_place = odd._place
    def place_with_odd_time(args):
        answer = original_place(args)
        odd.orders[-1]["update_time"] = 1795000000
        return answer
    odd._place = place_with_odd_time
    def restore_on_cancel(args, original_cancel=odd._cancel):
        odd.orders[-1]["update_time"] = "1795000000000009"
        return original_cancel(args)
    odd._cancel = restore_on_cancel
    result = accept(exe, odd)
    assert result["status"] == "FAILED" and [write[2] for write in odd.writes()] == ["buy", "cancel"]
    assert result["own_order_field_kinds"] and result["cancel_attempted"] is True and result["order_may_exist"] is False


def test_acceptance_interrupted_by_the_user_still_tries_to_cancel_and_warns(exe):
    broker = FAKE["FakeBroker"]()
    broker.async_cancel = True
    def interrupt(seconds):
        raise KeyboardInterrupt()
    result = supervised_acceptance(exe, runner=broker, clock=lambda: AT, sleeper=interrupt)
    assert result["status"] == "FAILED" and result["interrupted"] is True and result["order_may_exist"] is True
    assert "by hand" in result["warning"] and [write[2] for write in broker.writes()] == ["buy", "cancel"]


def test_new_commands_parse_and_fail_closed_without_configuration(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("TRADING_PAPER_CLI", raising=False)
    assert cli.main(["paper-accept"]) == 1
    assert json.loads(capsys.readouterr().out) == {"status": "NOT_CONFIGURED", "orders_placed": 0,
        "reason": "Pass --paper-cli or set TRADING_PAPER_CLI to the official moomoo CLI path."}
    args = cli.parser().parse_args(["--backend", "CLI_sim_trade", "resolve-missing", "Iabc"])
    assert args.backend == "CLI_sim_trade" and args.client_id == "Iabc"
    runtime_dir = tmp_path / "runtime"
    code = cli.main(["--runtime-dir", str(runtime_dir), "--environment", "BROKER_PAPER", "--backend", "CLI_sim_trade",
                     "--paper-cli", str(tmp_path / "missing" / "moomoo.exe"), "reconcile"])
    report = json.loads(capsys.readouterr().out)
    assert code == 0 and report["status"] == "NOT_CONFIGURED" and report["orders_submitted"] is False
