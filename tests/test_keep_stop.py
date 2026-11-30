"""Offline-only: a sell stop that stays in force across trading days until it fires or is withdrawn."""
from datetime import timedelta
import json
from pathlib import Path
import runpy

import pytest

from trading_system import overnight, phone_view, ui

DESK = runpy.run_path(str(Path(__file__).with_name("test_desk.py")))
system, limits, Quotes, tick, own_shares = DESK["system"], DESK["limits"], DESK["Quotes"], DESK["tick"], DESK["own_shares"]
STOP = {"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "STOP", "stop_price": "95", "max_notional": "2000"}


def status(runtime, ticket):
    return runtime.desk._row(ticket["ticket_id"])["status"]


def sells(broker):
    return [write for write in broker.writes() if write[2] == "sell"]


def test_a_kept_stop_outlives_the_close_and_the_night_and_fires_once_on_a_later_day(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.protect("NVDA", stop_price="95")
        assert ticket["keep"] is True and ticket["protects"]["kept"] is True
        assert "stays in force across trading days until it fires or is withdrawn; watched in regular hours only" in ticket["order"]
        assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "ARMED"
        assert runtime.desk.expire_day() == 0 and status(runtime, ticket) == "ARMED"              # the close does not end it
        for _ in range(2):                                                                         # two more trading days
            clock.value += timedelta(days=1)
            assert tick(runtime, clock)["triggers_fired"] == 0 and status(runtime, ticket) == "ARMED" and sells(broker) == []
        assert runtime.desk.protect("NVDA", stop_price="94")["reason"] == "EVERY_SHARE_ALREADY_HAS_A_STOP_TICKET"   # it still covers them
        quotes.price = 94.0
        assert tick(runtime, clock)["triggers_fired"] == 1
        assert len(sells(broker)) == 1 and sells(broker)[0][3:5] == ("US.NVDA", "3")
        quotes.price = 90.0
        clock.value += timedelta(days=1)
        tick(runtime, clock)
        assert len(sells(broker)) == 1                                                             # once, whatever comes later


def test_a_stop_for_today_only_still_ends_with_its_day(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.protect("NVDA", stop_price="95", today_only=True)
        assert "keep" not in ticket and "stays in force" not in ticket["order"] and ticket["protects"]["kept"] is False
        runtime.desk.confirm(ticket["ticket_id"])
        clock.value += timedelta(days=1)
        quotes.price = 94.0
        assert tick(runtime, clock)["triggers_fired"] == 0 and status(runtime, ticket) == "EXPIRED" and sells(broker) == []


def test_a_kept_stop_recorded_after_the_close_watches_from_the_next_session(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        clock.value = clock.value.replace(hour=22, minute=0)                                       # 18:00 New York: after the close
        ticket = runtime.desk.protect("NVDA", max_loss="15")
        assert ticket["status"] == "AWAITING_CONFIRMATION" and runtime.desk.confirm(ticket["ticket_id"])["status"] == "ARMED"
        quotes.price = 90.0
        assert tick(runtime, clock)["triggers_fired"] == 0 and sells(broker) == []                 # out of session: nothing fires at night
        clock.value = (clock.value + timedelta(days=1)).replace(hour=14, minute=0)                 # the next session
        assert tick(runtime, clock)["triggers_fired"] == 1 and len(sells(broker)) == 1             # the price is under it at the open


def test_a_kept_ticket_that_was_never_confirmed_ends_with_its_day_like_any_other(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.protect("NVDA", stop_price="95")
        assert runtime.desk.expire_day() == 1 and status(runtime, ticket) == "EXPIRED"
        clock.value += timedelta(seconds=1)
        other = runtime.desk.protect("NVDA", stop_price="95")
        clock.value += timedelta(days=1)
        tick(runtime, clock)
        assert status(runtime, other) == "EXPIRED"
        assert "REJECTED" in runtime.desk.confirm(other["ticket_id"]).get("confirmation", "")


@pytest.mark.parametrize("fields,reason", [
    ({**STOP, "keep": "yes"}, "INVALID_KEEP"), ({**STOP, "keep": False}, "INVALID_KEEP"), ({**STOP, "keep": 1}, "INVALID_KEEP"),
    ({"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500", "keep": True}, "KEEP_ONLY_FOR_A_SELL_STOP"),
    ({"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "STOP", "stop_price": "105", "max_notional": "500", "keep": True}, "KEEP_ONLY_FOR_A_SELL_STOP")])
def test_only_a_sell_stop_can_be_kept_and_only_with_a_plain_yes(tmp_path, fields, reason):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        assert runtime.desk.submit(fields) == {"status": "REJECTED", "reason": reason}
        assert runtime.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0


def test_an_exit_that_waits_for_its_buy_cannot_be_kept(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        buy = runtime.desk.submit({"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"})
        clock.value += timedelta(seconds=1)
        exit_fields = {"symbol": "AMD", "side": "SELL", "quantity": 2, "order_type": "STOP", "stop_price": "95", "max_notional": "500",
                       "after_ticket": buy["ticket_id"], "keep": True}
        assert runtime.desk.submit(exit_fields) == {"status": "REJECTED", "reason": "KEEP_ONLY_FOR_A_SELL_STOP"}


def test_a_kept_stop_ends_when_the_shares_it_was_for_are_no_longer_all_held(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.protect("NVDA", stop_price="95")
        runtime.desk.confirm(ticket["ticket_id"])
        assert tick(runtime, clock)["triggers_fired"] == 0 and status(runtime, ticket) == "ARMED"
        account = runtime.db.execute("SELECT account FROM executions LIMIT 1").fetchone()[0]
        runtime.db.execute("INSERT INTO executions(id,account,payload,recorded_at) VALUES(?,?,?,?)",
                           ("sold-one", account, json.dumps({"symbol": "NVDA", "side": "SELL", "quantity": 1, "price": "101"}), "2024-03-11T15:01:00Z"))
        clock.value += timedelta(days=1)
        quotes.price = 94.0
        assert tick(runtime, clock)["triggers_fired"] == 0 and sells(broker) == []
        row = runtime.desk._row(ticket["ticket_id"])
        assert row["status"] == "EXPIRED" and "holds 2 of the 3 shares" in row["reason"] and "NOT protected" in row["reason"]
        events = [json.loads(item[0]) for item in runtime.db.execute("SELECT payload FROM audit WHERE kind='TRIGGER_UNPROTECTED'")]
        assert events[-1]["action"] == "SHARES_CHANGED"
        assert "NVDA 持有 2 股：今天没有止损在盯" in phone_view._stops(runtime)


def test_a_kept_stop_is_withdrawn_like_any_stop_and_the_panel_can_ask_for_today_only(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        runtime.quote_provider = Quotes(clock)
        kept = ui.act(runtime, "protect", {"symbol": "NVDA", "stop_price": "95"})
        runtime.desk.confirm(kept["ticket_id"])
        clock.value += timedelta(days=1)
        tick(runtime, clock)
        assert ui.act(runtime, "ticket-cancel", {"id": kept["ticket_id"]})["reason"] == "WITHDRAWING_A_STOP_NEEDS_A_SECOND_YES"
        assert ui.act(runtime, "ticket-cancel", {"id": kept["ticket_id"], "sure": True})["status"] == "CANCELLED"
        clock.value += timedelta(seconds=1)
        today = ui.act(runtime, "protect", {"symbol": "NVDA", "stop_price": "95", "today_only": True})
        assert today["status"] == "AWAITING_CONFIRMATION" and "keep" not in today
        assert ui.act(runtime, "protect", {"symbol": "NVDA", "stop_price": "95", "today_only": "no"})["status"] == "REJECTED"
        static = Path(ui.__file__).with_name("ui_static")
        assert 'name="lasts"' in (static / "index.html").read_text(encoding="utf-8")
        assert "body.today_only = true" in (static / "app.js").read_text(encoding="utf-8")


def test_at_night_a_kept_stop_gives_its_own_level_and_the_notice_says_it_is_still_armed(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        runtime.quote_provider = Quotes(clock)

        class Same:
            def __enter__(self):
                return runtime

            def __exit__(self, *_):
                return False
        ticket = runtime.desk.protect("NVDA", stop_price="95")
        assert phone_view.overnight_stop_levels(None, open_runtime=lambda: Same()) == []           # not confirmed: no level
        runtime.desk.confirm(ticket["ticket_id"])
        runtime.desk.expire_day()
        levels = phone_view.overnight_stop_levels(None, open_runtime=lambda: Same())
        assert levels == [{"symbol": "NVDA", "price": "95", "quantity": 3, "armed": True}]
        text = overnight.stop_text(levels[0], "94.2")
        assert "低于你的止损价 95" in text and "跨日有效" in text and "开盘时触发" in text and "不会卖出" in text
        assert "已经失效" in overnight.stop_text({"symbol": "NVDA", "price": "95", "quantity": 3}, "94.2")       # a stop that ended with its day
