"""Offline-only: the few commands the owner may send from Telegram. Every exchange goes to a fake."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from trading_system import external_alerts, external_store, notify, telegram_commands
from trading_system.telegram_commands import HELP, handle, listen, poll
from tests.test_notify import CHAT, TOKEN, configure

NOW = datetime(2026, 11, 28, 23, 50, tzinfo=timezone.utc)


def message(update_id, text, *, chat=CHAT, sender=None, kind="private", age=5, bot=False):
    return {"update_id": update_id, "message": {"text": text, "date": int((NOW - timedelta(seconds=age)).timestamp()),
                                                "chat": {"id": int(chat), "type": kind}, "from": {"id": int(sender or chat), "is_bot": bot}}}


class Telegram:
    """Hands out the updates a test queued, and remembers what was sent back."""

    def __init__(self, *updates):
        self.updates, self.sent, self.requests = list(updates), [], []

    def __call__(self, token, method, body):
        assert token == TOKEN
        if method == "getUpdates":
            self.requests.append(dict(body))
            start = body.get("offset", 0)
            return {"ok": True, "result": [update for update in self.updates if update["update_id"] >= start]}
        self.sent.append(body)
        return {"ok": True}

    def replies(self):
        return [body["text"] for body in self.sent]


@pytest.fixture
def ready(acceptance_folder, tmp_path):
    configure(acceptance_folder)
    (acceptance_folder / "telegram-commands.json").write_text(json.dumps({"next_update": 1}), encoding="utf-8")       # the listener has run before
    return tmp_path, notify.load_settings()


def run(ready, *updates, **kwargs):
    folder, settings = ready
    telegram = Telegram(*updates)
    return poll(folder, settings=settings, post=telegram, clock=lambda: NOW, **kwargs), telegram, folder


# ---- what each sentence does -------------------------------------------------------------------------------------

def test_status_shows_the_settings_and_each_group(tmp_path):
    text = handle(tmp_path, "状态", now=NOW)
    assert "提醒：开，只在周末和假期" in text and "NVDA：还没有读数，阈值 2.3%" in text and "NASDAQ100" in text and "SP500" in text
    for same in ("status", "/status", "读数", " Status "):
        assert handle(tmp_path, same, now=NOW) == text
    folder = tmp_path / "external" / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "2026-11-28.jsonl").write_text(json.dumps({"source": "composite", "id": "NVDA", "observed_at": "2026-11-28T23:47:00Z",
        "move_percent": -1.84, "venues_used": ["a"], "venues_excluded": [], "spread_points": 0.1, "inconsistent": False, "alerts_apply_now": True}) + "\n",
        encoding="utf-8")
    assert "NVDA：-1.84%（3 分钟前），阈值 2.3%" in handle(tmp_path, "状态", now=NOW)
    assert "读数已过时" in handle(tmp_path, "状态", now=NOW + timedelta(hours=2))


@pytest.mark.parametrize("text,group,value", [("阈值 NVDA 1.5", "NVDA", 1.5), ("set nvda 1.5", "NVDA", 1.5), ("/set SP500 0.8", "SP500", 0.8),
                                              ("阈值 NASDAQ100=2", "NASDAQ100", 2.0), ("门槛 NVDA 3%", "NVDA", 3.0), ("SET NVDA  1.25", "NVDA", 1.25)])
def test_a_threshold_is_changed_by_one_short_sentence(tmp_path, text, group, value):
    answer = handle(tmp_path, text, now=NOW)
    assert f"已把 {group} 的提醒阈值改成 {value:g}%" in answer and f"{group}：" in answer
    assert external_alerts.load_rules(tmp_path)["groups"][group]["move_percent"] == value


def test_alerts_are_switched_and_their_hours_chosen(tmp_path):
    assert "提醒已关闭" in handle(tmp_path, "提醒 关", now=NOW) and external_alerts.load_rules(tmp_path)["enabled"] is False
    assert "提醒已开启" in handle(tmp_path, "alerts on", now=NOW) and external_alerts.load_rules(tmp_path)["enabled"] is True
    assert "美股休市时都提醒" in handle(tmp_path, "时段 休市", now=NOW) and external_alerts.load_rules(tmp_path)["when"] == "whenever_closed"
    assert "只在周末和假期" in handle(tmp_path, "when weekend", now=NOW) and external_alerts.load_rules(tmp_path)["when"] == "weekend_windows"


@pytest.mark.parametrize("text", ["阈值 TSLA 2", "阈值 NVDA 0", "阈值 NVDA 99"])
def test_a_change_that_cannot_be_made_says_so_and_changes_nothing(tmp_path, text):
    before = external_alerts.load_rules(tmp_path)
    assert handle(tmp_path, text, now=NOW).startswith("没有修改：") and external_alerts.load_rules(tmp_path) == before


@pytest.mark.parametrize("text", ["买入 NVDA 100 股", "buy 100 NVDA", "confirm", "确认", "pause", "暂停", "resume", "ticket", "mode AUTO_EXECUTE",
                                  "/positions", "阈值 NVDA", "阈值 NVDA abc", "set NVDA 1.5; rm -rf", "阈值 NVDA 1.5 SP500 2", "", "   ", "x" * 500, None, 7])
def test_nothing_about_orders_or_trading_can_be_said_and_anything_else_gets_the_list(tmp_path, text):
    before = external_alerts.load_rules(tmp_path)
    answer = handle(tmp_path, text, now=NOW)
    assert HELP in answer and external_alerts.load_rules(tmp_path) == before
    assert "不能下单" in HELP


def test_help_is_given_on_request(tmp_path):
    for text in ("帮助", "help", "/help", "/start", "?"):
        assert handle(tmp_path, text, now=NOW) == HELP


# ---- who is listened to ------------------------------------------------------------------------------------------

def test_the_owners_message_is_carried_out_and_answered_silently(ready):
    result, telegram, folder = run(ready, message(1, "阈值 NVDA 1.5"))
    assert result == {"status": "TELEGRAM_COMMANDS_POLLED", "handled": 1, "ignored": 0, "skipped": 0}
    assert external_alerts.load_rules(folder)["groups"]["NVDA"]["move_percent"] == 1.5
    assert len(telegram.sent) == 1 and telegram.sent[0]["chat_id"] == CHAT and telegram.sent[0]["disable_notification"] is True
    assert "已把 NVDA 的提醒阈值改成 1.5%" in telegram.replies()[0]
    again, telegram, folder = run(ready)                                              # the same message is never carried out twice
    assert again["handled"] == 0 and telegram.requests[0]["offset"] == 2


@pytest.mark.parametrize("update", [
    message(1, "阈值 NVDA 1.5", chat="777", sender="777"),                             # a stranger who found the bot
    message(1, "阈值 NVDA 1.5", chat=CHAT, sender="777"),                              # another person in the owner's chat id
    message(1, "阈值 NVDA 1.5", chat="-100123", sender=CHAT, kind="group"),            # the owner, but in a group
    message(1, "阈值 NVDA 1.5", kind="group"), message(1, "阈值 NVDA 1.5", bot=True),
    {"update_id": 1, "message": {"photo": [], "date": int(NOW.timestamp()), "chat": {"id": int(CHAT), "type": "private"}, "from": {"id": int(CHAT)}}},
    {"update_id": 1, "edited_message": {"text": "阈值 NVDA 1.5"}}, {"update_id": 1}])
def test_anybody_else_and_anything_that_is_not_the_owners_text_is_dropped_without_an_answer(ready, update):
    result, telegram, folder = run(ready, update)
    assert result["handled"] == 0 and result["ignored"] == 1 and telegram.sent == []
    assert external_alerts.load_rules(folder)["groups"]["NVDA"]["move_percent"] == 2.3
    assert run(ready)[1].requests[0]["offset"] == 2                                   # and it is not looked at again


def test_an_old_message_is_not_carried_out(ready):
    result, telegram, folder = run(ready, message(1, "提醒 关", age=121), message(2, "状态", age=119))
    assert result["handled"] == 1 and result["skipped"] == 1 and len(telegram.sent) == 1
    assert external_alerts.load_rules(folder)["enabled"] is True                      # yesterday's "off" did not act today


def test_the_first_run_skips_everything_already_waiting(acceptance_folder, tmp_path):
    configure(acceptance_folder)
    telegram = Telegram(message(40, "/start"), message(41, "提醒 关"), message(42, "阈值 NVDA 0.5"))
    result = poll(tmp_path, settings=notify.load_settings(), post=telegram, clock=lambda: NOW, wait_seconds=20)
    assert result == {"status": "TELEGRAM_COMMANDS_POLLED", "handled": 0, "ignored": 0, "skipped": 3} and telegram.sent == []
    assert telegram.requests[0]["timeout"] == 0 and "offset" not in telegram.requests[0]         # the first look does not wait
    assert json.loads((acceptance_folder / "telegram-commands.json").read_text(encoding="utf-8")) == {"next_update": 43}
    telegram.updates.append(message(43, "状态"))
    assert poll(tmp_path, settings=notify.load_settings(), post=telegram, clock=lambda: NOW, wait_seconds=20)["handled"] == 1
    assert telegram.requests[1]["timeout"] == 20 and telegram.requests[1]["offset"] == 43
    empty = Telegram()
    (acceptance_folder / "telegram-commands.json").unlink()
    poll(tmp_path, settings=notify.load_settings(), post=empty, clock=lambda: NOW)
    assert json.loads((acceptance_folder / "telegram-commands.json").read_text(encoding="utf-8")) == {"next_update": 0}


def test_at_most_a_few_commands_are_carried_out_at_once(ready):
    result, telegram, folder = run(ready, *[message(number, "状态") for number in range(1, 9)])
    assert result["handled"] == 5 and result["skipped"] == 3 and len(telegram.sent) == 5


def test_a_change_stands_even_when_the_answer_cannot_be_delivered(ready):
    folder, settings = ready

    class Deaf(Telegram):
        def __call__(self, token, method, body):
            if method == "sendMessage":
                raise notify.NotifyError("NOTIFY_UNREACHABLE")
            return super().__call__(token, method, body)
    result = poll(folder, settings=settings, post=Deaf(message(1, "阈值 NVDA 1.5")), clock=lambda: NOW)
    assert result["handled"] == 1 and external_alerts.load_rules(folder)["groups"]["NVDA"]["move_percent"] == 1.5


def test_listening_fills_the_time_between_two_snapshots_and_survives_telegram_being_away(ready, monkeypatch):
    folder, settings = ready
    ticks = iter([0, 0, 20, 40, 60, 80])
    telegram = Telegram(message(1, "状态"))
    assert listen(folder, 60, settings=settings, post=telegram, clock=lambda: NOW, monotonic=lambda: next(ticks)) == 1
    assert [request["timeout"] for request in telegram.requests] == [20, 20, 20]       # long polls, never longer than what is left

    def away(token, method, body):
        raise notify.NotifyError("NOTIFY_UNREACHABLE")
    naps = []
    monkeypatch.setattr("time.sleep", naps.append)
    ticks = iter([0, 0, 30, 61])
    assert listen(folder, 60, settings=settings, post=away, clock=lambda: NOW, monotonic=lambda: next(ticks)) == 0 and naps == [5, 5]


def test_the_collector_listens_between_snapshots_when_notices_are_set_up(tmp_path):
    from tests.test_external_markets import reader
    markets, service = reader()
    heard = []
    result = external_store.collect(tmp_path, every=300, rounds=2, markets=markets, listen=heard.append)
    assert result["rounds"] == 2 and heard == [300]


def test_the_module_can_reach_nothing_but_reminder_settings():
    import types
    reachable = {value.__name__ for value in vars(telegram_commands).values() if isinstance(value, types.ModuleType)
                 and value.__name__.startswith("trading_system")}
    assert reachable == {"trading_system.external_alerts", "trading_system.notify"}        # no order desk, no runtime, no adapter
    import ast, inspect
    tree = ast.parse(inspect.getsource(telegram_commands))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.level == 1}
    assert imported <= {None, "external_markets"}                                          # from . import ..., and one error type


# ---- reading the system's own book from the phone ------------------------------------------------------

def test_reading_words_are_answered_by_the_view_and_change_nothing(tmp_path):
    asked = []
    view = lambda what: asked.append(what) or f"<{what}>"
    before = external_alerts.load_rules(tmp_path)
    for text, kind in (("持仓", "positions"), ("/positions", "positions"), ("盈亏", "positions"), ("票据", "tickets"), ("Tickets", "tickets"),
                       ("想法", "ideas"), ("ideas", "ideas"), ("系统", "system"), ("system", "system")):
        assert handle(tmp_path, text, now=NOW, view=view) == f"<{kind}>"
    assert asked == ["positions", "positions", "positions", "tickets", "tickets", "ideas", "ideas", "system", "system"]
    assert external_alerts.load_rules(tmp_path) == before
    guide = handle(tmp_path, "帮助", now=NOW, view=view)
    assert guide == telegram_commands.GUIDE == handle(tmp_path, "/help", now=NOW, view=view) and len(guide) < 3500
    for word in ("系统", "持仓", "票据", "想法", "状态", "阈值 NVDA 1.5", "提醒 开", "时段 周末", "手机上不能做的", "改每单股数和金额", "亏损上限 15000", "跳空 5"):
        assert word in guide, word
    assert handle(tmp_path, "帮助", now=NOW) == HELP                             # without the reader, the short list as before
    # Still nothing about orders, with or without the view.
    for text in ("买入 NVDA 100 股", "确认", "confirm T123", "暂停", "ticket-confirm T1", "持仓 清空", "卖出全部持仓"):
        assert HELP in handle(tmp_path, text, now=NOW, view=view)
    assert len(asked) == 9


def test_a_view_that_fails_gives_a_plain_answer_and_without_a_view_the_words_are_not_understood(tmp_path):
    def broken(what):
        raise RuntimeError("database is locked")
    assert handle(tmp_path, "持仓", now=NOW, view=broken) == "现在读不到账本，稍后再试。"
    assert HELP in handle(tmp_path, "持仓", now=NOW)


def test_the_phone_views_read_the_journal_and_never_create_one(tmp_path):
    import runpy
    from pathlib import Path
    from trading_system import phone_view, ui
    from trading_system.ideas import IdeaBook
    from trading_system.policy import StrategyPolicy
    from trading_system.runtime import RuntimeConfig, TradingRuntime
    assert "还没有交易账本" in phone_view.text(tmp_path / "empty", "positions") and not (tmp_path / "empty" / "journal.sqlite3").exists()
    helpers = runpy.run_path(str(Path(__file__).with_name("test_cli_runtime_integration.py")))["HELPERS"]
    limits = StrategyPolicy(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000", max_working_orders=2,
                            flatten_before_close=False)
    first = RuntimeConfig(runtime_dir=tmp_path / "runtime", symbols=("NVDA",), automation_mode="CONFIRM_BEFORE_SEND",
                          execution_environment="BROKER_PAPER", policy=limits)
    opener = lambda: TradingRuntime(ui.panel_config(first), market_state=helpers["market_state"], next_capture_at=lambda now: now)
    with TradingRuntime(first, market_state=helpers["market_state"], next_capture_at=lambda now: now) as runtime:
        runtime.desk.submit({"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"})
        day = runtime.clock().date().isoformat() if hasattr(runtime.clock(), "date") else "2024-03-11"
        IdeaBook(runtime).add({"symbol": "MU", "direction": "LONG", "thesis": "Memory prices.", "source": "manual", "valid_until": day,
                               "entry": "100", "stop": "95"})
        runtime.db.execute("INSERT INTO executions(id,account,payload,recorded_at) VALUES(?,?,?,?)",
                           ("e1", "a", json.dumps({"symbol": "AMD", "side": "BUY", "quantity": 2, "price": "99.40"}), "2024-03-11T15:01:00Z"))
        mode_before = runtime.policy()
    texts = {kind: phone_view.text(None, kind, open_runtime=opener) for kind in phone_view.KINDS}
    assert "AMD 2 股" in texts["positions"] and "不含实时报价" in texts["positions"]
    # With a quote for the stock the view says the price, the result and how old the quote is; without a usable one it stays as it was.
    from datetime import datetime, timezone
    asked = []
    quote = lambda names: asked.append(list(names)) or {"AMD": {"price": "101.40", "at": datetime(2024, 3, 11, 15, 30, tzinfo=timezone.utc)},
                                                        "TSLA": {"price": "1", "at": None}}
    priced = phone_view.text(None, "positions", open_runtime=opener, quotes=quote)
    assert asked == [["AMD"]] and "现价 101.40，浮动盈亏 4.00 美元" in priced and "纽约 03-11 11:30" in priced and "不是盘前、盘后或夜盘" in priced
    assert "不含实时报价" not in priced and "没有可用报价" not in priced

    def failing(names):
        raise OSError("no quote")
    for unusable in (failing, lambda names: {}, lambda names: {"AMD": {"price": "101.40", "at": None}}, lambda names: {"AMD": {"price": "x", "at": NOW}}):
        assert "不含实时报价" in phone_view.text(None, "positions", open_runtime=opener, quotes=unusable)
    assert "AWAITING_CONFIRMATION" in texts["tickets"] and "BUY, 2, AMD, LIMIT" in texts["tickets"] and "要在电脑上做" in texts["tickets"]
    assert "MU 看多" in texts["ideas"] and "入场 100，止损 95" in texts["ideas"] and "不是订单" in texts["ideas"]
    assert "CONFIRM_BEFORE_SEND" in texts["system"] and "没有运行" in texts["system"]
    assert "AMD 持有 2 股：今天没有止损在盯" in texts["stops"] and "隔夜的持仓要重新记一张" in texts["stops"]
    assert all(len(value) < 3500 and "account" not in value for value in texts.values())
    with opener() as runtime:
        assert runtime.policy() == mode_before and [row["status"] for row in runtime.desk.list()] == ["AWAITING_CONFIRMATION"]
    with pytest.raises(ValueError):
        phone_view.text(None, "orders", open_runtime=opener)
    stop = {"symbol": "AMD", "side": "SELL", "order_type": "STOP", "stop_price": "95", "max_notional": "500"}
    with TradingRuntime(first, market_state=helpers["market_state"], next_capture_at=lambda now: now) as runtime:
        one = runtime.desk.submit({**stop, "quantity": 1})
        assert "有一张止损票据还没确认" in phone_view._stops(runtime)
        assert runtime.desk.confirm(one["ticket_id"])["status"] == "ARMED"
        assert "AMD 持有 2 股：只有 1 股有止损在盯" in phone_view._stops(runtime)
        other = runtime.desk.submit({**stop, "quantity": 1, "stop_price": "94"})
        runtime.desk.confirm(other["ticket_id"])
        assert phone_view._stops(runtime) == ""                                    # every share is watched: nothing to say
        runtime.db.execute("UPDATE tickets SET created_at='2020-01-02T15:00:00Z'")   # stops of an earlier day do not count
        assert "今天没有止损在盯" in phone_view._stops(runtime)
    answer = handle(tmp_path, "止损", now=datetime.now(timezone.utc), view=lambda kind: "")
    assert "都有止损在盯" in answer and "止损 / stops" in telegram_commands.GUIDE
    source = Path(phone_view.__file__).read_text(encoding="utf-8")
    for word in (".submit(", ".confirm(", ".cancel(", ".pause(", ".resume(", "request_confirmation"):
        assert word not in source, word


# ---- the button under the answer to a stop request ----------------------------------------------------------------

def pressed(update_id, data, *, chat=CHAT, sender=None, kind="private", bot=False):
    return {"update_id": update_id, "callback_query": {"id": "q" + str(update_id), "data": data, "from": {"id": int(sender or chat), "is_bot": bot},
                                                       "message": {"chat": {"id": int(chat), "type": kind}}}}


def test_the_answer_to_a_stop_request_carries_one_button_and_tapping_it_is_the_confirmation(ready):
    codes = []
    stop = lambda symbol, basis, value: "已记下，还没有生效：卖出止损 MU 900 股。点下面的按钮确认，或者只回这四位确认码 4821，它才开始盯盘。"
    sure = lambda code: codes.append(code) or "🛡 已确认：卖出止损 MU 900 股\n已开始盯盘。"
    result, telegram, _ = run(ready, message(1, "止损 MU 673"), message(2, "持仓"), stop=stop, stop_confirm=sure, view=lambda what: "view")
    assert result["handled"] == 2 and telegram.requests[0]["allowed_updates"] == ["message", "callback_query"]
    offered, plain = telegram.sent
    assert offered["reply_markup"] == {"inline_keyboard": [[{"text": "✅ 确认这张止损", "callback_data": "stop:4821"}]]}
    assert "reply_markup" not in plain                                      # only the answer to a stop request gets a button
    result, telegram, _ = run(ready, pressed(3, "stop:4821"), stop=stop, stop_confirm=sure)
    assert result["handled"] == 1 and codes == ["4821"]
    assert telegram.sent[0] == {"callback_query_id": "q3"} and "已开始盯盘" in telegram.sent[1]["text"]


def test_a_button_tapped_by_anyone_else_or_carrying_anything_else_does_nothing(ready):
    codes = []
    sure = lambda code: codes.append(code) or "ok"
    strangers = [pressed(1, "stop:4821", sender="999"), pressed(2, "stop:4821", chat="-100200", kind="group"), pressed(3, "stop:4821", bot=True),
                 pressed(4, "confirm:4821"), pressed(5, "stop:48211"), pressed(6, "stop:4821; pause"), {"update_id": 7, "callback_query": {"id": "q7"}}]
    result, telegram, _ = run(ready, *strangers, stop_confirm=sure)
    assert result == {"status": "TELEGRAM_COMMANDS_POLLED", "handled": 0, "ignored": 7, "skipped": 0} and codes == [] and telegram.sent == []
    result, telegram, _ = run(ready, pressed(8, "stop:4821"))               # no stop function given: the button means nothing
    assert result["handled"] == 0 and telegram.sent == []


def test_a_text_that_only_looks_like_a_code_offer_gets_no_button(ready):
    view = lambda what: "确认码 4821"                                        # the same words in an answer to something else
    result, telegram, _ = run(ready, message(1, "持仓"), view=view, stop=lambda *a: "x", stop_confirm=lambda code: "y")
    assert result["handled"] == 1 and "reply_markup" not in telegram.sent[0]


def test_a_change_of_a_soft_limit_gets_its_own_button_and_the_tap_confirms_it(ready):
    codes = []
    limit = lambda name, value: "要修改：当日亏损上限 50 美元 → 15000 美元。点下面的按钮确认，或者只回这四位确认码 4821。"
    sure = lambda code: codes.append(code) or "已修改：当日亏损上限 50 美元 → 15000 美元"
    result, telegram, _ = run(ready, message(1, "亏损上限 15000"), limit=limit, stop_confirm=sure)
    assert result["handled"] == 1
    assert telegram.sent[0]["reply_markup"] == {"inline_keyboard": [[{"text": "✅ 确认修改", "callback_data": "limit:4821"}]]}
    result, telegram, _ = run(ready, pressed(2, "limit:4821"), limit=limit, stop_confirm=sure)
    assert result["handled"] == 1 and codes == ["4821"] and "已修改" in telegram.sent[1]["text"]