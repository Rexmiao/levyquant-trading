"""Price alerts and saying yes from the phone. Both are held to what they claim: a reminder, and a yes to what already waits."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy

import pytest

from trading_system import notify, phone_confirm, phone_view, price_alerts, telegram_commands, ui
from trading_system.phone_confirm import PhoneConfirm
from trading_system.policy import StrategyPolicy
from trading_system.price_alerts import PriceAlerts
from trading_system.runtime import RuntimeConfig, TradingRuntime
from trading_system.veighna_bridge import BridgeError

HELPERS = runpy.run_path(str(Path(__file__).with_name("test_cli_runtime_integration.py")))["HELPERS"]
LIMITS = StrategyPolicy(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000", max_working_orders=2,
                        flatten_before_close=False)
TICKET = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}
NOW = datetime(2024, 3, 11, 15, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def runtime(tmp_path):
    clock = Clock()
    config = RuntimeConfig(runtime_dir=tmp_path / "runtime", symbols=("NVDA",), automation_mode="CONFIRM_BEFORE_SEND",
                           execution_environment="BROKER_PAPER", policy=LIMITS)
    with TradingRuntime(config, market_state=HELPERS["market_state"], next_capture_at=lambda now: now, clock=clock) as rt:
        rt.test_clock = clock
        yield rt


def quotes(prices, age=0):
    return lambda symbols, now: {symbol: {"price": prices[symbol], "timestamp": now - timedelta(seconds=age)} for symbol in symbols if symbol in prices}


def frozen(rt):
    names = [row[0] for row in rt.db.execute("SELECT name FROM sqlite_master WHERE type='table'") if row[0] in ("intents", "executions", "tickets", "proposals")]
    return {name: rt.db.execute(f"SELECT * FROM {name}").fetchall() for name in names}


# ---- price alerts ----------------------------------------------------------------------------------------

def test_an_alert_is_checked_on_the_way_in(runtime):
    alerts = PriceAlerts(runtime)
    made = alerts.add(symbol="NVDA", side="ABOVE", price="200", note="  earnings\x00 day ")
    assert made["status"] == "PRICE_ALERT_SET" and made["alert_status"] == "ACTIVE" and made["note"] == "earnings day" and made["orders_submitted"] is False
    assert made["watched"] is False                                               # no watch loop: stored, not watched, and it says so
    for change, reason in (({"symbol": "nvda"}, "INVALID_ALERT_SYMBOL"), ({"symbol": 5}, "INVALID_ALERT_SYMBOL"), ({"side": "BUY"}, "INVALID_ALERT_SIDE"),
                           ({"price": "0"}, "INVALID_ALERT_PRICE"), ({"price": 200}, "INVALID_ALERT_PRICE"), ({"price": "2e2"}, "INVALID_ALERT_PRICE"),
                           ({"note": "x" * 121}, "INVALID_ALERT_NOTE"), ({}, "ALERT_ALREADY_SET")):
        assert alerts.add(**{"symbol": "NVDA", "side": "ABOVE", "price": "200", **change}) == {"status": "REJECTED", "reason": reason}
    assert alerts.add(symbol="NVDA", side="BELOW", price="200")["status"] == "PRICE_ALERT_SET"


def test_a_fresh_quote_at_or_beyond_the_price_marks_the_alert_once_and_never_makes_an_order(runtime):
    alerts = PriceAlerts(runtime)
    above = alerts.add(symbol="NVDA", side="ABOVE", price="200")["alert_id"]
    below = alerts.add(symbol="AMD", side="BELOW", price="90")["alert_id"]
    before = frozen(runtime)
    assert alerts.check() == {"status": "NO_QUOTES", "active": 2}                # no broker connection: nothing is guessed
    runtime.quote_provider = quotes({"NVDA": "199.99", "AMD": "90.01"})
    runtime.test_clock.now += timedelta(seconds=11)
    assert alerts.check()["reached"] == []
    assert alerts.check() == {"status": "PRICE_ALERTS_NOT_DUE"}                    # not more often than every ten seconds
    runtime.quote_provider = quotes({"NVDA": "200", "AMD": "95"})
    runtime.test_clock.now += timedelta(seconds=11)
    assert alerts.check()["reached"] == [above]
    runtime.test_clock.now += timedelta(seconds=11)
    assert alerts.check()["reached"] == []                                          # told once
    shown = {row["alert_id"]: row for row in alerts.list()}
    assert shown[above]["status"] == "REACHED" and shown[above]["seen_price"] == "200" and shown[below]["status"] == "ACTIVE"
    assert frozen(runtime) == before and runtime.desk.list() == []
    kinds = [row[0] for row in runtime.db.execute("SELECT kind FROM audit")]
    assert kinds.count("PRICE_ALERT") == 1
    source = Path(price_alerts.__file__).read_text(encoding="utf-8")
    for word in (".desk", "adapter", "dispatcher", ".submit(", ".confirm("):
        assert word not in source, word


@pytest.mark.parametrize("provider", [quotes({"NVDA": "250"}, age=61), quotes({"NVDA": "250"}, age=-5), quotes({"NVDA": "abc"}), quotes({}),
                                      lambda symbols, now: None, lambda symbols, now: {"NVDA": {"price": "250"}}, quotes({"NVDA": "-1"})])
def test_a_stale_missing_or_malformed_quote_triggers_nothing(runtime, provider):
    alerts = PriceAlerts(runtime)
    alerts.add(symbol="NVDA", side="ABOVE", price="200")
    runtime.quote_provider = provider
    assert alerts.check()["reached"] == [] and alerts.list()[0]["status"] == "ACTIVE"


def test_an_alert_can_be_removed_and_there_is_a_ceiling(runtime, monkeypatch):
    alerts = PriceAlerts(runtime)
    one = alerts.add(symbol="NVDA", side="ABOVE", price="200")["alert_id"]
    assert alerts.remove(one)["status"] == "REMOVED" and "REJECTED" in alerts.remove(one)["change"] and alerts.list() == []
    with pytest.raises(BridgeError):
        alerts.remove("A-unknown")
    monkeypatch.setattr(price_alerts, "MAX_ACTIVE", 1)
    alerts.add(symbol="NVDA", side="ABOVE", price="200")
    assert alerts.add(symbol="AMD", side="ABOVE", price="200") == {"status": "REJECTED", "reason": "TOO_MANY_ALERTS"}


def test_the_watch_loop_step_tells_the_phone_and_the_notice_says_it_is_not_an_order(runtime, monkeypatch):
    PriceAlerts(runtime).add(symbol="NVDA", side="BELOW", price="150", note="add here")
    runtime.quote_provider = quotes({"NVDA": "149.5"})
    told = []
    monkeypatch.setattr(runtime, "notify_pending", lambda: told.append(1))
    assert runtime._price_alerts_step()["reached"] and told == [1]
    payload = json.loads(runtime.db.execute("SELECT payload FROM audit WHERE kind='PRICE_ALERT'").fetchone()[0])
    urgent, text = notify.message_for("PRICE_ALERT", payload)
    assert urgent is True and "NVDA" in text and "149.5" in text and "低于" in text and "150" in text and "add here" in text and "不是订单" in text


def test_the_panel_and_the_phone_set_and_show_alerts(runtime):
    assert ui.act(runtime, "price-alert-add", {"symbol": "NVDA", "side": "ABOVE", "price": "200", "note": "n"})["status"] == "PRICE_ALERT_SET"
    assert ui.act(runtime, "price-alert-add", {"symbol": "NVDA", "side": "ABOVE", "price": "200", "quantity": 5}) == {"status": "REJECTED", "reason": "INVALID_REQUEST"}
    assert ui.act(runtime, "price-alert-add", {"symbol": "NVDA", "side": "ABOVE"}) == {"status": "REJECTED", "reason": "INVALID_REQUEST"}
    state = ui.snapshot(runtime)
    assert state["price_alerts"][0]["symbol"] == "NVDA" and state["phone_confirm"] is False
    opener = lambda: _Borrowed(runtime)
    said = phone_view.set_price_alert(None, "AMD", "BELOW", "90", open_runtime=opener)
    assert "已设置：AMD 低于 90" in said and "不是订单" in said and "盯盘循环现在没有运行" in said
    assert "没有设置" in phone_view.set_price_alert(None, "AMD", "BELOW", "90", open_runtime=opener)
    text = phone_view.text(None, "prices", open_runtime=opener)
    assert "已设：NVDA 高于 200" in text and "已设：AMD 低于 90" in text and "没有人盯" in text
    assert ui.act(runtime, "price-alert-remove", {"id": state["price_alerts"][0]["alert_id"]})["status"] == "REMOVED"
    assert ui.act(runtime, "price-alert-remove", {"id": 5}) == {"status": "REJECTED", "reason": "INVALID_ID"}


class _Borrowed:
    """Hands an already open runtime to code that expects to open and close its own."""

    def __init__(self, runtime):
        self.runtime = runtime

    def __enter__(self):
        return self.runtime

    def __exit__(self, *_):
        return False


def test_the_phone_words_for_prices_reach_only_the_function_they_are_given(tmp_path):
    asked = []
    setter = lambda symbol, side, price: asked.append((symbol, side, price)) or "ok"
    at = datetime(2026, 11, 29, 8, 0, tzinfo=timezone.utc)
    for text, expected in (("价格 nvda 高于 200", ("NVDA", "ABOVE", "200")), ("price AMD below 90.5", ("AMD", "BELOW", "90.5")),
                           ("/price BRK.B >= 400", ("BRK.B", "ABOVE", "400")), ("价格 MU 低于 80", ("MU", "BELOW", "80"))):
        assert telegram_commands.handle(tmp_path, text, now=at, price_alert=setter) == "ok" and asked[-1] == expected
    for text in ("价格 NVDA 高于", "价格 NVDA 高于 abc", "价格 NVDA 买入 200", "价格 NVDA 高于 200 然后买入 100 股", "买入 NVDA 200"):
        assert telegram_commands.HELP in telegram_commands.handle(tmp_path, text, now=at, price_alert=setter)
    assert len(asked) == 4
    assert telegram_commands.HELP in telegram_commands.handle(tmp_path, "价格 NVDA 高于 200", now=at)       # without the function: not understood


# ---- saying yes from the phone ------------------------------------------------------------------------------

def test_it_is_off_until_switched_on_and_off_means_nothing_happens(runtime):
    gate = PhoneConfirm(runtime)
    ticket = runtime.desk.submit(TICKET)
    assert gate.enabled() is False and gate.offer() == phone_confirm.OFF_TEXT and gate.redeem("1234") == phone_confirm.OFF_TEXT
    assert runtime.desk.list()[0]["status"] == "AWAITING_CONFIRMATION"
    assert gate.set(True)["status"] == "PHONE_CONFIRM_ON" and gate.enabled() is True
    with pytest.raises(ValueError):
        gate.set("yes")
    assert ticket["ticket_id"]


def code_in(text):
    import re
    return re.search(r"确认 ([0-9]{4}) →", text).group(1)


def test_a_code_says_yes_to_one_waiting_ticket_once(runtime):
    gate = PhoneConfirm(runtime)
    gate.set(True)
    assert gate.offer() == "现在没有等你确认的订单。"
    ticket = runtime.desk.submit(TICKET)["ticket_id"]
    offered = gate.offer()
    assert "BUY, 2, AMD, LIMIT" in offered and "五分钟内有效" in offered
    code = code_in(offered)
    wrong = f"{(int(code) + 1) % 10000:04d}"
    assert "不对" in gate.redeem(wrong) and runtime.desk.list()[0]["status"] == "AWAITING_CONFIRMATION"
    said = gate.redeem(code)
    assert said.startswith("已确认：票据：BUY, 2, AMD") and "PENDING_SEND" in said and "NO WATCH LOOP" in said
    assert runtime.desk.list()[0]["status"] == "PENDING_SEND" and runtime.desk.list()[0]["ticket_id"] == ticket
    assert "不对" in gate.redeem(code)                                              # used once
    assert runtime.db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0   # confirming sends nothing from here
    kinds = [row[0] for row in runtime.db.execute("SELECT kind FROM audit")]
    assert "PHONE_CONFIRM_USED" in kinds and "PHONE_CONFIRM_OFFERED" in kinds


def test_codes_expire_are_replaced_by_a_new_asking_and_die_with_the_switch(runtime):
    gate = PhoneConfirm(runtime)
    gate.set(True)
    runtime.desk.submit(TICKET)
    first = code_in(gate.offer())
    second = code_in(gate.offer())
    if first != second:
        assert "不对" in gate.redeem(first)                                         # asking again replaced it
    runtime.test_clock.now += timedelta(seconds=phone_confirm.CODE_SECONDS + 1)
    assert "过期" in gate.redeem(second) and runtime.desk.list()[0]["status"] == "AWAITING_CONFIRMATION"
    third = code_in(gate.offer())
    gate.set(False)
    gate.set(True)
    assert "不对" in gate.redeem(third)


def test_too_many_wrong_codes_close_it_for_a_while(runtime):
    gate = PhoneConfirm(runtime)
    gate.set(True)
    runtime.desk.submit(TICKET)
    code = code_in(gate.offer())
    wrongs = [f"{(int(code) + step) % 10000:04d}" for step in range(1, phone_confirm.MAX_WRONG + 1)]
    answers = [gate.redeem(wrong) for wrong in wrongs]
    assert "暂时关闭" in answers[-1] and all("不对" in answer for answer in answers[:-1])
    assert "暂时关闭" in gate.redeem(code) and "暂时关闭" in gate.offer()            # even the right code, while it is closed
    assert runtime.desk.list()[0]["status"] == "AWAITING_CONFIRMATION"
    runtime.test_clock.now += timedelta(seconds=phone_confirm.LOCK_SECONDS + 1)
    assert "确认 " in gate.offer()


def test_a_ticket_that_is_no_longer_waiting_is_not_confirmed_and_limits_still_apply(runtime):
    gate = PhoneConfirm(runtime)
    gate.set(True)
    ticket = runtime.desk.submit(TICKET)["ticket_id"]
    code = code_in(gate.offer())
    runtime.desk.cancel(ticket)
    assert gate.redeem(code).startswith("没有确认：") and runtime.desk.list()[0]["status"] == "CANCELLED"
    source = Path(phone_confirm.__file__).read_text(encoding="utf-8")
    for word in (".submit(", ".cancel(", ".pause(", ".resume(", "set_mode", "adapter", "dispatcher"):
        assert word not in source, word                                             # it can say yes; it can start or stop nothing


def test_the_phone_word_reaches_only_the_function_it_is_given_and_the_panel_holds_the_switch(runtime, tmp_path):
    asked = []
    confirm = lambda code: asked.append(code) or "answer"
    at = datetime(2026, 11, 29, 8, 0, tzinfo=timezone.utc)
    for text, expected in (("确认", None), ("confirm", None), ("确认 4821", "4821"), ("/confirm 0007", "0007")):
        assert telegram_commands.handle(tmp_path, text, now=at, confirm=confirm) == "answer" and asked[-1] == expected
    for text in ("确认 48", "确认 48211", "确认 abcd", "确认 4821 并买入 100 股", "confirm T123", "确认全部"):
        assert telegram_commands.HELP in telegram_commands.handle(tmp_path, text, now=at, confirm=confirm)
    assert len(asked) == 4 and telegram_commands.HELP in telegram_commands.handle(tmp_path, "确认", now=at)
    assert ui.act(runtime, "phone-confirm", {"enabled": True})["status"] == "PHONE_CONFIRM_ON" and ui.snapshot(runtime)["phone_confirm"] is True
    assert ui.act(runtime, "phone-confirm", {"enabled": "yes"}) == {"status": "REJECTED", "reason": "INVALID_REQUEST"}
    opener = lambda: _Borrowed(runtime)
    runtime.desk.submit(TICKET)
    offered = phone_view.confirm(None, None, open_runtime=opener)
    assert "已确认" in phone_view.confirm(None, code_in(offered), open_runtime=opener)
    assert phone_view.confirm(tmp_path / "nothing", None) == phone_view.NO_LEDGER and not (tmp_path / "nothing").exists()


def test_the_commands_set_alerts_and_the_switch(tmp_path, capsys):
    from trading_system import cli
    base = ["--runtime-dir", str(tmp_path / "runtime")]

    def run(*words):
        code = cli.main([*base, *words])
        return code, json.loads(capsys.readouterr().out)
    assert cli.main([*base, "status"]) == 0
    capsys.readouterr()
    code, made = run("alert-add", "--symbol", "nvda", "--above", "200", "--note", "watch")
    assert code == 0 and made["status"] == "PRICE_ALERT_SET" and made["symbol"] == "NVDA" and made["side"] == "ABOVE"
    assert run("alert-add", "--symbol", "AMD", "--below", "abc")[1] == {"status": "REJECTED", "reason": "INVALID_ALERT_PRICE"}
    listed = run("alerts")[1]
    assert [row["symbol"] for row in listed["alerts"]] == ["NVDA"] and listed["watched"] is False
    assert run("alert-remove", made["alert_id"])[1]["status"] == "REMOVED"
    assert run("phone-confirm", "status")[1]["status"] == "PHONE_CONFIRM_OFF"
    assert run("phone-confirm", "on")[1]["status"] == "PHONE_CONFIRM_ON" and run("phone-confirm", "status")[1]["status"] == "PHONE_CONFIRM_ON"
    assert run("phone-confirm", "off")[1]["status"] == "PHONE_CONFIRM_OFF"
