"""Offline-only: a limit ticket that is confirmed now and sent at a time of the day."""
from datetime import timedelta
from pathlib import Path
import runpy
from zoneinfo import ZoneInfo

import pytest

from trading_system import ui

DESK = runpy.run_path(str(Path(__file__).with_name("test_desk.py")))
system, limits, Quotes, tick = DESK["system"], DESK["limits"], DESK["Quotes"], DESK["tick"]
NY = ZoneInfo("America/New_York")
BUY = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "100.50", "max_notional": "500"}


def at(clock, minutes):
    return (clock() + timedelta(minutes=minutes)).astimezone(NY).strftime("%H:%M")


def status(runtime, ticket):
    return runtime.desk._row(ticket["ticket_id"])["status"]


def test_a_timed_ticket_waits_after_confirmation_and_is_sent_once_at_its_time(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        when = at(clock, 10)
        ticket = runtime.desk.submit({**BUY, "not_before": when})
        assert ticket["status"] == "AWAITING_CONFIRMATION" and f"sent no earlier than {when} New York time" in ticket["order"]
        confirmed = runtime.desk.confirm(ticket["ticket_id"])
        assert confirmed["status"] == "SCHEDULED" and "at its time" in confirmed["reason"]
        for _ in range(5):                                            # well past the usual two minutes: it still waits
            assert tick(runtime, clock, seconds=60)["limit_orders_sent"] == 0
        assert status(runtime, ticket) == "SCHEDULED" and broker.writes() == []
        clock.value += timedelta(minutes=5)
        assert tick(runtime, clock)["limit_orders_sent"] == 1 and status(runtime, ticket) == "SENT"
        assert len(broker.writes()) == 1 and tick(runtime, clock)["limit_orders_sent"] == 0 and len(broker.writes()) == 1


def test_a_time_that_was_missed_is_not_sent_late(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit({**BUY, "not_before": at(clock, 5)})
        runtime.desk.confirm(ticket["ticket_id"])
        tick(runtime, clock, seconds=20 * 60)                         # no watch loop at its time
        row = runtime.desk._row(ticket["ticket_id"])
        assert row["status"] == "NOT_SENT" and "send time passed" in row["reason"] and broker.writes() == []


def test_a_waiting_timed_ticket_can_be_withdrawn_counts_as_a_working_buy_and_ends_with_the_day(tmp_path):
    with system(tmp_path, policy=limits(max_working_orders=1)) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        first = runtime.desk.submit({**BUY, "not_before": at(clock, 10)})
        runtime.desk.confirm(first["ticket_id"])
        clock.value += timedelta(seconds=1)
        second = runtime.desk.submit(BUY)
        assert second["status"] == "REJECTED"                         # the waiting buy already uses the one working order
        assert runtime.desk.cancel(first["ticket_id"])["status"] == "CANCELLED"
        clock.value += timedelta(seconds=1)
        third = runtime.desk.submit({**BUY, "not_before": at(clock, 10)})
        runtime.desk.confirm(third["ticket_id"])
        assert runtime.desk.expire_day() == 1 and status(runtime, third) == "EXPIRED"
        tick(runtime, clock, seconds=15 * 60)
        assert broker.writes() == []


@pytest.mark.parametrize("change,reason", [
    ({"not_before": "9:45"}, "INVALID_SEND_TIME"), ({"not_before": "25:00"}, "INVALID_SEND_TIME"), ({"not_before": 945}, "INVALID_SEND_TIME"),
    ({"not_before": "09:29"}, "SEND_TIME_OUTSIDE_REGULAR_HOURS"), ({"not_before": "16:00"}, "SEND_TIME_OUTSIDE_REGULAR_HOURS"),
    ({"side": "SELL", "order_type": "STOP", "stop_price": "95", "limit_price": None, "not_before": "15:00"}, "SEND_TIME_ONLY_FOR_LIMIT_ORDERS")])
def test_a_send_time_that_makes_no_sense_is_refused(tmp_path, change, reason):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        fields = {key: value for key, value in {**BUY, **change}.items() if value is not None}
        assert runtime.desk.submit(fields) == {"status": "REJECTED", "reason": reason}
        assert runtime.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0


def test_a_time_already_past_is_refused_and_a_time_reached_before_confirmation_is_sent_at_once(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        assert runtime.desk.submit({**BUY, "not_before": at(clock, -1)})["reason"] == "SEND_TIME_IS_PAST"
        ticket = runtime.desk.submit({**BUY, "not_before": at(clock, 2)})
        clock.value += timedelta(minutes=3)                           # confirmed after its time: nothing left to wait for
        assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "PENDING_SEND"
        assert tick(runtime, clock)["limit_orders_sent"] == 1


def test_the_panel_takes_the_send_time_and_a_buy_with_an_exit_can_be_timed(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        when = at(clock, 10)
        answer = ui.act(runtime, "ticket", {"ticket": {**BUY, "not_before": when}, "exit": {"stop_price": "95"}})
        assert f"sent no earlier than {when}" in answer["order"] and answer["exit_ticket_id"]
        runtime.desk.confirm(answer["exit_ticket_id"])
        assert runtime.desk.confirm(answer["ticket_id"])["status"] == "SCHEDULED"
        tick(runtime, clock)
        assert runtime.desk._row(answer["exit_ticket_id"])["status"] == "WAITING_FOR_FILL"     # the timed buy is still alive
        clock.value += timedelta(minutes=10)
        assert tick(runtime, clock)["limit_orders_sent"] == 1
