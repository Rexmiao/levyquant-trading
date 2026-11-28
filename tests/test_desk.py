"""Offline-only: the user's limits in the runtime, and order tickets end to end with a fake CLI."""
from datetime import timedelta
import json
from pathlib import Path
import runpy
import sqlite3

import pytest

from trading_system.policy import StrategyPolicy
from trading_system.runtime import RuntimeConfig, TradingRuntime
from trading_system.veighna_bridge import BridgeError

INTEGRATION = runpy.run_path(str(Path(__file__).with_name("test_cli_runtime_integration.py")))
system, confirm_one, at_close_window = INTEGRATION["system"], INTEGRATION["confirm_one"], INTEGRATION["at_close_window"]
HELPERS, ACCOUNT = INTEGRATION["HELPERS"], INTEGRATION["ACCOUNT"]


def limits(**changes):
    values = dict(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000",
                  max_working_orders=2, flatten_before_close=False, order_quantity=3)
    return StrategyPolicy(**{**values, **changes})


class Quotes:
    """A quote source the test can move: one price, stamped now unless told otherwise."""

    def __init__(self, clock, price=100.0):
        self.clock, self.price, self.age, self.takes = clock, price, 0, 0

    def __call__(self, symbols, now):
        self.clock.value += timedelta(seconds=self.takes)        # a real quote call takes time
        stamp = self.clock() - timedelta(seconds=self.age)
        return {symbol: {"price": self.price, "timestamp": stamp} for symbol in symbols}


def tick(runtime, clock, seconds=6):
    """Advance past the desk's own pacing and run one pass, as the watch loop would."""
    clock.value += timedelta(seconds=seconds)
    runtime.heartbeat()
    return runtime.desk.run()


def own_shares(runtime, adapter, broker, clock, quantity=3):
    """Let the system buy and fill ``quantity`` shares of NVDA, so it has something of its own to sell."""
    confirm_one(runtime)
    order_id = next(iter(adapter.orders))
    broker.fill(order_id, quantity, "100")
    broker.positions.append({"symbol": "NVDA", "market": 100, "qty": str(quantity), "qty_avbl": str(quantity)})
    runtime.reconcile()
    runtime.reconcile()
    assert adapter.owned_quantity("NVDA") == quantity


# ---- the user's limits drive the strategy -----------------------------------------------------------

def test_the_strategy_trades_the_size_the_user_set_within_the_users_limit(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        _, status = confirm_one(runtime)
        assert status == "DISPATCHED" and broker.writes()[0][3:5] == ("US.NVDA", "3")
        assert session.max_shares == 5 and runtime.order_quantity == 3 and runtime.max_order_notional == 2000


def test_a_buy_above_the_users_per_order_limit_is_blocked_and_limits_are_part_of_the_strategy_version(tmp_path):
    with system(tmp_path, policy=limits(max_notional_per_order="200")) as (runtime, adapter, broker, session, clock):
        _, status = confirm_one(runtime)                     # 3 shares at 100 is 300, over the 200 limit
        assert status == "RISK_BLOCKED" and broker.writes() == []
        small = runtime.strategy_version
    with system(tmp_path / "other", policy=limits()) as (runtime, *_):
        assert runtime.strategy_version != small


def test_policies_the_runtime_cannot_honour_are_refused_at_start(tmp_path):
    for policy, text in [(limits(strategy_id="another_strategy"), "validated policy"),
                         (limits(flatten_before_close=True), "not implemented yet")]:
        with pytest.raises(BridgeError, match=text):
            TradingRuntime(RuntimeConfig(runtime_dir=tmp_path / "runtime", policy=policy),
                           market_state=HELPERS["market_state"], next_capture_at=lambda now: now)
    with pytest.raises(BridgeError, match="validated policy"):
        TradingRuntime(RuntimeConfig(runtime_dir=tmp_path / "runtime", policy={"max_quantity_per_order": 5}),
                       market_state=HELPERS["market_state"], next_capture_at=lambda now: now)


# ---- tickets ------------------------------------------------------------------------------------------

LIMIT_BUY = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}


def test_a_limit_ticket_is_sent_only_after_confirmation_and_then_lives_in_the_normal_journal(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit(LIMIT_BUY)
        assert ticket["status"] == "AWAITING_CONFIRMATION" and ticket["routing"] == "NATIVE"
        assert "BUY, 2, AMD, LIMIT, limit 99.50" in ticket["order"]
        assert tick(runtime, clock)["limit_orders_sent"] == 0 and broker.writes() == []      # unconfirmed: nothing happens
        assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "PENDING_SEND"
        assert broker.writes() == []                                                      # confirming sends nothing itself
        assert tick(runtime, clock)["limit_orders_sent"] == 1
        assert broker.writes() == [("sim", "order", "buy", "US.AMD", "2", "--account", ACCOUNT, "--market", "US",
                                    "--type", "limit", "--price", "99.5", "--session", "RTH", "--text", ticket["ticket_id"])]
        assert runtime.desk.list()[0]["status"] == "SENT"
        row = runtime.db.execute("SELECT proposal_id,status FROM intents WHERE id=?", (ticket["ticket_id"],)).fetchone()
        assert row["proposal_id"] is None and [intent["id"] for intent in runtime._working_intents()] == [ticket["ticket_id"]]
        assert tick(runtime, clock)["limit_orders_sent"] == 0 and len(broker.writes()) == 1   # never sent twice
        at_close_window(clock)
        runtime.heartbeat()
        result = runtime.close_of_day()                      # the close job treats it like any other order of this system
        assert result["cancelled_orders"] == 1 and [write[2] for write in broker.writes()] == ["buy", "cancel"]


@pytest.mark.parametrize("change,reason", [({"order_type": "MARKET", "limit_price": None}, "MARKET_ORDERS_NOT_AVAILABLE_YET"),
    ({"session": "EXTENDED"}, "EXTENDED_HOURS_NOT_AVAILABLE_YET"), ({"quantity": 6, "max_notional": "1000"}, "QUANTITY_EXCEEDS_POLICY"),
    ({"max_notional": "5000"}, "NOTIONAL_CAP_EXCEEDS_POLICY"), ({"limit_price": "99.505"}, "INVALID_LIMIT_PRICE"),
    ({"quantity": 2.0}, "INVALID_QUANTITY"), ({"leverage": 2}, "UNKNOWN_TICKET_FIELD"), ({"side": "SELL_SHORT"}, "INVALID_SIDE"),
    ({"limit_price": "600", "max_notional": "1000"}, "NOTIONAL_EXCEEDS_CAP"),
    ({"side": "SELL", "quantity": 6, "max_notional": "1000"}, "QUANTITY_EXCEEDS_POLICY")])
def test_tickets_outside_the_order_model_or_the_users_limits_are_refused(tmp_path, change, reason):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        fields = {key: value for key, value in {**LIMIT_BUY, **change}.items() if value is not None}
        assert runtime.desk.submit(fields) == {"status": "REJECTED", "reason": reason}
        assert runtime.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0


def test_tickets_need_the_users_limits_and_respect_the_mode(tmp_path):
    with system(tmp_path) as (runtime, *_):
        assert runtime.desk.submit(LIMIT_BUY)["status"] == "REJECTED"
    with system(tmp_path / "alert", policy=limits(), mode="ALERT_ONLY") as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit(LIMIT_BUY)
        assert ticket["status"] == "ALERT_ONLY_NOT_ACTIVE"
        assert "REJECTED" in runtime.desk.confirm(ticket["ticket_id"])["confirmation"]
        tick(runtime, clock)
        assert broker.writes() == []
    with system(tmp_path / "auto", policy=limits(), mode="AUTO_EXECUTE") as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        assert runtime.desk.submit(LIMIT_BUY)["status"] == "PENDING_SEND"       # automatic mode needs no second step


def test_a_ticket_can_be_withdrawn_expires_unsent_and_expires_at_the_close(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        first = runtime.desk.submit(LIMIT_BUY)
        assert runtime.desk.cancel(first["ticket_id"])["status"] == "CANCELLED"
        assert "REJECTED" in runtime.desk.cancel(first["ticket_id"])["cancellation"]
        clock.value += timedelta(seconds=1)
        late = runtime.desk.submit(LIMIT_BUY)
        runtime.desk.confirm(late["ticket_id"])
        tick(runtime, clock, seconds=130)                    # the loop was not running for two minutes
        assert runtime.desk.list()[0]["status"] == "EXPIRED" and broker.writes() == []
        clock.value += timedelta(seconds=1)
        stop = runtime.desk.submit({"symbol": "AMD", "side": "SELL", "quantity": 1, "order_type": "STOP",
                                    "stop_price": "90", "max_notional": "500"})
        runtime.desk.confirm(stop["ticket_id"])
        at_close_window(clock)
        runtime.heartbeat()
        report = runtime.close_of_day()["report"]
        assert runtime.desk.list()[0]["status"] == "EXPIRED" and "1 张订单票据" in report and broker.writes() == []


def test_a_trailing_stop_follows_the_price_up_fires_on_the_pullback_and_sends_a_protected_limit(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit({"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "TRAILING_STOP",
                                      "trail_type": "AMOUNT", "trail_value": "2", "max_notional": "2000"})
        assert ticket["routing"] == "SYNTHETIC" and "works only while this system and its quotes are running" in ticket["order"]
        assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "ARMED"
        for price, expected_stop in ((100.0, "98.00"), (103.0, "101.00"), (102.0, "101.00")):
            quotes.price = price
            assert tick(runtime, clock)["triggers_fired"] == 0
            state = json.loads(runtime.db.execute("SELECT trigger_state FROM tickets WHERE id=?", (ticket["ticket_id"],)).fetchone()[0])
            assert state["stop"] == expected_stop          # saved before it is relied on; never loosened
        assert len(broker.writes()) == 1                     # only the earlier buy so far
        quotes.price = 100.5
        assert tick(runtime, clock)["triggers_fired"] == 1
        sell = broker.writes()[-1]
        assert sell[2:5] == ("sell", "US.NVDA", "3") and sell[12] == "100.49"       # 0.5% through the 101.00 stop, rounded down
        listed = runtime.desk.list()[0]
        assert listed["status"] == "TRIGGERED_ORDER_SENT" and listed["child_order"] == sell[16]
        quotes.price = 50.0
        assert tick(runtime, clock)["triggers_fired"] == 0 and len(broker.writes()) == 2   # a stop fires once


def test_a_stop_without_a_usable_quote_does_not_fire_and_says_it_is_not_protecting(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock, price=50.0)      # far below the stop
        quotes.age = 30                                                  # but half a minute old
        ticket = runtime.desk.submit({"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "STOP",
                                      "stop_price": "95", "max_notional": "2000"})
        runtime.desk.confirm(ticket["ticket_id"])
        for _ in range(12):
            assert tick(runtime, clock)["triggers_fired"] == 0
        listed = runtime.desk.list()[0]
        assert listed["status"] == "ARMED" and "NOT protecting" in listed["reason"] and len(broker.writes()) == 1
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='TRIGGER_UNPROTECTED'").fetchone()[0] == 1
        quotes.age = 0                                                   # quotes are back: now it fires
        assert tick(runtime, clock)["triggers_fired"] == 1 and broker.writes()[-1][2] == "sell"


def test_a_paused_system_fires_no_stop_and_a_stop_on_shares_it_does_not_own_sends_nothing(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        quotes = runtime.quote_provider = Quotes(clock, price=50.0)
        ticket = runtime.desk.submit({"symbol": "TSLA", "side": "SELL", "quantity": 1, "order_type": "STOP",
                                      "stop_price": "95", "max_notional": "2000"})      # TSLA is held by hand, not by the system
        runtime.desk.confirm(ticket["ticket_id"])
        runtime.pause()
        assert tick(runtime, clock)["triggers_fired"] == 0 and runtime.desk.list()[0]["status"] == "ARMED"
        runtime.resume()
        assert tick(runtime, clock)["triggers_fired"] == 1
        listed = runtime.desk.list()[0]
        assert listed["status"] == "TRIGGERED_NOTHING_SENT" and "NOT protected" in listed["reason"]
        assert broker.writes() == []                                     # the hand-held shares were not sold


def test_a_fired_stop_keeps_trying_briefly_then_reports_that_it_failed(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock, price=90.0)
        ticket = runtime.desk.submit({"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "STOP",
                                      "stop_price": "95", "max_notional": "2000"})
        runtime.desk.confirm(ticket["ticket_id"])
        expires = (clock() + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        runtime.db.execute("INSERT INTO leases VALUES('coordinator','another-process',?)", (expires,))   # the account is busy
        assert tick(runtime, clock)["triggers_fired"] == 1
        assert runtime.desk.list()[0]["status"] == "TRIGGERED" and len(broker.writes()) == 1
        runtime.db.execute("DELETE FROM leases WHERE name='coordinator'")
        tick(runtime, clock)                                             # free again: the order goes out
        assert runtime.desk.list()[0]["status"] == "TRIGGERED_ORDER_SENT" and broker.writes()[-1][2] == "sell"
    with system(tmp_path / "never", policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        runtime.quote_provider = Quotes(clock, price=90.0)
        ticket = runtime.desk.submit({"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "STOP",
                                      "stop_price": "95", "max_notional": "2000"})
        runtime.desk.confirm(ticket["ticket_id"])
        expires = (clock() + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        runtime.db.execute("INSERT INTO leases VALUES('coordinator','another-process',?)", (expires,))
        for _ in range(12):
            tick(runtime, clock)
        listed = runtime.desk.list()[0]
        assert listed["status"] == "TRIGGERED_NOTHING_SENT" and "NOT protected" in listed["reason"]
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='TRIGGER_CHILD_NOT_SENT'").fetchone()[0] == 1


def test_a_journal_from_before_tickets_is_upgraded_in_place_and_keeps_its_rows(tmp_path):
    directory = tmp_path / "runtime"
    with TradingRuntime(RuntimeConfig(runtime_dir=directory), market_state=HELPERS["market_state"],
                        next_capture_at=lambda now: now) as runtime:
        runtime.db.executescript("""
        DROP TABLE intents;
        CREATE TABLE intents(id TEXT PRIMARY KEY,proposal_id TEXT NOT NULL REFERENCES proposals(id),
          created_at TEXT NOT NULL,owner TEXT NOT NULL,status TEXT NOT NULL,payload TEXT NOT NULL,
          receipt TEXT,UNIQUE(proposal_id,id));
        PRAGMA foreign_keys=OFF;
        INSERT INTO proposals VALUES('P1','S1','2026-11-01T00:00:00Z','CONFIRM_BEFORE_SEND','BROKER_PAPER','a',1,'DISPATCHED','{}','');
        INSERT INTO intents VALUES('old-intent','P1','2026-11-01T00:00:00Z','x','FILLED_ALL','{}',NULL);
        PRAGMA foreign_keys=ON;
        """)
        with pytest.raises(sqlite3.IntegrityError):
            runtime.db.execute("INSERT INTO intents VALUES('t1',NULL,'2026-11-01T00:00:00Z','x','SUBMITTING','{}',NULL)")
    with TradingRuntime(RuntimeConfig(runtime_dir=directory), market_state=HELPERS["market_state"],
                        next_capture_at=lambda now: now) as runtime:
        assert runtime.db.execute("SELECT status FROM intents WHERE id='old-intent'").fetchone()[0] == "FILLED_ALL"
        runtime.db.execute("PRAGMA foreign_keys=OFF")
        runtime.db.execute("INSERT INTO intents VALUES('t1',NULL,'2026-11-01T00:00:00Z','x','NOT_SENT','{}',NULL)")


# ---- found by independent review -------------------------------------------------------------------------

SELL_STOP = {"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "STOP", "stop_price": "95", "max_notional": "2000"}
BUY_STOP = {"symbol": "AMD", "side": "BUY", "quantity": 1, "order_type": "STOP", "stop_price": "105", "max_notional": "500"}


def armed(runtime, clock, fields):
    clock.value += timedelta(seconds=1)
    ticket = runtime.desk.submit(fields)
    assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "ARMED"
    return ticket["ticket_id"]


def state_of(runtime, ticket_id):
    return next(row for row in runtime.desk.list() if row["ticket_id"] == ticket_id)


def test_a_quote_call_that_takes_seconds_or_a_slightly_fast_feed_clock_does_not_disable_the_stop(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock, price=90.0)
        quotes.takes, quotes.age = 2, -0.5               # the call takes 2 s; the feed clock is half a second ahead
        ticket_id = armed(runtime, clock, SELL_STOP)
        assert tick(runtime, clock)["triggers_fired"] == 1
        assert state_of(runtime, ticket_id)["status"] == "TRIGGERED_ORDER_SENT" and broker.writes()[-1][2] == "sell"


def test_one_ticket_that_cannot_be_evaluated_ends_alone_and_the_other_stops_keep_working(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        runtime.quote_provider = Quotes(clock, price=90.0)
        broken = armed(runtime, clock, {"symbol": "AMD", "side": "SELL", "quantity": 1, "order_type": "TRAILING_STOP",
                                        "trail_type": "AMOUNT", "trail_value": "150", "max_notional": "500"})   # trail above the price
        good = armed(runtime, clock, SELL_STOP)
        assert tick(runtime, clock)["triggers_fired"] == 1
        assert state_of(runtime, broken)["status"] == "TRIGGER_INVALID" and "NOT protecting" in state_of(runtime, broken)["reason"]
        assert state_of(runtime, good)["status"] == "TRIGGERED_ORDER_SENT" and broker.writes()[-1][2] == "sell"


def test_confirmed_tickets_do_not_act_after_a_switch_to_alert_only(tmp_path):
    clock = HELPERS["Clock"]()
    with system(tmp_path, policy=limits(), clock=clock) as (runtime, adapter, broker, session, _):
        runtime.quote_provider = Quotes(clock)
        stop = armed(runtime, clock, BUY_STOP)
        clock.value += timedelta(seconds=1)
        limit = runtime.desk.submit(LIMIT_BUY)["ticket_id"]
        runtime.desk.confirm(limit)
    with system(tmp_path, policy=limits(), clock=clock, mode="ALERT_ONLY") as (runtime, adapter, broker, session, _):
        runtime.quote_provider = Quotes(clock, price=110.0)              # through the stop
        assert tick(runtime, clock) == {"status": "DESK_RAN", "limit_orders_sent": 0, "triggers_fired": 0}
        assert state_of(runtime, stop)["status"] == "SUPERSEDED" and "NOT protecting" in state_of(runtime, stop)["reason"]
        assert state_of(runtime, limit)["status"] == "SUPERSEDED" and broker.writes() == []
        clock.value += timedelta(seconds=1)
        waiting = runtime.desk.submit(LIMIT_BUY)
        assert "REJECTED" in runtime.desk.confirm(waiting["ticket_id"])["confirmation"]


def test_yesterdays_tickets_are_dead_even_if_the_close_job_never_ran(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock, price=110.0)
        clock.value += timedelta(seconds=1)
        unconfirmed = runtime.desk.submit(LIMIT_BUY)["ticket_id"]
        runtime.pause()                                                  # so the stop cannot fire today
        stop = armed(runtime, clock, BUY_STOP)
        runtime.resume()
        clock.value += timedelta(days=1)
        assert "REJECTED" in runtime.desk.confirm(unconfirmed)["confirmation"]
        assert state_of(runtime, unconfirmed)["status"] == "EXPIRED"
        assert tick(runtime, clock)["triggers_fired"] == 0
        assert state_of(runtime, stop)["status"] == "EXPIRED" and "NOT protecting" in state_of(runtime, stop)["reason"]
        assert broker.writes() == []


def test_a_paused_stop_says_that_it_is_not_protecting(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock, price=100.0)
        stop = armed(runtime, clock, BUY_STOP)
        runtime.pause()
        tick(runtime, clock)
        tick(runtime, clock)
        assert "paused" in state_of(runtime, stop)["reason"] and "NOT protecting" in state_of(runtime, stop)["reason"]
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='TRIGGER_UNPROTECTED'").fetchone()[0] == 1
        runtime.resume()
        tick(runtime, clock)
        assert state_of(runtime, stop)["status"] == "ARMED" and "paused" not in state_of(runtime, stop)["reason"]


def test_the_working_order_limit_is_checked_again_at_confirmation(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):           # at most two
        tickets = []
        for _ in range(3):
            clock.value += timedelta(seconds=1)
            tickets.append(runtime.desk.submit(BUY_STOP)["ticket_id"])
        assert [runtime.desk.confirm(ticket)["status"] for ticket in tickets[:2]] == ["ARMED", "ARMED"]
        third = runtime.desk.confirm(tickets[2])
        assert third["status"] == "AWAITING_CONFIRMATION" and "TOO_MANY_WORKING_ORDERS" in third["confirmation"]


def test_after_a_crash_mid_send_the_ticket_reports_an_unknown_outcome_and_later_the_truth(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        clock.value += timedelta(seconds=1)
        ticket = runtime.desk.submit(LIMIT_BUY)["ticket_id"]
        runtime.desk.confirm(ticket)
        # What a crash between saving the intent and hearing from the broker leaves behind.
        runtime.db.execute("INSERT INTO intents VALUES(?,NULL,'2026-01-01T00:00:00Z','gone','SUBMISSION_UNKNOWN','{}',NULL)", (ticket,))
        tick(runtime, clock, seconds=130)                                # well past the confirmation window
        shown = state_of(runtime, ticket)
        assert shown["status"] == "SUBMISSION_UNKNOWN" and "may be at the broker" in shown["reason"] and broker.writes() == []
        runtime.db.execute("UPDATE intents SET status='SUBMITTED' WHERE id=?", (ticket,))       # reconciliation found it
        tick(runtime, clock)
        assert state_of(runtime, ticket)["status"] == "SENT" and broker.writes() == []


def test_a_confirmation_that_runs_out_while_the_send_is_being_prepared_is_not_sent(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        quotes = runtime.quote_provider = Quotes(clock)
        clock.value += timedelta(seconds=1)
        ticket = runtime.desk.submit(LIMIT_BUY)["ticket_id"]
        runtime.desk.confirm(ticket)
        quotes.takes = 125                                               # the checks before sending took too long
        assert tick(runtime, clock)["limit_orders_sent"] == 0
        assert state_of(runtime, ticket)["status"] == "EXPIRED" and broker.writes() == []
        assert runtime.db.execute("SELECT status FROM intents WHERE id=?", (ticket,)).fetchone()[0] == "CANCELLED_BEFORE_RPC"


def test_a_ticket_cannot_add_shares_to_a_symbol_the_strategy_manages(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        assert runtime.desk.submit({**LIMIT_BUY, "symbol": "NVDA"}) == {"status": "REJECTED", "reason": "SYMBOL_IS_MANAGED_BY_THE_STRATEGY"}
        assert runtime.desk.submit(SELL_STOP)["status"] == "AWAITING_CONFIRMATION"      # selling them with a stop is allowed


def test_confirming_without_a_watch_loop_says_that_nothing_is_watching(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.db.execute("DELETE FROM leases WHERE name='watch'")       # no watch loop is running
        ticket = runtime.desk.submit(BUY_STOP)["ticket_id"]
        assert "NOT protecting" in runtime.desk.confirm(ticket)["warning"]
        assert "NO WATCH LOOP" in runtime.desk.list()[0]["warning"]
        runtime.heartbeat()                                              # what a running watch loop writes
        assert "warning" not in runtime.desk.list()[0]


def test_a_ticket_withdrawn_while_it_is_being_sent_is_not_sent(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        clock.value += timedelta(seconds=1)
        ticket = runtime.desk.submit(LIMIT_BUY)["ticket_id"]
        runtime.desk.confirm(ticket)

        def withdraw_during_the_checks(symbols, now):                    # another process runs ticket-cancel right now
            assert runtime.desk.cancel(ticket)["status"] == "CANCELLED"
            return {symbol: {"price": 100.0, "timestamp": clock()} for symbol in symbols}
        runtime.quote_provider = withdraw_during_the_checks
        assert tick(runtime, clock)["limit_orders_sent"] == 0
        assert state_of(runtime, ticket)["status"] == "CANCELLED" and broker.writes() == []
        assert runtime.db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0


def test_an_order_larger_than_the_gateway_takes_is_blocked_before_any_intent_exists(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        session.max_shares = 1                                           # as on a backend limited to one share
        _, status = confirm_one(runtime)                                 # the strategy wants 3
        assert status == "RISK_BLOCKED" and broker.writes() == []
        assert runtime.db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0


def test_a_buy_ticket_for_a_symbol_the_strategy_manages_is_stopped_where_it_is_sent_too(tmp_path):
    # The ticket may have been recorded by another process, such as the panel, started with other --symbols.
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        clock.value += timedelta(seconds=1)
        ticket = runtime.desk.submit(LIMIT_BUY)["ticket_id"]         # AMD: accepted, the strategy manages only NVDA here
        runtime.desk.confirm(ticket)
        runtime.symbols = (*runtime.symbols, "AMD")                  # the watch loop that sends it does manage AMD
        assert tick(runtime, clock)["limit_orders_sent"] == 0
        shown = state_of(runtime, ticket)
        assert shown["status"] == "NOT_SENT" and "SYMBOL_IS_MANAGED_BY_THE_STRATEGY" in shown["reason"] and broker.writes() == []
