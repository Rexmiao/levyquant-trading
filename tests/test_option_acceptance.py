"""Offline-only: the supervised option acceptance against a fake process. The real one is run by the account holder."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from trading_system import cli, cli_paper_exec
from trading_system.cli_paper_exec import build_cli_paper_adapter
from trading_system.option_acceptance import supervised_option_acceptance
from trading_system.options import OptionContract
from tests.test_cli_option_exec import OptionBroker
from tests.test_cli_paper_exec import ACCOUNT, AT, exe  # noqa: F401
from tests.test_option_marketdata import chain_row, ms, snapshot_row

CALL = "SPY261211C730000"                                   # the call nearest 728.30 in the earliest expiry of the window


class Service(OptionBroker):
    """The paper account plus the three market-data answers the acceptance reads."""

    def __init__(self):
        super().__init__()
        self.chain = [chain_row("2026-12-11", right, strike) for strike in (725, 730, 735) for right in ("CALL", "PUT")]
        self.chain.append(chain_row("2026-12-18", "CALL", 730))
        self.bid, self.ask, self.quote_at = 9.9, 10.0, AT - timedelta(seconds=1)
        self.fill_on_place = False

    def __call__(self, argv, timeout):
        args = tuple(argv[1:-2])
        if args[:2] == ("option", "chain"):
            self.calls.append(args)
            return self._ok({"option_chain": self.chain})
        if args[0] == "snapshot":
            self.calls.append(args)
            return self._ok({"snapshot_list": [snapshot_row(OptionContract.parse(args[1]), bid=self.bid, ask=self.ask, at=self.quote_at)]})
        if args[0] == "quote":
            self.calls.append(args)
            return self._ok([{"code": args[1], "last_price": 728.3, "data_time": ms(AT)}])
        return super().__call__(argv, timeout)

    def _place(self, args):
        result = super()._place(args)
        if self.fill_on_place:
            self.fill(self.orders[-1]["order_id"], 1, "0.05")
            self.hold(CALL, 1)
        return result


def accept(exe, service=None, *, now=AT, **kwargs):
    service = service or Service()
    return supervised_option_acceptance(exe, runner=service, clock=lambda: now, sleeper=lambda seconds: None, **kwargs), service


def recorded(folder):
    return (folder / cli_paper_exec.OPTION_ACCEPTANCE_FILE).exists()


def test_a_pass_places_one_unfillable_option_order_cancels_it_and_writes_the_record(exe, acceptance_folder):
    result, service = accept(exe)
    assert result["status"] == "ACCEPTED" and all(result["checks"].values()) and len(result["checks"]) >= 15
    assert result["orders_placed"] == 1 and result["order_may_exist"] is False and "warning" not in result
    assert result["contract"]["code"] == "US." + CALL and result["quote"]["usable"] is True
    buy, cancel = service.writes()
    assert buy[:5] == ("sim", "order", "buy", "US." + CALL, "1") and buy[5:15] == (
        "--account", ACCOUNT, "--market", "US_OPTION", "--type", "limit", "--price", "0.05", "--session", "RTH")
    assert cancel == ("sim", "order", "cancel", "7001", "--account", ACCOUNT, "--market", "US_OPTION")
    assert result["acceptance_recorded"] is True and recorded(acceptance_folder)
    saved = json.loads((acceptance_folder / cli_paper_exec.OPTION_ACCEPTANCE_FILE).read_text(encoding="utf-8"))
    assert ACCOUNT not in json.dumps(saved) and ACCOUNT not in json.dumps(result) and "7001" not in json.dumps(result)
    assert build_cli_paper_adapter(exe, runner=Service(), clock=lambda: AT).option_enabled is True


def nothing_sent(result, service, folder, text):
    assert result["status"] == "FAILED" and result["orders_placed"] == 0 and result["order_may_exist"] is False
    assert service.writes() == [] and not recorded(folder) and text in result.get("reason", result["error"])
    assert "warning" not in result and result["acceptance_recorded"] is False


def test_a_bid_under_one_dollar_sends_nothing(exe, acceptance_folder):
    service = Service()
    service.bid, service.ask = 0.95, 1.0
    nothing_sent(*accept(exe, service), acceptance_folder, "below 1.00")


@pytest.mark.parametrize("now,quote_age,text", [
    (datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc), 1, "MARKET_CLOSED"),          # a Saturday
    (AT, 30, "STALE_QUOTE")])
def test_outside_the_session_or_with_an_old_quote_nothing_is_sent(exe, acceptance_folder, now, quote_age, text):
    service = Service()
    service.quote_at = now - timedelta(seconds=quote_age)
    result, service = accept(exe, service, now=now)
    nothing_sent(result, service, acceptance_folder, text)


def test_it_needs_the_stock_acceptance_first_and_a_writable_folder(exe, acceptance_folder, monkeypatch):
    (acceptance_folder / cli_paper_exec.ACCEPTANCE_FILE).unlink()
    nothing_sent(*accept(exe), acceptance_folder, "paper-accept for this paper account first")
    monkeypatch.setattr(cli_paper_exec, "acceptance_dir", lambda: None)
    result, service = accept(exe)
    assert result["orders_placed"] == 0 and service.calls == [] and "No writable local folder" in result["reason"]


def test_only_spy_or_qqq_and_only_a_sign_in_without_trading_permission(exe, acceptance_folder):
    result, service = accept(exe, underlying="TSLA")
    assert result["orders_placed"] == 0 and service.calls == []
    service = Service()
    service.status["permissions"]["trade"] = True
    result, service = accept(exe, service)
    assert result["status"] == "FAILED" and service.writes() == [] and not recorded(acceptance_folder)


def test_an_unexpected_fill_warns_and_writes_no_record(exe, acceptance_folder):
    service = Service()
    service.fill_on_place = True
    result, service = accept(exe, service)
    assert result["status"] != "ACCEPTED" and not recorded(acceptance_folder) and result["acceptance_recorded"] is False
    assert "by hand" in result["warning"]


@pytest.mark.parametrize("failure", ["timeout", "lost"])
def test_an_order_whose_answer_was_lost_is_looked_for_and_cancelled_once(exe, acceptance_folder, failure):
    service = Service()
    service.fail_write = failure
    original = service._place

    def place(args):
        try:
            return original(args)
        finally:
            service.fail_write = None                        # only the order command fails; the cleanup can run
    service._place = place
    result, service = accept(exe, service)
    assert result["status"] == "FAILED" and not recorded(acceptance_folder)
    assert len([args for args in service.writes() if args[2] == "buy"]) == 1          # never sent twice
    if failure == "lost":
        assert result["cleanup"] == "The test order was cancelled after the failure." and result["order_may_exist"] is False
    else:
        assert result["order_may_exist"] is True and "by hand" in result["warning"]


def test_a_check_that_fails_writes_no_record(exe, acceptance_folder):
    service = Service()
    service.async_cancel = True                              # acknowledged, never applied: the order stays open
    result, service = accept(exe, service, polls=2)
    assert result["status"] == "CHECKS_FAILED" and result["checks"]["final_state_cancelled"] is False
    assert not recorded(acceptance_folder) and "by hand" in result["warning"]


def test_the_command_refuses_to_start_without_the_official_cli(monkeypatch, capsys):
    monkeypatch.delenv("TRADING_PAPER_CLI", raising=False)
    assert cli.main(["paper-accept-option"]) == 1
    assert json.loads(capsys.readouterr().out) == {"status": "NOT_CONFIGURED", "orders_placed": 0,
        "reason": "Pass --paper-cli or set TRADING_PAPER_CLI to the official moomoo CLI path."}
