"""Offline-only: option tickets end to end, ticket -> desk -> real VeighNa gateway -> CLI adapter -> fake CLI process."""
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
import json
from pathlib import Path
import runpy

import pytest

from trading_system.cli_paper_exec import CliPaperAdapter, OfficialCliContext
from trading_system.option_marketdata import OptionDataError
from trading_system.options import OptionContract
from trading_system.paper_gateway import PaperGatewaySession
from trading_system.policy import StrategyPolicy, daily_cancel_report
from trading_system.runtime import RuntimeConfig, TradingRuntime
from trading_system.veighna_bridge import BridgeError
from tests.test_cli_option_exec import OptionBroker
from tests.test_cli_paper_exec import ACCOUNT, META

HELPERS = runpy.run_path(str(Path(__file__).with_name("test_execution_runtime.py")))
CALL = "SPY240405C500000"                                   # the helper clock is 2024-03-11: 25 days to expiry
CONTRACT = OptionContract.parse_symbol(CALL)
TODAY = date(2024, 3, 11)
OPTION_LIMITS = dict(allowed_underlyings=["SPY"], penny_increment_underlyings=["SPY"], max_contracts_per_order=2, max_open_contracts=3,
                     max_premium_per_order="600", max_total_premium_at_risk="1000", min_days_to_expiry=5, max_days_to_expiry=60,
                     no_open_within_days_of_expiry=2, max_spread_fraction="0.2", min_bid="0.10", fee_reserve_per_contract="1",
                     short_modes=[], max_short_contracts=0, max_defined_risk_per_position="0", max_total_defined_risk="0",
                     allowed_structures=[], auto_short_open=False)
BUY = {"symbol": CALL, "side": "BUY", "quantity": 1, "order_type": "LIMIT", "limit_price": "2.50", "max_notional": "600",
       "instrument_type": "OPTION", "open_close": "OPEN"}
SELL = {**BUY, "side": "SELL", "open_close": "CLOSE", "limit_price": "2.45"}


def limits(options=OPTION_LIMITS, **changes):
    values = dict(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000", max_working_orders=2,
                  flatten_before_close=False, order_quantity=3, options=options)
    return StrategyPolicy(**{**values, **changes})


class OptionSource:
    """Chain and quote answers the test controls. Stands in for the read-only option reader."""

    def __init__(self, clock):
        self.clock, self.contracts = clock, [CONTRACT, OptionContract.parse_symbol("SPY240405P480000")]
        self.bid, self.ask, self.age, self.usable, self.reason, self.error = Decimal("2.45"), Decimal("2.50"), 1, True, None, None
        self.chain_calls = self.quote_calls = 0

    def read_chain(self, underlying, start, end):
        self.chain_calls += 1
        if self.error:
            raise OptionDataError(self.error)
        return {"contracts": [item for item in self.contracts if item.underlying == underlying and start <= item.expiry <= end]}

    def read_quote(self, contract):
        self.quote_calls += 1
        return {"contract": contract, "bid": self.bid, "ask": self.ask, "event_time": self.clock() - timedelta(seconds=self.age),
                "usable": self.usable, "reason": self.reason}


@contextmanager
def system(tmp_path, *, mode="CONFIRM_BEFORE_SEND", policy=None, enabled=True, max_contracts=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    exe = tmp_path / "moomoo.exe"
    exe.write_bytes(b"offline placeholder, never executed")
    clock, broker = HELPERS["Clock"](), OptionBroker()
    policy = policy or limits()
    adapter = CliPaperAdapter(OfficialCliContext(exe, ACCOUNT, runner=broker, clock=clock), account_metadata=META,
                              max_order_notional=float(policy.max_notional_per_order))
    adapter.option_enabled = enabled                          # in real use the factory sets this from the option record
    config = RuntimeConfig(runtime_dir=tmp_path / "local-runtime", symbols=("NVDA",), automation_mode=mode,
                           execution_environment="BROKER_PAPER", paper_account_id=ACCOUNT, manage_order_expiry=True, policy=policy)
    with TradingRuntime(config, market_source=HELPERS["Source"](), clock=clock, market_state=HELPERS["market_state"],
                        next_capture_at=lambda now: now + timedelta(minutes=5), paper_adapter=adapter,
                        quote_provider=HELPERS["quotes"]) as runtime:
        runtime.heartbeat()
        runtime.bind_paper_adapter(adapter)
        runtime.option_source = OptionSource(clock)
        contracts = policy.options.max_contracts_per_order if policy.options and max_contracts is None else (max_contracts or 0)
        with PaperGatewaySession(tmp_path / "veighna", adapter, clock=clock, max_shares=policy.max_quantity_per_order,
                                 max_contracts=contracts) as session:
            runtime.order_dispatcher = session
            yield runtime, adapter, broker, session, clock


def tick(runtime, clock, seconds=6):
    clock.value += timedelta(seconds=seconds)
    runtime.heartbeat()
    return runtime.desk.run()


def confirmed(runtime, fields=BUY):
    ticket = runtime.desk.submit(fields)
    assert ticket["status"] == "AWAITING_CONFIRMATION", ticket
    assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "PENDING_SEND"
    return ticket["ticket_id"]


def state(runtime, ticket_id):
    row = runtime.db.execute("SELECT status,reason FROM tickets WHERE id=?", (ticket_id,)).fetchone()
    return row["status"], row["reason"]


def own_contracts(runtime, adapter, broker, clock, quantity=1):
    """Buy and fill ``quantity`` contracts through the normal ticket path."""
    ticket_id = confirmed(runtime, {**BUY, "quantity": quantity})
    assert tick(runtime, clock)["limit_orders_sent"] == 1
    order_id = adapter.intents[ticket_id]["order_id"]
    broker.fill(order_id, quantity, "2.50")
    broker.hold(CALL, quantity)
    runtime.reconcile()
    runtime.reconcile()
    assert adapter.owned_quantity(CALL) == quantity
    return ticket_id


def test_a_confirmed_option_ticket_is_sent_once_as_one_exact_command_with_the_intent_saved_first(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket = runtime.desk.submit(BUY)
        assert ticket["status"] == "AWAITING_CONFIRMATION" and "TO OPEN" in ticket["order"].upper() and "SPY" in ticket["order"]
        assert tick(runtime, clock)["limit_orders_sent"] == 0 and broker.writes() == []          # unconfirmed: nothing happens
        assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "PENDING_SEND" and broker.writes() == []
        seen, place = [], broker._place

        def watched(args):                                                                       # what is durable when the process starts
            seen.append((runtime.db.execute("SELECT status FROM intents WHERE id=?", (ticket["ticket_id"],)).fetchone()["status"],
                         json.loads(runtime.db.execute("SELECT payload FROM broker_states").fetchone()["payload"])
                         ["intents"][ticket["ticket_id"]]["status"]))
            return place(args)
        broker._place = watched
        assert tick(runtime, clock)["limit_orders_sent"] == 1
        assert seen == [("SUBMITTING", "SUBMITTING")]                                            # journal and adapter state, both before the call
        assert broker.writes() == [("sim", "order", "buy", "US." + CALL, "1", "--account", ACCOUNT, "--market", "US_OPTION",
                                    "--type", "limit", "--price", "2.5", "--session", "RTH", "--text", ticket["ticket_id"])]
        row = runtime.db.execute("SELECT status,payload FROM intents WHERE id=?", (ticket["ticket_id"],)).fetchone()
        payload = json.loads(row["payload"])
        assert (payload["instrument"], payload["effect"], payload["quantity"], payload["symbol"]) == ("OPTION", "OPEN", 1, CALL)
        assert state(runtime, ticket["ticket_id"])[0] == "SENT" and session.route_count == 1
        assert tick(runtime, clock)["limit_orders_sent"] == 0 and len(broker.writes()) == 1      # never sent twice
        order = session.main.get_all_orders()[0]                                                 # shown in the order view as an option
        assert order.symbol == CALL and order.offset == session.api.Offset.OPEN and order.volume == 1


def test_a_fill_is_booked_in_contracts_and_the_same_contracts_can_be_sold_to_close(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 2)
        saved = json.loads(runtime.db.execute("SELECT payload FROM executions").fetchone()["payload"])
        assert (saved["instrument"], saved["multiplier"], saved["quantity"]) == ("OPTION", 100, 2)        # never booked as two shares
        assert runtime.desk._option_book(adapter, TODAY) == (2, Decimal("500.00"))
        ticket_id = confirmed(runtime, {**SELL, "quantity": 2})
        assert tick(runtime, clock)["limit_orders_sent"] == 1
        assert broker.writes()[-1][:5] == ("sim", "order", "sell", "US." + CALL, "2") and broker.writes()[-1][8] == "US_OPTION"
        broker.fill(adapter.intents[ticket_id]["order_id"], 2, "2.45")
        broker.hold(CALL, 0)
        runtime.reconcile()
        runtime.reconcile()
        assert adapter.owned_quantity(CALL) == 0 and runtime.desk._option_book(adapter, TODAY) == (0, Decimal("0.00"))
        trades = session.main.get_all_trades()
        assert sorted(trade.offset.name for trade in trades) == ["CLOSE", "OPEN"]


def test_a_sell_beyond_what_the_system_bought_is_refused_and_nothing_is_sent(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket_id = confirmed(runtime, SELL)                                                     # it owns nothing yet
        assert tick(runtime, clock)["limit_orders_sent"] == 0
        assert state(runtime, ticket_id) == ("NOT_SENT", "SELL_EXCEEDS_CONTRACTS_HELD") and broker.writes() == []
        assert runtime.db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0
        own_contracts(runtime, adapter, broker, clock, 1)
        ticket_id = confirmed(runtime, {**SELL, "quantity": 2})
        tick(runtime, clock)
        assert state(runtime, ticket_id) == ("NOT_SENT", "SELL_EXCEEDS_CONTRACTS_HELD")


@pytest.mark.parametrize("change,reason", [
    ({"open_close": None}, "OPEN_CLOSE_REQUIRED"), ({"side": "SELL", "open_close": "OPEN"}, "SHORT_OPTIONS_NOT_ALLOWED"),
    ({"side": "BUY", "open_close": "CLOSE"}, "SHORT_OPTIONS_NOT_AVAILABLE_YET"), ({"quantity": 3, "max_notional": "800"}, "CONTRACTS_EXCEED_POLICY"),
    ({"symbol": "QQQ240405C440000"}, "OPTION_UNDERLYING_NOT_ALLOWED"), ({"symbol": "SPX240405C5000000"}, "INDEX_OPTIONS_NOT_SUPPORTED"),
    ({"symbol": "SPY240312C500000"}, "EXPIRY_OUTSIDE_POLICY"), ({"symbol": "SPY240621C500000"}, "EXPIRY_OUTSIDE_POLICY"),
    ({"limit_price": "7.00", "max_notional": "800"}, "PREMIUM_EXCEEDS_POLICY"), ({"max_notional": "100"}, "NOTIONAL_EXCEEDS_CAP"),
    ({"limit_price": "2.505"}, None), ({"limit_price": "2.500"}, "OPTION_PRICE_TOO_MANY_DECIMALS"),
    ({"side": "SELL", "open_close": "CLOSE", "quantity": 3, "max_notional": "800"}, "CONTRACTS_EXCEED_POLICY"), ({"order_type": "STOP", "limit_price": None, "stop_price": "2.00"}, None),
    ({"symbol": "SPY"}, "INVALID_OPTION_SYMBOL")])
def test_option_tickets_outside_the_model_or_the_users_option_limits_are_refused_when_recorded(tmp_path, change, reason):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        fields = {key: value for key, value in {**BUY, **change}.items() if value is not None}
        result = runtime.desk.submit(fields)
        assert result["status"] == "REJECTED" and (reason is None or result["reason"] == reason), result
        assert runtime.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0 and broker.writes() == []


def test_without_option_limits_or_in_alert_only_mode_no_option_ticket_becomes_active(tmp_path):
    with system(tmp_path / "a", policy=limits(options=None), max_contracts=0) as (runtime, adapter, broker, session, clock):
        assert runtime.desk.submit(BUY) == {"status": "REJECTED", "reason": "OPTION_LIMITS_REQUIRED"}
    with system(tmp_path / "b", mode="ALERT_ONLY") as (runtime, adapter, broker, session, clock):
        ticket = runtime.desk.submit(BUY)
        assert ticket["status"] == "ALERT_ONLY_NOT_ACTIVE" and "REJECTED" in runtime.desk.confirm(ticket["ticket_id"])["confirmation"]
        assert tick(runtime, clock)["limit_orders_sent"] == 0 and broker.writes() == []


@pytest.mark.parametrize("prepare,text", [
    (lambda rt, adapter, broker, session: setattr(adapter, "option_enabled", False), "paper-accept-option"),
    (lambda rt, adapter, broker, session: setattr(rt, "option_source", None), "not ready"),
    (lambda rt, adapter, broker, session: (setattr(adapter, "option_enabled", False), setattr(rt, "option_source", None),
                                           setattr(session, "max_contracts", 0)), "paper-accept-option"),      # as the command line wires it
    (lambda rt, adapter, broker, session: setattr(rt.option_source, "ask", Decimal("2.49")), "OPTION_BUY_LIMIT_ABOVE_ASK"),
    (lambda rt, adapter, broker, session: broker.funds.update(balance="250.50"), "not enough USD cash"),      # 250 premium + 1 kept aside
    (lambda rt, adapter, broker, session: setattr(session, "max_contracts", 0), "not ready"),
    (lambda rt, adapter, broker, session: setattr(rt.option_source, "contracts", []), "CONTRACT_NOT_IN_THE_OPTION_CHAIN"),
    (lambda rt, adapter, broker, session: setattr(rt.option_source, "error", "CLI_TIMEOUT_NO_RETRY"), "option data could not be read"),
    (lambda rt, adapter, broker, session: (setattr(rt.option_source, "usable", False), setattr(rt.option_source, "reason", "STALE_QUOTE")), "STALE_QUOTE"),
    (lambda rt, adapter, broker, session: setattr(rt.option_source, "age", 30), "aged"),
    (lambda rt, adapter, broker, session: setattr(rt.option_source, "ask", Decimal("3.20")), "OPTION_SPREAD_TOO_WIDE"),
    (lambda rt, adapter, broker, session: (setattr(rt.option_source, "bid", Decimal("0.05")), setattr(rt.option_source, "ask", Decimal("0.06"))),
     "OPTION_BID_BELOW_MINIMUM"),
    (lambda rt, adapter, broker, session: (setattr(rt.option_source, "bid", Decimal("2.00")), setattr(rt.option_source, "ask", Decimal("2.05"))),
     "OPTION_LIMIT_THROUGH_THE_MARKET"),
    (lambda rt, adapter, broker, session: broker.funds.update(balance="200"), "not enough USD cash"),
    (lambda rt, adapter, broker, session: broker.hold(CALL, 1), "nothing is traded in it"),
    (lambda rt, adapter, broker, session: broker.positions.append({"symbol": "SPY 240405C00500000", "qty": "1", "qty_avbl": "1"}), "cannot identify"),
    (lambda rt, adapter, broker, session: rt.pause(), "paused")])
def test_each_reason_not_to_send_is_stated_and_leaves_no_order(tmp_path, prepare, text):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket_id = confirmed(runtime)
        prepare(runtime, adapter, broker, session)
        assert tick(runtime, clock)["limit_orders_sent"] == 0 and broker.writes() == []
        status, reason = state(runtime, ticket_id)
        assert status == "NOT_SENT" and text in reason, (status, reason)
        assert [row["status"] for row in runtime.db.execute("SELECT status FROM intents")] in ([], ["CANCELLED_BEFORE_RPC"], ["NOT_SENT"])


def test_the_limits_on_open_contracts_and_total_premium_count_what_is_already_held(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 2)                                        # 500 USD paid, 2 contracts held
        ticket_id = confirmed(runtime, {**BUY, "quantity": 2})                                  # would be 4 open, limit is 3
        tick(runtime, clock)
        assert state(runtime, ticket_id) == ("NOT_SENT", "TOO_MANY_OPEN_CONTRACTS")
    policy = limits(options={**OPTION_LIMITS, "max_total_premium_at_risk": "700"})
    with system(tmp_path / "b", policy=policy) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 2)
        ticket_id = confirmed(runtime)                                                           # 500 + 251 > 700
        tick(runtime, clock)
        assert state(runtime, ticket_id) == ("NOT_SENT", "TOTAL_PREMIUM_EXCEEDS_POLICY") and len(broker.writes()) == 1


def test_an_unknown_outcome_shows_on_the_ticket_and_blocks_stock_and_option_orders(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket_id = confirmed(runtime)
        broker.fail_write = "lost"                                                               # created at the broker, answer lost
        assert tick(runtime, clock)["limit_orders_sent"] == 0
        broker.fail_write = None
        assert state(runtime, ticket_id)[0] == "SUBMISSION_UNKNOWN" and len(broker.writes()) == 1
        other = confirmed(runtime, {**BUY, "symbol": "SPY240405P480000"})
        stock = runtime.desk.submit({"symbol": "AMD", "side": "BUY", "quantity": 1, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"})
        runtime.desk.confirm(stock["ticket_id"])
        tick(runtime, clock)
        assert "unknown outcome" in state(runtime, other)[1] and state(runtime, stock["ticket_id"])[0] == "NOT_SENT"
        assert len(broker.writes()) == 1
        assert runtime.reconcile()["status"] in {"RECONCILED", "RECONCILIATION_PENDING"}        # found again by its remark
        assert adapter.intents[ticket_id]["order_id"] == "7001"


def test_a_lost_adapter_state_is_rebuilt_from_the_journal_with_the_option_terms(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket_id = confirmed(runtime)
        broker.fail_write = "lost"
        tick(runtime, clock)
        broker.fail_write = None
        runtime.db.execute("DELETE FROM broker_states")                                          # as if the adapter state was never saved
        adapter.intents.clear()
        adapter.status = "READY"
        runtime.reconcile()
        rebuilt = adapter.intents[ticket_id]
        assert rebuilt["payload"] == {"symbol": CALL, "side": "BUY", "quantity": 1, "price": "2.5", "instrument": "OPTION", "effect": "OPEN"}
        assert rebuilt["order_id"] == "7001" and len(broker.writes()) == 1


def test_the_close_job_cancels_a_working_option_order_and_reports_it_in_contracts(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket_id = confirmed(runtime)
        tick(runtime, clock)
        late = confirmed(runtime, {**BUY, "symbol": "SPY240405P480000"})
        clock.value = clock.value.replace(hour=19, minute=56, second=10)                         # the helper session closes at 20:00
        runtime.heartbeat()
        result = runtime.close_of_day()
        assert result["cancelled_orders"] == 1 and broker.writes()[-1] == (
            "sim", "order", "cancel", "7001", "--account", ACCOUNT, "--market", "US_OPTION")
        report = daily_cancel_report(date(2024, 3, 11), [{"strategy_id": "rth_momentum6", "symbol": CALL, "side": "BUY",
                                                          "quantity": 1, "filled_quantity": 0}])
        assert f"买入 {CALL} 1 张（期权）" in report["text"]
        assert state(runtime, late)[0] in ("EXPIRED", "PENDING_SEND")                            # an opening order is not sent near the close
        runtime.desk._last_run_at = None
        runtime.desk.run()
        assert broker.writes()[-1][2] == "cancel"                                                # nothing new was sent


def test_option_orders_do_not_use_up_the_stock_working_order_limit_and_the_gateway_keeps_the_two_apart(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        confirmed(runtime)
        assert runtime.desk._working_buys() == 0
        with pytest.raises(BridgeError):
            session.submit_limit(client_id="X" * 20, symbol=CALL, side="BUY", quantity=1, price="2.50",
                                 quote_at=clock(), as_of=clock())                                # a contract is not a stock
        for changes in ({"effect": "ROLL"}, {"side": "SELL"}, {"quantity": 3}, {"quantity": 1.0}, {"price": 2.5}, {"symbol": "SPY"},
                        {"symbol": "US." + CALL}, {"symbol": "SPX240405C5000000"}):
            values = dict(client_id="Y" * 20, symbol=CALL, side="BUY", effect="OPEN", quantity=1, price="2.50", bid=Decimal("2.45"),
                          ask=Decimal("2.50"), quote_at=clock(), as_of=clock())
            with pytest.raises(BridgeError):
                session.submit_option_limit(**{**values, **changes})
        assert broker.writes() == [] and session.route_count == 0


def test_a_gateway_without_a_contract_limit_routes_no_option_order_and_other_backends_cannot_have_one(tmp_path):
    with system(tmp_path, max_contracts=0) as (runtime, adapter, broker, session, clock):
        with pytest.raises(BridgeError):
            session.submit_option_limit(client_id="Y" * 20, symbol=CALL, side="BUY", effect="OPEN", quantity=1, price="2.50",
                                        bid=Decimal("2.45"), ask=Decimal("2.50"), quote_at=clock(), as_of=clock())
        ticket_id = confirmed(runtime)
        tick(runtime, clock)
        assert "not ready" in state(runtime, ticket_id)[1] and broker.writes() == []
        for bad in (-1, 1000, True, "2"):
            with pytest.raises(BridgeError):
                PaperGatewaySession(tmp_path / "other", adapter, max_contracts=bad)


# ---- found by the independent review of the option tickets, 2026-11-28 ---------------------------------------

class Fills:
    """Just enough of an adapter for the book arithmetic."""

    def __init__(self, *rows):
        self.executions = [{"instrument": "OPTION", "symbol": symbol, "side": side, "quantity": quantity,
                            "notional": str(Decimal(price) * quantity), "multiplier": 100} for symbol, side, quantity, price in rows]


def test_the_book_is_exactly_zero_when_nothing_is_held_and_never_negative():
    from trading_system.desk import OrderDesk
    fills = Fills((CALL, "BUY", 2, "2.54"), (CALL, "BUY", 1, "5.22"), (CALL, "SELL", 2, "3"), (CALL, "BUY", 1, "5.31"), (CALL, "SELL", 2, "3"))
    assert OrderDesk._option_book(fills, TODAY) == (0, Decimal("0.00"))
    part = Fills((CALL, "BUY", 3, "2.00"), (CALL, "SELL", 1, "9"))
    assert OrderDesk._option_book(part, TODAY) == (2, Decimal("400.00"))                           # two thirds of 600 still at risk
    assert OrderDesk._option_book(Fills((CALL, "SELL", 1, "9")), TODAY) == (0, Decimal("0.00"))
    stock = Fills()
    stock.executions = [{"symbol": "NVDA", "side": "BUY", "quantity": 3, "notional": "300"}]
    assert OrderDesk._option_book(stock, TODAY) == (0, Decimal("0.00"))


def test_an_expired_contract_no_longer_uses_up_the_limits(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 2)
        assert runtime.desk._option_book(adapter, date(2024, 4, 5)) == (2, Decimal("500.00"))       # the expiry day itself still counts
        assert runtime.desk._option_book(adapter, date(2024, 4, 6)) == (0, Decimal("0.00"))
        clock.value += timedelta(days=30)                                                        # 2024-04-10
        broker.hold(CALL, 0)
        later = OptionContract.parse_symbol("SPY240510C500000")
        runtime.option_source.contracts.append(later)
        runtime.heartbeat()
        ticket_id = confirmed(runtime, {**BUY, "symbol": later.symbol, "quantity": 2})
        assert tick(runtime, clock)["limit_orders_sent"] == 1 and state(runtime, ticket_id)[0] == "SENT"


def test_the_option_premium_limit_and_not_the_stock_notional_limit_bounds_an_option_buy(tmp_path):
    policy = limits(max_notional_per_order="200")                                               # options allow 600 of premium per order
    with system(tmp_path, policy=policy) as (runtime, adapter, broker, session, clock):
        adapter.max_option_premium = policy.options.max_premium_per_order                       # as the command line sets it
        ticket_id = confirmed(runtime)                                                           # 250 USD of premium
        assert tick(runtime, clock)["limit_orders_sent"] == 1 and state(runtime, ticket_id)[0] == "SENT"
    with system(tmp_path / "b", policy=policy) as (runtime, adapter, broker, session, clock):
        adapter.max_option_premium = "100"
        ticket_id = confirmed(runtime)
        tick(runtime, clock)
        assert state(runtime, ticket_id)[0] == "NOT_SENT" and broker.writes() == []


def test_a_contract_with_no_bid_can_still_be_offered_for_sale_but_never_bought(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)
        source = runtime.option_source
        source.bid, source.ask, source.usable, source.reason = Decimal("0"), Decimal("0.05"), False, "NO_BID"
        ticket_id = confirmed(runtime, {**SELL, "limit_price": "0.05"})
        assert tick(runtime, clock)["limit_orders_sent"] == 1 and state(runtime, ticket_id)[0] == "SENT"
        assert broker.writes()[-1][2] == "sell" and broker.writes()[-1][12] == "0.05"
    with system(tmp_path / "b") as (runtime, adapter, broker, session, clock):
        source = runtime.option_source
        source.bid, source.ask, source.usable, source.reason = Decimal("0"), Decimal("0.05"), False, "NO_BID"
        ticket_id = confirmed(runtime, {**BUY, "limit_price": "0.05"})
        tick(runtime, clock)
        assert "NO_BID" in state(runtime, ticket_id)[1] and broker.writes() == []
    with system(tmp_path / "c") as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)
        source = runtime.option_source
        source.usable, source.reason = False, "STALE_QUOTE"                                      # any other reason still stops a close
        ticket_id = confirmed(runtime, SELL)
        tick(runtime, clock)
        assert "STALE_QUOTE" in state(runtime, ticket_id)[1] and len(broker.writes()) == 1


def test_a_withdrawal_is_never_acknowledged_once_the_order_is_on_its_way_and_a_withdrawn_ticket_keeps_its_outcome(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket_id = confirmed(runtime)
        answers, place = [], broker._place

        def during_the_send(args):
            answers.append(runtime.desk.cancel(ticket_id))                                       # the user withdraws while the process runs
            return place(args)
        broker._place = during_the_send
        assert tick(runtime, clock)["limit_orders_sent"] == 1
        assert "REJECTED" in answers[0]["cancellation"] and "being sent" in answers[0]["cancellation"]
        assert state(runtime, ticket_id)[0] == "SENT" and len(broker.writes()) == 1
    with system(tmp_path / "b") as (runtime, adapter, broker, session, clock):
        ticket_id = confirmed(runtime)
        source, read = runtime.option_source, runtime.option_source.read_quote

        def during_the_checks(contract):
            assert runtime.desk.cancel(ticket_id)["status"] == "CANCELLED"                       # withdrawn before any intent exists
            source.usable, source.reason = False, "STALE_QUOTE"
            return read(contract)
        source.read_quote = during_the_checks
        assert tick(runtime, clock)["limit_orders_sent"] == 0 and broker.writes() == []
        assert state(runtime, ticket_id)[0] == "CANCELLED"                                       # not overwritten by the later refusal
    with system(tmp_path / "c") as (runtime, adapter, broker, session, clock):                  # the same for a stock ticket
        runtime.quote_provider = lambda symbols, now: {symbol: {"price": 100.0, "timestamp": clock()} for symbol in symbols}
        ticket = runtime.desk.submit({"symbol": "AMD", "side": "BUY", "quantity": 1, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"})
        runtime.desk.confirm(ticket["ticket_id"])
        answers, place = [], broker._place
        broker._place = lambda args: (answers.append(runtime.desk.cancel(ticket["ticket_id"])), place(args))[1]
        assert tick(runtime, clock)["limit_orders_sent"] == 1 and "REJECTED" in answers[0]["cancellation"]
        assert state(runtime, ticket["ticket_id"])[0] == "SENT"
