"""Offline-only: a sell ticket with a stop and a target, and an exit that waits for its buy to fill."""
from pathlib import Path
import inspect
import json
import runpy

import pytest

from trading_system import desk as desk_module, notify, ui

DESK = runpy.run_path(str(Path(__file__).with_name("test_desk.py")))
system, limits, Quotes, tick, own_shares = DESK["system"], DESK["limits"], DESK["Quotes"], DESK["tick"], DESK["own_shares"]

PAIR = {"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "STOP", "stop_price": "95", "target_price": "105",
        "max_notional": "2000"}
BUY = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}


def status(runtime, ticket):
    return runtime.desk._row(ticket["ticket_id"])["status"]


def sells(broker):
    return [write for write in broker.writes() if write[2] == "sell"]


def fill_buy(runtime, adapter, broker, quantity, *, of=2):
    """Fill the AMD buy order at the fake broker and let the system learn of it."""
    order = broker.orders[-1]
    broker.fill(order["order_id"], quantity, "99.5")
    broker.positions.append({"symbol": "AMD", "market": 100, "qty": str(quantity), "qty_avbl": str(quantity)})
    runtime.reconcile()
    runtime.reconcile()
    return order


@pytest.mark.parametrize("prices,limit,by", [((104.0, 105.2), "104.47", "TARGET"), ((96.0, 94.0), "94.52", "STOP")])
def test_whichever_level_is_reached_first_sends_the_one_sell_and_the_other_level_never_sells(tmp_path, prices, limit, by):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit(PAIR)
        assert "stop 95" in ticket["order"] and "or target 105: whichever is reached first, one sell only" in ticket["order"]
        assert ticket["target_price"] == "105"
        assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "ARMED"
        quotes.price = prices[0]
        assert tick(runtime, clock)["triggers_fired"] == 0 and sells(broker) == []
        quotes.price = prices[1]
        assert tick(runtime, clock)["triggers_fired"] == 1
        sold = sells(broker)
        assert len(sold) == 1 and sold[0][3:5] == ("US.NVDA", "3") and sold[0][12] == limit      # 0.5% through the level reached
        assert runtime.desk.list()[0]["status"] == "TRIGGERED_ORDER_SENT"
        fired = [json.loads(row["payload"]) for row in runtime.db.execute("SELECT payload FROM audit WHERE kind='TRIGGER_FIRED'")]
        assert [event["by"] for event in fired] == [by]
        for later in (120.0, 50.0, 105.0, 95.0):                                               # the other level, afterwards
            quotes.price = later
            tick(runtime, clock)
        assert len(sells(broker)) == 1


def test_a_trailing_stop_can_carry_a_target_too(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit({"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "TRAILING_STOP",
                                      "trail_type": "AMOUNT", "trail_value": "2", "target_price": "104", "max_notional": "2000"})
        runtime.desk.confirm(ticket["ticket_id"])
        for price in (100.0, 103.0):
            quotes.price = price
            assert tick(runtime, clock)["triggers_fired"] == 0
        quotes.price = 104.0
        assert tick(runtime, clock)["triggers_fired"] == 1 and sells(broker)[0][12] == "103.48"


@pytest.mark.parametrize("change,reason", [
    ({"target_price": "95"}, "TARGET_NOT_ABOVE_STOP"), ({"target_price": "90"}, "TARGET_NOT_ABOVE_STOP"),
    ({"target_price": "105.005"}, "INVALID_TARGET_PRICE"), ({"target_price": 105}, "INVALID_TARGET_PRICE"),
    ({"symbol": "AMD", "side": "BUY", "stop_price": "101", "target_price": "110"}, "TARGET_NEEDS_A_SELL_STOP"),
    ({"symbol": "AMD", "side": "BUY", "order_type": "LIMIT", "stop_price": None, "limit_price": "101"}, "TARGET_NEEDS_A_SELL_STOP"),
    ({"order_type": "LIMIT", "stop_price": None, "limit_price": "101"}, "TARGET_NEEDS_A_SELL_STOP"),
    ({"after_ticket": "T" + "0" * 40}, "UNKNOWN_PARENT_TICKET"), ({"after_ticket": 7}, "UNKNOWN_PARENT_TICKET")])
def test_a_target_or_a_wait_that_makes_no_sense_is_refused_and_nothing_is_recorded(tmp_path, change, reason):
    with system(tmp_path, policy=limits()) as (runtime, *_):
        fields = {key: value for key, value in {**PAIR, **change}.items() if value is not None}
        assert runtime.desk.submit(fields) == {"status": "REJECTED", "reason": reason}
        assert runtime.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0


def test_an_exit_waits_for_its_buy_to_fill_then_watches_and_sells_once(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        quotes = runtime.quote_provider = Quotes(clock)
        recorded = runtime.desk.submit_with_exit(BUY, stop_price="95", target_price="105")
        entry, leaving = recorded["entry"], recorded["exit"]
        assert recorded["status"] == "RECORDED" and entry["status"] == leaving["status"] == "AWAITING_CONFIRMATION"
        assert "SELL, 2, AMD, STOP, stop 95" in leaving["order"] and "or target 105" in leaving["order"]
        assert f"starts only after buy ticket {entry['ticket_id'][:10]} is filled in full" in leaving["order"]
        confirmed = runtime.desk.confirm(leaving["ticket_id"])
        assert confirmed["status"] == "WAITING_FOR_FILL" and "NOT protecting until then" in confirmed["reason"]
        runtime.desk.confirm(entry["ticket_id"])
        assert tick(runtime, clock)["limit_orders_sent"] == 1
        quotes.price = 120.0                                    # far beyond the target while the buy is not filled
        assert tick(runtime, clock)["triggers_fired"] == 0 and sells(broker) == []
        assert status(runtime, leaving) == "WAITING_FOR_FILL"
        quotes.price = 100.0
        fill_buy(runtime, adapter, broker, 2)
        tick(runtime, clock)
        assert status(runtime, leaving) == "ARMED"
        assert tick(runtime, clock)["triggers_fired"] == 0
        quotes.price = 105.0
        assert tick(runtime, clock)["triggers_fired"] == 1
        sold = sells(broker)
        assert len(sold) == 1 and sold[0][3:5] == ("US.AMD", "2") and sold[0][12] == "104.47"
        quotes.price = 90.0
        tick(runtime, clock)
        assert len(sells(broker)) == 1


def test_an_exit_whose_buy_never_fills_in_full_says_so_and_never_sells(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        quotes = runtime.quote_provider = Quotes(clock)
        recorded = runtime.desk.submit_with_exit(BUY, stop_price="95")
        entry, leaving = recorded["entry"], recorded["exit"]
        runtime.desk.confirm(leaving["ticket_id"])
        assert runtime.desk.cancel(entry["ticket_id"])["status"] == "CANCELLED"       # the buy is withdrawn before it is sent
        tick(runtime, clock)
        ended = runtime.desk._row(leaving["ticket_id"])
        assert ended["status"] == "NOT_ARMED" and "0 of 2 shares filled" in ended["reason"] and "NOT protected" not in ended["reason"]
        quotes.price = 90.0
        tick(runtime, clock)
        assert broker.writes() == []


def test_a_partly_filled_buy_leaves_the_exit_unarmed_and_says_the_shares_are_not_protected(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        quotes = runtime.quote_provider = Quotes(clock)
        recorded = runtime.desk.submit_with_exit(BUY, stop_price="95", target_price="105")
        for part in ("exit", "entry"):
            runtime.desk.confirm(recorded[part]["ticket_id"])
        tick(runtime, clock)
        order = fill_buy(runtime, adapter, broker, 1)
        tick(runtime, clock)
        assert status(runtime, recorded["exit"]) == "WAITING_FOR_FILL"                # one of two: still waiting
        broker.clock += 1
        order.update(status=7, update_time=str(broker.clock))                         # the rest is cancelled at the broker
        runtime.reconcile()
        runtime.reconcile()
        tick(runtime, clock)
        ended = runtime.desk._row(recorded["exit"]["ticket_id"])
        assert ended["status"] == "NOT_ARMED" and "1 of 2 shares filled" in ended["reason"] and "NOT protected" in ended["reason"]
        urgent, text = notify.message_for("TICKET_STATUS", {"status": "NOT_ARMED", "reason": ended["reason"]})
        assert urgent is True and "没有在保护" in text
        quotes.price = 90.0
        tick(runtime, clock)
        assert sells(broker) == []


@pytest.mark.parametrize("stop,target,reason", [("99.50", "105", "EXIT_PRICES_ON_WRONG_SIDE_OF_ENTRY"),
                                               ("95", "99.50", "EXIT_PRICES_ON_WRONG_SIDE_OF_ENTRY"),
                                               ("95", "94", "TARGET_NOT_ABOVE_STOP"), ("95.001", None, "INVALID_STOP_PRICE")])
def test_a_refused_exit_takes_its_buy_ticket_back_with_it(tmp_path, stop, target, reason):
    with system(tmp_path, policy=limits()) as (runtime, *_):
        result = runtime.desk.submit_with_exit(BUY, stop_price=stop, target_price=target)
        assert result["status"] == "REJECTED" and result["reason"] == reason and result["entry"]["status"] == "CANCELLED"
        assert [row["status"] for row in runtime.db.execute("SELECT status FROM tickets")] == ["CANCELLED"]


def test_an_exit_must_fit_its_buy_and_a_dead_buy_cannot_be_waited_for(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        entry = runtime.desk.submit(BUY)
        exit_fields = {"symbol": "AMD", "side": "SELL", "quantity": 2, "order_type": "STOP", "stop_price": "95",
                       "max_notional": "500", "after_ticket": entry["ticket_id"]}
        assert runtime.desk.submit({**exit_fields, "quantity": 3})["reason"] == "QUANTITY_EXCEEDS_PARENT"
        assert runtime.desk.submit({**exit_fields, "symbol": "INTC"})["reason"] == "PARENT_IS_NOT_A_BUY_LIMIT_OF_THIS_SYMBOL"
        waiting = runtime.desk.submit(exit_fields)
        assert waiting["status"] == "AWAITING_CONFIRMATION" and waiting["after_ticket"] == entry["ticket_id"]
        assert runtime.desk.submit({**exit_fields, "after_ticket": waiting["ticket_id"]})["reason"] == "PARENT_IS_NOT_A_BUY_LIMIT_OF_THIS_SYMBOL"
        runtime.desk.cancel(entry["ticket_id"])
        assert runtime.desk.submit(exit_fields)["reason"] == "PARENT_TICKET_IS_OVER"


def test_a_waiting_exit_can_be_withdrawn_ends_with_the_day_and_does_nothing_in_alert_only_mode(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        first = runtime.desk.submit_with_exit(BUY, stop_price="95")
        runtime.desk.confirm(first["exit"]["ticket_id"])
        assert runtime.desk.cancel(first["exit"]["ticket_id"])["status"] == "CANCELLED"
        clock.value += DESK["timedelta"](seconds=1)
        second = runtime.desk.submit_with_exit(BUY, stop_price="95")
        runtime.desk.confirm(second["exit"]["ticket_id"])
        assert runtime.desk.expire_day() >= 1
        assert runtime.desk._row(second["exit"]["ticket_id"])["status"] == "EXPIRED"
    with system(tmp_path / "alert", policy=limits(), mode="ALERT_ONLY") as (runtime, adapter, broker, session, clock):
        recorded = runtime.desk.submit_with_exit(BUY, stop_price="95", target_price="105")
        assert recorded["entry"]["status"] == recorded["exit"]["status"] == "ALERT_ONLY_NOT_ACTIVE"
        assert "REJECTED" in runtime.desk.confirm(recorded["exit"]["ticket_id"])["confirmation"]


def test_the_panel_records_a_buy_with_its_exit_and_a_target_on_a_sell_stop(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        both = ui._act(runtime, "ticket", {"ticket": BUY, "exit": {"stop_price": "95", "target_price": "105"}})
        assert both["status"] == "AWAITING_CONFIRMATION" and "BUY, 2, AMD" in both["order"] and "or target 105" in both["exit_order"]
        assert runtime.desk._row(both["exit_ticket_id"])["after_ticket"] == both["ticket_id"]
        refused = ui._act(runtime, "ticket", {"ticket": BUY, "exit": {"target_price": "105"}})
        assert refused == {"status": "REJECTED", "reason": "UNKNOWN_TICKET_FIELD"}
        assert ui._act(runtime, "ticket", {"ticket": BUY, "exit": {"stop_price": "95", "leverage": "2"}})["reason"] == "UNKNOWN_TICKET_FIELD"
        clock.value += DESK["timedelta"](seconds=1)
        wrong = ui._act(runtime, "ticket", {"ticket": BUY, "exit": {"stop_price": "101"}})
        assert wrong["reason"] == "EXIT_PRICES_ON_WRONG_SIDE_OF_ENTRY" and "withdrawn" in wrong["warning"]
        single = ui._act(runtime, "ticket", {"ticket": PAIR})
        assert single["target_price"] == "105"
        # The panel cannot attach an exit to an arbitrary ticket: that field is for the command line.
        assert ui._act(runtime, "ticket", {"ticket": {**PAIR, "after_ticket": both["ticket_id"]}})["reason"] == "UNKNOWN_TICKET_FIELD"


def test_the_pair_is_one_ticket_with_one_child_and_adds_no_way_to_send(tmp_path):
    source = inspect.getsource(desk_module.OrderDesk._await_fill)
    assert "dispatcher" not in source and "_send" not in source and "adapter" not in source      # waiting only reads and writes the journal
    assert inspect.getsource(desk_module.OrderDesk.submit_with_exit).count("self.submit(") == 2   # two ordinary tickets, nothing else
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit(PAIR)
        runtime.desk.confirm(ticket["ticket_id"])
        quotes.price = 105.0
        tick(runtime, clock)
        row = runtime.desk._row(ticket["ticket_id"])
        assert row["child_id"] and runtime.db.execute("SELECT COUNT(*) FROM intents WHERE id=?", (row["child_id"],)).fetchone()[0] == 1
        assert json.loads(row["trigger_state"])["fired_by"] == "TARGET"

def test_a_buy_cannot_be_confirmed_before_its_exit(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        recorded = runtime.desk.submit_with_exit(BUY, stop_price="95", target_price="105")
        entry, leaving = recorded["entry"], recorded["exit"]
        refused = runtime.desk.confirm(entry["ticket_id"])
        assert refused["status"] == "AWAITING_CONFIRMATION" and leaving["ticket_id"][:10] in refused["confirmation"]
        assert "confirm that one first, or withdraw it" in refused["confirmation"]
        assert tick(runtime, clock)["limit_orders_sent"] == 0 and broker.writes() == []
        runtime.desk.confirm(leaving["ticket_id"])
        assert runtime.desk.confirm(entry["ticket_id"])["status"] == "PENDING_SEND"


def test_a_buy_can_be_confirmed_alone_once_its_exit_is_withdrawn(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        recorded = runtime.desk.submit_with_exit(BUY, stop_price="95")
        assert runtime.desk.cancel(recorded["exit"]["ticket_id"])["status"] == "CANCELLED"
        assert runtime.desk.confirm(recorded["entry"]["ticket_id"])["status"] == "PENDING_SEND"


def test_the_phone_is_told_plainly_what_happened_to_a_waiting_exit():
    calm = notify.message_for("TICKET_STATUS", {"status": "NOT_ARMED", "reason": "its buy ended with 0 of 2 shares filled: this exit never started"})
    assert calm[0] is False and "没有成交" in calm[1] and "没有在保护" not in calm[1]
    assert notify.message_for("TRIGGER_UNPROTECTED", {"ticket_id": "T1", "action": "PARTIAL_FILL"}) is None
    armed = notify.message_for("EXIT_ARMED_AFTER_FILL", {"ticket_id": "T1", "after_ticket": "T0"})
    assert armed[0] is False and "开始盯盘" in armed[1]
