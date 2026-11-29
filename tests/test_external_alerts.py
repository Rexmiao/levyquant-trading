"""Offline-only: composite readings and alerts while the US market is closed. Reminders only."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from trading_system import external_alerts, external_store
from trading_system.external_alerts import DEFAULT_RULES, check, closed_period, composite, last_close, load_rules, window
from trading_system.external_markets import ExternalDataError

SATURDAY = datetime(2026, 11, 28, 23, 50, tzinfo=timezone.utc)
CLOSE, NEXT_OPEN, _ = closed_period(SATURDAY)                 # whatever the exchange calendar says
SOURCE = {"xyz:XYZ100": "hyperliquid", "xyz:SP500": "hyperliquid", "xyz:NVDA": "hyperliquid", "io:NVDA": "hyperliquid",
          "QQQ-USDT-SWAP": "okx", "SPY-USDT-SWAP": "okx", "NVDA-USDT-SWAP": "okx", "PF_QQQXUSD": "kraken", "PF_SPYXUSD": "kraken",
          "PF_NVDAXUSD": "kraken", "QQQBUSDT": "binance", "SPYBUSDT": "binance", "NVDABUSDT": "binance"}


class Markets:
    """Reference candles the test controls; the current prices come in as readings."""

    def __init__(self, now=SATURDAY):
        self.now, self.references, self.requests = now, {name: 100.0 for name in SOURCE}, []
        self.last_candle_ends_before_close = timedelta(0)

    def clock(self):
        return self.now

    def _candles(self, name, close):
        self.requests.append(name)
        if name not in self.references:
            raise ExternalDataError("EXTERNAL_MARKET_NOT_FOUND")
        end, price = close - self.last_candle_ends_before_close, self.references[name]
        row = lambda start, value: {"start": start, "open": value, "high": value, "low": value, "close": value, "volume": 1, "trades": 1}
        return [row(end - timedelta(minutes=10), price * 0.5), row(end - timedelta(minutes=5), price), row(end, price * 3)]     # the last began at the close

    def hyperliquid_candles(self, name, interval, start, end):
        assert interval == "5m"
        return self._candles(name, end)

    def binance_candles(self, name, interval, *, start, limit):
        return self._candles(name, start + timedelta(minutes=30))

    def okx_candles(self, name, interval, *, before, limit):
        return self._candles(name, before)[:2]                # this service only gives candles older than the moment asked

    def kraken_candles(self, name, interval, start, end):
        return self._candles(name, end), False


def reading(name, price, *, at=SATURDAY, traded=None):
    value = {"source": SOURCE.get(name, "polymarket"), "id": name, "price": price, "observed_at": at}
    if traded is not None:
        value.update(venue_time=at - timedelta(seconds=traded), venue_time_is="last trade")
    return value


def group(result, name):
    return next(line for line in result["composites"] if line["id"] == name)


# ---- the rules file ----------------------------------------------------------------------------------------------

def test_the_groups_and_thresholds_are_the_users_and_start_from_the_research_projects_values(tmp_path):
    rules = load_rules(tmp_path)
    assert {name: item["move_percent"] for name, item in rules["groups"].items()} == {"NASDAQ100": 1.2, "SP500": 1.0, "NVDA": 2.3}
    assert rules["when"] == "weekend_windows" and rules["inconsistent_points"] == 0.5 and rules["max_trade_age_seconds"] == 300
    path = tmp_path / "external" / "alerts.json"
    assert json.loads(path.read_text(encoding="utf-8")) == DEFAULT_RULES
    changed = json.loads(json.dumps(DEFAULT_RULES))
    changed["groups"]["NVDA"]["move_percent"] = 3
    changed["when"] = "whenever_closed"
    path.write_text(json.dumps(changed), encoding="utf-8")
    assert load_rules(tmp_path)["groups"]["NVDA"]["move_percent"] == 3.0 and load_rules(tmp_path)["when"] == "whenever_closed"

    def broken(edit):
        value = json.loads(json.dumps(DEFAULT_RULES))
        edit(value)
        return value
    for bad in (broken(lambda v: v.update(when="always")), broken(lambda v: v.update(enabled="yes")), broken(lambda v: v.update(schema=1)),
                broken(lambda v: v.update(inconsistent_points=0)), broken(lambda v: v.update(max_trade_age_seconds="300")),
                broken(lambda v: v["groups"]["NVDA"].update(kind="crypto")), broken(lambda v: v["groups"]["NVDA"].update(move_percent=True)),
                broken(lambda v: v["groups"]["NVDA"].update(members=[])), broken(lambda v: v["groups"]["NVDA"].update(members=["xyz:XYZ100"])),
                broken(lambda v: v["groups"]["NVDA"].update(extra=1)), broken(lambda v: v.update(extra=1)), [], {"enabled": True}):
        path.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ExternalDataError):
            load_rules(tmp_path)


def test_a_first_version_file_the_user_never_changed_is_replaced_and_an_edited_one_is_not_touched(tmp_path):
    path = tmp_path / "external" / "alerts.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(external_alerts._FIRST_VERSION), encoding="utf-8")
    assert "NASDAQ100" in load_rules(tmp_path)["groups"] and json.loads(path.read_text(encoding="utf-8")) == DEFAULT_RULES
    edited = {**external_alerts._FIRST_VERSION, "gap_percent": 2.5}
    path.write_text(json.dumps(edited), encoding="utf-8")
    with pytest.raises(ExternalDataError) as caught:
        load_rules(tmp_path)
    assert caught.value.code == "ALERT_RULES_FROM_AN_OLDER_VERSION" and json.loads(path.read_text(encoding="utf-8")) == edited


# ---- one number from several venues ------------------------------------------------------------------------------

def member(name, move, *, read_ago=0, traded_ago=None):
    at = SATURDAY - timedelta(seconds=read_ago)
    return {"id": name, "move": move, "observed_at": at, "venue_time": None if traded_ago is None else at - timedelta(seconds=traded_ago),
            "venue_time_is": None if traded_ago is None else "last trade"}


RULE = dict(max_trade_age_seconds=300, max_read_span_seconds=20, inconsistent_points=0.5)


def test_the_composite_is_the_median_of_the_venues_that_are_timely():
    result = composite([member("a", -1.9), member("b", -1.8), member("c", -1.7), member("d", -1.75)], **RULE)
    assert result["move"] == pytest.approx(-1.775) and result["used"] == ["a", "b", "c", "d"] and result["excluded"] == []
    assert result["inconsistent"] is False and result["spread_points"] == pytest.approx(0.2)
    assert composite([member("a", 0.4)], **RULE)["move"] == 0.4
    assert composite([], **RULE) == {"move": None, "used": [], "excluded": [], "spread_points": 0, "inconsistent": False}


def test_a_venue_whose_last_trade_is_old_or_that_was_read_at_another_moment_is_left_out():
    result = composite([member("busy", -1.8, traded_ago=3), member("thin", -0.2, traded_ago=8 * 3600), member("early", -5.0, read_ago=45),
                        member("no-trade-time", -1.7)], **RULE)
    assert result["used"] == ["busy", "no-trade-time"] and result["move"] == pytest.approx(-1.75) and result["inconsistent"] is False
    assert result["excluded"] == [{"id": "thin", "why": "STALE_LAST_TRADE", "age_seconds": 28800},
                                  {"id": "early", "why": "READ_TOO_EARLY", "age_seconds": 45}]
    edge = composite([member("a", 1.0, traded_ago=300), member("b", 1.0, read_ago=20)], **RULE)          # exactly at the limits: still used
    assert edge["used"] == ["a", "b"]


def test_a_venue_far_from_the_others_is_left_out_and_the_group_is_marked_inconsistent():
    result = composite([member("a", -1.8), member("b", -1.7), member("c", -1.75), member("wrong", 2.0)], **RULE)
    assert result["used"] == ["a", "b", "c"] and result["move"] == pytest.approx(-1.75) and result["inconsistent"] is True
    assert result["excluded"][0]["id"] == "wrong" and result["excluded"][0]["why"] == "FAR_FROM_THE_OTHERS"
    two = composite([member("a", 1.0), member("b", 2.0)], **RULE)                      # two that disagree: neither is called the outlier
    assert two["used"] == ["a", "b"] and two["move"] == 1.5 and two["inconsistent"] is True
    assert composite([member("a", 1.0), member("b", 1.4)], **RULE)["inconsistent"] is False


# ---- when alerts apply -------------------------------------------------------------------------------------------

def test_the_windows_follow_the_exchange_calendar():
    assert NEXT_OPEN == datetime(2026, 11, 30, 14, 30, tzinfo=timezone.utc) and CLOSE.date().isoformat() == "2026-11-27"
    index, stock = window("index", CLOSE, NEXT_OPEN), window("stock", CLOSE, NEXT_OPEN)
    assert index == (CLOSE, datetime(2026, 11, 29, 23, 0, tzinfo=timezone.utc))                          # until Sunday 18:00 New York
    assert stock == (datetime(2026, 11, 28, 1, 0, tzinfo=timezone.utc), datetime(2026, 11, 30, 1, 0, tzinfo=timezone.utc))      # Friday 20:00 to Sunday 20:00
    tuesday_night = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)
    close, following, open_now = closed_period(tuesday_night)
    assert open_now is False and window("index", close, following) is None and window("stock", close, following) is None     # an ordinary weeknight
    assert closed_period(datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc))[2] is True and last_close(SATURDAY) == (CLOSE, False)


def test_a_move_is_alerted_when_the_composite_first_reaches_the_threshold_and_again_only_at_the_next_multiple(tmp_path):
    markets, sent = Markets(), []
    prices = lambda value: [reading("xyz:XYZ100", value), reading("QQQ-USDT-SWAP", value), reading("QQQBUSDT", value)]
    quiet = check(tmp_path, prices(101.1), markets=markets, send=sent.append)
    assert quiet["alerts"] == [] and group(quiet, "NASDAQ100")["move_percent"] == 1.1 and group(quiet, "NASDAQ100")["alerts_apply_now"] is True
    first = check(tmp_path, prices(101.3), markets=markets, send=lambda text: sent.append(text) or True)
    assert [alert["kind"] for alert in first["alerts"]] == ["MOVE"] and first["alerts"][0]["sent"] is True
    assert "NASDAQ100 较上个美股收盘 +1.30%（3 家平台的中位数，你设的阈值 1.2%）" in sent[0] and "不是美股价格" in sent[0]
    assert check(tmp_path, prices(101.9), markets=markets)["alerts"] == []             # still the first step
    assert check(tmp_path, prices(100.1), markets=markets)["alerts"] == []             # coming back says nothing
    assert len(check(tmp_path, prices(102.5), markets=markets)["alerts"]) == 1         # twice the threshold
    down = check(tmp_path, prices(98.5), markets=markets)["alerts"]
    assert len(down) == 1 and "-1.50%" in down[0]["text"] and down[0]["subject"] == "NASDAQ100:down"
    assert sorted(markets.requests) == ["QQQ-USDT-SWAP", "QQQBUSDT", "xyz:XYZ100"]     # each reference at the close is read once and kept
    lines = [json.loads(line) for line in (tmp_path / "external" / "alerts" / "2026-11-28.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 3 and [line["sent"] for line in lines] == [True, False, False]


def test_a_thin_venue_with_an_old_trade_does_not_move_the_composite_and_is_named(tmp_path):
    readings = [reading("xyz:NVDA", 97.6), reading("io:NVDA", 97.5), reading("NVDA-USDT-SWAP", 97.7), reading("NVDABUSDT", 97.6, traded=40),
                reading("PF_NVDAXUSD", 99.9, traded=3600)]                             # the thin venue still shows an hour-old price
    result = check(tmp_path, readings, markets=Markets())
    line = group(result, "NVDA")
    assert line["venues_used"] == ["xyz:NVDA", "io:NVDA", "NVDA-USDT-SWAP", "NVDABUSDT"] and line["move_percent"] == -2.4
    assert line["venues_excluded"] == [{"id": "PF_NVDAXUSD", "why": "STALE_LAST_TRADE", "age_seconds": 3600}] and line["inconsistent"] is False
    assert len(result["alerts"]) == 1 and "未用 PF_NVDAXUSD（最后成交太久以前）" in result["alerts"][0]["text"] and "4 家平台" in result["alerts"][0]["text"]


def test_venues_that_disagree_raise_an_inconsistency_alert_once(tmp_path):
    readings = [reading("xyz:SP500", 100.1), reading("SPY-USDT-SWAP", 100.2), reading("SPYBUSDT", 100.15), reading("PF_SPYXUSD", 103.0, traded=5)]
    result = check(tmp_path, readings, markets=Markets())
    assert [alert["kind"] for alert in result["alerts"]] == ["INCONSISTENT"] and "不表示方向" in result["alerts"][0]["text"]
    assert group(result, "SP500")["inconsistent"] is True and group(result, "SP500")["move_percent"] == 0.15
    assert check(tmp_path, readings, markets=Markets())["alerts"] == []                 # said once per close


def test_on_a_weeknight_and_outside_the_windows_the_composite_is_recorded_but_nothing_is_alerted(tmp_path):
    night = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)                           # Tuesday night
    result = check(tmp_path, [reading("xyz:NVDA", 110.0, at=night), reading("NVDA-USDT-SWAP", 110.0, at=night)], markets=Markets(night))
    assert result["alerts"] == [] and group(result, "NVDA")["move_percent"] == 10.0 and group(result, "NVDA")["alerts_apply_now"] is False
    sunday_evening = datetime(2026, 11, 29, 23, 30, tzinfo=timezone.utc)               # Sunday 18:30 New York: futures are open again
    readings = [reading(name, 105.0, at=sunday_evening) for name in ("xyz:XYZ100", "QQQ-USDT-SWAP", "xyz:NVDA", "NVDA-USDT-SWAP")]
    result = check(tmp_path / "b", readings, markets=Markets(sunday_evening))
    assert [alert["subject"] for alert in result["alerts"]] == ["NVDA:up"]              # the index window has ended, the stock window has not
    rules = json.loads(json.dumps(DEFAULT_RULES))
    rules["when"] = "whenever_closed"
    (tmp_path / "c" / "external").mkdir(parents=True)
    (tmp_path / "c" / "external" / "alerts.json").write_text(json.dumps(rules), encoding="utf-8")
    result = check(tmp_path / "c", [reading("xyz:NVDA", 110.0, at=night), reading("NVDA-USDT-SWAP", 110.0, at=night)], markets=Markets(night))
    assert [alert["kind"] for alert in result["alerts"]] == ["MOVE"]


def test_nothing_is_done_while_a_session_is_open_or_when_alerts_are_off(tmp_path):
    monday_noon = datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)
    assert check(tmp_path, [reading("xyz:XYZ100", 150.0)], markets=Markets(monday_noon)) == {"status": "US_MARKET_OPEN", "alerts": [], "composites": []}
    rules = {**json.loads(json.dumps(DEFAULT_RULES)), "enabled": False}
    (tmp_path / "external" / "alerts.json").write_text(json.dumps(rules), encoding="utf-8")
    assert check(tmp_path, [reading("xyz:XYZ100", 150.0)], markets=Markets()) == {"status": "ALERTS_OFF", "alerts": [], "composites": []}


def test_an_instrument_without_a_price_at_the_close_is_left_out_not_estimated(tmp_path):
    markets = Markets()
    markets.last_candle_ends_before_close = timedelta(minutes=40)
    del markets.references["QQQBUSDT"]
    result = check(tmp_path, [reading("xyz:XYZ100", 130.0), reading("QQQBUSDT", 130.0), reading("BTCUSDT", 5.0), reading("some-market", 0.5)],
                   markets=markets)
    assert result["alerts"] == [] and result["composites"] == []
    assert result["skipped"] == [{"id": "xyz:XYZ100", "code": "NO_REFERENCE_AT_THE_CLOSE"}, {"id": "QQQBUSDT", "code": "EXTERNAL_MARKET_NOT_FOUND"}]


def test_a_new_close_starts_afresh_and_an_alert_is_recorded_when_the_phone_cannot_be_reached(tmp_path):
    def broken(text):
        raise RuntimeError("no network")
    first = check(tmp_path, [reading("xyz:XYZ100", 101.3), reading("QQQ-USDT-SWAP", 101.3)], markets=Markets(), send=broken)
    assert len(first["alerts"]) == 1 and first["alerts"][0]["sent"] is False
    next_weekend = datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc)
    later = Markets(next_weekend)
    later.references["xyz:XYZ100"] = later.references["QQQ-USDT-SWAP"] = 110.0
    result = check(tmp_path, [reading("xyz:XYZ100", 111.5, at=next_weekend), reading("QQQ-USDT-SWAP", 111.5, at=next_weekend)], markets=later)
    assert len(result["alerts"]) == 1 and "+1.36%" in result["alerts"][0]["text"] and sorted(later.requests) == ["QQQ-USDT-SWAP", "xyz:XYZ100"]


def test_the_alert_check_can_never_cost_a_snapshot_and_composites_are_saved_and_shown(tmp_path):
    from tests.test_external_markets import NOW, reader
    markets, service = reader()
    result = external_store.snapshot(tmp_path, markets=markets)
    assert result["status"] == "EXTERNAL_SNAPSHOT_SAVED" and result["alerts"]["status"] in ("ALERTS_CHECKED", "ALERT_CHECK_FAILED")
    (tmp_path / "external" / "alerts.json").write_text("{broken", encoding="utf-8")
    markets, service = reader()
    result = external_store.snapshot(tmp_path, markets=markets)
    assert result["status"] == "EXTERNAL_SNAPSHOT_SAVED" and result["read"] > 0
    assert result["alerts"] == {"status": "ALERT_CHECK_FAILED", "code": "INVALID_ALERT_RULES", "alerts": []}
    assert external_store._telegram() is None                                         # notices are not set up in tests
    path = tmp_path / "external" / "snapshots" / "2026-11-28.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + json.dumps({"source": "composite", "id": "NVDA", "observed_at": "2026-11-28T23:50:00Z",
        "move_percent": -1.84, "venues_used": ["a", "b", "c"], "venues_excluded": [{"id": "d", "why": "STALE_LAST_TRADE"}], "spread_points": 0.14,
        "inconsistent": False, "alerts_apply_now": True, "since_close": "2026-11-27T18:00:00+00:00"}) + "\n", encoding="utf-8")
    shown = {row["id"]: row for row in external_store.latest_readings(tmp_path, now=NOW)}["NVDA"]
    assert (shown["move_percent"], shown["venues_used"], shown["venues_excluded"], shown["inconsistent"]) == (-1.84, 3, 1, False)


# ---- changing the settings without editing the file -------------------------------------------------------------

def test_the_settings_can_be_changed_by_command_and_a_bad_change_leaves_the_file_as_it_was(tmp_path):
    from trading_system.external_alerts import change_rules, describe
    changed = change_rules(tmp_path, thresholds={"NVDA": 1.5, "SP500": 0.8}, when="whenever_closed", inconsistent_points=1.0, max_trade_age_seconds=120)
    assert changed["groups"]["NVDA"]["move_percent"] == 1.5 and changed["groups"]["SP500"]["move_percent"] == 0.8
    assert changed["groups"]["NASDAQ100"]["move_percent"] == 1.2 and changed["when"] == "whenever_closed"
    assert changed["inconsistent_points"] == 1.0 and changed["max_trade_age_seconds"] == 120.0
    path = tmp_path / "external" / "alerts.json"
    before = path.read_text(encoding="utf-8")
    for kwargs in ({"thresholds": {"TSLA": 2}}, {"thresholds": {"NVDA": 0}}, {"thresholds": {"NVDA": "1.5"}}, {"thresholds": {"NVDA": 500}},
                   {"when": "always"}, {"enabled": "yes"}, {"inconsistent_points": 0}, {"max_trade_age_seconds": 1},
                   {"thresholds": {"NVDA": 2.0, "TSLA": 2.0}}):
        with pytest.raises(ExternalDataError):
            change_rules(tmp_path, **kwargs)
        assert path.read_text(encoding="utf-8") == before                              # nothing half-applied
    assert change_rules(tmp_path, enabled=False)["enabled"] is False and change_rules(tmp_path, enabled=True)["enabled"] is True
    shown = describe(tmp_path, now=SATURDAY)
    assert shown["status"] == "EXTERNAL_ALERT_SETTINGS"
    assert {group["group"]: group["threshold_percent"] for group in shown["groups"]} == {"NASDAQ100": 1.2, "SP500": 0.8, "NVDA": 1.5}
    assert all(group["latest_move_percent"] is None and group["would_alert_at_this_level"] is None for group in shown["groups"])


def test_a_lowered_threshold_takes_effect_at_the_next_pass_and_the_settings_show_the_latest_reading(tmp_path):
    from trading_system.external_alerts import change_rules, describe
    readings = [reading("xyz:NVDA", 98.3), reading("NVDA-USDT-SWAP", 98.3), reading("NVDABUSDT", 98.3)]        # down 1.7%: under 2.3%
    assert check(tmp_path, readings, markets=Markets())["alerts"] == []
    change_rules(tmp_path, thresholds={"NVDA": 1.5})
    result = check(tmp_path, readings, markets=Markets())
    assert len(result["alerts"]) == 1 and "你设的阈值 1.5%" in result["alerts"][0]["text"]
    folder = tmp_path / "external" / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "2026-11-28.jsonl").write_text("\n".join(json.dumps(line) for line in result["composites"]) + "\n", encoding="utf-8")
    nvda = next(group for group in describe(tmp_path, now=SATURDAY)["groups"] if group["group"] == "NVDA")
    assert (nvda["threshold_percent"], nvda["latest_move_percent"], nvda["would_alert_at_this_level"], nvda["venues_used"]) == (1.5, -1.7, True, 3)


def test_the_command_shows_and_changes_the_settings(tmp_path, capsys):
    from trading_system import cli
    base = ["--runtime-dir", str(tmp_path / "runtime")]
    assert cli.main(base + ["ext-alerts"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert sorted(group["group"] for group in shown["groups"]) == ["NASDAQ100", "NVDA", "SP500"] and shown["when"] == "weekend_windows"
    assert cli.main(base + ["ext-alerts", "--set", "NVDA=1.5", "--set", "SP500=0.8", "--when", "whenever_closed", "--off"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert {group["group"]: group["threshold_percent"] for group in shown["groups"]} == {"NASDAQ100": 1.2, "SP500": 0.8, "NVDA": 1.5}
    assert shown["enabled"] is False and shown["when"] == "whenever_closed"
    for bad in (["--set", "NVDA"], ["--set", "NVDA=abc"], ["--set", "=1.5"], ["--set", "TSLA=2"], ["--set", "NVDA=0"]):
        assert cli.main(base + ["ext-alerts"] + bad) == 1
        assert json.loads(capsys.readouterr().out)["status"] == "FAILED"
    assert cli.main(base + ["ext-alerts", "--on"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["enabled"] is True and {group["group"]: group["threshold_percent"] for group in shown["groups"]}["NVDA"] == 1.5      # the bad attempts changed nothing


def test_the_panel_shows_the_settings_and_saves_a_change_and_refuses_a_bad_one(tmp_path):
    from trading_system.ui import act, snapshot
    from tests.test_option_desk import system
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        shown = snapshot(runtime)["alert_settings"]
        assert {group["group"]: group["threshold_percent"] for group in shown["groups"]} == {"NASDAQ100": 1.2, "SP500": 1.0, "NVDA": 2.3}
        assert "settings_file" not in shown and shown["when"] == "weekend_windows" and shown["enabled"] is True
        assert act(runtime, "alert-settings", {"thresholds": {"NVDA": 1.5}, "when": "whenever_closed", "enabled": False}) == {"status": "ALERT_SETTINGS_SAVED"}
        shown = snapshot(runtime)["alert_settings"]
        assert {group["group"]: group["threshold_percent"] for group in shown["groups"]}["NVDA"] == 1.5
        assert shown["when"] == "whenever_closed" and shown["enabled"] is False
        for body, reason in (({"thresholds": {"TSLA": 2}}, "UNKNOWN_ALERT_GROUP"), ({"thresholds": {"NVDA": 0}}, "INVALID_ALERT_RULES"),
                             ({"thresholds": "NVDA=1"}, "INVALID_REQUEST"), ({"when": "always"}, "INVALID_ALERT_RULES"),
                             ({"enabled": "yes"}, "INVALID_ALERT_RULES"), ({"thresholds": {"NVDA": 2}, "mode": "AUTO_EXECUTE"}, "INVALID_REQUEST")):
            assert act(runtime, "alert-settings", body) == {"status": "REJECTED", "reason": reason}
        assert {group["group"]: group["threshold_percent"] for group in snapshot(runtime)["alert_settings"]["groups"]}["NVDA"] == 1.5
        assert broker.writes() == [] and runtime.db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0     # a settings change is never an order


def test_a_group_can_be_added_and_removed_and_its_members_are_then_read(tmp_path):
    from trading_system.external_alerts import add_group, remove_group
    rules = add_group(tmp_path, name="TSLA", kind="stock", move_percent=3, members=["xyz:TSLA", "TSLA-USDT-SWAP", "PF_TSLAXUSD", "TSLABUSDT"])
    assert rules["groups"]["TSLA"] == {"kind": "stock", "move_percent": 3.0, "members": ("xyz:TSLA", "TSLA-USDT-SWAP", "PF_TSLAXUSD", "TSLABUSDT")}
    watching = {(source, name) for source, name in external_store.load_watchlist(tmp_path)}
    assert {("hyperliquid", "xyz:TSLA"), ("okx", "TSLA-USDT-SWAP"), ("kraken", "PF_TSLAXUSD"), ("binance", "TSLABUSDT")} <= watching
    assert add_group(tmp_path, name="TSLA", kind="stock", move_percent=4, members=["xyz:TSLA", "TSLA-USDT-SWAP"])["groups"]["TSLA"]["move_percent"] == 4.0
    path = tmp_path / "external" / "alerts.json"
    before = path.read_text(encoding="utf-8")
    for kwargs, code in ((dict(name="tsla", kind="stock", move_percent=3, members=["xyz:AAPL"]), "INVALID_ALERT_GROUP"),
                         (dict(name="AAPL", kind="crypto", move_percent=3, members=["xyz:AAPL"]), "INVALID_ALERT_GROUP"),
                         (dict(name="AAPL", kind="stock", move_percent=3, members=[]), "INVALID_ALERT_GROUP_MEMBERS"),
                         (dict(name="AAPL", kind="stock", move_percent=3, members=["AAPL"]), "INVALID_ALERT_GROUP_MEMBERS"),
                         (dict(name="AAPL", kind="stock", move_percent=3, members=["SPX-USDT-SWAP"]), "INVALID_ALERT_GROUP_MEMBERS"),
                         (dict(name="AAPL", kind="stock", move_percent=3, members=["xyz:NVDA"]), "MEMBER_ALREADY_IN_ANOTHER_GROUP"),
                         (dict(name="AAPL", kind="stock", move_percent=0, members=["xyz:AAPL"]), "INVALID_ALERT_RULES")):
        with pytest.raises(ExternalDataError) as caught:
            add_group(tmp_path, **kwargs)
        assert caught.value.code == code and path.read_text(encoding="utf-8") == before
    assert "TSLA" not in remove_group(tmp_path, "TSLA")["groups"]
    assert ("hyperliquid", "xyz:TSLA") in {(source, name) for source, name in external_store.load_watchlist(tmp_path)}     # still recorded
    with pytest.raises(ExternalDataError):
        remove_group(tmp_path, "TSLA")


def test_the_panel_adds_and_removes_groups_and_watched_codes(tmp_path):
    from trading_system.ui import act, snapshot
    from tests.test_option_desk import system
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        saved = {"status": "EXTERNAL_SETTINGS_SAVED"}
        assert act(runtime, "alert-group-add", {"name": "TSLA", "kind": "stock", "move_percent": 3, "members": ["xyz:TSLA", "TSLA-USDT-SWAP"]}) == saved
        shown = snapshot(runtime)["alert_settings"]
        assert "TSLA" in {group["group"] for group in shown["groups"]} and {"source": "okx", "id": "TSLA-USDT-SWAP"} in shown["watching"]
        assert act(runtime, "watch-add", {"id": "xyz:AAPL"}) == saved and act(runtime, "watch-add", {"source": "kalshi", "id": "KXFED-26DEC-T4.00"}) == saved
        assert act(runtime, "watch-remove", {"source": "hyperliquid", "id": "xyz:AAPL"}) == saved
        assert act(runtime, "alert-group-remove", {"name": "TSLA"}) == saved
        for action, body, reason in (("watch-add", {"id": "SPX-USDT-SWAP"}, "SOURCE_NEEDED_FOR_THIS_ID"), ("watch-add", {}, "INVALID_REQUEST"),
                                     ("watch-add", {"id": "xyz:AAPL", "mode": "x"}, "INVALID_REQUEST"), ("alert-group-remove", {"name": "TSLA"}, "UNKNOWN_ALERT_GROUP"),
                                     ("alert-group-add", {"name": "TSLA"}, "INVALID_REQUEST"),
                                     ("alert-group-add", {"name": "X", "kind": "stock", "move_percent": 3, "members": ["xyz:NVDA"]}, "MEMBER_ALREADY_IN_ANOTHER_GROUP")):
            assert act(runtime, action, body) == {"status": "REJECTED", "reason": reason}
        assert broker.writes() == [] and runtime.db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] == 0


def test_the_commands_change_the_watchlist_and_the_groups(tmp_path, capsys):
    from trading_system import cli
    base = ["--runtime-dir", str(tmp_path / "runtime")]
    assert cli.main(base + ["ext-watch", "--add", "xyz:TSLA", "TSLA-USDT-SWAP"]) == 0
    assert {"source": "okx", "id": "TSLA-USDT-SWAP"} in json.loads(capsys.readouterr().out)["watching"]
    assert cli.main(base + ["ext-watch", "--source", "kalshi", "--add", "KXFED-26DEC-T4.00"]) == 0
    capsys.readouterr()
    assert cli.main(base + ["ext-watch", "--add", "SPX-USDT-SWAP"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "SOURCE_NEEDED_FOR_THIS_ID"
    assert cli.main(base + ["ext-alerts", "--add-group", "TSLA", "--kind", "stock", "--threshold", "3", "--members", "xyz:TSLA", "TSLA-USDT-SWAP"]) == 0
    assert "TSLA" in {group["group"] for group in json.loads(capsys.readouterr().out)["groups"]}
    assert cli.main(base + ["ext-alerts", "--remove-group", "TSLA"]) == 0
    assert "TSLA" not in {group["group"] for group in json.loads(capsys.readouterr().out)["groups"]}
    assert cli.main(base + ["ext-watch", "--remove", "xyz:TSLA"]) == 0
    assert {"source": "hyperliquid", "id": "xyz:TSLA"} not in json.loads(capsys.readouterr().out)["watching"]
