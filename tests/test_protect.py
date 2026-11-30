"""Offline-only: a stop for shares already held, set by a stop price or by the most they may lose, also from the phone."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import runpy

from trading_system import phone_view, telegram_commands, ui
from trading_system.phone_confirm import PhoneConfirm

DESK = runpy.run_path(str(Path(__file__).with_name("test_desk.py")))
system, limits, Quotes, tick, own_shares = DESK["system"], DESK["limits"], DESK["Quotes"], DESK["tick"], DESK["own_shares"]
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)


def held(tmp_path):
    """A system that bought and holds 3 NVDA, with a quote source the test can move."""
    context = system(tmp_path, policy=limits())
    runtime, adapter, broker, session, clock = context.__enter__()
    own_shares(runtime, adapter, broker, clock)
    runtime.quote_provider = Quotes(clock)
    return context, runtime, broker, clock


def test_a_stop_by_price_or_by_the_largest_loss_becomes_one_ordinary_ticket_for_every_share_held(tmp_path):
    context, runtime, broker, clock = held(tmp_path)
    try:
        average = runtime.position_book()["positions"][0]["average_cost"]
        by_loss = runtime.desk.protect("nvda", max_loss="10")
        shown = by_loss["protects"]
        assert by_loss["status"] == "AWAITING_CONFIRMATION" and shown["basis"] == "LARGEST_LOSS" and shown["shares"] == 3 == shown["shares_held"]
        # 10 USD over 3 shares is 3.333 a share: the stop is rounded up to a cent, so the loss at the stop is not more than was asked.
        from decimal import Decimal
        assert Decimal(shown["stop_price"]) == (Decimal(average) - Decimal(10) / 3).quantize(Decimal("0.01"), rounding="ROUND_CEILING")
        assert Decimal("9.97") <= Decimal(shown["loss_at_stop_usd"]) <= Decimal("10") and "SELL, 3, NVDA, STOP" in by_loss["order"]
        assert runtime.desk.protect("NVDA", stop_price="95") == {"status": "REJECTED", "reason": "EVERY_SHARE_ALREADY_HAS_A_STOP_TICKET"}
        runtime.desk.cancel(by_loss["ticket_id"])
        clock.value += timedelta(seconds=1)
        by_price = runtime.desk.protect("NVDA", stop_price="95", last_price="100")
        assert by_price["protects"]["basis"] == "STOP_PRICE" and by_price["protects"]["stop_price"] == "95"
        assert runtime.desk.confirm(by_price["ticket_id"])["status"] == "ARMED"
        runtime.quote_provider.price = 94.0
        assert tick(runtime, clock)["triggers_fired"] == 1
        sold = [write for write in broker.writes() if write[2] == "sell"]
        assert len(sold) == 1 and sold[0][3:5] == ("US.NVDA", "3")
    finally:
        context.__exit__(None, None, None)


def test_what_makes_no_sense_is_refused_and_nothing_is_recorded(tmp_path):
    context, runtime, broker, clock = held(tmp_path)
    try:
        count = lambda: runtime.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
        before = count()
        for arguments, reason in ((dict(), "GIVE_A_STOP_PRICE_OR_A_LARGEST_LOSS"), (dict(stop_price="95", max_loss="10"), "GIVE_A_STOP_PRICE_OR_A_LARGEST_LOSS"),
                                  (dict(max_loss="-5"), "INVALID_LARGEST_LOSS"), (dict(max_loss=10), "INVALID_LARGEST_LOSS"), (dict(max_loss="0"), "INVALID_LARGEST_LOSS"),
                                  (dict(max_loss="99999"), "LARGEST_LOSS_EXCEEDS_THE_COST"), (dict(stop_price="abc"), "INVALID_STOP_PRICE"),
                                  (dict(stop_price="100", last_price="100"), "STOP_NOT_UNDER_THE_LAST_PRICE"),
                                  (dict(stop_price="101", last_price="100"), "STOP_NOT_UNDER_THE_LAST_PRICE")):
            assert runtime.desk.protect("NVDA", **arguments) == {"status": "REJECTED", "reason": reason}, arguments
        assert runtime.desk.protect("AMD", stop_price="95") == {"status": "REJECTED", "reason": "NOTHING_HELD_OF_THIS_SYMBOL"}
        assert runtime.desk.protect(None, stop_price="95")["reason"] == "INVALID_SYMBOL"
        clock.value = clock.value.replace(hour=21, minute=0)                           # 16:00 New York or later: today's stops are over
        assert runtime.desk.protect("NVDA", stop_price="95", today_only=True) == {"status": "REJECTED", "reason": "TODAYS_SESSION_IS_OVER"}
        assert runtime.desk.protect("NVDA", stop_price="95", today_only="yes")["reason"] == "INVALID_KEEP"
        assert count() == before
    finally:
        context.__exit__(None, None, None)


def test_the_panel_records_the_same_stop_and_it_still_waits_for_confirmation(tmp_path):
    context, runtime, broker, clock = held(tmp_path)
    try:
        answer = ui.act(runtime, "protect", {"symbol": "NVDA", "max_loss": "6"})
        assert answer["status"] == "AWAITING_CONFIRMATION" and answer["protects"]["shares"] == 3
        assert tick(runtime, clock)["triggers_fired"] == 0 and runtime.desk._row(answer["ticket_id"])["status"] == "AWAITING_CONFIRMATION"
        for body in ({"symbol": "NVDA"}, {"symbol": "NVDA", "stop_price": "95", "quantity": 1}, {"stop_price": "95"}, "x"):
            assert ui.act(runtime, "protect", body)["status"] == "REJECTED"
        static = Path(ui.__file__).with_name("ui_static")
        page, script = (static / "index.html").read_text(encoding="utf-8"), (static / "app.js").read_text(encoding="utf-8")
        assert 'id="protect-form"' in page and '<option value="max_loss"' in page and '"/api/act/protect"' in script
        assert '"protect.title": "给持仓设止损"' in script
    finally:
        context.__exit__(None, None, None)


def test_from_the_phone_a_stop_is_recorded_first_and_starts_only_with_its_code(tmp_path):
    context, runtime, broker, clock = held(tmp_path)
    try:
        class Same:                                            # the phone functions open and close the ledger: here it stays this one
            def __enter__(self):
                return runtime

            def __exit__(self, *_):
                return False
        opener = lambda: Same()
        quote = lambda names: {name: {"price": "100", "at": NOW} for name in names}
        said = phone_view.set_stop(None, "nvda", "LOSS", "6", quotes=quote, open_runtime=opener)
        code = re.search(r"确认码 (\d{4})", said).group(1)
        assert "还没有生效" in said and "卖出止损 NVDA 3 股" in said and "最新价 100" in said and "触发时大约亏" in said and "一直有效，直到触发或你在电脑上撤回" in said
        ticket = runtime.desk.list()[0]
        assert ticket["status"] == "AWAITING_CONFIRMATION" and not PhoneConfirm(runtime).enabled()      # the confirm switch stays off
        assert "不对" in phone_view.confirm_stop(None, "0000" if code != "0000" else "1111", open_runtime=opener)
        assert runtime.desk.list()[0]["status"] == "AWAITING_CONFIRMATION"
        # Asking again replaces the earlier try: its ticket is withdrawn and its code is dead.
        clock.value += timedelta(seconds=1)
        again = phone_view.set_stop(None, "NVDA", "PRICE", "95", quotes=quote, open_runtime=opener)
        new_code = re.search(r"确认码 (\d{4})", again).group(1)
        assert runtime.desk._row(ticket["ticket_id"])["status"] == "CANCELLED" and "止损价 95" in again
        if new_code != code:
            assert "不对" in phone_view.confirm_stop(None, code, open_runtime=opener)
        done = phone_view.confirm_stop(None, new_code, open_runtime=opener)
        assert done.startswith("🛡 已确认") and "已开始盯盘" in done and "ARMED" not in done
        assert sorted(row["status"] for row in runtime.desk.list()) == ["ARMED", "CANCELLED"]
        assert "不对" in phone_view.confirm_stop(None, new_code, open_runtime=opener)               # a code works once
        assert "已经有止损票据" in phone_view.set_stop(None, "NVDA", "PRICE", "94", quotes=quote, open_runtime=opener)
        # The ordinary "confirm" word still needs its own switch, and a stop code is not taken for another order.
        assert "没有打开" in phone_view.confirm(None, new_code, open_runtime=opener)
    finally:
        context.__exit__(None, None, None)


def test_the_phone_refuses_a_stop_it_cannot_check_against_a_price_and_one_that_would_sell_at_once(tmp_path):
    context, runtime, broker, clock = held(tmp_path)
    try:
        class Same:
            def __enter__(self):
                return runtime

            def __exit__(self, *_):
                return False
        opener = lambda: Same()
        count = lambda: runtime.db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
        before = count()

        def broken(names):
            raise OSError("no quote")
        for quotes in (broken, lambda names: {}, lambda names: {"NVDA": {"price": None, "at": NOW}}):
            assert "读不到这只股票的价格" in phone_view.set_stop(None, "NVDA", "PRICE", "95", quotes=quotes, open_runtime=opener)
        low = lambda names: {"NVDA": {"price": "94", "at": NOW}}
        assert "一生效就会立刻卖出" in phone_view.set_stop(None, "NVDA", "PRICE", "95", quotes=low, open_runtime=opener)
        assert "没有持有" in phone_view.set_stop(None, "AMD", "PRICE", "95", quotes=lambda names: {"AMD": {"price": "100", "at": NOW}}, open_runtime=opener)
        assert count() == before
    finally:
        context.__exit__(None, None, None)


def test_the_words_the_bot_understands_for_a_stop():
    asked = []
    stop = lambda symbol, basis, value: asked.append((symbol, basis, value)) or "ok"
    sure = lambda code: "sure " + code
    say = lambda text: telegram_commands.handle(None, text, now=NOW, view=lambda what: "view " + what, stop=stop, stop_confirm=sure)
    for text, wanted in (("止损 MU 673", ("MU", "PRICE", "673")), ("stop mu 673.14", ("MU", "PRICE", "673.14")), ("止损 MU 亏 10000", ("MU", "LOSS", "10000")),
                         ("stop MU loss 10000", ("MU", "LOSS", "10000")), ("止损 MU 最多亏 $2500 美元", ("MU", "LOSS", "2500")), ("/stop MU 600", ("MU", "PRICE", "600")),
                         ("止损MU亏10000", ("MU", "LOSS", "10000")), ("止损 mu 亏损 10,000 美元。", ("MU", "LOSS", "10000")), ("止损MU673", ("MU", "PRICE", "673")),
                         ("Stop MU loss $10,000", ("MU", "LOSS", "10000")), ("止损 BRK.B 最多亏损 500块", ("BRK.B", "LOSS", "500"))):
        asked.clear()
        assert say(text) == "ok" and asked == [wanted], text
    assert say("确认止损 4821") == "sure 4821" and say("confirm stop 0042") == "sure 0042" and say("确认止损4821。") == "sure 4821"
    assert "没有听懂这句止损" in say("止损 MU") and "止损 MU 亏 10000" in say("止损 一万") and "没有听懂这句止损" in say("确认止损 12")
    assert say("4821") == "sure 4821"                                               # the four digits alone are enough
    assert say("止损") == "view stops"                                              # the word alone still only reads
    for text in ("止损 MU", "止损 MU 买 100", "止损 MU -5", "确认止损 12"):
        asked.clear()
        assert asked == [] and "sure" not in say(text)
    assert telegram_commands.handle(None, "止损 MU 673", now=NOW, view=lambda what: what).startswith("没有听懂")      # without the function: not understood
    assert "止损 MU 亏 10000" in telegram_commands.GUIDE and "确认这张止损" in telegram_commands.GUIDE and "只回四位确认码" in telegram_commands.GUIDE
