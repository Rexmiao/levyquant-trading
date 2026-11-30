"""Offline-only: overnight-session prices for reminders. A fake process runner, a fake phone, no market."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy

import pytest

from trading_system import overnight, phone_view, telegram_commands, ui
from trading_system.price_alerts import PriceAlerts
from trading_system.policy import StrategyPolicy
from trading_system.runtime import RuntimeConfig, TradingRuntime

HELPERS = runpy.run_path(str(Path(__file__).with_name("test_cli_runtime_integration.py")))["HELPERS"]
STATUS = {"permissions": {"quote": True, "trade": False}, "quote_permissions": ["quote:read", "quote:write"]}
OPEN = datetime(2024, 3, 12, 13, 30, tzinfo=timezone.utc)            # Tuesday 09:30 New York (daylight time)
START = datetime(2024, 3, 12, 0, 0, tzinfo=timezone.utc)             # Monday 20:00 New York
NIGHT = START + timedelta(hours=1)
before_open = lambda now: (OPEN - timedelta(hours=17, minutes=30), OPEN, False)


class Phone:
    def __init__(self):
        self.sent, self.fail = [], False

    def __call__(self, text, urgent):
        if self.fail:
            raise RuntimeError("no network")
        self.sent.append((text, urgent))


class Feed:
    """What the quote command would answer: an overnight price and volume per symbol."""

    def __init__(self, **rows):
        self.rows, self.calls, self.error = rows, [], None

    def __call__(self, names):
        self.calls.append(list(names))
        if self.error:
            raise overnight.OvernightError(self.error)
        return {name: {"price": self.rows[name][0], "volume": self.rows[name][1], "change_percent": 1.25} for name in names if name in self.rows}


def go(folder, feed, phone, now, alerts=(), marked=None, symbols=("NVDA",)):
    marked = [] if marked is None else marked
    return overnight.round_once(folder, now=now, symbols=lambda: list(symbols), reader=feed, send=phone, active_alerts=lambda: list(alerts),
                                mark_reached=lambda alert_id, price: marked.append((alert_id, price)), closed_period=before_open)


ALERT = {"alert_id": "A1", "symbol": "NVDA", "side": "ABOVE", "price": "152", "note": "trim"}


def test_the_session_runs_from_eight_in_the_evening_before_a_trading_day_until_four():
    assert overnight.session(datetime(2024, 3, 12, 0, 0, tzinfo=timezone.utc)) == (START, START + timedelta(hours=8))
    assert overnight.session(datetime(2024, 3, 12, 7, 59, tzinfo=timezone.utc)) is not None
    for outside in (datetime(2024, 3, 11, 23, 59, tzinfo=timezone.utc),      # Monday 19:59
                    datetime(2024, 3, 12, 8, 0, tzinfo=timezone.utc),        # Tuesday 04:00: pre-market, not overnight
                    datetime(2024, 3, 12, 15, 0, tzinfo=timezone.utc),       # regular hours
                    datetime(2024, 3, 16, 2, 0, tzinfo=timezone.utc),        # Friday 22:00: no session before a Saturday
                    datetime(2024, 3, 17, 2, 0, tzinfo=timezone.utc)):       # Saturday 22:00
        assert overnight.session(outside) is None
    assert overnight.session(datetime(2024, 3, 18, 1, 0, tzinfo=timezone.utc)) is not None      # Sunday 21:00, before Monday
    # The night before a session that follows a holiday: Thanksgiving evening leads into Friday.
    assert overnight.session(datetime(2024, 11, 29, 2, 0, tzinfo=timezone.utc)) is not None
    assert overnight.session(datetime(2024, 11, 28, 2, 0, tzinfo=timezone.utc)) is None         # Wednesday night: Thursday is closed


def test_outside_the_session_nothing_is_read(tmp_path):
    feed, phone = Feed(NVDA=("150", 10)), Phone()
    assert go(tmp_path, feed, phone, OPEN - timedelta(hours=2)) == {"status": "NOT_OVERNIGHT"}
    assert feed.calls == [] and phone.sent == [] and not (tmp_path / "external" / "overnight.json").exists()


def test_a_price_counts_only_once_its_volume_has_grown_since_the_round_before(tmp_path):
    feed, phone, marked = Feed(NVDA=("155", 1000), SPY=("700", 50), QQQ=("600", 5)), Phone(), []
    first = go(tmp_path, feed, phone, NIGHT, [ALERT], marked)
    assert first["read"] == ["NVDA", "QQQ", "SPY"] and first["confirmed"] == [] and phone.sent == [] and marked == []
    assert feed.calls == [["SPY", "QQQ", "NVDA"]]                                  # the two index funds are always read
    second = go(tmp_path, feed, phone, NIGHT + timedelta(minutes=5), [ALERT], marked)
    assert second["confirmed"] == [] and phone.sent == []                          # same volume: this may be an old number
    feed.rows["NVDA"] = ("155.2", 1500)
    third = go(tmp_path, feed, phone, NIGHT + timedelta(minutes=10), [ALERT], marked)
    assert third["confirmed"] == ["NVDA"] and third["reached"] == ["A1"] and marked == [("A1", "155.2")]
    text, urgent = phone.sent[0]
    assert urgent is True and "NVDA 夜盘价 155.2" in text and "高于你设的 152" in text and "备注：trim" in text and "不是订单" in text


def test_a_gap_too_long_or_a_new_night_confirms_nothing(tmp_path):
    feed, phone, marked = Feed(NVDA=("155", 1000)), Phone(), []
    go(tmp_path, feed, phone, NIGHT, [ALERT], marked)
    feed.rows["NVDA"] = ("155", 2000)
    assert go(tmp_path, feed, phone, NIGHT + timedelta(minutes=20), [ALERT], marked)["confirmed"] == []      # the collector was away
    feed.rows["NVDA"] = ("155", 100)                                              # the next night starts counting again
    tomorrow = lambda now: (OPEN + timedelta(hours=6, minutes=30), OPEN + timedelta(days=1), False)
    later = overnight.round_once(tmp_path, now=NIGHT + timedelta(days=1), symbols=lambda: ["NVDA"], reader=feed, send=phone,
                                 active_alerts=lambda: [ALERT], mark_reached=lambda *a: marked.append(a), closed_period=tomorrow)
    assert later["confirmed"] == [] and later["session_start"] == "2024-03-13T00:00:00Z" and phone.sent == [] and marked == []


def test_an_alert_on_the_other_side_or_another_symbol_stays_quiet_and_below_works(tmp_path):
    feed, phone, marked = Feed(NVDA=("150", 1)), Phone(), []
    alerts = [ALERT, {"alert_id": "A2", "symbol": "NVDA", "side": "BELOW", "price": "150.5", "note": ""},
              {"alert_id": "A3", "symbol": "AMD", "side": "BELOW", "price": "999", "note": ""}]
    go(tmp_path, feed, phone, NIGHT, alerts, marked)
    feed.rows["NVDA"] = ("150", 2)
    assert go(tmp_path, feed, phone, NIGHT + timedelta(minutes=5), alerts, marked)["reached"] == ["A2"]
    assert marked == [("A2", "150")] and len(phone.sent) == 1 and "低于你设的 150.5" in phone.sent[0][0]


def test_if_the_phone_cannot_be_told_the_alert_stays_active_for_the_next_round(tmp_path):
    feed, phone, marked = Feed(NVDA=("155", 1)), Phone(), []
    go(tmp_path, feed, phone, NIGHT, [ALERT], marked)
    feed.rows["NVDA"], phone.fail = ("155", 2), True
    with pytest.raises(RuntimeError):
        go(tmp_path, feed, phone, NIGHT + timedelta(minutes=5), [ALERT], marked)
    assert marked == []
    feed.rows["NVDA"], phone.fail = ("155", 3), False
    assert go(tmp_path, feed, phone, NIGHT + timedelta(minutes=10), [ALERT], marked)["reached"] == ["A1"] and marked == [("A1", "155")]


def test_a_read_that_fails_is_told_once_per_night_and_never_filled_in(tmp_path):
    feed, phone = Feed(NVDA=("155", 1)), Phone()
    feed.error = "TOKEN_EXPIRED"
    for minutes in (0, 5, 10):
        assert go(tmp_path, feed, phone, NIGHT + timedelta(minutes=minutes), [ALERT]) == {"status": "OVERNIGHT_NOT_READ", "code": "TOKEN_EXPIRED"}
    assert len(phone.sent) == 1 and phone.sent[0][1] is False and "登录过期" in phone.sent[0][0] and "不在工作" in phone.sent[0][0]
    assert "登录过期" in overnight.text(tmp_path, now=NIGHT + timedelta(minutes=11), closed_period=before_open)
    feed.error = None
    assert go(tmp_path, feed, phone, NIGHT + timedelta(minutes=15), [ALERT])["status"] == "OVERNIGHT_READ"
    assert overnight.describe(tmp_path, now=NIGHT + timedelta(minutes=16), closed_period=before_open)["last_error"] is None


def test_the_words_for_the_phone_and_the_brief(tmp_path):
    assert "还没有夜盘读数" in overnight.text(tmp_path, now=NIGHT, closed_period=before_open)
    assert overnight.text(tmp_path, now=NIGHT, brief=True, closed_period=before_open) == ""
    feed, phone = Feed(NVDA=("155", 1), SPY=("700", 7)), Phone()
    go(tmp_path, feed, phone, NIGHT)
    feed.rows["NVDA"] = ("155.5", 9)
    go(tmp_path, feed, phone, NIGHT + timedelta(minutes=5))
    live = overnight.text(tmp_path, now=NIGHT + timedelta(minutes=6), closed_period=before_open)
    assert "夜盘进行中" in live and "NVDA 155.5（较上一收盘 +1.25%），读于 21:05" in live and "不采用：SPY" in live
    brief = overnight.text(tmp_path, now=OPEN - timedelta(minutes=40), brief=True, closed_period=before_open)
    assert "上一场夜盘（03-11 20:00 开始）" in brief and "NVDA 155.5" in brief and "不采用" not in brief
    assert overnight.text(tmp_path, now=OPEN + timedelta(days=2), brief=True, closed_period=before_open) == ""     # an old night is not news
    shown = overnight.describe(tmp_path, now=NIGHT + timedelta(minutes=6), closed_period=before_open)
    assert shown["in_session"] is True and shown["orders_submitted"] is False
    assert {row["symbol"]: row["confirmed"] for row in shown["readings"]} == {"NVDA": True, "SPY": False}


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "moomoo.exe"
    path.write_bytes(b"offline placeholder, never executed")
    return path


def test_the_reader_takes_the_overnight_fields_and_refuses_a_token_that_can_trade(exe):
    calls = []
    rows = [{"code": "US.NVDA", "last_price": 150.49, "data_time": 1, "overnight": {"price": 152.09, "volume": 114171, "change_rate": 1.063}},
            {"code": "US.SPY", "overnight": {"price": 0, "volume": 0}}, {"code": "US.AMD", "overnight": {"price": 9, "volume": 1}}]

    def runner(argv, timeout):
        calls.append(tuple(argv[1:-2]))
        return 0, json.dumps(STATUS if argv[1] == "auth" else rows).encode()
    seen = overnight.read(exe, ["NVDA", "SPY", "NVDA", "bad symbol"], runner=runner, clock=lambda: NIGHT)
    assert seen == {"NVDA": {"price": "152.09", "volume": 114171, "change_percent": 1.063}}       # no price: left out; AMD was not asked for
    assert calls == [("auth", "status"), ("quote", "US.NVDA", "US.SPY")]
    # The same read gives the last regular-session price with the provider's time; a row without a usable time has none.
    rows[1].update(last_price=730.5, data_time=1785528000000)
    last = overnight.last_prices(exe, ["NVDA", "SPY", "AMD"], runner=runner, clock=lambda: NIGHT)
    assert last["SPY"] == {"price": "730.5", "at": datetime(2026, 7, 31, 20, 0, tzinfo=timezone.utc)} and last["NVDA"] == {"price": "150.49", "at": None}
    assert "AMD" not in last and overnight.last_prices(exe, [], runner=runner, clock=lambda: NIGHT) == {}
    trading =lambda argv, timeout: (0, json.dumps({**STATUS, "permissions": {"quote": True, "trade": True}}).encode())
    with pytest.raises(overnight.OvernightError) as refused:
        overnight.read(exe, ["NVDA"], runner=trading, clock=lambda: NIGHT)
    assert refused.value.code == "NOT_CONFIGURED"
    failing = lambda argv, timeout: (0, json.dumps(STATUS).encode()) if argv[1] == "auth" else (1, b"")
    with pytest.raises(overnight.OvernightError) as failed:
        overnight.read(exe, ["NVDA"], runner=failing, clock=lambda: NIGHT)
    assert failed.value.code == "READ_FAILED"
    with pytest.raises(overnight.OvernightError) as missing:
        overnight.read(None, ["NVDA"], runner=runner, clock=lambda: NIGHT)
    assert missing.value.code == "NOT_CONFIGURED"
    reader = overnight._Reader(exe, runner=runner, clock=lambda: NIGHT)
    for args in (("sim", "account", "list"), ("quote",), ("quote", "US.NVDA", "US.NVDA"), ("quote", "HK.00700"), ("kline", "US.NVDA"), ("trade", "order")):
        assert reader._permitted(args) is False


def test_the_ledger_side_marks_the_alert_reached_and_the_watch_loop_has_nothing_more_to_say(tmp_path):
    from trading_system import notify
    limits = StrategyPolicy(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000", max_working_orders=2,
                            flatten_before_close=False)
    config = RuntimeConfig(runtime_dir=tmp_path / "runtime", symbols=("NVDA",), automation_mode="CONFIRM_BEFORE_SEND",
                           execution_environment="BROKER_PAPER", policy=limits)
    opener = lambda: TradingRuntime(ui.panel_config(config), market_state=HELPERS["market_state"], next_capture_at=lambda now: now)
    with TradingRuntime(config, market_state=HELPERS["market_state"], next_capture_at=lambda now: now) as runtime:
        added = PriceAlerts(runtime).add(symbol="MU", side="ABOVE", price="120", note="")
        runtime.db.execute("INSERT INTO executions(id,account,payload,recorded_at) VALUES(?,?,?,?)",
                           ("e1", "a", json.dumps({"symbol": "AMD", "side": "BUY", "quantity": 2, "price": "99.40"}), "2024-03-11T15:01:00Z"))
    assert phone_view.overnight_symbols(None, open_runtime=opener) == ["MU", "AMD", "NVDA"]       # alerts, shares held, the strategy's symbols
    assert [alert["alert_id"] for alert in phone_view.overnight_alerts(None, open_runtime=opener)] == [added["alert_id"]]
    assert phone_view.overnight_reached(None, added["alert_id"], "121.5", open_runtime=opener) is True
    assert phone_view.overnight_reached(None, added["alert_id"], "122", open_runtime=opener) is False          # only once
    with opener() as runtime:
        row = PriceAlerts(runtime).list()[0]
        assert row["status"] == "REACHED" and row["seen_price"] == "121.5" and PriceAlerts(runtime).active() == []
        event = runtime.db.execute("SELECT kind,payload FROM audit WHERE kind LIKE 'PRICE_ALERT%' ORDER BY id DESC").fetchone()
        assert event["kind"] == "PRICE_ALERT_OVERNIGHT" and notify.message_for(event["kind"], json.loads(event["payload"])) is None
        shown = ui.snapshot(runtime)["overnight"]                 # the panel shows the collector's file and reads no market
        assert shown["orders_submitted"] is False and shown["readings"] == [] and shown["session_start"] is None
    assert "夜盘" in phone_view.text(None, "overnight", open_runtime=opener) and "由采集窗口盯着" in phone_view.text(None, "prices", open_runtime=opener)
    answer = telegram_commands.handle(tmp_path, "夜盘", now=NIGHT, view=lambda kind: kind)
    assert answer == "overnight" and "夜盘 / overnight" in telegram_commands.GUIDE


def test_a_price_under_the_last_stop_rings_once_that_night_and_sells_nothing(tmp_path):
    feed, phone = Feed(MU=("680", 100)), Phone()
    level = {"symbol": "MU", "price": "673.14", "quantity": 900}
    step = lambda minutes: overnight.round_once(tmp_path, now=NIGHT + timedelta(minutes=minutes), symbols=lambda: ["MU"], reader=feed, send=phone,
                                                closed_period=before_open, stop_levels=lambda: [level, {"symbol": "AMD", "price": "oops", "quantity": 1}])
    assert step(0)["under_last_stop"] == []
    feed.rows["MU"] = ("675", 200)
    assert step(5)["under_last_stop"] == [] and phone.sent == []                    # confirmed, but above the stop
    feed.rows["MU"] = ("672.9", 200)
    assert step(10)["under_last_stop"] == [] and phone.sent == []                   # under it, but the volume did not move: not confirmed
    feed.rows["MU"] = ("672.9", 300)
    phone.fail = True
    with pytest.raises(RuntimeError):
        step(15)                                                                     # telling failed: nothing is remembered
    phone.fail = False
    feed.rows["MU"] = ("672.5", 400)
    assert step(20)["under_last_stop"] == ["MU"]
    text, urgent = phone.sent[0]
    assert urgent is True and "MU 夜盘价 672.5" in text and "止损价 673.14" in text and "900 股" in text and "不会卖出" in text and "只是提醒" in text
    feed.rows["MU"] = ("670", 500)
    assert step(25)["under_last_stop"] == [] and len(phone.sent) == 1               # once a night
    assert overnight.round_once(tmp_path, now=NIGHT + timedelta(minutes=30), symbols=lambda: ["MU"], reader=feed, send=phone,
                                closed_period=before_open)["under_last_stop"] == []  # without the levels nothing is compared


def test_only_a_confirmed_stop_that_ended_with_the_day_for_shares_still_held_gives_a_level(tmp_path):
    limits = StrategyPolicy(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000", max_working_orders=2,
                            flatten_before_close=False)
    config = RuntimeConfig(runtime_dir=tmp_path / "runtime", symbols=("NVDA",), automation_mode="CONFIRM_BEFORE_SEND",
                           execution_environment="BROKER_PAPER", policy=limits)
    opener = lambda: TradingRuntime(ui.panel_config(config), market_state=HELPERS["market_state"], next_capture_at=lambda now: now)
    assert phone_view.overnight_stop_levels(tmp_path / "none") == []
    with TradingRuntime(config, market_state=HELPERS["market_state"], next_capture_at=lambda now: now) as runtime:
        assert phone_view.overnight_stop_levels(None, open_runtime=opener) == []     # nothing held
        runtime.db.execute("INSERT INTO executions(id,account,payload,recorded_at) VALUES(?,?,?,?)",
                           ("e1", "a", json.dumps({"symbol": "AMD", "side": "BUY", "quantity": 2, "price": "99.40"}), "2024-03-11T15:01:00Z"))
        stop = {"symbol": "AMD", "side": "SELL", "quantity": 2, "order_type": "STOP", "max_notional": "500"}
        withdrawn = runtime.desk.submit({**stop, "stop_price": "97"})
        runtime.desk.confirm(withdrawn["ticket_id"])
        runtime.desk.cancel(withdrawn["ticket_id"])                                  # withdrawn: says nothing
        unconfirmed = runtime.desk.submit({**stop, "stop_price": "96"})              # never confirmed: says nothing
        kept = runtime.desk.submit({**stop, "stop_price": "95"})
        assert runtime.desk.confirm(kept["ticket_id"])["status"] == "ARMED"
        other = runtime.desk.submit({**stop, "symbol": "TSLA", "stop_price": "200"})  # not held
        assert phone_view.overnight_stop_levels(None, open_runtime=opener) == []     # still the same day: the stop itself is watching
        assert runtime.desk.expire_day() >= 2
        assert unconfirmed["status"] == "AWAITING_CONFIRMATION" and other["status"] in ("AWAITING_CONFIRMATION", "REJECTED")
    assert phone_view.overnight_stop_levels(None, open_runtime=opener) == [{"symbol": "AMD", "price": "95", "quantity": 2}]


def test_the_module_reads_market_data_only():
    source = Path(overnight.__file__).read_text(encoding="utf-8")
    for word in (".submit(", ".confirm(", ".cancel(", "place_order", "dispatcher", "sim\", \"order", "paper_adapter"):
        assert word not in source
