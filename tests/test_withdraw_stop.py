"""Offline-only: a stop that guards shares is not taken away by one click, and the phone is told when it goes."""
import json
from pathlib import Path
import runpy

from trading_system import notify, ui

DESK = runpy.run_path(str(Path(__file__).with_name("test_desk.py")))
system, limits, Quotes, tick, own_shares = DESK["system"], DESK["limits"], DESK["Quotes"], DESK["tick"], DESK["own_shares"]
STOP = {"symbol": "NVDA", "side": "SELL", "quantity": 3, "order_type": "STOP", "stop_price": "95", "max_notional": "2000"}
BUY = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}
STATIC = Path(ui.__file__).with_name("ui_static")


def cancelled(runtime):
    return [json.loads(row["payload"]) for row in runtime.db.execute("SELECT payload FROM audit WHERE kind='TICKET_STATUS'")
            if json.loads(row["payload"]).get("status") == "CANCELLED"]


def test_the_panel_needs_a_second_yes_to_withdraw_a_watching_stop_and_the_phone_is_told(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit(STOP)
        assert runtime.desk.confirm(ticket["ticket_id"])["status"] == "ARMED" and runtime.desk.guards_shares(ticket["ticket_id"])
        for body in ({"id": ticket["ticket_id"]}, {"id": ticket["ticket_id"], "sure": "yes"}, {"id": ticket["ticket_id"], "sure": 1}):
            assert ui.act(runtime, "ticket-cancel", body) == {"status": "REJECTED", "reason": "WITHDRAWING_A_STOP_NEEDS_A_SECOND_YES"}
        assert runtime.desk._row(ticket["ticket_id"])["status"] == "ARMED" and cancelled(runtime) == []
        assert ui.act(runtime, "ticket-cancel", {"id": ticket["ticket_id"], "sure": True})["status"] == "CANCELLED"
        event = cancelled(runtime)[0]
        assert event["was"] == "ARMED" and event["stop_withdrawn"] == {"symbol": "NVDA", "quantity": 3, "was_watching": True}
        urgent, text = notify.message_for("TICKET_STATUS", event)
        assert urgent is True and "NVDA 3 股现在没有止损在盯" in text
        runtime.quote_provider.price = 50.0                            # far under the old stop: nothing watches it any more
        assert tick(runtime, clock)["triggers_fired"] == 0 and [write for write in broker.writes() if write[2] == "sell"] == []


def test_a_ticket_that_guards_nothing_is_withdrawn_as_before_and_says_nothing_to_the_phone(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit(BUY)
        assert not runtime.desk.guards_shares(ticket["ticket_id"])
        assert ui.act(runtime, "ticket-cancel", {"id": ticket["ticket_id"]})["status"] == "CANCELLED"
        event = cancelled(runtime)[0]
        assert event["was"] == "AWAITING_CONFIRMATION" and "stop_withdrawn" not in event
        assert notify.message_for("TICKET_STATUS", event) is None


def test_a_waiting_exit_needs_the_second_yes_too_and_its_notice_is_calm(tmp_path):
    with system(tmp_path, policy=limits()) as (runtime, adapter, broker, session, clock):
        runtime.quote_provider = Quotes(clock)
        pair = ui.act(runtime, "ticket", {"ticket": BUY, "exit": {"stop_price": "95"}})
        runtime.desk.confirm(pair["exit_ticket_id"])
        assert runtime.desk._row(pair["exit_ticket_id"])["status"] == "WAITING_FOR_FILL"
        assert ui.act(runtime, "ticket-cancel", {"id": pair["exit_ticket_id"]})["status"] == "REJECTED"
        assert ui.act(runtime, "ticket-cancel", {"id": pair["exit_ticket_id"], "sure": True})["status"] == "CANCELLED"
        urgent, text = notify.message_for("TICKET_STATUS", cancelled(runtime)[0])
        assert urgent is False and "买入成交后不会有止损" in text


def test_the_panel_asks_before_any_withdrawal_and_offers_the_safe_answer_first():
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    assert script.count('command("ticket-cancel"') == 1 and 'command("ticket-cancel", { id: ticket.ticket_id, sure: true })' in script
    asked = script.index('t(guards ? "ask.withdraw.stop" : "ask.withdraw")')
    assert asked < script.index('t("b.no"), "", () => { withdrawing = null', asked) < script.index('t("b.yes.withdraw")', asked)
    for key in ("ask.withdraw", "ask.withdraw.stop", "b.yes.withdraw"):
        assert script.count(f'"{key}":') == 2, key                      # English and Chinese
