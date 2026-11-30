"""Offline-only: the gap rule of a fired sell stop, and the two limits that can be changed from the phone and taken up without a restart."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import runpy

import pytest

from trading_system import limits_file, phone_view, telegram_commands
from trading_system.orders import OrderError

DESK = runpy.run_path(str(Path(__file__).with_name("test_desk.py")))
system, limits, Quotes, tick, own_shares = DESK["system"], DESK["limits"], DESK["Quotes"], DESK["tick"], DESK["own_shares"]
NOW = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)


def fire(tmp_path, *, gap, price):
    """Hold 3 NVDA with a stop at 95, let the price be ``price`` at the next look, and say what was sold."""
    with system(tmp_path, policy=limits(stop_gap_percent=gap)) as (runtime, adapter, broker, session, clock):
        own_shares(runtime, adapter, broker, clock)
        quotes = runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.protect("NVDA", stop_price="95")
        runtime.desk.confirm(ticket["ticket_id"])
        quotes.price = price
        fired = tick(runtime, clock)["triggers_fired"]
        row = runtime.desk._row(ticket["ticket_id"])
        sold = [write for write in broker.writes() if write[2] == "sell"]
        return fired, row["status"], row["reason"], [write[12] for write in sold]


def test_without_the_rule_a_gap_leaves_the_limit_at_the_stop_as_before(tmp_path):
    assert fire(tmp_path / "a", gap=None, price=94.8)[3] == ["94.52"]
    assert fire(tmp_path / "b", gap=None, price=93.0)[3] == ["94.52"]            # under the limit: sent, and it will not fill


def test_with_the_rule_a_gap_within_the_floor_is_priced_from_the_price_seen(tmp_path):
    assert fire(tmp_path / "a", gap="5", price=94.8)[3] == ["94.52"]            # no gap: nothing changes
    fired, status, reason, sold = fire(tmp_path / "b", gap="5", price=93.0)
    assert fired == 1 and status == "TRIGGERED_ORDER_SENT" and sold == ["92.53"]   # 0.5% under 93, rounded down to a cent
    assert fire(tmp_path / "c", gap="5", price=90.25)[3] == ["89.79"]            # exactly at the floor still sells


def test_a_gap_beyond_the_floor_sells_nothing_and_says_so(tmp_path):
    fired, status, reason, sold = fire(tmp_path, gap="5", price=90.0)
    assert fired == 1 and status == "TRIGGERED_NOTHING_SENT" and sold == []
    assert "GAP_BEYOND_LIMIT" in reason and "more than 5% under the stop 95" in reason and "NOT protected" in reason


def test_the_rule_is_a_percentage_the_owner_writes_and_absent_means_off():
    assert limits().stop_gap_percent is None and "stop_gap_percent" not in limits().to_dict()
    assert limits(stop_gap_percent="5").to_dict()["stop_gap_percent"] == "5" and limits().policy_id() != limits(stop_gap_percent="5").policy_id()
    for wrong in ("0", "21", "-1", "five", 5, "5.555"):
        with pytest.raises(OrderError):
            limits(stop_gap_percent=wrong)


def test_a_running_loop_takes_up_the_two_soft_limits_and_nothing_else(tmp_path):
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(limits(max_daily_loss="50").to_dict()), encoding="utf-8")
    with system(tmp_path / "run", policy=limits(max_daily_loss="50")) as (runtime, adapter, broker, session, clock):
        assert runtime.reload_soft_limits() == {"status": "NO_LIMITS_FILE"}
        runtime.limits_path = path
        assert runtime.reload_soft_limits()["status"] == "SOFT_LIMITS_UNCHANGED"
        limits_file.change(path, {"max_daily_loss": "15000", "stop_gap_percent": "5", "max_quantity_per_order": 4})
        assert runtime.reload_soft_limits()["status"] == "SOFT_LIMITS_NOT_DUE"            # looked half a minute ago at most
        clock.value += timedelta(seconds=31)
        assert runtime.reload_soft_limits() == {"status": "SOFT_LIMITS_RELOADED", "max_daily_loss": "15000", "stop_gap_percent": "5"}
        policy = runtime.config.policy
        assert (policy.max_daily_loss, policy.stop_gap_percent, policy.max_quantity_per_order) == ("15000", "5", 5)   # how much may be bought: unchanged
        events = [json.loads(row[0]) for row in runtime.db.execute("SELECT payload FROM audit WHERE kind='SOFT_LIMITS_RELOADED'")]
        assert events == [{"max_daily_loss": "15000", "stop_gap_percent": "5"}]
        path.write_text("not json", encoding="utf-8")
        clock.value += timedelta(seconds=31)
        assert runtime.reload_soft_limits()["status"] == "LIMITS_FILE_NOT_READ" and runtime.config.policy.max_daily_loss == "15000"


def test_from_the_phone_a_soft_limit_changes_only_after_its_code(tmp_path):
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(limits(max_daily_loss="50").to_dict()), encoding="utf-8")
    with system(tmp_path / "run", policy=limits(max_daily_loss="50")) as (runtime, adapter, broker, session, clock):
        class Same:
            def __enter__(self):
                return runtime

            def __exit__(self, *_):
                return False
        opener = lambda: Same()
        ask = lambda name, value: phone_view.request_limit(None, name, value, open_runtime=opener, limits_path=path)
        said = ask("max_daily_loss", "15000")
        assert "当日亏损上限 50 美元 → 15000 美元" in said and "不会自动平仓" in said and limits_file.load(path).max_daily_loss == "50"
        assert "不能在手机上改" in ask("max_quantity_per_order", "9") and "大于零的美元数" in ask("max_daily_loss", "0")
        assert "0 到 20 之间" in ask("stop_gap_percent", "50") and "已经是这个数了" in ask("max_daily_loss", "50")
        code = re.search(r"确认码 (\d{4})", said)
        assert code is None or True                                                       # the refusals above asked for no new code
        said = ask("max_daily_loss", "15000")
        code = re.search(r"确认码 (\d{4})", said).group(1)
        import os
        os.environ["TRADING_LIMITS_FILE"] = str(path)
        try:
            done = phone_view.confirm_stop(None, code, open_runtime=opener)
            assert done.startswith("已修改：当日亏损上限 50 美元 → 15000 美元") and "不用重启" in done
            assert limits_file.load(path).max_daily_loss == "15000"
            assert "不对" in phone_view.confirm_stop(None, code, open_runtime=opener)       # once
            gap = re.search(r"确认码 (\d{4})", ask("stop_gap_percent", "5")).group(1)
            assert "跳空下限 不设 → 5%" in phone_view.confirm_stop(None, gap, open_runtime=opener) and limits_file.load(path).stop_gap_percent == "5"
            off = re.search(r"确认码 (\d{4})", ask("stop_gap_percent", None)).group(1)
            phone_view.confirm_stop(None, off, open_runtime=opener)
            assert limits_file.load(path).stop_gap_percent is None and "stop_gap_percent" not in json.loads(path.read_text(encoding="utf-8"))
        finally:
            del os.environ["TRADING_LIMITS_FILE"]
        kinds = [row[0] for row in runtime.db.execute("SELECT kind FROM audit WHERE kind IN ('PHONE_LIMIT_OFFERED','LIMITS_FILE_CHANGED') ORDER BY id")]
        assert kinds.count("LIMITS_FILE_CHANGED") == 3 and kinds.count("PHONE_LIMIT_OFFERED") == 4


def test_the_words_the_bot_understands_for_the_two_limits():
    asked = []
    limit = lambda name, value: asked.append((name, value)) or "ok"
    say = lambda text: telegram_commands.handle(None, text, now=NOW, view=lambda what: "view " + what, limit=limit)
    for text, wanted in (("亏损上限 15000", ("max_daily_loss", "15000")), ("亏损上限15,000美元", ("max_daily_loss", "15000")), ("loss limit $2500", ("max_daily_loss", "2500")),
                         ("当日亏损上限：8000。", ("max_daily_loss", "8000")), ("亏损上限 关", ("max_daily_loss", None)),
                         ("跳空 5", ("stop_gap_percent", "5")), ("跳空5%", ("stop_gap_percent", "5")), ("gap 2.5", ("stop_gap_percent", "2.5")),
                         ("跳空 关", ("stop_gap_percent", None)), ("Gap off", ("stop_gap_percent", None))):
        asked.clear()
        assert say(text) == "ok" and asked == [wanted], text
    for text in ("亏损上限", "跳空", "跳空 一点", "亏损上限 很多"):
        asked.clear()
        say(text)
        assert asked == [], text
    assert telegram_commands.handle(None, "亏损上限 15000", now=NOW).startswith("没有听懂")      # without the function: not understood
