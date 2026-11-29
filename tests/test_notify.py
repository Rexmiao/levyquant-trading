"""Offline-only: notices to the user's phone. Every send goes to a fake; nothing leaves the machine."""
from datetime import timedelta
from decimal import Decimal
import json

import pytest

from trading_system import cli, notify
from trading_system.notify import NotifyError, message_for
from tests.test_option_desk import BUY, CALL, confirmed, limits, own_contracts, system, tick

TOKEN = "123456789:" + "A" * 35                               # shaped like a bot token; not a real one
CHAT = "5550001"


class Phone:
    """Stands in for Telegram: remembers what it was asked to send."""

    def __init__(self):
        self.messages, self.fail = [], None

    def __call__(self, token, method, body):
        assert token == TOKEN
        if self.fail:
            raise NotifyError(self.fail)
        self.messages.append({"method": method, **body})
        return {"ok": True, "result": []}

    def texts(self):
        return [message["text"] for message in self.messages]


def configure(folder, **telegram):
    values = {"bot_token": TOKEN, "chat_id": CHAT, **telegram}
    (folder / notify.SETTINGS_FILE).write_text(json.dumps({"telegram": values}), encoding="utf-8")


# ---- settings and the sender ---------------------------------------------------------------------------------

def test_notices_are_off_until_the_user_writes_the_settings_and_a_malformed_file_is_an_error(acceptance_folder):
    assert notify.load_settings() is None
    configure(acceptance_folder)
    assert notify.load_settings() == {"bot_token": TOKEN, "chat_id": CHAT}
    configure(acceptance_folder, chat_id=-1001234567890)       # a group id may be negative and a number
    assert notify.load_settings()["chat_id"] == "-1001234567890"
    for bad in ({"bot_token": "abc"}, {"bot_token": TOKEN + "/../x"}, {"chat_id": "@channel"}, {"chat_id": ""}, {"bot_token": 5}):
        configure(acceptance_folder, **bad)
        with pytest.raises(NotifyError) as caught:
            notify.load_settings()
        assert caught.value.code == "NOTIFY_SETTINGS_INVALID" and TOKEN not in str(caught.value)
    (acceptance_folder / notify.SETTINGS_FILE).write_text("not json", encoding="utf-8")
    with pytest.raises(NotifyError):
        notify.load_settings()


def test_one_message_goes_to_the_users_chat_and_only_urgent_ones_ring(acceptance_folder):
    configure(acceptance_folder)
    phone, settings = Phone(), notify.load_settings()
    assert notify.send(settings, "hello", post=phone) and notify.send(settings, "wake up", urgent=True, post=phone)
    assert phone.messages == [
        {"method": "sendMessage", "chat_id": CHAT, "text": "hello", "disable_notification": True, "disable_web_page_preview": True},
        {"method": "sendMessage", "chat_id": CHAT, "text": "wake up", "disable_notification": False, "disable_web_page_preview": True}]
    notify.send(settings, "x" * 9000, post=phone)
    assert len(phone.messages[-1]["text"]) == notify.MAX_TEXT
    for empty in ("", "   ", None, 5):
        with pytest.raises(NotifyError):
            notify.send(settings, empty, post=phone)


def test_the_real_sender_is_never_reached_in_tests_and_no_error_carries_the_token():
    with pytest.raises(AssertionError, match="network connection"):          # the test suite forbids connections
        notify._post(TOKEN, "sendMessage", {"chat_id": CHAT, "text": "x"})
    import inspect
    source = inspect.getsource(notify)
    assert source.count("api.telegram.org") == 1 and "print(" not in source and "logging" not in source
    for code in ("NOTIFY_UNREACHABLE", "NOTIFY_REFUSED_BY_TELEGRAM", "NOTIFY_SETTINGS_INVALID"):
        assert str(NotifyError(code)) == code


def test_finding_the_chat_shows_ids_only_never_what_was_written():
    def answer(token, method, body):
        assert method == "getUpdates"
        return {"ok": True, "result": [{"message": {"text": "my secret note", "chat": {"id": 5550001, "type": "private", "first_name": "R"}}},
                                       {"message": {"text": "again", "chat": {"id": 5550001, "type": "private", "first_name": "R"}}},
                                       {"edited_message": {}}, "junk"]}
    chats = notify.recent_chats(TOKEN, post=answer)
    assert chats == [{"chat_id": "5550001", "kind": "private", "first_name": "R"}] and "secret" not in json.dumps(chats)
    with pytest.raises(NotifyError):
        notify.recent_chats("not-a-token", post=answer)


# ---- what is said ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind,payload,urgent,words", [
    ("DAILY_LOSS_STOP", {"reason": "LIMIT_REACHED", "result": "-25.00", "limit": "20"}, True, "今日亏损达到上限"),
    ("DAILY_LOSS_STOP", {"reason": "BOOK_UNREADABLE"}, True, "成交记录不自洽"),
    ("TICKET_STATUS", {"status": "SUBMISSION_UNKNOWN"}, True, "结果不明"), ("RECOVERY_SUBMISSION_UNKNOWN", {}, True, "结果不明"),
    ("TRIGGER_UNPROTECTED", {"action": "PAUSED"}, True, "没有在保护"), ("TICKET_STATUS", {"status": "TRIGGERED_NOTHING_SENT"}, True, "没有在保护"),
    ("OMS_SYNC_FAILED", {}, True, "阻断"), ("CLOSE_OF_DAY_FAILED", {}, True, "撤单作业出错"), ("CLOSE_OF_DAY_PENDING", {"unconfirmed": 2}, True, "2 张"),
    ("PROPOSAL_STATUS", {"status": "AWAITING_CONFIRMATION"}, True, "等你确认"), ("TRIGGER_FIRED", {}, True, "触发"),
    ("WATCH_STOPPED", {}, True, "盯盘已停止"), ("WATCH_STARTED", {}, False, "盯盘已启动"),
    ("TICKET_STATUS", {"status": "SENT"}, False, "已发出"), ("TICKET_STATUS", {"status": "NOT_SENT", "reason": "no fresh quote"}, False, "no fresh quote"),
    ("FILL_RECORDED", {"symbol": CALL, "side": "BUY", "quantity": 2, "price": "2.50", "instrument": "OPTION"}, False, f"买入 {CALL} 2 张（期权）"),
    ("FILL_RECORDED", {"symbol": "NVDA", "side": "SELL", "quantity": 3, "price": "101"}, False, "卖出 NVDA 3 股"),
    ("DAILY_RESULT_REPORT", {"date": "2024-03-11", "text": "当日成交 1 笔"}, False, "当日成交 1 笔"),
    ("DAILY_CANCEL_REPORT", {"final": True, "text": "收盘前没有需要撤掉的未成交订单。"}, False, "收盘前"),
    ("PAUSED_NO_CANCEL_NO_FLATTEN", {}, False, "已暂停")])
def test_each_event_worth_knowing_becomes_one_plain_sentence(kind, payload, urgent, words):
    rings, text = message_for(kind, payload)
    assert rings is urgent and words in text


@pytest.mark.parametrize("kind,payload", [("BROKER_STATE_DURABLE", {"account": "CLI_sim_trade:9990001"}), ("CAPTURE_COMMITTED", {}),
    ("INTENT_COMMITTED_BEFORE_RPC", {"intent_id": "T123"}), ("TICKET_STATUS", {"status": "AWAITING_CONFIRMATION"}), ("TICKET_RECORDED", {}),
    ("DAILY_CANCEL_REPORT", {"final": False, "text": "x"}), ("DESK_STEP_SKIPPED", {}), ("UNKNOWN_KIND", {}), ("DAILY_LOSS_STOP", "not a dict")])
def test_routine_bookkeeping_is_not_sent(kind, payload):
    assert message_for(kind, payload) is None


def test_a_message_never_carries_an_account_or_order_identifier_or_raw_control_characters():
    for kind, payload in (("TICKET_STATUS", {"status": "SENT", "ticket_id": "T" + "9" * 40, "account": "9990001", "order_id": "7001"}),
                          ("PROPOSAL_STATUS", {"status": "DISPATCHED", "proposal_id": "P" + "8" * 40}),
                          ("FILL_RECORDED", {"symbol": "NVDA", "side": "BUY", "quantity": 1, "price": "100", "order_id": "7001", "client_id": "Txyz"})):
        text = message_for(kind, payload)[1]
        assert "9990001" not in text and "7001" not in text and "9" * 40 not in text and "8" * 40 not in text and "Txyz" not in text
    text = message_for("TICKET_STATUS", {"status": "NOT_SENT", "reason": "bad\x00\x1b[31m" + "y" * 900})[1]
    assert "\x1b" not in text and "\x00" not in text and len(text) < 260


# ---- through the running system --------------------------------------------------------------------------------

def test_events_from_now_on_are_told_in_order_and_history_is_not_replayed(tmp_path, acceptance_folder):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        phone = Phone()
        own_contracts(runtime, adapter, broker, clock, 1)                             # happened before notices were set up
        assert runtime.notify_pending(post=phone) == {"status": "NOTIFY_NOT_CONFIGURED"}
        configure(acceptance_folder)
        assert runtime.notify_pending(post=phone)["status"] == "NOTIFY_STARTED" and phone.messages == []
        ticket_id = confirmed(runtime, {**BUY, "symbol": "SPY240405P480000"})
        tick(runtime, clock)
        broker.fill(adapter.intents[ticket_id]["order_id"], 1, "2.50")
        runtime.reconcile()
        assert runtime.notify_pending(post=phone)["sent"] == 2
        assert phone.texts() == ["📤 一张订单已发出。", "✅ 成交：买入 SPY240405P480000 1 张（期权），价格 2.50。"]
        assert all(message["disable_notification"] for message in phone.messages)
        assert runtime.notify_pending(post=phone)["sent"] == 0                         # nothing is told twice


def test_a_message_that_cannot_be_sent_waits_and_trading_is_not_touched(tmp_path, acceptance_folder):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        configure(acceptance_folder)
        phone = Phone()
        runtime.notify_pending(post=phone)
        phone.fail = "NOTIFY_UNREACHABLE"
        ticket_id = confirmed(runtime)
        assert tick(runtime, clock)["limit_orders_sent"] == 1                          # the order went out all the same
        assert runtime.notify_pending(post=phone) == {"status": "NOTIFY_NOT_SENT", "code": "NOTIFY_UNREACHABLE", "sent": 0}
        phone.fail = None
        assert runtime.notify_pending(post=phone)["sent"] == 1 and phone.texts() == ["📤 一张订单已发出。"]
        (acceptance_folder / notify.SETTINGS_FILE).write_text("{broken", encoding="utf-8")
        assert runtime.notify_pending(post=phone) == {"status": "NOTIFY_NOT_SENT", "code": "NOTIFY_SETTINGS_INVALID"}
        assert runtime._watch_step(runtime.notify_pending)["status"] == "NOTIFY_NOT_SENT"         # the watch loop survives it


def test_the_daily_loss_stop_rings_and_the_same_words_are_not_repeated_within_half_an_hour(tmp_path, acceptance_folder):
    with system(tmp_path, policy=limits(max_daily_loss="20")) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)
        configure(acceptance_folder)
        phone = Phone()
        runtime.notify_pending(post=phone)
        runtime.option_source.bid, runtime.option_source.ask = Decimal("2.20"), Decimal("2.30")
        clock.value += timedelta(seconds=61)
        runtime.risk_check()
        runtime.notify_pending(post=phone)
        assert len(phone.messages) == 1 and phone.messages[0]["disable_notification"] is False and "今日亏损达到上限" in phone.texts()[0]
        for _ in range(3):
            runtime.pause()
        runtime.notify_pending(post=phone)
        assert phone.texts().count("⏸ 系统已暂停：不再发新订单，止损也不会触发。没有撤单，也没有平仓。") == 1
        clock.value += timedelta(minutes=31)
        runtime.pause()
        runtime.notify_pending(post=phone)
        assert sum("已暂停" in text for text in phone.texts()) == 2


def test_many_events_are_sent_a_few_at_a_time_and_a_huge_backlog_is_summarised(tmp_path, acceptance_folder):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        configure(acceptance_folder)
        phone = Phone()
        runtime.notify_pending(post=phone)
        for number in range(20):
            runtime._audit("FILL_RECORDED", {"symbol": "NVDA", "side": "BUY", "quantity": number + 1, "price": "100"})
        assert runtime.notify_pending(post=phone)["sent"] == notify.MAX_PER_PASS
        assert runtime.notify_pending(post=phone)["sent"] == notify.MAX_PER_PASS and runtime.notify_pending(post=phone)["sent"] == 4
        assert [text.split(" ")[3] for text in phone.texts()] == [str(number + 1) for number in range(20)]         # in order, none lost
        for number in range(2100):
            runtime._audit("CAPTURE_COMMITTED", {})
        assert runtime.notify_pending(post=phone)["status"] == "NOTIFY_BACKLOG_SKIPPED"
        runtime.notify_pending(post=phone)
        assert "2100 条较早的事件" in phone.texts()[-1] and phone.messages[-1]["disable_notification"] is False


def test_starting_and_stopping_the_watch_loop_is_told(tmp_path, acceptance_folder):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        configure(acceptance_folder)
        sent = []
        from trading_system import notify as module

        def post(token, method, body):
            sent.append(body)
            return {"ok": True}
        original, module._post = module._post, post
        try:
            runtime.notify_pending()
            runtime.watch(max_cycles=1, sleeper=lambda seconds: None)
        finally:
            module._post = original
        texts = [body["text"] for body in sent]
        assert texts[0] == "🟢 盯盘已启动。" and "盯盘已停止" in texts[-1] and sent[-1]["disable_notification"] is False


def test_the_commands_say_where_the_settings_go_and_never_print_the_token(monkeypatch, capsys, acceptance_folder):
    assert cli.main(["notify-test"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["code"] == "NOTIFY_NOT_CONFIGURED" and out["settings_file"].endswith(notify.SETTINGS_FILE)
    configure(acceptance_folder)
    sent = []
    monkeypatch.setattr(notify, "_post", lambda token, method, body: sent.append((method, body)) or {"ok": True, "result": [
        {"message": {"text": "hi", "chat": {"id": 5550001, "type": "private", "first_name": "R"}}}]})
    assert cli.main(["notify-test"]) == 0
    printed = capsys.readouterr().out
    assert json.loads(printed)["status"] == "NOTIFY_TEST_SENT" and TOKEN not in printed and sent[0][0] == "sendMessage"
    assert cli.main(["notify-chats"]) == 0
    printed = capsys.readouterr().out
    assert json.loads(printed)["chats"] == [{"chat_id": "5550001", "kind": "private", "first_name": "R"}] and TOKEN not in printed


def test_the_panel_can_send_one_test_message_and_says_whether_notices_are_set_up(tmp_path, acceptance_folder, monkeypatch):
    from trading_system.ui import act, snapshot
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        assert snapshot(runtime)["notices_configured"] is False
        assert act(runtime, "notify-test", {}) == {"status": "REJECTED", "reason": "NOTIFY_NOT_CONFIGURED"}
        configure(acceptance_folder)
        sent = []
        monkeypatch.setattr(notify, "_post", lambda token, method, body, timeout=10: sent.append((method, body)) or {"ok": True})
        shown = snapshot(runtime)
        assert shown["notices_configured"] is True and TOKEN not in json.dumps(shown, default=str)
        assert act(runtime, "notify-test", {}) == {"status": "NOTIFY_TEST_SENT"}
        assert sent[0][0] == "sendMessage" and sent[0][1]["chat_id"] == CHAT and "测试消息" in sent[0][1]["text"]
        monkeypatch.setattr(notify, "_post", lambda *a, **k: (_ for _ in ()).throw(NotifyError("NOTIFY_UNREACHABLE")))
        assert act(runtime, "notify-test", {}) == {"status": "REJECTED", "reason": "NOTIFY_UNREACHABLE"}
        assert broker.writes() == []
