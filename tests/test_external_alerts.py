"""Offline-only: alerts on external readings while the US market is closed. Reminders only."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from trading_system import external_alerts, external_store
from trading_system.external_alerts import DEFAULT_RULES, check, last_close, load_rules
from trading_system.external_markets import ExternalDataError

SATURDAY = datetime(2026, 11, 28, 23, 50, tzinfo=timezone.utc)
CLOSE, _ = last_close(SATURDAY)                               # whatever the exchange calendar says the Friday close was


class Markets:
    """Reference candles the test controls; the current prices come in as readings."""

    def __init__(self, now=SATURDAY):
        self.now, self.references, self.requests = now, {"xyz:XYZ100": 100.0, "xyz:SP500": 100.0, "xyz:NVDA": 100.0,
                                                         "QQQBUSDT": 100.0, "SPYBUSDT": 100.0, "NVDABUSDT": 100.0}, []
        self.last_candle_ends_before_close = timedelta(0)

    def clock(self):
        return self.now

    def _candles(self, name, close):
        if name not in self.references:
            raise ExternalDataError("EXTERNAL_MARKET_NOT_FOUND")
        end = close - self.last_candle_ends_before_close
        price = self.references[name]
        return [{"start": end - timedelta(minutes=10), "open": price, "high": price, "low": price, "close": price * 0.5, "volume": 1, "trades": 1},
                {"start": end - timedelta(minutes=5), "open": price, "high": price, "low": price, "close": price, "volume": 1, "trades": 1},
                {"start": end, "open": price, "high": price * 3, "low": price, "close": price * 3, "volume": 1, "trades": 1}]      # began at the close: not used

    def hyperliquid_candles(self, name, interval, start, end):
        self.requests.append(name)
        assert interval == "5m" and end == last_close(self.now)[0]
        return self._candles(name, end)

    def binance_candles(self, name, interval, *, start, limit):
        self.requests.append(name)
        return self._candles(name, start + timedelta(minutes=30))


def reading(name, price, source=None):
    return {"source": source or ("hyperliquid" if ":" in name else "binance"), "id": name, "price": price}


def test_the_thresholds_are_the_users_and_start_from_stated_placeholders(tmp_path):
    rules = load_rules(tmp_path)
    assert rules["move_percent"] == {"xyz:XYZ100": 1.0, "xyz:SP500": 1.0} and rules["default_move_percent"] == 3.0 and rules["gap_percent"] == 1.0
    path = tmp_path / "external" / "alerts.json"
    assert json.loads(path.read_text(encoding="utf-8")) == DEFAULT_RULES
    path.write_text(json.dumps({**DEFAULT_RULES, "move_percent": {"xyz:NVDA": 0.5}, "gap_percent": 2}), encoding="utf-8")
    assert load_rules(tmp_path)["move_percent"] == {"xyz:NVDA": 0.5} and load_rules(tmp_path)["gap_percent"] == 2.0
    for bad in ({**DEFAULT_RULES, "gap_percent": 0}, {**DEFAULT_RULES, "gap_percent": "1"}, {**DEFAULT_RULES, "default_move_percent": 500},
                {**DEFAULT_RULES, "move_percent": {"xyz:NVDA": True}}, {**DEFAULT_RULES, "pairs": [["a", "a"]]}, {**DEFAULT_RULES, "pairs": "x"},
                {**DEFAULT_RULES, "enabled": "yes"}, {"enabled": True}, {**DEFAULT_RULES, "extra": 1}, []):
        path.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(ExternalDataError):
            load_rules(tmp_path)
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(ExternalDataError):
        load_rules(tmp_path)


def test_a_move_is_alerted_when_it_first_reaches_the_threshold_and_again_only_at_the_next_multiple(tmp_path):
    markets, sent = Markets(), []
    quiet = check(tmp_path, [reading("xyz:XYZ100", 100.9)], markets=markets, send=sent.append)
    assert quiet["alerts"] == [] and quiet["moves_percent"] == {"xyz:XYZ100": 0.9} and quiet["since_close"] == CLOSE.isoformat()
    first = check(tmp_path, [reading("xyz:XYZ100", 101.2)], markets=markets, send=lambda text: sent.append(text) or True)
    assert [alert["kind"] for alert in first["alerts"]] == ["MOVE"] and first["alerts"][0]["sent"] is True
    assert "xyz:XYZ100 较上个美股收盘 +1.20%" in sent[0] and "阈值 1%" in sent[0] and "不是美股价格" in sent[0]
    assert check(tmp_path, [reading("xyz:XYZ100", 101.5)], markets=markets)["alerts"] == []           # still the first step: not repeated
    assert check(tmp_path, [reading("xyz:XYZ100", 100.2)], markets=markets)["alerts"] == []           # coming back says nothing
    assert len(check(tmp_path, [reading("xyz:XYZ100", 102.1)], markets=markets)["alerts"]) == 1       # twice the threshold
    down = check(tmp_path, [reading("xyz:XYZ100", 98.7)], markets=markets)["alerts"]
    assert len(down) == 1 and "-1.30%" in down[0]["text"] and down[0]["subject"] == "xyz:XYZ100:down"
    assert markets.requests == ["xyz:XYZ100"]                                         # the reference at the close is read once and kept
    lines = [json.loads(line) for line in (tmp_path / "external" / "alerts" / "2026-11-28.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 3 and [line["sent"] for line in lines] == [True, False, False]


def test_stocks_use_the_default_threshold_and_tokens_and_crypto_are_not_alerted_on_their_own(tmp_path):
    markets = Markets()
    result = check(tmp_path, [reading("xyz:NVDA", 102.9), reading("NVDABUSDT", 110.0), reading("BTCUSDT", 99999.0),
                              reading("some-market", 0.5, "polymarket"), reading("xyz:SP500", None)], markets=markets)
    assert [alert["kind"] for alert in result["alerts"]] == ["GAP"]                    # 2.9% is under 3%; the two sources differ by 7.1 points
    assert "BTCUSDT" not in result["moves_percent"] and set(result["moves_percent"]) == {"xyz:NVDA", "NVDABUSDT"}
    assert [alert["kind"] for alert in check(tmp_path, [reading("xyz:NVDA", 103.1)], markets=markets)["alerts"]] == ["MOVE"]


def test_two_sources_that_disagree_are_alerted_as_a_gap(tmp_path):
    markets = Markets()
    result = check(tmp_path, [reading("xyz:XYZ100", 100.5), reading("QQQBUSDT", 99.3)], markets=markets)
    assert len(result["alerts"]) == 1 and result["alerts"][0]["kind"] == "GAP" and "相差 1.20 个百分点" in result["alerts"][0]["text"]
    assert check(tmp_path, [reading("xyz:XYZ100", 100.5), reading("QQQBUSDT", 99.4)], markets=markets)["alerts"] == []
    assert check(tmp_path, [reading("xyz:XYZ100", 100.5)], markets=markets)["alerts"] == []            # one side alone is no gap


def test_nothing_is_alerted_while_the_market_is_open_or_when_alerts_are_off(tmp_path):
    monday_noon = datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc)                  # 12:00 in New York, a session
    assert last_close(monday_noon)[1] is True
    assert check(tmp_path, [reading("xyz:XYZ100", 150.0)], markets=Markets(monday_noon)) == {"status": "US_MARKET_OPEN", "alerts": []}
    after = datetime(2026, 11, 30, 21, 30, tzinfo=timezone.utc)                       # after that day's close
    closed, open_now = last_close(after)
    assert open_now is False and closed.date().isoformat() == "2026-11-30" and closed > CLOSE
    path = tmp_path / "external" / "alerts.json"
    path.write_text(json.dumps({**DEFAULT_RULES, "enabled": False}), encoding="utf-8")
    assert check(tmp_path, [reading("xyz:XYZ100", 150.0)], markets=Markets()) == {"status": "ALERTS_OFF", "alerts": []}


def test_an_instrument_without_a_price_at_the_close_is_left_out_not_estimated(tmp_path):
    markets = Markets()
    markets.last_candle_ends_before_close = timedelta(minutes=40)                     # its last candle ended long before the close
    result = check(tmp_path, [reading("xyz:XYZ100", 130.0), reading("xyz:UNKNOWN", 5.0)], markets=markets)
    assert result["alerts"] == [] and result["moves_percent"] == {}
    assert result["skipped"] == [{"id": "xyz:XYZ100", "code": "NO_REFERENCE_AT_THE_CLOSE"}, {"id": "xyz:UNKNOWN", "code": "EXTERNAL_MARKET_NOT_FOUND"}]


def test_a_new_close_starts_afresh(tmp_path):
    markets = Markets()
    assert len(check(tmp_path, [reading("xyz:XYZ100", 101.2)], markets=markets)["alerts"]) == 1
    later = Markets(datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc))                # after Monday's close
    later.references["xyz:XYZ100"] = 110.0
    result = check(tmp_path, [reading("xyz:XYZ100", 111.5)], markets=later)
    assert len(result["alerts"]) == 1 and "+1.36%" in result["alerts"][0]["text"] and later.requests == ["xyz:XYZ100"]


def test_an_alert_is_recorded_even_when_the_phone_cannot_be_reached(tmp_path):
    def broken(text):
        raise RuntimeError("no network")
    result = check(tmp_path, [reading("xyz:XYZ100", 101.2)], markets=Markets(), send=broken)
    assert result["alerts"][0]["sent"] is False
    assert (tmp_path / "external" / "alerts" / "2026-11-28.jsonl").read_text(encoding="utf-8").count("\n") == 1


def test_the_alert_check_can_never_cost_a_snapshot(tmp_path):
    from tests.test_external_markets import reader
    markets, service = reader()
    result = external_store.snapshot(tmp_path, markets=markets)
    assert result["status"] == "EXTERNAL_SNAPSHOT_SAVED" and result["read"] == 7 and result["alerts"]["status"] in ("ALERTS_CHECKED", "ALERT_CHECK_FAILED")
    (tmp_path / "external" / "alerts.json").write_text("{broken", encoding="utf-8")
    markets, service = reader()
    result = external_store.snapshot(tmp_path, markets=markets)
    assert result["status"] == "EXTERNAL_SNAPSHOT_SAVED" and result["read"] == 7
    assert result["alerts"] == {"status": "ALERT_CHECK_FAILED", "code": "INVALID_ALERT_RULES", "alerts": []}
    assert external_store._telegram() is None                                         # notices are not set up in tests
