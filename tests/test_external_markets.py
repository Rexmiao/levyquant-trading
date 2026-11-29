"""Offline-only: read-only readings from other markets, with a fake transport. No test touches the network."""
from datetime import datetime, timedelta, timezone
import json

import pytest

from trading_system import cli, external_store
from trading_system.external_markets import (BINANCE, HYPERLIQUID, KALSHI, POLYMARKET, ExternalDataError, ExternalMarkets, _http,
                                             _permitted)

NOW = datetime(2026, 11, 28, 23, 50, tzinfo=timezone.utc)                # a Saturday
HL = "https://api.hyperliquid.xyz/info"
BN = "https://data-api.binance.vision/api/v3/"
PM = "https://gamma-api.polymarket.com/markets?"
KA = "https://api.elections.kalshi.com/trade-api/v2/markets"
SLUG = "will-the-fed-increase-interest-rates-by-25-bps-after-the-december-2026-meeting"


def ms(moment):
    return int(moment.timestamp() * 1000)


def hl_markets():
    return [{"universe": [{"name": "xyz:XYZ100", "maxLeverage": 30}, {"name": "xyz:SP500", "maxLeverage": 50},
                          {"name": "xyz:NVDA", "maxLeverage": 10}, {"name": "xyz:OLD", "isDelisted": True}, {"name": "weird name"}]},
            [{"markPx": "26642.0", "oraclePx": "26646.0", "midPx": "26638.5", "funding": "0.00000625", "openInterest": "13761.1132",
              "dayNtlVlm": "94578291.47", "prevDayPx": "26706.0"},
             {"markPx": "7291.1", "oraclePx": "7291.5", "midPx": None, "funding": "-0.000001", "openInterest": "60000", "dayNtlVlm": "53533058"},
             {"markPx": "148.2", "oraclePx": "148.19", "funding": "0.000013", "openInterest": "2428330.7", "dayNtlVlm": "40696142"},
             {"markPx": "1"}, {"markPx": "1"}]]


def kline(start, close="148.3", trades=40):
    return [ms(start), "148.0", "149.0", "147.5", close, "1200.5", ms(start) + 3599999, "178000.1", trades, "600", "89000", "0"]


class Service:
    """Answers the exact requests the module makes, and remembers them."""

    def __init__(self):
        self.calls, self.fail = [], {}
        self.klines = [kline(NOW.replace(minute=0) - timedelta(hours=offset)) for offset in range(5, -1, -1)]     # the last one is still forming
        self.hl_candles = [{"t": ms(NOW.replace(minute=0) - timedelta(hours=offset)), "T": 0, "s": "xyz:NVDA", "i": "1h", "o": "148.0",
                            "h": "149.0", "l": "147.0", "c": "148.3", "v": "900", "n": 12} for offset in range(3, 0, -1)]
        self.markets = hl_markets()
        self.polymarket = {"slug": SLUG, "question": "Will the Fed increase interest rates by 25 bps after the December 2026 meeting?",
                           "outcomes": '["Yes", "No"]', "outcomePrices": '["0.945", "0.055"]', "bestBid": 0.94, "bestAsk": 0.95,
                           "volume24hr": 116225.4, "liquidityNum": 90000.0, "endDate": "2026-12-09T23:59:00Z", "closed": False}
        self.kalshi = [{"ticker": f"KXFED-26DEC-T{strike}", "title": f"Upper bound above {strike}%?", "yes_bid_dollars": bid,
                        "yes_ask_dollars": ask, "last_price_dollars": ask, "volume_24h_fp": "9505.19", "open_interest_fp": "120000.00",
                        "close_time": "2026-12-09T18:55:00Z", "status": "active"}
                       for strike, bid, ask in (("4.25", "0.0300", "0.0400"), ("4.00", "0.9500", "0.9600"))]
        self.cursor = ""
        hour = NOW.replace(minute=0)
        # Newest first, as the service gives them; the newest is still forming (last field "0").
        self.okx_candles = [[str(ms(hour - timedelta(hours=offset))), "148.0", "149.0", "147.5", "148.3", "900", "900", "133000", "0" if offset == 0 else "1"]
                            for offset in range(0, 4)]
        self.kraken_candles = [{"time": ms(hour - timedelta(hours=offset)), "open": "148.0", "high": "149.0", "low": "147.5", "close": "148.3",
                                "volume": "131.05"} for offset in range(3, 0, -1)]
        self.kraken_last, self.kraken_suspended = "2026-11-28T23:49:30.944249120Z", False

    def __call__(self, method, url, body):
        self.calls.append((method, url, body))
        for fragment, code in self.fail.items():
            if fragment in url or (body and fragment in json.dumps(body)):
                raise ExternalDataError(code)
        if url == HL:
            if body["type"] == "perpDexs":
                return [None, {"name": "xyz", "fullName": "XYZ"}, {"name": "io", "fullName": "EntropyIO"}, {"name": "Bad Name"}]
            if body["type"] == "metaAndAssetCtxs":
                return self.markets if body["dex"] == "xyz" else [{"universe": [{"name": "io:NVDA"}]}, [{"markPx": "148.37", "dayNtlVlm": "6033476"}]]
            return [row for row in self.hl_candles if body["req"]["startTime"] <= row["t"] <= body["req"]["endTime"]]
        if url.startswith(BN + "klines"):
            start = int(url.split("startTime=")[1]) if "startTime=" in url else 0
            return [row for row in self.klines if row[0] >= start]
        if url.startswith(BN + "ticker/24hr"):
            symbol = url.split("symbol=")[1]
            return {"symbol": symbol, "lastPrice": "648.00000000", "bidPrice": "647.96000000", "askPrice": "648.00000000",
                    "quoteVolume": "681326.35", "count": 4822, "closeTime": ms(NOW) - 30000}
        if url.startswith("https://www.okx.com/api/v5/market/ticker"):
            name = url.split("instId=")[1]
            return {"code": "0", "data": [{"instId": name, "last": "148.11", "bidPx": "148.10", "askPx": "148.12", "volCcy24h": "523500.5",
                                           "vol24h": "523500.5", "ts": str(ms(NOW) - 1000)}]}
        if url.startswith("https://www.okx.com/api/v5/market/history-candles"):
            return {"code": "0", "data": self.okx_candles}
        if url.startswith("https://futures.kraken.com/derivatives/api/v3/tickers/"):
            name = url.rsplit("/", 1)[1]
            return {"result": "success", "ticker": {"symbol": name, "last": 147.98, "lastTime": self.kraken_last, "markPrice": 148.05,
                                                    "bid": 147.99, "ask": 148.04, "volumeQuote": 1132660.4, "openInterest": 31322.8,
                                                    "fundingRate": 1.12, "relativeFundingRate": 0.00001, "suspended": self.kraken_suspended}}
        if url.startswith("https://futures.kraken.com/api/charts/"):
            return {"candles": self.kraken_candles, "more_candles": False}
        if url.startswith(PM + "slug="):
            return [self.polymarket] if url.endswith(self.polymarket["slug"]) else []
        if url.startswith(PM):
            return [self.polymarket, {"slug": "another-market", "question": "Will it rain?", "outcomes": '["Yes","No"]',
                                      "outcomePrices": '["0.5","0.5"]', "volume24hr": 5.0}, {"slug": "BROKEN ROW"}]
        if url.startswith(KA + "/"):
            found = [row for row in self.kalshi if url.endswith("/" + row["ticker"])]
            return {"market": found[0]} if found else {"error": "not found"}
        if url.startswith(KA + "?"):
            return {"markets": self.kalshi, "cursor": self.cursor}
        raise AssertionError("a request this module should never make: " + url)


def reader(service=None):
    service = service or Service()
    return ExternalMarkets(fetch=service, clock=lambda: NOW), service


def refused(code, function, *args, **kwargs):
    with pytest.raises(ExternalDataError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code


# ---- what can be asked at all ----------------------------------------------------------------------------

@pytest.mark.parametrize("method,url,body", [
    ("GET", BN + "klines?symbol=NVDABUSDT&interval=1h&limit=1000", None),
    ("GET", BN + "klines?symbol=BTCUSDT&interval=5m&limit=10&startTime=1795908600000", None),
    ("GET", BN + "ticker/24hr?symbol=QQQBUSDT", None), ("GET", PM + "slug=" + SLUG, None),
    ("GET", PM + "limit=100&offset=200&closed=false&order=volume24hr&ascending=false", None),
    ("GET", "https://www.okx.com/api/v5/market/ticker?instId=NVDA-USDT-SWAP", None),
    ("GET", "https://www.okx.com/api/v5/market/history-candles?instId=QQQ-USDT-SWAP&bar=1H&limit=100&after=1795908600000", None),
    ("GET", "https://futures.kraken.com/derivatives/api/v3/tickers/PF_NVDAXUSD", None),
    ("GET", "https://futures.kraken.com/api/charts/v1/trade/PF_QQQXUSD/1h?from=1795900000&to=1795910000", None),
    ("GET", KA + "/KXFED-26DEC-T4.00", None), ("GET", KA + "?limit=1000&status=open&series_ticker=KXFED", None),
    ("GET", KA + "?limit=1000&event_ticker=KXFED-26DEC", None),
    ("POST", HL, {"type": "perpDexs"}), ("POST", HL, {"type": "metaAndAssetCtxs", "dex": "xyz"}),
    ("POST", HL, {"type": "candleSnapshot", "req": {"coin": "xyz:NVDA", "interval": "1h", "startTime": 1, "endTime": 2}})])
def test_the_read_requests_this_module_makes_are_permitted(method, url, body):
    assert _permitted(method, url, body)


@pytest.mark.parametrize("method,url,body", [
    ("GET", "https://api.binance.com/api/v3/klines?symbol=NVDABUSDT&interval=1h&limit=10", None),          # the main host: never
    ("GET", "https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT", None),
    ("GET", "http://data-api.binance.vision/api/v3/ticker/24hr?symbol=QQQBUSDT", None),                    # not HTTPS
    ("GET", BN + "klines?symbol=DOGEUSDT&interval=1h&limit=10", None), ("GET", BN + "klines?symbol=NVDABUSDT&interval=1s&limit=10", None),
    ("GET", BN + "ticker/24hr?symbol=QQQBUSDT&signature=abc", None), ("GET", BN + "account", None), ("GET", BN + "order?symbol=QQQBUSDT", None),
    ("POST", BN + "order", {"symbol": "NVDABUSDT"}), ("DELETE", BN + "ticker/24hr?symbol=QQQBUSDT", None),
    ("GET", BN + "klines?symbol=NVDABUSDT&interval=1h&limit=10@evil.example", None),
    ("GET", "https://data-api.binance.vision.evil.example/api/v3/ticker/24hr?symbol=QQQBUSDT", None),
    ("GET", "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT-SWAP", None), ("GET", "https://www.okx.com/api/v5/account/balance", None),
    ("POST", "https://www.okx.com/api/v5/trade/order", {"instId": "NVDA-USDT-SWAP"}), ("GET", "https://www.okx.com/api/v5/market/ticker?instId=NVDA-USDT-SWAP&x=1", None),
    ("GET", "https://www.okx.com/api/v5/market/history-candles?instId=NVDA-USDT-SWAP&bar=1s&limit=100", None),
    ("GET", "https://futures.kraken.com/derivatives/api/v3/tickers/PF_XBTUSD", None), ("GET", "https://futures.kraken.com/derivatives/api/v3/accounts", None),
    ("POST", "https://futures.kraken.com/derivatives/api/v3/sendorder", {"symbol": "PF_NVDAXUSD"}),
    ("GET", "https://futures.kraken.com/api/charts/v1/trade/PF_NVDAXUSD/1h?from=1&to=2&x=3", None),
    ("GET", PM + "slug=../../x", None), ("GET", PM + "slug=abc&closed=true", None), ("GET", "https://clob.polymarket.com/order", None),
    ("GET", KA + "/../portfolio/balance", None), ("GET", "https://api.elections.kalshi.com/trade-api/v2/portfolio/orders", None),
    ("GET", KA + "?limit=10&status=open&series_ticker=KX FED", None), ("POST", KA, {"ticker": "KXFED"}),
    ("POST", HL, {"type": "clearinghouseState", "user": "0xabc"}), ("POST", HL, {"type": "metaAndAssetCtxs", "dex": "xyz", "user": "0x1"}),
    ("POST", HL, {"type": "metaAndAssetCtxs", "dex": "X Y"}), ("POST", "https://api.hyperliquid.xyz/exchange", {"type": "perpDexs"}),
    ("POST", HL, {"type": "candleSnapshot", "req": {"coin": "xyz:NVDA", "interval": "1h", "startTime": 1, "endTime": 2, "x": 1}}),
    ("POST", HL, {"type": "candleSnapshot", "req": {"coin": "BTC", "interval": "1h", "startTime": 1, "endTime": 2}}),
    ("POST", HL, None), ("GET", HL, None), ("GET", "file:///C:/Windows/win.ini", None)])
def test_nothing_else_can_be_requested_and_nothing_is_sent_when_refused(method, url, body):
    assert not _permitted(method, url, body)
    markets, service = reader()
    refused("EXTERNAL_REQUEST_REFUSED", markets._read, method, url, body)
    assert service.calls == [] and markets.requests == 0


def test_the_real_transport_is_never_reached_in_tests_and_carries_no_credentials():
    with pytest.raises(AssertionError, match="network connection"):                              # the test suite forbids connections
        _http("GET", BN + "ticker/24hr?symbol=QQQBUSDT", None)
    import inspect
    from trading_system import external_markets
    # The one function that builds a request, and the class that calls it: no credential is named in either.
    source = (inspect.getsource(external_markets._http) + inspect.getsource(external_markets.ExternalMarkets)).casefold()
    assert "headers = {\"user-agent\": client_name, \"accept\": \"application/json\"}" in source
    for word in ("authorization", "x-mbx-apikey", "api_key", "apikey", "secret", "cookie", "private_key", "signature"):
        assert word not in source, word


# ---- Hyperliquid -------------------------------------------------------------------------------------------

def test_an_index_perpetual_is_read_with_its_funding_and_open_interest():
    markets, service = reader()
    row = markets.reading(HYPERLIQUID, "xyz:XYZ100")
    assert (row["price"], row["reference_price"], row["funding_rate"], row["open_interest"], row["max_leverage"]) == (
        26642.0, 26646.0, 6.25e-06, 13761.1132, 30)
    assert row["observed_at"] == NOW and round(row["volume_24h_usd"]) == 94578291
    assert [item["id"] for item in markets.hyperliquid_markets("xyz")] == ["xyz:XYZ100", "xyz:SP500", "xyz:NVDA"]     # delisted and odd names left out
    assert markets.hyperliquid_venues() == ["xyz", "io"]
    refused("EXTERNAL_MARKET_NOT_FOUND", markets.reading, HYPERLIQUID, "xyz:QQQ")
    for bad in ("XYZ100", "xyz:", "xyz:nvda", "xyz:NVDA;drop", 7, None):
        refused("INVALID_EXTERNAL_ID", markets.reading, HYPERLIQUID, bad)


@pytest.mark.parametrize("change,code", [({"markPx": "abc"}, "EXTERNAL_FIELD_INVALID"), ({"markPx": "-1"}, "EXTERNAL_FIELD_INVALID"),
    ({"markPx": None}, "EXTERNAL_FIELD_INVALID"), ({"markPx": True}, "EXTERNAL_FIELD_INVALID"), ({"funding": "NaN"}, "EXTERNAL_FIELD_INVALID"),
    ({"openInterest": float("inf")}, "EXTERNAL_FIELD_INVALID"), ({"dayNtlVlm": "1_000"}, "EXTERNAL_FIELD_INVALID")])
def test_a_number_that_is_not_a_plain_finite_number_fails_the_read(change, code):
    markets, service = reader()
    service.markets[1][0].update(change)
    refused(code, markets.reading, HYPERLIQUID, "xyz:XYZ100")


def test_a_malformed_answer_fails_the_read_instead_of_being_guessed_at():
    for broken in ([], {"universe": []}, [{"universe": [{"name": "xyz:NVDA"}]}, []], [{"universe": "x"}, []],
                   [{"universe": [{"name": "xyz:NVDA"}, {"name": "xyz:NVDA"}]}, [{"markPx": "1"}, {"markPx": "1"}]]):
        markets, service = reader()
        service.markets = broken
        refused("EXTERNAL_RESPONSE_INVALID", markets.hyperliquid_markets, "xyz")


def test_candles_must_be_about_the_contract_asked_for_and_in_order():
    markets, service = reader()
    candles = markets.hyperliquid_candles("xyz:NVDA", "1h", NOW - timedelta(days=1), NOW)
    assert len(candles) == 3 and candles[0]["start"] < candles[-1]["start"] and candles[0]["close"] == 148.3 and candles[0]["trades"] == 12
    service.hl_candles[1]["s"] = "xyz:TSLA"
    refused("EXTERNAL_RESPONSE_INVALID", markets.hyperliquid_candles, "xyz:NVDA", "1h", NOW - timedelta(days=1), NOW)
    service.hl_candles[1]["s"] = "xyz:NVDA"
    service.hl_candles[1]["h"] = "100"                                                # a high below the open
    refused("EXTERNAL_CANDLE_INVALID", markets.hyperliquid_candles, "xyz:NVDA", "1h", NOW - timedelta(days=1), NOW)
    service.hl_candles[1]["h"] = "149.0"
    service.hl_candles.reverse()
    refused("EXTERNAL_CANDLES_OUT_OF_ORDER", markets.hyperliquid_candles, "xyz:NVDA", "1h", NOW - timedelta(days=1), NOW)


# ---- Binance, Polymarket, Kalshi --------------------------------------------------------------------------

def test_a_stock_token_is_read_from_the_market_data_host_only():
    markets, service = reader()
    row = markets.reading(BINANCE, "QQQBUSDT")
    assert (row["price"], row["bid"], row["ask"], row["trades_24h"]) == (648.0, 647.96, 648.0, 4822)
    assert all(call[1].startswith("https://data-api.binance.vision/") for call in service.calls)
    for bad in ("DOGEUSDT", "qqqbusdt", "QQQBUSDT&x=1", "NVDAUSDT", None):
        refused("INVALID_EXTERNAL_ID", markets.reading, BINANCE, bad)
    assert len(markets.binance_candles("NVDABUSDT", "1h")) == 6
    refused("INVALID_EXTERNAL_ID", markets.binance_candles, "NVDABUSDT", "1h", limit=5000)


def test_an_event_market_is_read_as_probabilities():
    markets, service = reader()
    row = markets.reading(POLYMARKET, SLUG)
    assert row["probabilities"] == {"Yes": 0.945, "No": 0.055} and row["price"] == 0.945 and row["bid"] == 0.94
    assert "25 bps" in row["question"] and row["closes_at"] == "2026-12-09T23:59:00Z"
    assert [item["id"] for item in markets.polymarket_most_traded(limit=100)] == [SLUG, "another-market"]      # the broken row is left out
    refused("EXTERNAL_MARKET_NOT_FOUND", markets.reading, POLYMARKET, "some-other-market")
    refused("INVALID_EXTERNAL_ID", markets.reading, POLYMARKET, "Bad Slug")
    service.polymarket["outcomePrices"] = '["1.5", "0.055"]'
    refused("EXTERNAL_FIELD_INVALID", markets.reading, POLYMARKET, SLUG)
    service.polymarket["outcomePrices"] = '["0.945"]'
    refused("EXTERNAL_RESPONSE_INVALID", markets.reading, POLYMARKET, SLUG)
    service.polymarket.update(outcomePrices='["0.945", "0.055"]', question="Rate\x00 hike?\x1b[31m" + "x" * 900)
    assert len(markets.reading(POLYMARKET, SLUG)["question"]) == 300 and "\x1b" not in markets.reading(POLYMARKET, SLUG)["question"]


def test_a_kalshi_event_is_listed_whole_or_not_at_all():
    markets, service = reader()
    row = markets.reading(KALSHI, "KXFED-26DEC-T4.00")
    assert (row["bid"], row["ask"], row["price"], row["status"]) == (0.95, 0.96, 0.96, "active")
    assert [item["id"] for item in markets.kalshi_series("KXFED-26DEC")] == ["KXFED-26DEC-T4.00", "KXFED-26DEC-T4.25"]
    assert "event_ticker=KXFED-26DEC" in service.calls[-1][1]
    markets.kalshi_series("KXFED")
    assert "series_ticker=KXFED" in service.calls[-1][1]
    service.cursor = "more"                                                           # the service says the list goes on
    refused("EXTERNAL_LIST_INCOMPLETE", markets.kalshi_series, "KXFED")
    refused("EXTERNAL_MARKET_NOT_FOUND", markets.reading, KALSHI, "KXFED-26DEC-T9.99")
    refused("INVALID_EXTERNAL_ID", markets.kalshi_series, "kx fed")
    service.cursor, service.kalshi[0]["yes_ask_dollars"] = "", "1.2000"
    refused("EXTERNAL_FIELD_INVALID", markets.kalshi_series, "KXFED-26DEC")
    refused("INVALID_EXTERNAL_SOURCE", markets.reading, "nasdaq", "NVDA")


# ---- the local store ---------------------------------------------------------------------------------------

def test_a_snapshot_reads_the_watchlist_once_and_appends_every_reading_and_every_failure(tmp_path):
    markets, service = reader()
    first = external_store.snapshot(tmp_path, markets=markets)
    assert first["status"] == "EXTERNAL_SNAPSHOT_SAVED" and first["read"] == 14 and first["failed"] == []
    assert first["orders_submitted"] is False and first["account_queries"] is False
    assert sum(1 for call in service.calls if call[2] and call[2].get("type") == "metaAndAssetCtxs") == 2      # one request per venue, not per contract
    assert json.loads((tmp_path / "external" / "watchlist.json").read_text(encoding="utf-8")) == external_store.DEFAULT_WATCHLIST
    service.fail = {"SPYBUSDT": "EXTERNAL_RATE_LIMITED"}
    second = external_store.snapshot(tmp_path, markets=markets)
    assert second["read"] == 13 and second["failed"] == [{"source": "binance", "id": "SPYBUSDT", "code": "EXTERNAL_RATE_LIMITED"}]
    lines = [json.loads(line) for line in (tmp_path / "external" / "snapshots" / "2026-11-28.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 28 and [line for line in lines if line.get("failed")] == [
        {"source": "binance", "id": "SPYBUSDT", "observed_at": "2026-11-28T23:50:00Z", "failed": "EXTERNAL_RATE_LIMITED"}]
    assert lines[0]["id"] == "xyz:XYZ100" and lines[0]["price"] == 26642.0 and lines[0]["observed_at"] == "2026-11-28T23:50:00Z"


def test_the_watchlist_is_the_users_and_a_malformed_one_reads_nothing(tmp_path):
    folder = tmp_path / "external"
    folder.mkdir()
    (folder / "watchlist.json").write_text(json.dumps({"polymarket": [SLUG], "kalshi": ["KXFED-26DEC-T4.00"], "hyperliquid": ["xyz:QQQ"]}), encoding="utf-8")
    markets, service = reader()
    result = external_store.snapshot(tmp_path, markets=markets)
    assert result["read"] == 2 and result["failed"] == [{"source": "hyperliquid", "id": "xyz:QQQ", "code": "EXTERNAL_MARKET_NOT_FOUND"}]
    assert [row["id"] for row in result["readings"]] == [SLUG, "KXFED-26DEC-T4.00"]
    for bad in ('{"nasdaq": ["NVDA"]}', '{"binance": "NVDABUSDT"}', '{"binance": ["A", "A"]}', "[]", "not json",
                json.dumps({"polymarket": ["m%d" % index for index in range(61)]})):
        (folder / "watchlist.json").write_text(bad, encoding="utf-8")
        markets, service = reader()
        with pytest.raises(ExternalDataError):
            external_store.snapshot(tmp_path, markets=markets)
        assert service.calls == []
    (folder / "watchlist.json").write_text('{"binance": ["DOGEUSDT"]}', encoding="utf-8")
    markets, service = reader()
    result = external_store.snapshot(tmp_path, markets=markets)
    assert result["status"] == "EXTERNAL_SNAPSHOT_FAILED" and result["failed"][0]["code"] == "INVALID_EXTERNAL_ID" and service.calls == []


def test_history_is_saved_without_the_candle_that_is_still_forming_and_reads_back_the_same(tmp_path):
    markets, service = reader()
    result = external_store.download_history(tmp_path, source="binance", identifier="NVDABUSDT", interval="1h", days=30, markets=markets)
    assert result["status"] == "EXTERNAL_HISTORY_SAVED" and result["rows"] == 5 and result["complete"] is True and result["gaps"] == 0
    saved = external_store.load_history(tmp_path, "binance", "NVDABUSDT", "1h")
    assert len(saved) == 5 and saved[-1]["start"] == NOW.replace(minute=0) - timedelta(hours=1) and saved[0]["close"] == 148.3
    manifest = json.loads((tmp_path / "external" / "history" / "binance" / "NVDABUSDT_1h.json").read_text(encoding="utf-8"))
    assert manifest["sha256"] == result["sha256"] and "not prices of the stock itself" in manifest["what_this_is"]
    perp = external_store.download_history(tmp_path, source="hyperliquid", identifier="xyz:NVDA", interval="1h", days=2, markets=markets)
    assert perp["status"] == "EXTERNAL_HISTORY_SAVED" and perp["rows"] == 3
    assert (tmp_path / "external" / "history" / "hyperliquid" / "xyz_NVDA_1h.csv").is_file()
    for kwargs, code in (({"source": "polymarket", "identifier": SLUG}, "INVALID_EXTERNAL_ID"), ({"source": "binance", "identifier": "../x"}, "INVALID_EXTERNAL_ID"),
                         ({"source": "binance", "identifier": "DOGEUSDT"}, "INVALID_EXTERNAL_ID"), ({"source": "binance", "identifier": "NVDABUSDT", "days": 0}, "INVALID_EXTERNAL_ID")):
        assert external_store.download_history(tmp_path, markets=markets, **kwargs)["code"] == code
    with pytest.raises(ExternalDataError):
        external_store.load_history(tmp_path, "binance", "QQQBUSDT", "1h")


def test_a_download_that_fails_or_contradicts_itself_saves_nothing(tmp_path):
    markets, service = reader()
    service.fail = {"klines": "EXTERNAL_UNREACHABLE"}
    assert external_store.download_history(tmp_path, source="binance", identifier="NVDABUSDT", markets=markets)["code"] == "EXTERNAL_UNREACHABLE"
    assert not (tmp_path / "external" / "history").exists()
    markets, service = reader()
    service.klines = []
    assert external_store.download_history(tmp_path, source="binance", identifier="NVDABUSDT", markets=markets)["code"] == "NO_HISTORY_RETURNED"


def test_a_long_history_is_joined_from_pages_without_losing_or_repeating_a_candle(tmp_path):
    service = Service()
    service.klines = [kline(NOW.replace(minute=0) - timedelta(hours=offset)) for offset in range(1500, -1, -1)]
    answer = service.__call__

    class Paged(Service):
        def __call__(self, method, url, body):
            rows = Service.__call__(self, method, url, body)
            return rows[:1000] if "klines" in url else rows                          # the service gives at most 1000 candles a request
    service.__class__ = Paged
    markets = ExternalMarkets(fetch=service, clock=lambda: NOW)
    result = external_store.download_history(tmp_path, source="binance", identifier="NVDABUSDT", days=90, markets=markets)
    assert result["status"] == "EXTERNAL_HISTORY_SAVED" and result["rows"] == 1500 and result["gaps"] == 0 and result["requests"] == 2
    saved = external_store.load_history(tmp_path, "binance", "NVDABUSDT", "1h")
    assert len({row["start"] for row in saved}) == 1500 and saved[-1]["start"] - saved[0]["start"] == timedelta(hours=1499)
    capped = external_store.download_history(tmp_path, source="binance", identifier="NVDABUSDT", days=90, markets=markets, max_requests=1)
    assert capped["rows"] == 1000 and capped["complete"] is False                     # said plainly when the download did not reach the present

def test_find_looks_across_venues_and_orders_by_what_trades(tmp_path):
    markets, service = reader()
    found = external_store.find(source="hyperliquid", query="nvda", markets=markets)
    assert found["status"] == "EXTERNAL_FOUND" and [row["id"] for row in found["results"]] == ["xyz:NVDA", "io:NVDA"]      # the busier one first
    fed = external_store.find(source="polymarket", query="fed", markets=reader()[0])
    assert fed["found"] == 3 and fed["results"][0]["price"] == 0.945                  # the same market on each of three pages of the fake
    assert [row["id"] for row in external_store.find(source="kalshi", query="kxfed-26dec", markets=reader()[0])["results"]] == [
        "KXFED-26DEC-T4.00", "KXFED-26DEC-T4.25"]
    assert [row["id"] for row in external_store.find(source="binance", query="qqq", markets=reader()[0])["results"]] == ["QQQBUSDT", "TQQQBUSDT", "SQQQBUSDT"]
    assert external_store.find(source="polymarket", query="x" * 80, markets=reader()[0])["code"] == "INVALID_EXTERNAL_QUERY"
    assert external_store.quote(source="kalshi", identifier="nope", markets=reader()[0])["code"] == "INVALID_EXTERNAL_ID"


def test_collecting_repeats_the_snapshot_and_stops_cleanly(tmp_path, capsys):
    markets, service = reader()
    waits = []
    result = external_store.collect(tmp_path, every=300, rounds=3, markets=markets, sleeper=waits.append)
    assert result["rounds"] == 3 and waits == [300, 300] and result["last"]["read"] == 14
    assert len(capsys.readouterr().out.strip().splitlines()) == 3

    def interrupted(seconds):
        raise KeyboardInterrupt
    assert external_store.collect(tmp_path, every=300, markets=markets, sleeper=interrupted)["rounds"] == 1
    for bad in (5, 0, 1.5, "60", 10 ** 6):
        with pytest.raises(ExternalDataError):
            external_store.collect(tmp_path, every=bad, rounds=1, markets=markets)


def test_the_commands_fail_plainly_when_nothing_can_be_reached(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("TRADING_RUNTIME_DIR", raising=False)
    from trading_system import external_markets

    def down(method, url, body):
        raise ExternalDataError("EXTERNAL_UNREACHABLE")
    monkeypatch.setattr(external_markets, "_http", down)
    assert cli.main(["ext-quote", "--source", "binance", "--id", "QQQBUSDT"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "EXTERNAL_UNREACHABLE"
    assert cli.main(["ext-snapshot"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "FAILED"
    assert cli.main(["--runtime-dir", str(tmp_path / "runtime"), "ext-history", "--source", "binance", "--id", "DOGEUSDT"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "INVALID_EXTERNAL_ID"


def test_the_panel_shows_the_newest_saved_reading_of_each_instrument_with_its_age_and_never_fetches(tmp_path):
    markets, service = reader()
    external_store.snapshot(tmp_path, markets=markets)
    service.fail = {"SPYBUSDT": "EXTERNAL_RATE_LIMITED"}
    later = ExternalMarkets(fetch=service, clock=lambda: NOW + timedelta(minutes=5))
    external_store.snapshot(tmp_path, markets=later)
    calls = len(service.calls)
    path = tmp_path / "external" / "snapshots" / "2026-11-28.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "not json\n{\"source\": 5}\n", encoding="utf-8")       # damaged lines are skipped
    rows = external_store.latest_readings(tmp_path, now=NOW + timedelta(minutes=30))
    assert len(service.calls) == calls and len(rows) == 14
    by_id = {row["id"]: row for row in rows}
    assert by_id["xyz:XYZ100"]["price"] == 26642.0 and by_id["xyz:XYZ100"]["age_seconds"] == 1500 and "funding_rate" in by_id["xyz:XYZ100"]
    assert by_id["SPYBUSDT"] == {"source": "binance", "id": "SPYBUSDT", "observed_at": "2026-11-28T23:55:00Z", "age_seconds": 1500,
                                 "failed": "EXTERNAL_RATE_LIMITED"}                    # the earlier good value is not put in its place
    assert external_store.latest_readings(tmp_path / "nothing-here", now=NOW) == []


# ---- OKX and Kraken ------------------------------------------------------------------------------------------

def test_a_perpetual_on_okx_is_read_with_its_volume_in_dollars_and_the_time_said_to_be_the_tickers():
    from trading_system.external_markets import KRAKEN, OKX
    markets, service = reader()
    row = markets.reading(OKX, "NVDA-USDT-SWAP")
    assert (row["price"], row["bid"], row["ask"]) == (148.11, 148.10, 148.12) and row["volume_24h_usd"] == pytest.approx(523500.5 * 148.11)
    assert row["venue_time"] == NOW - timedelta(seconds=1) and row["venue_time_is"] == "ticker"        # not the time of the last trade
    candles = markets.okx_candles("NVDA-USDT-SWAP", "1h", before=NOW)
    assert len(candles) == 3 and candles[0]["start"] < candles[-1]["start"] and candles[-1]["volume"] == 900.0      # the forming one is left out
    for bad in ("BTC-USDT-SWAP", "NVDA-USDT", "nvda-usdt-swap", None):
        refused("INVALID_EXTERNAL_ID", markets.reading, OKX, bad)
    service.fail = {"okx.com": "EXTERNAL_RATE_LIMITED"}
    refused("EXTERNAL_RATE_LIMITED", markets.reading, OKX, "NVDA-USDT-SWAP")


def test_a_perpetual_on_kraken_is_read_with_the_time_of_its_last_trade():
    from trading_system.external_markets import KRAKEN
    markets, service = reader()
    row = markets.reading(KRAKEN, "PF_NVDAXUSD")
    assert (row["price"], row["reference_price"], row["funding_rate"], row["open_interest"]) == (147.98, 148.05, 0.00001, 31322.8)
    assert row["venue_time"] == datetime(2026, 11, 28, 23, 49, 30, 944249, tzinfo=timezone.utc) and row["venue_time_is"] == "last trade"
    assert round(row["volume_24h_usd"]) == 1132660
    candles, more = markets.kraken_candles("PF_NVDAXUSD", "1h", NOW - timedelta(hours=4), NOW)
    assert len(candles) == 3 and more is False and candles[0]["close"] == 148.3
    service.kraken_suspended = True
    refused("EXTERNAL_MARKET_SUSPENDED", markets.reading, KRAKEN, "PF_NVDAXUSD")
    service.kraken_suspended, service.kraken_last = False, "not a time"
    refused("EXTERNAL_FIELD_INVALID", markets.reading, KRAKEN, "PF_NVDAXUSD")
    refused("INVALID_EXTERNAL_ID", markets.reading, KRAKEN, "PF_XBTUSD")


def test_history_from_a_service_that_pages_backwards_is_joined_oldest_first(tmp_path):
    markets, service = reader()
    hour = NOW.replace(minute=0)
    every = [[str(ms(hour - timedelta(hours=offset))), "148.0", "149.0", "147.5", "148.3", "900", "900", "133000", "0" if offset == 0 else "1"]
             for offset in range(0, 251)]
    original = Service.__call__

    class Paged(Service):
        def __call__(self, method, url, body):
            if "history-candles" in url:
                self.calls.append((method, url, body))
                after = int(url.split("after=")[1]) if "after=" in url else 10 ** 15
                return {"code": "0", "data": [row for row in every if int(row[0]) < after][:100]}       # newest first, a hundred at a time
            return original(self, method, url, body)
    service.__class__ = Paged
    result = external_store.download_history(tmp_path, source="okx", identifier="NVDA-USDT-SWAP", interval="1h", days=30, markets=markets)
    assert result["status"] == "EXTERNAL_HISTORY_SAVED" and result["rows"] == 250 and result["gaps"] == 0 and result["complete"] is True
    saved = external_store.load_history(tmp_path, "okx", "NVDA-USDT-SWAP", "1h")
    assert saved[0]["start"] == hour - timedelta(hours=250) and saved[-1]["start"] == hour - timedelta(hours=1)
    manifest = json.loads((tmp_path / "external" / "history" / "okx" / "NVDA-USDT-SWAP_1h.json").read_text(encoding="utf-8"))
    assert manifest["volume_unit"] == "shares"
    kraken = external_store.download_history(tmp_path, source="kraken", identifier="PF_NVDAXUSD", interval="1h", days=2, markets=markets)
    assert kraken["status"] == "EXTERNAL_HISTORY_SAVED" and kraken["rows"] == 3
    assert [row["id"] for row in external_store.find(source="okx", query="qqq", markets=reader()[0])["results"]] == ["QQQ-USDT-SWAP"]


# ---- changing what is read ------------------------------------------------------------------------------------

def test_the_watchlist_is_changed_by_code_and_every_code_is_checked_first(tmp_path):
    from trading_system.external_markets import check_id, source_of
    assert [source_of(name) for name in ("xyz:TSLA", "TSLA-USDT-SWAP", "PF_TSLAXUSD", "TSLABUSDT", "SPX-USDT-SWAP", "TSLA", None)] == [
        "hyperliquid", "okx", "kraken", "binance", None, None, None]
    watching = external_store.change_watchlist(tmp_path, add=[(None, "xyz:TSLA"), (None, "TSLA-USDT-SWAP"), ("polymarket", SLUG), ("kalshi", "KXFED-26DEC-T4.00")])
    assert {"source": "hyperliquid", "id": "xyz:TSLA"} in watching and {"source": "okx", "id": "TSLA-USDT-SWAP"} in watching
    assert {"source": "polymarket", "id": SLUG} in watching and len(watching) == 18
    assert len(external_store.change_watchlist(tmp_path, add=[(None, "xyz:TSLA")])) == 18             # adding twice changes nothing
    path = tmp_path / "external" / "watchlist.json"
    before = path.read_text(encoding="utf-8")
    for kwargs, code in (({"add": [(None, "SPX-USDT-SWAP")]}, "SOURCE_NEEDED_FOR_THIS_ID"), ({"add": [("okx", "SPX-USDT-SWAP")]}, "INVALID_EXTERNAL_ID"),
                         ({"add": [("okx", "xyz:TSLA")]}, "INVALID_EXTERNAL_ID"), ({"add": [(None, SLUG)]}, "SOURCE_NEEDED_FOR_THIS_ID"),
                         ({"add": [("polymarket", "Bad Slug")]}, "INVALID_EXTERNAL_ID"), ({"add": [("nasdaq", "TSLA")]}, "INVALID_EXTERNAL_ID"),
                         ({"remove": [(None, "xyz:AAPL")]}, "NOT_IN_THE_WATCHLIST"),
                         ({"add": [(None, "xyz:A%d" % index) for index in range(50)]}, "WATCHLIST_TOO_LONG")):
        with pytest.raises(ExternalDataError) as caught:
            external_store.change_watchlist(tmp_path, **kwargs)
        assert caught.value.code == code and path.read_text(encoding="utf-8") == before
    assert len(external_store.change_watchlist(tmp_path, remove=[(None, "xyz:TSLA"), ("polymarket", SLUG)])) == 16
    assert check_id("kalshi", "KXFED-26DEC-T4.00") == "KXFED-26DEC-T4.00"
