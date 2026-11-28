"""Offline-only: option chains and option quotes through the official CLI, with a fake process runner."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json

import pytest

from trading_system import cli
from trading_system.cli_paper_read import CliReadError
from trading_system.option_marketdata import (OfficialCliOptionSource, OptionDataError, _OptionReader, nearest_the_money,
                                              option_check)
from trading_system.options import OptionContract

NOW = datetime(2024, 3, 11, 15, 0, 0, tzinfo=timezone.utc)             # 11:00 New York, a regular session
STATUS = {"permissions": {"quote": True, "trade": False}, "quote_permissions": ["quote:read", "quote:write"]}
START, END = date(2024, 3, 18), date(2024, 4, 1)


def ms(moment):
    return int(moment.timestamp() * 1000)


def chain_row(expiry="2024-03-22", right="CALL", strike=500, **changes):
    code = f"US.SPY{expiry[2:4]}{expiry[5:7]}{expiry[8:10]}{right[0]}{int(Decimal(str(strike)) * 1000)}"
    return {"code": code, "stock_owner": "US.SPY", "strike_price": strike, "strike_time": expiry, "option_type": right, "lot_size": 100,
            "option_standard_type": "STANDARD", "index_option_type": "N/A", "stock_type": "DRVT", "name": "x", **changes}


def snapshot_row(contract, *, bid=2.45, ask=2.5, at=None, **changes):
    return {"code": contract.code, "option_valid": True, "option_type": contract.right, "option_strike_price": float(contract.strike),
            "option_contract_multiplier": 100, "lot_size": 100, "bid_price": bid, "ask_price": ask, "last_price": 2.47,
            "update_time": ms(at or NOW - timedelta(seconds=1)), "option_open_interest": 1200, **changes}


class FakeCli:
    def __init__(self):
        self.calls, self.status = [], dict(STATUS)
        self.chain = [chain_row(strike=strike, right=right) for strike in (495, 500, 505) for right in ("CALL", "PUT")]
        self.chain += [chain_row("2024-03-28", strike=500)]
        self.snapshots, self.underlying = {}, {"code": "US.SPY", "last_price": 501.2, "data_time": ms(NOW)}

    def __call__(self, argv, timeout):
        args = tuple(argv[1:-2])
        self.calls.append(args)
        if args == ("auth", "status"):
            return 0, json.dumps(self.status).encode()
        if args[:2] == ("option", "chain"):
            return 0, json.dumps({"option_chain": self.chain}).encode()
        if args[0] == "snapshot":
            row = self.snapshots.get(args[1]) or snapshot_row(OptionContract.parse(args[1]))
            return 0, json.dumps({"snapshot_list": [row] if row != "none" else []}).encode()
        if args[0] == "quote":
            return 0, json.dumps([self.underlying]).encode()
        raise AssertionError("unexpected offline CLI command")

    def data_calls(self):
        return [args for args in self.calls if args[0] != "auth"]


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "moomoo.exe"
    path.write_bytes(b"offline placeholder, never executed")
    return path


def source(exe, fake, now=NOW):
    return OfficialCliOptionSource(exe, runner=fake, clock=lambda: now)


def refused(code, function, *args, **kwargs):
    with pytest.raises(OptionDataError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code


# ---- what can be asked at all ---------------------------------------------------------------------------

def test_only_three_market_data_commands_can_be_built(exe):
    reader = _OptionReader(exe, runner=FakeCli(), clock=lambda: NOW)
    allowed = [("auth", "status"), ("option", "chain", "US.SPY", "--start", "2024-03-18", "--end", "2024-04-01"),
               ("snapshot", "US.SPY240322C500000"), ("quote", "US.SPY")]
    assert all(reader._permitted(args) for args in allowed)
    for args in [("sim", "order", "buy", "US.SPY240322C500000", "1"), ("sim", "position", "--market", "US_OPTION"),
                 ("sim", "order", "max-qty", "US.SPY240322C500000"), ("sim", "account", "list"), ("auth", "login"),
                 ("option", "chain", "US.SPY"), ("option", "chain", "US.SPY", "--start", "2024-03-18", "--end", "soon"),
                 ("option", "chain", "US.SPY", "--start", "2024-03-18", "--end", "2024-04-01", "--filter-standard"),
                 ("snapshot", "US.SPY"), ("snapshot", "US.SPY240322C500000", "US.SPY240322P500000"), ("snapshot", "--help"),
                 ("quote", "US.SPY240322C500000"), ("quote", "US.SPY", "US.QQQ"), ("order", "buy", "US.SPY", "1"), ()]:
        assert not reader._permitted(args), args
        with pytest.raises(CliReadError):
            reader._json(*args)


def test_a_sign_in_with_a_trading_permission_reads_nothing(exe):
    fake = FakeCli()
    fake.status = {**STATUS, "permissions": {"quote": True, "trade": True}}
    refused("QUOTE_NOT_CONFIGURED", source(exe, fake).read_chain, "SPY", START, END)
    assert fake.data_calls() == []


# ---- the chain ------------------------------------------------------------------------------------------

def test_the_chain_is_read_once_checked_row_by_row_and_sorted(exe):
    fake = FakeCli()
    fake.chain.append(chain_row(strike=510, lot_size=10))                 # an adjusted contract
    fake.chain.append(chain_row(strike=515, option_standard_type="NON_STANDARD"))
    chain = source(exe, fake).read_chain("SPY", START, END)
    assert fake.data_calls() == [("option", "chain", "US.SPY", "--start", "2024-03-18", "--end", "2024-04-01")]
    assert chain["rows"] == 9 and chain["skipped_non_standard"] == 2 and len(chain["contracts"]) == 7
    assert [item.expiry for item in chain["contracts"]] == sorted(item.expiry for item in chain["contracts"])
    assert chain["contracts"][0].code == "US.SPY240322C495000" and len(chain["contracts_sha256"]) == 64
    again = source(exe, FakeCli()).read_chain("SPY", START, END)
    assert again["contracts_sha256"] == chain["contracts_sha256"]          # the same contracts give the same fingerprint


@pytest.mark.parametrize("bad_row,code", [
    (chain_row(strike=500, strike_price=501), "CHAIN_ROW_INVALID"),                             # disagrees with its own code
    ({**chain_row(), "code": "US.QQQ240322C500000", "stock_owner": "US.QQQ"}, "CHAIN_UNDERLYING_MISMATCH"),
    (chain_row("2024-05-17"), "CHAIN_EXPIRY_OUTSIDE_REQUEST"), (chain_row(strike=495), "CHAIN_DUPLICATE_CONTRACT"),
    (chain_row(index_option_type="NORMAL"), "INDEX_OPTIONS_NOT_SUPPORTED"), ("not a row", "CHAIN_ROW_INVALID"),
    ({k: v for k, v in chain_row(strike=520).items() if k != "option_standard_type"}, "CHAIN_ROW_INVALID")])
def test_one_untrustworthy_row_fails_the_whole_chain(exe, bad_row, code):
    fake = FakeCli()
    fake.chain.append(bad_row)
    refused(code, source(exe, fake).read_chain, "SPY", START, END)


def test_chain_requests_that_make_no_sense_are_refused_before_anything_is_asked(exe):
    fake = FakeCli()
    reader = source(exe, fake)
    for underlying, start, end, code in (("spy", START, END, "INVALID_UNDERLYING"), ("SPX", START, END, "INDEX_OPTIONS_NOT_SUPPORTED"),
                                         ("SPY", END, START, "INVALID_CHAIN_WINDOW"), ("SPY", START, START + timedelta(days=40), "INVALID_CHAIN_WINDOW"),
                                         ("SPY", "2024-03-18", END, "INVALID_CHAIN_WINDOW")):
        refused(code, reader.read_chain, underlying, start, end)
    assert fake.data_calls() == []
    fake.chain = "not a list"
    refused("INVALID_OPTION_DATA_RESPONSE", reader.read_chain, "SPY", START, END)


# ---- one contract's bid and ask -------------------------------------------------------------------------

CONTRACT = OptionContract.parse("US.SPY240322C500000")


def test_a_fresh_two_sided_quote_in_the_session_is_usable_and_exact(exe):
    quote = source(exe, FakeCli()).read_quote(CONTRACT)
    assert quote["usable"] is True and quote["reason"] is None and quote["in_session"] is True
    assert quote["bid"] == Decimal("2.45") and quote["ask"] == Decimal("2.5") and quote["age_seconds"] == 1.0
    assert quote["open_interest"] == 1200 and quote["execution_guarantee"] is False


@pytest.mark.parametrize("change,now,reason", [
    ({"at": NOW - timedelta(seconds=5)}, NOW, "STALE_QUOTE"), ({"at": NOW - timedelta(minutes=3)}, NOW, "STALE_QUOTE"),
    ({"at": NOW + timedelta(seconds=2)}, NOW, "QUOTE_FROM_THE_FUTURE"), ({"bid": 0}, NOW, "NO_BID"), ({"bid": 2.6}, NOW, "ASK_BELOW_BID"),
    ({"at": datetime(2024, 3, 11, 13, 0, tzinfo=timezone.utc)}, NOW, "QUOTE_FROM_OUTSIDE_THE_SESSION"),
    ({"at": datetime(2024, 3, 9, 15, 0, tzinfo=timezone.utc)}, datetime(2024, 3, 9, 15, 0, 1, tzinfo=timezone.utc), "MARKET_CLOSED")])
def test_a_quote_that_may_not_be_acted_on_is_returned_as_not_usable_with_the_reason(exe, change, now, reason):
    fake = FakeCli()
    fake.snapshots[CONTRACT.code] = snapshot_row(CONTRACT, **change)
    quote = source(exe, fake, now).read_quote(CONTRACT)
    assert quote["usable"] is False and quote["reason"] == reason
    assert isinstance(quote["bid"], Decimal) and isinstance(quote["ask"], Decimal)        # still shown, never acted on


def test_a_slightly_fast_feed_clock_is_tolerated(exe):
    fake = FakeCli()
    fake.snapshots[CONTRACT.code] = snapshot_row(CONTRACT, at=NOW + timedelta(milliseconds=600))
    assert source(exe, fake).read_quote(CONTRACT)["usable"] is True


@pytest.mark.parametrize("change", [{"code": "US.SPY240322P500000"}, {"option_type": "PUT"}, {"option_strike_price": 505.0},
    {"option_contract_multiplier": 10}, {"lot_size": 10}, {"option_valid": False}, {"lot_size": True}])
def test_an_answer_about_another_contract_is_refused(exe, change):
    fake = FakeCli()
    fake.snapshots[CONTRACT.code] = snapshot_row(CONTRACT, **change)
    refused("QUOTE_CONTRACT_MISMATCH", source(exe, fake).read_quote, CONTRACT)


@pytest.mark.parametrize("change", [{"bid_price": "2.45"}, {"bid_price": None}, {"ask_price": float("nan")}, {"bid_price": True},
    {"ask_price": -1}, {"update_time": "now"}, {"update_time": 12}, {"update_time": 1710169200.5}])
def test_quote_fields_of_the_wrong_kind_are_refused(exe, change):
    fake = FakeCli()
    fake.snapshots[CONTRACT.code] = snapshot_row(CONTRACT, **change)
    refused("INVALID_OPTION_QUOTE_FIELDS", source(exe, fake).read_quote, CONTRACT)


def test_an_empty_answer_or_something_that_is_not_a_contract_is_refused(exe):
    fake = FakeCli()
    fake.snapshots[CONTRACT.code] = "none"
    refused("INVALID_OPTION_DATA_RESPONSE", source(exe, fake).read_quote, CONTRACT)
    refused("INVALID_CONTRACT", source(exe, fake).read_quote, "US.SPY240322C500000")


def test_the_underlying_price_is_read_for_choosing_a_strike_only(exe):
    fake = FakeCli()
    price = source(exe, fake).read_underlying_price("SPY")
    assert price["price"] == Decimal("501.2") and fake.data_calls() == [("quote", "US.SPY")]
    fake.underlying = {**fake.underlying, "code": "US.QQQ"}
    refused("INVALID_OPTION_DATA_RESPONSE", source(exe, fake).read_underlying_price, "SPY")
    fake.underlying = {"code": "US.SPY", "last_price": 0, "data_time": ms(NOW)}
    refused("INVALID_OPTION_QUOTE_FIELDS", source(exe, fake).read_underlying_price, "SPY")


def test_nearest_the_money_takes_the_earliest_expiry_and_the_lower_strike_on_a_tie():
    contracts = [OptionContract.from_chain_row(chain_row(strike=s)) for s in (495, 500, 505)]
    contracts += [OptionContract.from_chain_row(chain_row("2024-03-28", strike=501)), OptionContract.from_chain_row(chain_row(strike=500, right="PUT"))]
    assert nearest_the_money(contracts, Decimal("501.2")).code == "US.SPY240322C500000"
    assert nearest_the_money(contracts, Decimal("497.5")).strike == Decimal("495")
    assert nearest_the_money(contracts, Decimal("501.2"), right="PUT").right == "PUT"
    refused("NO_CONTRACT_IN_CHAIN", nearest_the_money, [], Decimal("500"))


# ---- the command ----------------------------------------------------------------------------------------

def test_option_check_reads_chain_underlying_and_one_quote_and_nothing_else(exe):
    fake = FakeCli()
    result = option_check(exe, underlying="SPY", runner=fake, clock=lambda: NOW)
    assert result["status"] == "OPTION_DATA_READ" and result["orders_submitted"] is False and result["account_queries"] is False
    assert result["chain"]["standard_contracts"] == 7 and result["chain"]["calls"] == 4 and result["chain"]["puts"] == 3
    assert result["chain"]["window"] == ["2024-03-18", "2024-04-01"] and result["chain"]["expiries"] == ["2024-03-22", "2024-03-28"]
    assert result["contract"]["code"] == "US.SPY240322C500000" and result["contract"]["days_to_expiry"] == 11
    assert result["quote"]["bid"] == "2.45" and result["quote"]["usable_for_an_order"] is True and result["quote"]["spread_fraction"] == 0.0202
    assert [args[0] for args in fake.data_calls()] == ["option", "quote", "snapshot"]
    assert all(args[0] != "sim" for args in fake.calls)                    # no account, no order


def test_option_check_reports_a_failure_with_its_code_and_a_closed_market_as_not_usable(exe):
    fake = FakeCli()
    fake.chain.append(chain_row(index_option_type="NORMAL"))
    failed = option_check(exe, underlying="SPY", runner=fake, clock=lambda: NOW)
    assert failed["status"] == "FAILED" and failed["code"] == "INDEX_OPTIONS_NOT_SUPPORTED"
    assert option_check(exe, underlying="SPY", days_from=30, days_to=7, runner=FakeCli(), clock=lambda: NOW)["code"] == "INVALID_CHAIN_WINDOW"
    saturday = datetime(2024, 3, 9, 15, 0, tzinfo=timezone.utc)
    weekend = FakeCli()
    weekend.chain = [chain_row("2024-03-22", strike=500)]
    weekend.snapshots["US.SPY240322C500000"] = snapshot_row(CONTRACT, at=saturday - timedelta(hours=18))
    closed = option_check(exe, underlying="SPY", runner=weekend, clock=lambda: saturday)
    assert closed["status"] == "OPTION_DATA_READ" and closed["quote"]["usable_for_an_order"] is False and closed["quote"]["why_not"] == "MARKET_CLOSED"
    empty = FakeCli()
    empty.chain = []
    assert option_check(exe, underlying="SPY", runner=empty, clock=lambda: NOW)["status"] == "CHAIN_READ_NO_CONTRACTS"


def test_the_command_line_needs_the_official_cli_path(monkeypatch, capsys):
    monkeypatch.delenv("TRADING_PAPER_CLI", raising=False)
    assert cli.main(["option-check", "--underlying", "SPY"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "FAILED"


# ---- found by independent review ------------------------------------------------------------------------

def test_a_failed_sign_in_check_is_not_forgotten_by_later_reads(exe):
    fake = FakeCli()
    fake.status = {"permissions": {"quote": False, "trade": False}, "quote_permissions": []}
    reader = source(exe, fake)
    refused("QUOTE_NOT_CONFIGURED", reader.check_token)
    refused("QUOTE_NOT_CONFIGURED", reader.read_chain, "SPY", START, END)
    refused("QUOTE_NOT_CONFIGURED", reader.read_quote, CONTRACT)
    assert fake.data_calls() == []
    fake.status = dict(STATUS)                                   # the user signed in again properly
    assert reader.read_quote(CONTRACT)["usable"] is True


def test_rows_set_aside_as_non_standard_must_still_belong_to_this_chain_and_appear_once(exe):
    adjusted = {"code": "US.SPY1240322C510000", "stock_owner": "US.SPY", "option_standard_type": "NON_STANDARD", "lot_size": 150,
                "strike_price": 510, "strike_time": "2024-03-22", "option_type": "CALL", "index_option_type": "N/A", "stock_type": "DRVT"}
    fake = FakeCli()
    fake.chain.append(adjusted)                                  # an adjusted contract whose code does not fit the standard pattern
    assert source(exe, fake).read_chain("SPY", START, END)["skipped_non_standard"] == 1
    for bad in ({**adjusted, "stock_owner": "US.QQQ"}, chain_row(strike=510, lot_size=None), chain_row(strike=510, lot_size="garbage"),
                {**chain_row(strike=510, lot_size=10), "strike_price": 999}):
        fake = FakeCli()
        fake.chain.append(bad)
        refused("CHAIN_ROW_INVALID", source(exe, fake).read_chain, "SPY", START, END)
    fake = FakeCli()
    fake.chain += [adjusted, dict(adjusted)]                      # the same adjusted row twice
    refused("CHAIN_ROW_INVALID", source(exe, fake).read_chain, "SPY", START, END)


def test_an_absurd_number_is_refused_and_never_raises_something_else(exe):
    fake = FakeCli()
    fake.snapshots[CONTRACT.code] = snapshot_row(CONTRACT, bid=10 ** 400)
    refused("INVALID_OPTION_QUOTE_FIELDS", source(exe, fake).read_quote, CONTRACT)
    fake = FakeCli()
    fake.underlying = {"code": "US.SPY", "last_price": 10 ** 400, "data_time": ms(NOW)}
    result = option_check(exe, underlying="SPY", runner=fake, clock=lambda: NOW)
    assert result["status"] == "FAILED" and result["code"] == "INVALID_OPTION_QUOTE_FIELDS"
