"""Offline-only: option orders over the official CLI, against a fake process runner. No option order has reached a broker."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from trading_system import cli_paper_exec
from trading_system.cli_paper_exec import NotSentError, OfficialCliContext, _ExecReader, build_cli_paper_adapter
from trading_system.cli_paper_read import CliReadError
from trading_system.options import OptionContract
from trading_system.veighna_bridge import BridgeError
from tests.test_cli_paper_exec import ACCOUNT, AT, FakeBroker, build as build_stock, exe, submit as submit_stock  # noqa: F401

CALL = "SPY261207C728000"                                   # expires 2026-12-07; AT is 2026-11-30
CODE = "US." + CALL
CLIENT = "O" + "b" * 40
PUT = "SPY261207P700000"


class OptionBroker(FakeBroker):
    def _place(self, args):
        flags = dict(zip(args[5::2], args[6::2]))
        if flags["--market"] != "US_OPTION":
            return super()._place(args)
        failed = self._write_failure()
        if failed is not None:
            return failed
        assert flags["--account"] == ACCOUNT and flags["--type"] == "limit" and flags["--session"] == "RTH"
        order_id = str(self.next_id)
        self.next_id += 1
        self.clock += 1
        self.orders.append({"order_id": order_id, "side": 1 if args[2] == "buy" else 2, "market": 2, "symbol": args[3][3:],
                            "order_type": 1, "status": 2, "qty": args[4], "cum_qty": "0", "price": flags["--price"],
                            "avg_fill_price": "0", "time_in_force": None, "order_trade_time_type": 1,
                            "update_time": str(self.clock), "text": flags["--text"]})
        if self.fail_write == "lost":
            import subprocess
            raise subprocess.TimeoutExpired("moomoo", 30)
        return self._ok({"order_id": order_id})

    def hold(self, symbol, quantity):
        self.positions = [row for row in self.positions if row["symbol"] != symbol]
        if quantity:
            self.positions.append({"symbol": symbol, "market": 100, "qty": str(quantity), "qty_avbl": str(quantity)})


def build(exe, broker=None, *, enabled=True, **kwargs):
    adapter, broker, saved = build_stock(exe, broker or OptionBroker(), **kwargs)
    adapter.option_enabled = enabled                          # in real use only the factory sets this, from the record
    adapter.register_option_contracts([OptionContract.parse_symbol(CALL), OptionContract.parse_symbol(PUT)])   # as if read from the chain
    return adapter, broker, saved


def order(adapter, client_id=CLIENT, **changes):
    values = dict(client_id=client_id, symbol=CALL, side="BUY", effect="OPEN", quantity=1, price="2.50",
                  bid="2.40", ask="2.60", quote_at=AT, as_of=AT)
    return adapter.submit_option_limit(**{**values, **changes})


def refused(adapter, broker, text, **changes):
    intents, writes = dict(adapter.intents), len(broker.writes())
    with pytest.raises(NotSentError, match=text):
        order(adapter, **changes)
    assert adapter.intents == intents and len(broker.writes()) == writes        # nothing saved, nothing sent


def bought(exe, quantity=1, **kwargs):
    """An adapter that bought ``quantity`` contracts, filled, and reconciled."""
    adapter, broker, saved = build(exe, **kwargs)
    adapter.reconcile()
    intent = order(adapter, quantity=quantity)
    broker.fill(intent["order_id"], quantity, "2.50")
    broker.hold(CALL, quantity)
    adapter.reconcile()
    adapter.reconcile()
    return adapter, broker, saved


def test_buy_to_open_sends_one_exact_command_after_the_intent_is_saved(exe):
    adapter, broker, saved = build(exe)
    adapter.reconcile()
    before = len(broker.events)
    intent = order(adapter)
    assert intent["order_id"] == "7001" and intent["payload"] == {"symbol": CALL, "side": "BUY", "quantity": 1, "price": "2.5",
                                                                  "instrument": "OPTION", "effect": "OPEN"}
    assert broker.writes() == [("sim", "order", "buy", CODE, "1", "--account", ACCOUNT, "--market", "US_OPTION",
                                "--type", "limit", "--price", "2.5", "--session", "RTH", "--text", CLIENT)]
    after = broker.events[before:]
    assert after.index("persist:SUBMITTING") < after.index("cli:sim order buy")
    assert after[after.index("cli:sim order buy") - 1] == "cli:auth status"
    assert order(adapter)["order_id"] == "7001" and len(broker.writes()) == 1          # same client id: the receipt, no second order
    with pytest.raises(BridgeError, match="changed order economics") as caught:
        order(adapter, quantity=2)
    assert not isinstance(caught.value, NotSentError)         # that order is at the broker: this is not "nothing was sent"


def test_option_orders_are_refused_until_the_option_record_enables_them(exe):
    adapter, broker, _ = build(exe, enabled=False)
    adapter.reconcile()
    refused(adapter, broker, "have not been accepted")
    assert submit_stock(adapter)["order_id"] == "7001"                                 # stocks are unaffected


def test_the_factory_enables_options_only_with_both_records_for_this_account(exe, acceptance_folder):
    def record(account):
        (acceptance_folder / cli_paper_exec.OPTION_ACCEPTANCE_FILE).write_text(json.dumps({
            "schema": 1, "status": "ACCEPTED", "backend": "CLI_sim_trade", "kind": "OPTION",
            "account_fingerprint": cli_paper_exec._account_fingerprint(account)}), encoding="utf-8")
    make = lambda: build_cli_paper_adapter(exe, runner=OptionBroker(), clock=lambda: AT)
    assert make().status == "READY" and make().option_enabled is False                 # stock record only
    record("5550009")
    assert make().option_enabled is False                                              # somebody else's record
    stock = (acceptance_folder / cli_paper_exec.ACCEPTANCE_FILE).read_text(encoding="utf-8")
    (acceptance_folder / cli_paper_exec.OPTION_ACCEPTANCE_FILE).write_text(stock, encoding="utf-8")
    assert make().option_enabled is False                                              # a copy of the stock record is not an option record
    record(ACCOUNT)
    assert make().option_enabled is True
    (acceptance_folder / cli_paper_exec.ACCEPTANCE_FILE).unlink()
    assert make().status != "READY"                                                    # an option record alone opens nothing
    assert cli_paper_exec.option_acceptance_recorded(ACCOUNT) is False and cli_paper_exec.option_acceptance_recorded(None) is False


@pytest.mark.parametrize("changes,text", [
    ({"side": "SELL", "effect": "OPEN"}, "not available yet"), ({"side": "BUY", "effect": "CLOSE"}, "not available yet"),
    ({"effect": "ROLL"}, "OPEN or CLOSE"), ({"side": "SHORT"}, "BUY or SELL"),
    ({"symbol": "SPY"}, "cannot be read"), ({"symbol": "SPX261207C7280000"}, "index option"), ({"symbol": "SPY261307C728000"}, "cannot be read"),
    ({"quantity": 1000}, "contracts"), ({"quantity": 0}, "contracts"), ({"quantity": 1.5}, "contracts"),
    ({"quantity": "2_0"}, "contracts"), ({"quantity": "1"}, "contracts"), ({"quantity": True}, "contracts"),
    ({"price": 2.5}, "never a float"), ({"price": "0_2.50"}, "sent exactly"), ({"price": " 2.50"}, "sent exactly"), ({"price": "2.5e0"}, "sent exactly"),
    ({"symbol": "SPY261207C729000"}, "not read from the option chain"), ({"symbol": "A261207C1"}, "not read from the option chain"),
    ({"price": "2.37"}, "price grid"), ({"price": "3.05"}, "price grid"), ({"price": "2.505"}, "sent exactly"), ({"price": "0"}, "limit price"),
    ({"price": "2.65"}, "above the ask"), ({"price": "10.10", "ask": "10.20"}, "per-order budget"),
    ({"bid": "2.70"}, "crossed"), ({"bid": "0"}, "option bid"), ({"ask": None}, "option ask"),
    ({"quote_at": AT - timedelta(seconds=5)}, "stale"), ({"quote_at": AT + timedelta(seconds=1)}, "stale"), ({"quote_at": None}, "fresh"),
    ({"as_of": datetime(2026, 12, 8, 15, tzinfo=timezone.utc), "quote_at": datetime(2026, 12, 8, 15, tzinfo=timezone.utc)}, "expired"),
    ({"client_id": "--type"}, "client_id"), ({"penny": "yes"}, "price grid")])
def test_an_order_that_cannot_be_right_is_refused_before_anything_is_saved(exe, changes, text):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    refused(adapter, broker, text, **changes)


def test_the_price_grid_follows_what_the_caller_states_about_the_contract(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    assert order(adapter, price="2.37", bid="2.36", ask="2.38", penny=True)["order_id"] == "7001"
    assert broker.writes()[-1][12] == "2.37"


def test_cash_not_buying_power_must_cover_premium_and_the_fee_reserve(exe):
    adapter, broker, _ = build(exe)
    broker.funds = {"balance": "250.50", "hold": "0", "total_asset": "250.50", "max_power_long": "900000"}
    adapter.reconcile()
    refused(adapter, broker, "exceed queried USD cash")                                # 250 premium + 1 reserve > 250.50
    broker.funds["balance"] = "251"
    adapter.reconcile()
    assert order(adapter)["order_id"] == "7001"


def test_a_fill_is_recorded_in_contracts_and_only_owned_contracts_can_be_sold(exe):
    adapter, broker, _ = bought(exe, 2, max_order_notional=1000)
    execution = adapter.executions[-1]
    assert (execution["symbol"], execution["quantity"], float(execution["price"]), execution["instrument"], execution["multiplier"],
            execution["effect"]) == (CALL, 2, 2.5, "OPTION", 100, "OPEN")
    assert adapter.owned_quantity(CALL) == 2
    refused(adapter, broker, "only close contracts", client_id="S" + "c" * 40, side="SELL", effect="CLOSE", quantity=3)
    sold = order(adapter, client_id="S" + "c" * 40, side="SELL", effect="CLOSE", quantity=2, price="2.40")
    assert broker.writes()[-1] == ("sim", "order", "sell", CODE, "2", "--account", ACCOUNT, "--market", "US_OPTION",
                                   "--type", "limit", "--price", "2.4", "--session", "RTH", "--text", "S" + "c" * 40)
    broker.fill(sold["order_id"], 2, "2.40")
    broker.hold(CALL, 0)
    adapter.reconcile()
    adapter.reconcile()
    assert adapter.owned_quantity(CALL) == 0 and adapter.executions[-1]["effect"] == "CLOSE"
    refused(adapter, broker, "only close contracts", client_id="S" + "d" * 40, side="SELL", effect="CLOSE")


def test_a_sell_that_would_exceed_the_budget_is_still_allowed_to_close(exe):
    adapter, broker, _ = bought(exe, 2)
    sold = order(adapter, client_id="S" + "c" * 40, side="SELL", effect="CLOSE", quantity=2, price="9.00", bid="9.00", ask="9.20")
    assert sold["order_id"] == "7002"                                                  # 1,800 USD of premium, over the 1,000 buy budget


@pytest.mark.parametrize("held", [{"symbol": CALL, "qty": "1", "qty_avbl": "1"}, {"symbol": CALL, "qty": "-1", "qty_avbl": "0"},
                                  {"symbol": CALL, "qty": "1", "qty_avbl": "1", "pstn_type": 1}, {"symbol": CALL, "qty": "0.5", "qty_avbl": "0.5"}])
def test_a_contract_the_account_holds_by_hand_is_never_traded(exe, held):
    adapter, broker, _ = build(exe)
    broker.positions.append({"market": 100, **held})
    result = adapter.reconcile()
    assert result["option_positions_read"] + result["option_positions_unreadable"] == 1
    assert [row["code"] for row in result["positions"]] == ["US.TSLA"]                 # option rows never enter the stock view
    with pytest.raises(NotSentError, match="nothing is traded in it"):
        order(adapter)
    assert broker.writes() == []
    assert order(adapter, symbol=PUT)["payload"]["symbol"] == PUT                      # another contract is unaffected


def test_two_rows_for_one_contract_make_it_unreadable(exe):
    adapter, broker, _ = build(exe)
    broker.positions += [{"symbol": CALL, "qty": "1", "qty_avbl": "1"}, {"symbol": "US." + CALL, "qty": "1", "qty_avbl": "1"}]
    assert adapter.reconcile()["option_positions_unreadable"] == 1
    refused(adapter, broker, "cannot read")
    assert order(adapter, symbol=PUT)["payload"]["symbol"] == PUT


def test_contracts_sold_by_hand_block_the_systems_own_sell(exe):
    adapter, broker, _ = bought(exe, 2)
    broker.hold(CALL, 1)                                                               # the user sold one in the app
    adapter.reconcile()
    refused(adapter, broker, "differs from what this system", client_id="S" + "c" * 40, side="SELL", effect="CLOSE", quantity=1)


@pytest.mark.parametrize("failure", ["timeout", "exit", "garbage"])
def test_a_failed_option_write_is_unknown_and_blocks_stock_and_option_orders(exe, failure):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    broker.fail_write = failure
    with pytest.raises(BridgeError) as caught:
        order(adapter)
    assert not isinstance(caught.value, NotSentError) and adapter.intents[CLIENT]["status"] == "SUBMISSION_UNKNOWN"
    broker.fail_write = None
    writes = len(broker.writes())
    with pytest.raises(BridgeError):
        order(adapter, client_id="O" + "x" * 40)
    with pytest.raises(BridgeError):
        submit_stock(adapter)
    assert len(broker.writes()) == writes                                              # never retried, nothing else sent


def test_an_option_order_created_but_unanswered_is_found_again_by_its_remark(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    broker.fail_write = "lost"
    with pytest.raises(BridgeError):
        order(adapter)
    broker.fail_write = None
    result = adapter.reconcile()
    assert result["unknown_resolution"][0]["status"] == "bound_exact_unique_remark_and_economics"
    assert adapter.intents[CLIENT]["order_id"] == "7001" and len(broker.writes()) == 1


def test_a_grant_that_went_bad_and_a_command_that_never_started_send_nothing(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    broker.status_queue = [{"permissions": {"quote": True, "trade": True}, "quote_permissions": ["quote:read"]}]
    refused(adapter, broker, "not acceptable")
    assert order(adapter)["order_id"] == "7001"


def test_an_option_cancel_names_the_option_market_and_a_stock_cancel_does_not(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    intent = order(adapter)
    adapter.reconcile()
    assert adapter.cancel(intent["order_id"])["status"] == "CANCEL_PENDING"
    assert broker.writes()[-1] == ("sim", "order", "cancel", "7001", "--account", ACCOUNT, "--market", "US_OPTION")
    adapter.reconcile()
    adapter.reconcile()
    stock = submit_stock(adapter)
    adapter.reconcile()
    adapter.cancel(stock["order_id"])
    assert broker.writes()[-1] == ("sim", "order", "cancel", "7002", "--account", ACCOUNT, "--market", "US")


def test_one_working_order_blocks_the_other_instrument_too(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    order(adapter)
    adapter.reconcile()
    with pytest.raises(NotSentError, match="existing paper order"):
        submit_stock(adapter)
    refused(adapter, broker, "existing paper order", client_id="O" + "x" * 40, symbol="SPY261207P700000")


def test_an_own_order_listed_as_another_instrument_or_with_other_terms_blocks(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    intent = order(adapter)
    row = next(row for row in broker.orders if row["order_id"] == intent["order_id"])
    row["symbol"] = "SPY"
    with pytest.raises(BridgeError):
        adapter.reconcile()
    row.update(symbol=CALL, qty="2")
    with pytest.raises(BridgeError, match="economics conflict"):
        adapter.reconcile()
    row.update(qty="1", symbol="SPX261207C7280000")
    with pytest.raises(BridgeError, match="cannot be read"):
        adapter.reconcile()


def test_an_option_contract_cannot_be_ordered_as_a_stock(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    with pytest.raises(NotSentError):
        submit_stock(adapter, symbol="F261207C5")                                       # short enough to pass the stock pattern
    assert broker.writes() == [] and adapter.intents == {}


OPTION_BUY = ("sim", "order", "buy", CODE, "1", "--account", ACCOUNT, "--market", "US_OPTION", "--type", "limit", "--price", "2.5",
              "--session", "RTH", "--text", CLIENT)


def changed(index, value):
    return OPTION_BUY[:index] + (value,) + OPTION_BUY[index + 1:]


@pytest.mark.parametrize("args", [
    changed(2, "place"), changed(2, "modify"), changed(3, "US.SPY"), changed(3, "US.SPX261207C7280000"), changed(3, CALL),
    changed(3, "HK.00700"), changed(4, "1000"), changed(4, "0"), changed(4, "-1"), changed(6, "5550001"), changed(8, "HK"),
    changed(8, "US"), changed(10, "market"), changed(12, "2.505"), changed(12, "-1"), changed(14, "EXTENDED"), changed(16, "--type"),
    OPTION_BUY + ("--fill-outside-rth",), OPTION_BUY[:-2],
    ("sim", "order", "buy", "US.F261207C5", "1", "--account", ACCOUNT, "--market", "US", "--type", "limit", "--price", "2.5",
     "--session", "RTH", "--text", CLIENT),
    ("sim", "order", "cancel", "7001", "--account", ACCOUNT, "--market", "HKCC"),
    ("sim", "order", "cancel", "7001", "--account", "5550001", "--market", "US_OPTION"),
    ("sim", "order", "history", "--account", ACCOUNT, "--market", "US_OPTION"),
    ("order", "buy", CODE, "1"), ("trade", "order", "buy", CODE, "1")])
def test_no_other_option_command_can_be_built(exe, args):
    reader = _ExecReader(exe, ACCOUNT, runner=OptionBroker(), clock=lambda: AT)
    assert reader._permitted(OPTION_BUY) and reader._permitted(changed(2, "sell"))
    assert reader._permitted(("sim", "order", "cancel", "7001", "--account", ACCOUNT, "--market", "US_OPTION"))
    assert not reader._permitted(args)
    with pytest.raises(CliReadError):
        reader._json(*args)


def test_the_context_refuses_a_market_that_does_not_match_the_instrument(exe):
    broker = OptionBroker()
    context = OfficialCliContext(exe, ACCOUNT, runner=broker, clock=lambda: AT)
    common = dict(trd_env="SIMULATE", acc_id=ACCOUNT, order_type="LIMIT", time_in_force="DAY", session="RTH", adjust_limit=0,
                  fill_outside_rth=False, trd_side="BUY", qty=1, price="2.5", remark=CLIENT)
    for code, market in ((CODE, "US"), ("US.SPY", "US_OPTION"), (CODE, "HK"), (CODE, None)):
        with pytest.raises(NotSentError):
            context.place_order(code=code, market=market, **common)
    with pytest.raises(NotSentError):
        context.modify_order(trd_env="SIMULATE", acc_id=ACCOUNT, modify_order_op="CANCEL", qty=0, price=0, order_id="7001", market="HK")
    assert broker.writes() == []


# ---- found by the independent review of 2026-11-28 --------------------------------------------------------

@pytest.mark.parametrize("failing", ["funds", "positions"])
def test_a_reconcile_that_fails_part_way_leaves_the_adapter_untrusted(exe, failing):
    adapter, broker, _ = build(exe)
    broker.hold(CALL, 5)                                                               # held by hand
    seen = {"funds": 0, "positions": 0}
    original = broker.__call__

    class Flaky(type(broker)):
        def __call__(self, argv, timeout):
            args = tuple(argv[1:-2])
            kind = "funds" if args[:3] == ("sim", "account", "funds") else "positions" if args[:2] == ("sim", "position") else None
            if kind:
                seen[kind] += 1
                if kind == failing and seen[kind] == 2:                                # the second read of this reconcile
                    import subprocess
                    raise subprocess.TimeoutExpired("moomoo", 30)
            return super().__call__(argv, timeout)
    broker.__class__ = Flaky
    with pytest.raises(BridgeError):
        adapter.reconcile()
    assert adapter.requires_reconciliation is True
    refused(adapter, broker, "Reconcile the paper account")
    adapter.reconcile()
    refused(adapter, broker, "nothing is traded in it")                               # and after a good one, the hand-held contract is seen


def test_a_stale_option_view_is_not_kept_when_a_later_reconcile_fails(exe):
    adapter, broker, _ = bought(exe, 2)
    broker.hold(CALL, 1)                                                               # the user sold one by hand
    broker.fail_positions = True
    original = type(broker).__call__
    calls = {"positions": 0}

    class Flaky(type(broker)):
        def __call__(self, argv, timeout):
            if tuple(argv[1:3]) == ("sim", "position"):
                calls["positions"] += 1
                if calls["positions"] == 2:
                    import subprocess
                    raise subprocess.TimeoutExpired("moomoo", 30)
            return super().__call__(argv, timeout)
    broker.__class__ = Flaky
    with pytest.raises(BridgeError):
        adapter.reconcile()
    refused(adapter, broker, "Reconcile the paper account", client_id="S" + "c" * 40, side="SELL", effect="CLOSE", quantity=2, price="2.40")


@pytest.mark.parametrize("symbol", ["SPY261207C0728000", "US.SPY261207C00728000", "SPY 261207C00728000", "spy261207c728000",
                                    "SPY261207C728000 ", "SPY261207C728.0", "SPX261207C7280000", None, 7])
def test_a_position_row_that_names_no_contract_and_no_stock_stops_every_option_order(exe, symbol):
    adapter, broker, _ = build(exe)
    broker.positions.append({"symbol": symbol, "market": 100, "qty": "-3", "qty_avbl": "0", "pstn_type": 1})
    result = adapter.reconcile()
    assert result["positions_unidentified"] == 1 and [row["code"] for row in result["positions"]] == ["US.TSLA"]
    refused(adapter, broker, "cannot identify")
    refused(adapter, broker, "cannot identify", symbol=PUT)
    assert submit_stock(adapter)["order_id"] == "7001"                                 # stocks go on as before
    broker.positions.pop()
    adapter.reconcile()
    adapter.reconcile()


def test_a_short_or_fractional_stock_row_does_not_stop_option_orders(exe):
    adapter, broker, _ = build(exe)
    broker.positions += [{"symbol": "AMD", "market": 100, "qty": "-5", "qty_avbl": "-5"}, {"symbol": "MU", "market": 100, "qty": "1.5", "qty_avbl": "1.5"}]
    assert adapter.reconcile()["positions_unidentified"] == 0
    assert order(adapter)["order_id"] == "7001"


def test_an_existing_client_id_is_never_answered_with_nothing_was_sent(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    broker.fail_write = "lost"                                                         # created at the broker, answer lost
    with pytest.raises(BridgeError):
        order(adapter)
    broker.fail_write = None
    assert adapter.intents[CLIENT]["status"] == "SUBMISSION_UNKNOWN"
    assert order(adapter)["status"] == "SUBMISSION_UNKNOWN" and len(broker.writes()) == 1      # the saved receipt, no second order
    for changes in ({"quantity": 2}, {"price": "2.55"}, {"price": 2.5}, {"symbol": "nonsense"}, {"side": "SELL", "effect": "CLOSE"}):
        with pytest.raises(BridgeError) as caught:
            order(adapter, **changes)
        assert not isinstance(caught.value, NotSentError)
    adapter.option_enabled = False                                                     # even with the gate closed again
    assert order(adapter)["status"] == "SUBMISSION_UNKNOWN" and len(broker.writes()) == 1


def test_only_contracts_from_a_chain_can_be_opened_but_an_owned_one_can_always_be_closed(exe):
    adapter, broker, saved = bought(exe, 1)
    restarted, _, _ = build_stock(exe, broker, state=saved[-1])                        # a new process: nothing registered yet
    restarted.option_enabled = True
    restarted.reconcile()
    with pytest.raises(NotSentError, match="not read from the option chain"):
        order(restarted, client_id="O" + "y" * 40)
    sold = order(restarted, client_id="S" + "c" * 40, side="SELL", effect="CLOSE", price="2.40")
    assert sold["payload"]["effect"] == "CLOSE" and broker.writes()[-1][2] == "sell"
    with pytest.raises(BridgeError):
        restarted.register_option_contracts(["SPY261207C728000"])
    with pytest.raises(BridgeError):
        restarted.register_option_contracts([OptionContract.parse_symbol("SPX261207C7280000")])


def test_an_option_execution_carries_its_multiplier_in_the_first_state_ever_saved(exe):
    adapter, broker, saved = build(exe)
    adapter.reconcile()
    intent = order(adapter)
    broker.fill(intent["order_id"], 1, "2.50")
    adapter.reconcile()
    first = next(state for state in saved if state["executions"])
    assert first["executions"][0]["instrument"] == "OPTION" and first["executions"][0]["multiplier"] == 100 and first["executions"][0]["effect"] == "OPEN"
    stock, stock_broker, stock_saved = build(exe)
    stock.reconcile()
    receipt = submit_stock(stock)
    stock_broker.fill(receipt["order_id"], 3, "100")
    stock.reconcile()
    assert "instrument" not in stock.executions[0] and "multiplier" not in stock.executions[0]     # stock executions are as they were
