"""Offline-only: the official-CLI read path with a fake process runner."""
from datetime import datetime, timezone
import json
import subprocess

import pytest

from trading_system import cli, cli_paper_read, rest_transport
from trading_system.cli_paper_read import CliReadError, OfficialCliReader, read_only_cli_discovery


AT = datetime(2026, 11, 27, 20, 0, tzinfo=timezone.utc)
ACCOUNT = "9990001"
SECRET_AMOUNT = "92345.12"
STATUS = {"permissions": {"quote": True, "trade": False}, "quote_permissions": ["quote:read", "quote:write"],
          "token": {"client_name": "probe", "expires_at": int(AT.timestamp()) + 3600, "status": "valid"}}
ACCOUNTS = [{"account_id": ACCOUNT, "account_title": "US Margin Account [Paper Trading]", "account_type": 1, "market_id": 100},
            {"account_id": "5550001", "account_title": "HK Stock Paper Trading", "account_type": 1, "market_id": 1},
            {"account_id": "5550002", "account_title": "US Futures Paper Trading", "account_type": 1, "market_id": 11}]
POSITION = {"buy_avg_price": "100", "cost_price": "100", "cur_price": "101", "market": 100, "mv": "202",
            "profit": "2", "profit_ratio": "1", "pstn_id": "141990", "qty": "2", "qty_avbl": "2",
            "stock_name": "NVIDIA", "symbol": "NVDA", "today_turnover": "0"}
ORDER = {"order_id": "7001", "side": 1, "market": 2, "symbol": "NVDA", "order_type": 1, "status": 4, "qty": "2",
         "cum_qty": "2", "price": "100", "avg_fill_price": "100", "time_in_force": 1, "order_trade_time_type": 2}


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "moomoo.exe"
    path.write_bytes(b"offline placeholder, never executed")
    return path


class FakeCli:
    def __init__(self, **changes):
        self.calls = []
        self.status, self.accounts = dict(STATUS), list(ACCOUNTS)
        self.funds = {"balance": SECRET_AMOUNT, "hold": "345.12", "total_asset": "95678.9", "max_power_long": "199999",
                      "mv": "0", "long_mv": "0", "short_mv": "0"}
        self.positions, self.orders = [POSITION], [ORDER]
        self.exit_code, self.raw, self.error = 0, None, None
        for key, value in changes.items():
            setattr(self, key, value)

    def __call__(self, argv, timeout):
        assert 0 < timeout <= 60 and argv[-2:] == ["--format", "json"]
        args = tuple(argv[1:-2])
        self.calls.append(args)
        if self.error:
            raise self.error
        if self.raw is not None:
            return self.exit_code, self.raw
        if args == ("auth", "status"):
            value = self.status
        elif args == ("sim", "account", "list"):
            value = {"accounts": self.accounts}
        elif args[:3] == ("sim", "account", "funds"):
            value = self.funds
        elif args[:2] == ("sim", "position"):
            value = {"positions": self.positions}
        elif args[:3] == ("sim", "order", "list"):
            value = {"orders": self.orders}
        else:
            raise AssertionError("unexpected offline CLI command")
        return self.exit_code, json.dumps(value).encode()


def run(exe, fake=None):
    fake = fake or FakeCli()
    return read_only_cli_discovery(exe, runner=fake, clock=lambda: AT), fake


def test_quote_only_grant_reads_five_commands_and_exposes_no_identity_or_amount(exe):
    result, fake = run(exe)
    assert result["status"] == "PAPER_READ_ONLY_RECONCILED" and result["backend"] == "official_cli_read_only"
    assert fake.calls == [("auth", "status"), ("sim", "account", "list"),
        ("sim", "account", "funds", "--account", ACCOUNT), ("sim", "position", "--account", ACCOUNT, "--market", "US"),
        ("sim", "order", "list", "--account", ACCOUNT, "--market", "US")]
    assert result["grant"]["trade_permission"] is False and result["grant"]["scopes"] == ["quote:read", "quote:write"]
    assert result["selection"]["paper_accounts_returned"] == 3 and result["selection"]["broker_id_reported"] is False
    assert result["position_rows"] == 1 and result["positions_adopted_by_system"] == 0
    assert result["orders"]["time_in_force_counts"] == {"GTC": 1}
    assert result["orders"]["observation_proves_rest_day_default"] is False
    assert result["actual_order_submissions"] == 0 and result["persisted"] is False
    assert result["execution_gates"] == {"rest_factory_gate_open": False, "day_default_verified": False,
                                         "opened_by_this_read": False}
    encoded = json.dumps(result)
    for private in (ACCOUNT, SECRET_AMOUNT, "7001", "NVDA", "141990", str(exe)):
        assert private not in encoded
    assert rest_transport.SERVER_PAPER_ONLY_SCOPE_VERIFIED is False


@pytest.mark.parametrize("status,code", [
    ({**STATUS, "permissions": {"quote": True, "trade": True}}, "TRADE_PERMISSION_PRESENT"),
    ({**STATUS, "trade_permissions": ["trade:read"]}, "TRADE_OR_ACCOUNT_SCOPE_PRESENT"),
    ({**STATUS, "token": {"scope": "quote:read accid:*"}}, "TRADE_OR_ACCOUNT_SCOPE_PRESENT"),
    ({**STATUS, "accounts": [{"scope": "ACCID:123456"}]}, "TRADE_OR_ACCOUNT_SCOPE_PRESENT"),
    ({**STATUS, "quote_permissions": ["quote:read", "other:read"]}, "UNEXPECTED_SCOPE"),
    ({**STATUS, "permissions": {"quote": True}}, "CLI_STATUS_INVALID"),
    ({**STATUS, "permissions": {"quote": True, "trade": "false"}}, "CLI_STATUS_INVALID"),
    ({"quote_permissions": []}, "CLI_STATUS_INVALID")])
def test_any_trade_or_account_grant_stops_before_a_simulated_read(exe, status, code):
    result, fake = run(exe, FakeCli(status=status))
    assert result["status"] == "FAILED" and result["code"] == code
    assert fake.calls == [("auth", "status")]


@pytest.mark.parametrize("args", [("auth", "login"), ("auth", "logout"), ("auth", "register"), ("account", "list"),
    ("sim", "order", "buy", "US.NVDA", "1", "--account", ACCOUNT, "--market", "US"),
    ("sim", "order", "cancel", "7001", "--account", ACCOUNT, "--market", "US"),
    ("sim", "order", "list", "--account", ACCOUNT, "--market", "HK"),
    ("sim", "position", "--account", "abc", "--market", "US"),
    ("sim", "account", "funds", "--account", ACCOUNT, "--execute"), ("order", "list"), ("sim", "account", "list", "--all")])
def test_only_the_five_read_commands_can_ever_be_run(exe, args):
    fake = FakeCli()
    reader = OfficialCliReader(exe, runner=fake, clock=lambda: AT)
    reader.verify_grant()
    with pytest.raises(CliReadError, match="CLI_COMMAND_REFUSED"):
        reader._json(*args)
    assert fake.calls == [("auth", "status")]


def test_simulated_reads_require_a_verified_grant_first(exe):
    fake = FakeCli()
    reader = OfficialCliReader(exe, runner=fake, clock=lambda: AT)
    with pytest.raises(CliReadError, match="GRANT_NOT_VERIFIED"):
        reader.discover()
    assert not fake.calls


@pytest.mark.parametrize("accounts,code", [([], "NO_US_PAPER_ACCOUNT"), (ACCOUNTS[1:], "NO_US_PAPER_ACCOUNT"),
    ([ACCOUNTS[0], {**ACCOUNTS[0], "account_id": "9999999"}], "AMBIGUOUS_US_PAPER_ACCOUNT"),
    ([{**ACCOUNTS[0], "account_type": 2}], "NO_US_PAPER_ACCOUNT"),
    ([{**ACCOUNTS[0], "broker_id": 7}], "PAPER_IDENTITY_REJECTED"),
    ([{**ACCOUNTS[0], "trd_env": "REAL"}], "PAPER_IDENTITY_REJECTED"),
    ([{**ACCOUNTS[0], "account_id": 9990001}], "INVALID_PAPER_ACCOUNT_ID")])
def test_no_unique_us_personal_paper_account_never_reads_funds(exe, accounts, code):
    result, fake = run(exe, FakeCli(accounts=accounts))
    assert result["code"] == code and len(fake.calls) == 2


@pytest.mark.parametrize("change,direction,source", [({}, "LONG", "quantity_sign"),
    ({"qty": "-2", "qty_avbl": "-2"}, "SHORT", "quantity_sign"), ({"market": 2, "pstn_type": 0}, "LONG", "pstn_type"),
    ({"market": 2, "pstn_type": 1, "qty": "-2", "qty_avbl": "-1"}, "SHORT", "pstn_type"),
    ({"symbol": "US.NVDA"}, "LONG", "quantity_sign")])
def test_observed_cli_and_documented_position_rows_are_both_parsed(exe, change, direction, source):
    reader = OfficialCliReader(exe, runner=FakeCli(positions=[{**POSITION, **change}]), clock=lambda: AT)
    reader.verify_grant()
    row = reader.read(ACCOUNT)["positions"][0]
    assert row["direction"] == direction and row["direction_source"] == source
    assert "not adopted" in row["ownership"]


@pytest.mark.parametrize("change,code", [({"market": 1}, "UNSUPPORTED_POSITION_SCHEMA"),
    ({"market": "100"}, "UNSUPPORTED_POSITION_SCHEMA"), ({"pstn_type": 2}, "UNSUPPORTED_POSITION_SCHEMA"),
    ({"symbol": "nvda"}, "UNSUPPORTED_POSITION_SCHEMA"), ({"qty": "1.5"}, "INVALID_POSITION_QUANTITY"),
    ({"qty": None}, "INVALID_POSITION_QUANTITY"), ({"qty_avbl": "3"}, "INVALID_POSITION_QUANTITY"),
    ({"pstn_type": 0, "qty": "-1", "qty_avbl": "0"}, "INVALID_POSITION_QUANTITY")])
def test_malformed_position_rows_fail_closed(exe, change, code):
    result, _ = run(exe, FakeCli(positions=[{**POSITION, **change}]))
    assert result["status"] == "FAILED" and result["code"] == code


def test_cli_failures_return_static_codes_without_output_or_retry(exe):
    leaked = b'{"error":"PRIVATE 9990001 ' + SECRET_AMOUNT.encode() + b'"}'
    cases = [(FakeCli(exit_code=1, raw=leaked), "CLI_COMMAND_FAILED"), (FakeCli(raw=b"not json " + leaked), "CLI_OUTPUT_INVALID"),
             (FakeCli(raw=b"[1]"), "CLI_OUTPUT_INVALID"), (FakeCli(raw="text"), "CLI_OUTPUT_INVALID"),
             (FakeCli(raw=b"x" * (cli_paper_read.MAX_OUTPUT_BYTES + 1)), "CLI_OUTPUT_INVALID"),
             (FakeCli(error=subprocess.TimeoutExpired("moomoo", 30)), "CLI_TIMEOUT_NO_RETRY"),
             (FakeCli(error=cli_paper_read.CliNotStarted()), "CLI_UNAVAILABLE"),
             # An OSError once the process exists says nothing about what it did.
             (FakeCli(error=OSError("PRIVATE PATH")), "CLI_COMMAND_FAILED")]
    for fake, code in cases:
        result, _ = run(exe, fake)
        assert result == {"status": "FAILED", "code": code, "cli_commands": 1, "actual_order_submissions": 0}
        assert len(fake.calls) == 1


def test_executable_must_be_explicit_named_and_outside_synced_folders(exe, tmp_path):
    other = tmp_path / "python.exe"
    other.write_bytes(b"x")
    synced = tmp_path / "Dropbox" / "moomoo.exe"
    synced.parent.mkdir()
    synced.write_bytes(b"x")
    for path, code in [("moomoo.exe", "CLI_PATH_NOT_EXPLICIT"), ("", "CLI_PATH_NOT_EXPLICIT"), (other, "CLI_PATH_REFUSED"),
                       (synced, "CLI_PATH_REFUSED"), (tmp_path / "missing" / "moomoo.exe", "CLI_NOT_FOUND")]:
        fake = FakeCli()
        with pytest.raises(CliReadError, match=code):
            OfficialCliReader(path, runner=fake)
        assert not fake.calls
    assert read_only_cli_discovery(None)["status"] == "NOT_CONFIGURED"
    with pytest.raises(CliReadError, match="INVALID_TIMEOUT"):
        OfficialCliReader(exe, runner=FakeCli(), timeout=0)


def test_default_runner_is_never_given_a_shell_or_stdin(exe, monkeypatch):
    seen = {}
    class FakeProcess:
        returncode = 0
        def communicate(self, timeout=None):
            seen["timeout"] = timeout
            return json.dumps(STATUS).encode(), None
    def fake_popen(argv, **kwargs):
        seen.update(kwargs, argv=argv)
        return FakeProcess()
    monkeypatch.setattr(cli_paper_read.subprocess, "Popen", fake_popen)
    OfficialCliReader(exe, clock=lambda: AT).verify_grant()
    assert seen["shell"] is False and seen["stdin"] == subprocess.DEVNULL and seen["stderr"] == subprocess.DEVNULL
    assert seen["argv"][1:] == ["auth", "status", "--format", "json"] and 0 < seen["timeout"] <= 60


def test_only_a_failure_to_create_the_process_counts_as_not_started(exe, monkeypatch):
    def cannot_start(argv, **kwargs):
        raise FileNotFoundError("PRIVATE PATH")
    monkeypatch.setattr(cli_paper_read.subprocess, "Popen", cannot_start)
    with pytest.raises(CliReadError, match="CLI_UNAVAILABLE"):
        OfficialCliReader(exe, clock=lambda: AT).verify_grant()
    class Hanging:
        returncode = None
        killed = False
        def communicate(self, timeout=None):
            if not self.killed:
                raise subprocess.TimeoutExpired("moomoo", timeout)
            return b"", None
        def kill(self):
            self.killed = True
            raise PermissionError("cannot terminate")       # the process may still be running
    monkeypatch.setattr(cli_paper_read.subprocess, "Popen", lambda argv, **kwargs: Hanging())
    with pytest.raises(CliReadError, match="CLI_TIMEOUT_NO_RETRY"):
        OfficialCliReader(exe, clock=lambda: AT).verify_grant()


def test_paper_discover_command_needs_no_runtime_and_fails_closed_without_a_path(monkeypatch, capsys, exe):
    def forbidden(*args, **kwargs):
        pytest.fail("paper-discover activated a runtime or the execution factory")
    monkeypatch.setattr(cli, "TradingRuntime", forbidden)
    monkeypatch.setattr(rest_transport, "build_rest_paper_adapter", forbidden)
    monkeypatch.delenv("TRADING_PAPER_CLI", raising=False)
    assert cli.main(["paper-discover"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "NOT_CONFIGURED"
    fake = FakeCli()
    monkeypatch.setattr(cli_paper_read, "_default_runner", fake)
    assert cli.main(["--paper-cli", str(exe), "paper-discover"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "PAPER_READ_ONLY_RECONCILED" and ACCOUNT not in json.dumps(report)
    assert len(fake.calls) == 5
