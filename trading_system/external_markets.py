"""Read-only market readings from four public services. No account, no key, no order.

What is read, and why:
- Hyperliquid, OKX and Kraken Futures: perpetual contracts on US indices and
  stocks that trade all week, including the weekend when the stock market and
  its futures are closed. Price, volume, and where given the funding rate, open
  interest and the time of the last trade.
- Binance (market-data-only host): spot tokens that track US stocks and ETFs.
  Price and candles only. Used as a second opinion on the Hyperliquid price.
- Polymarket and Kalshi: prices of event contracts, read as probabilities.

These are readings of other markets. They are not prices of the stocks
themselves: a perpetual contract or a token can trade away from the share it
names, most of all at the weekend. Nothing here produces an order.

Safety properties:
- Exactly the request shapes listed in ``_permitted`` can be sent, to six fixed
  hosts, over HTTPS. Every variable part is pattern-checked. There is no way to
  pass a URL in.
- No credentials exist in this module. No cookie, no token, no account id is
  sent; the only header is a generic client name.
- One request per call, no retry, no redirect followed, a time limit and a size
  limit. A failure is reported with a static code and never replaced by an
  older or invented value.
- Every number from a service is checked to be a finite number before it is
  returned. Nothing here writes a file; ``external_store`` does.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import re
import urllib.error
import urllib.request

BINANCE, HYPERLIQUID, POLYMARKET, KALSHI, OKX, KRAKEN = "binance", "hyperliquid", "polymarket", "kalshi", "okx", "kraken"
SOURCES = (HYPERLIQUID, OKX, KRAKEN, BINANCE, POLYMARKET, KALSHI)
_HOSTS = {BINANCE: "https://data-api.binance.vision", HYPERLIQUID: "https://api.hyperliquid.xyz",
          POLYMARKET: "https://gamma-api.polymarket.com", KALSHI: "https://api.elections.kalshi.com",
          OKX: "https://www.okx.com", KRAKEN: "https://futures.kraken.com"}
# Stock and index perpetuals seen on the two venues on 2026-11-29, each checked by its price and its instrument record, not by
# its name: OKX's SPX-USDT-SWAP is a crypto token at 0.27 USD, not the S&P 500, and is deliberately absent. One OKX contract is one share.
OKX_SWAPS = tuple(name + "-USDT-SWAP" for name in ("NVDA", "TSLA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "COIN", "MSTR", "MU", "SNDK",
                                                   "QQQ", "SPY", "US500"))
KRAKEN_PERPS = tuple("PF_" + name + "USD" for name in ("NVDAX", "TSLAX", "AAPLX", "AMZNX", "GOOGLX", "METAX", "COINX", "MSTRX", "SPYX", "QQQX",
                                                       "MU", "SNDK"))
_OKX_BAR = {"5m": "5m", "15m": "15m", "1h": "1H", "4h": "4H", "1d": "1Dutc"}
# The stock and ETF tokens seen on the market-data host on 2026-11-28. A symbol outside this list is not requested.
BINANCE_STOCK_TOKENS = tuple(name + "BUSDT" for name in ("NVDA", "TSLA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "COIN", "MSTR",
                                                         "SPY", "QQQ", "TQQQ", "SQQQ"))
BINANCE_REFERENCE = ("BTCUSDT", "ETHUSDT")
INTERVALS = ("5m", "15m", "1h", "4h", "1d")
MAX_BYTES = 8 * 1024 * 1024
TIMEOUT_SECONDS = 20
CLIENT_NAME = "levyquant-trading-readonly/0.1"
_HL_DEX = re.compile(r"[a-z]{2,8}\Z")
_HL_NAME = re.compile(r"[a-z]{2,8}:[A-Z0-9]{1,12}\Z")
_PM_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{2,180}\Z")
_KALSHI_TICKER = re.compile(r"[A-Z0-9][A-Z0-9.-]{2,80}\Z")
_KALSHI_SERIES = re.compile(r"[A-Z0-9]{2,40}\Z")
_KALSHI_EVENT = re.compile(r"[A-Z0-9]{2,40}-[A-Z0-9]{2,20}\Z")
_NUMBER = re.compile(r"-?[0-9]{1,15}(?:\.[0-9]{1,18})?(?:[eE]-?[0-9]{1,3})?\Z")


class ExternalDataError(Exception):
    """Static code only."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _fail(code):
    raise ExternalDataError(code) from None


def _permitted(method, url, body):
    """Is this exactly one of the read requests this module makes?"""
    if method == "GET" and body is None:
        if url.startswith(_HOSTS[BINANCE] + "/api/v3/"):
            path, _, query = url[len(_HOSTS[BINANCE]) + len("/api/v3/"):].partition("?")
            symbol = r"(?:" + "|".join(BINANCE_STOCK_TOKENS + BINANCE_REFERENCE) + ")"
            if path == "klines":
                return re.fullmatch(rf"symbol={symbol}&interval=(?:{'|'.join(INTERVALS)})&limit=[0-9]{{1,4}}(?:&startTime=[0-9]{{1,14}})?", query) is not None
            if path == "ticker/24hr":
                return re.fullmatch(rf"symbol={symbol}", query) is not None
            return False
        if url.startswith(_HOSTS[OKX] + "/api/v5/market/"):
            path, _, query = url[len(_HOSTS[OKX]) + len("/api/v5/market/"):].partition("?")
            inst = r"(?:" + "|".join(OKX_SWAPS) + ")"
            if path == "ticker":
                return re.fullmatch(rf"instId={inst}", query) is not None
            if path == "history-candles":
                return re.fullmatch(rf"instId={inst}&bar=(?:{'|'.join(_OKX_BAR.values())})&limit=[0-9]{{1,3}}(?:&after=[0-9]{{1,14}})?", query) is not None
            return False
        if url.startswith(_HOSTS[KRAKEN] + "/"):
            rest, perp = url[len(_HOSTS[KRAKEN]) + 1:], r"(?:" + "|".join(KRAKEN_PERPS) + ")"
            return (re.fullmatch(rf"derivatives/api/v3/tickers/{perp}", rest) is not None
                    or re.fullmatch(rf"api/charts/v1/trade/{perp}/(?:{'|'.join(INTERVALS)})\?from=[0-9]{{1,11}}&to=[0-9]{{1,11}}", rest) is not None)
        if url.startswith(_HOSTS[POLYMARKET] + "/markets?"):
            query = url[len(_HOSTS[POLYMARKET]) + len("/markets?"):]
            return (re.fullmatch(r"slug=[a-z0-9][a-z0-9-]{2,180}", query) is not None
                    or re.fullmatch(r"limit=[0-9]{1,3}&offset=[0-9]{1,5}&closed=false&order=volume24hr&ascending=false", query) is not None)
        if url.startswith(_HOSTS[KALSHI] + "/trade-api/v2/markets"):
            rest = url[len(_HOSTS[KALSHI]) + len("/trade-api/v2/markets"):]
            return (re.fullmatch(r"/[A-Z0-9][A-Z0-9.-]{2,80}", rest) is not None
                    or re.fullmatch(r"\?limit=[0-9]{1,4}&status=open&series_ticker=[A-Z0-9]{2,40}", rest) is not None
                    or re.fullmatch(r"\?limit=[0-9]{1,4}&event_ticker=[A-Z0-9]{2,40}-[A-Z0-9]{2,20}", rest) is not None)
        return False
    if method == "POST" and url == _HOSTS[HYPERLIQUID] + "/info" and isinstance(body, dict):
        if set(body) == {"type"} and body["type"] == "perpDexs":
            return True
        if set(body) == {"type", "dex"} and body["type"] == "metaAndAssetCtxs":
            return isinstance(body["dex"], str) and _HL_DEX.fullmatch(body["dex"]) is not None
        if set(body) == {"type", "req"} and body["type"] == "candleSnapshot":
            req = body["req"]
            return (isinstance(req, dict) and set(req) == {"coin", "interval", "startTime", "endTime"}
                    and isinstance(req["coin"], str) and _HL_NAME.fullmatch(req["coin"]) is not None and req["interval"] in INTERVALS
                    and all(type(req[key]) is int and 0 <= req[key] < 10 ** 14 for key in ("startTime", "endTime")))
    return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _http(method, url, body):
    """The one place that touches the network. Returns the decoded JSON value."""
    data = None if body is None else json.dumps(body, separators=(",", ":")).encode("ascii")
    headers = {"User-Agent": CLIENT_NAME, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, data=data, headers=headers, method=method), timeout=TIMEOUT_SECONDS) as response:
            if response.status != 200:
                _fail("EXTERNAL_HTTP_STATUS")
            raw = response.read(MAX_BYTES + 1)
    except ExternalDataError:
        raise
    except urllib.error.HTTPError as error:
        # 451 is what a service answers when it does not serve this region.
        _fail("EXTERNAL_REGION_REFUSED" if error.code == 451 else "EXTERNAL_RATE_LIMITED" if error.code in (418, 429) else "EXTERNAL_HTTP_STATUS")
    except (urllib.error.URLError, TimeoutError, OSError):
        _fail("EXTERNAL_UNREACHABLE")
    if len(raw) > MAX_BYTES:
        _fail("EXTERNAL_RESPONSE_TOO_LARGE")
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        _fail("EXTERNAL_RESPONSE_UNREADABLE")


def _number(value, *, minimum=None):
    """A finite number from a service, as a float. Text is accepted only in plain numeric form."""
    if isinstance(value, bool):
        _fail("EXTERNAL_FIELD_INVALID")
    if isinstance(value, str):
        if not _NUMBER.fullmatch(value):
            _fail("EXTERNAL_FIELD_INVALID")
        value = float(value)
    if not isinstance(value, (int, float)) or not math.isfinite(value) or (minimum is not None and value < minimum):
        _fail("EXTERNAL_FIELD_INVALID")
    return float(value)


def _optional(value, **rules):
    return None if value in (None, "") else _number(value, **rules)


def _moment(milliseconds):
    if type(milliseconds) is not int or not 946684800000 <= milliseconds <= 4102444800000:
        _fail("EXTERNAL_FIELD_INVALID")
    return datetime.fromtimestamp(milliseconds / 1000, tz=timezone.utc)


def _text(value, limit=300):
    if not isinstance(value, str):
        _fail("EXTERNAL_FIELD_INVALID")
    # Kept for display only: control characters are dropped and the length is bounded.
    return "".join(ch for ch in value if ch.isprintable())[:limit]


class ExternalMarkets:
    """One read per call. ``fetch`` and ``clock`` are injectable for offline tests."""

    def __init__(self, *, fetch=None, clock=None):
        self._fetch = fetch or _http
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.requests = 0

    def _read(self, method, url, body=None):
        if not _permitted(method, url, body):
            _fail("EXTERNAL_REQUEST_REFUSED")
        self.requests += 1
        return self._fetch(method, url, body)

    def _observed(self):
        now = self.clock()
        if not isinstance(now, datetime) or now.tzinfo is None:
            _fail("INVALID_CLOCK")
        return now.astimezone(timezone.utc)

    # ---- Hyperliquid ------------------------------------------------------------------------------------

    def hyperliquid_venues(self):
        """The names of the venues that list perpetual contracts there. The first, unnamed one holds crypto only."""
        rows = self._read("POST", _HOSTS[HYPERLIQUID] + "/info", {"type": "perpDexs"})
        if not isinstance(rows, list) or len(rows) > 200:
            _fail("EXTERNAL_RESPONSE_INVALID")
        names = [row.get("name") for row in rows if isinstance(row, dict)]
        return [name for name in names if isinstance(name, str) and _HL_DEX.fullmatch(name)]

    def hyperliquid_markets(self, venue="xyz"):
        """Every listed contract of one venue with its current reading."""
        if not isinstance(venue, str) or not _HL_DEX.fullmatch(venue):
            _fail("INVALID_EXTERNAL_ID")
        value = self._read("POST", _HOSTS[HYPERLIQUID] + "/info", {"type": "metaAndAssetCtxs", "dex": venue})
        observed = self._observed()
        try:
            universe, contexts = value[0]["universe"], value[1]
        except (TypeError, KeyError, IndexError):
            _fail("EXTERNAL_RESPONSE_INVALID")
        if not isinstance(universe, list) or not isinstance(contexts, list) or len(universe) != len(contexts) or len(universe) > 2000:
            _fail("EXTERNAL_RESPONSE_INVALID")
        rows = []
        for item, context in zip(universe, contexts):
            if not isinstance(item, dict) or not isinstance(context, dict):
                _fail("EXTERNAL_RESPONSE_INVALID")
            name = item.get("name")
            if not isinstance(name, str) or not _HL_NAME.fullmatch(name) or item.get("isDelisted") is True:
                continue                                     # a name this module would never request, or a market that ended
            mark = _number(context.get("markPx"), minimum=0)
            rows.append({"source": HYPERLIQUID, "id": name, "observed_at": observed, "price": mark,
                         "reference_price": _optional(context.get("oraclePx"), minimum=0), "mid": _optional(context.get("midPx"), minimum=0),
                         "funding_rate": _optional(context.get("funding")), "open_interest": _optional(context.get("openInterest"), minimum=0),
                         "volume_24h_usd": _optional(context.get("dayNtlVlm"), minimum=0),
                         "previous_day_price": _optional(context.get("prevDayPx"), minimum=0),
                         "max_leverage": item.get("maxLeverage") if type(item.get("maxLeverage")) is int else None})
        if len({row["id"] for row in rows}) != len(rows):
            _fail("EXTERNAL_RESPONSE_INVALID")
        return rows

    def hyperliquid_market(self, name):
        if not isinstance(name, str) or not _HL_NAME.fullmatch(name):
            _fail("INVALID_EXTERNAL_ID")
        rows = [row for row in self.hyperliquid_markets(name.split(":")[0]) if row["id"] == name]
        if len(rows) != 1:
            _fail("EXTERNAL_MARKET_NOT_FOUND")
        return rows[0]

    def hyperliquid_candles(self, name, interval, start, end):
        """Candles of one contract from ``start`` to ``end`` (aware datetimes), oldest first."""
        if not isinstance(name, str) or not _HL_NAME.fullmatch(name) or interval not in INTERVALS:
            _fail("INVALID_EXTERNAL_ID")
        body = {"type": "candleSnapshot", "req": {"coin": name, "interval": interval, "startTime": int(start.timestamp() * 1000),
                                                  "endTime": int(end.timestamp() * 1000)}}
        rows = self._read("POST", _HOSTS[HYPERLIQUID] + "/info", body)
        if not isinstance(rows, list) or len(rows) > 20000:
            _fail("EXTERNAL_RESPONSE_INVALID")
        result = []
        for row in rows:
            if not isinstance(row, dict) or row.get("s") != name or row.get("i") != interval:
                _fail("EXTERNAL_RESPONSE_INVALID")
            result.append(_candle(_moment(row.get("t")), row.get("o"), row.get("h"), row.get("l"), row.get("c"), row.get("v"), row.get("n")))
        return _ordered(result)

    # ---- Binance (market-data-only host) -----------------------------------------------------------------

    @staticmethod
    def _binance_symbol(symbol):
        if symbol not in BINANCE_STOCK_TOKENS + BINANCE_REFERENCE:
            _fail("INVALID_EXTERNAL_ID")
        return symbol

    def binance_ticker(self, symbol):
        row = self._read("GET", f"{_HOSTS[BINANCE]}/api/v3/ticker/24hr?symbol={self._binance_symbol(symbol)}")
        observed = self._observed()
        if not isinstance(row, dict) or row.get("symbol") != symbol:
            _fail("EXTERNAL_RESPONSE_INVALID")
        return {"source": BINANCE, "id": symbol, "observed_at": observed, "price": _number(row.get("lastPrice"), minimum=0),
                "bid": _optional(row.get("bidPrice"), minimum=0), "ask": _optional(row.get("askPrice"), minimum=0),
                "volume_24h_usd": _optional(row.get("quoteVolume"), minimum=0),
                "trades_24h": row.get("count") if type(row.get("count")) is int else None,
                "last_trade_at": _moment(row.get("closeTime")) if type(row.get("closeTime")) is int else None,
                "venue_time": _moment(row.get("closeTime")) if type(row.get("closeTime")) is int else None,
                "venue_time_is": "last trade"}

    def binance_candles(self, symbol, interval, *, start=None, limit=1000):
        """Up to ``limit`` candles from ``start`` (an aware datetime; default the most recent), oldest first."""
        if interval not in INTERVALS or type(limit) is not int or not 1 <= limit <= 1000:
            _fail("INVALID_EXTERNAL_ID")
        url = f"{_HOSTS[BINANCE]}/api/v3/klines?symbol={self._binance_symbol(symbol)}&interval={interval}&limit={limit}"
        if start is not None:
            url += f"&startTime={int(start.timestamp() * 1000)}"
        rows = self._read("GET", url)
        if not isinstance(rows, list) or len(rows) > limit:
            _fail("EXTERNAL_RESPONSE_INVALID")
        result = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 9:
                _fail("EXTERNAL_RESPONSE_INVALID")
            result.append(_candle(_moment(row[0]), row[1], row[2], row[3], row[4], row[5], row[8]))
        return _ordered(result)

    # ---- OKX ------------------------------------------------------------------------------------------------

    @staticmethod
    def _okx_instrument(name):
        if name not in OKX_SWAPS:
            _fail("INVALID_EXTERNAL_ID")
        return name

    def okx_ticker(self, name):
        value = self._read("GET", f"{_HOSTS[OKX]}/api/v5/market/ticker?instId={self._okx_instrument(name)}")
        observed = self._observed()
        rows = value.get("data") if isinstance(value, dict) else None
        if value.get("code") != "0" or not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get("instId") != name:
            _fail("EXTERNAL_RESPONSE_INVALID")
        row = rows[0]
        price, shares = _number(row.get("last"), minimum=0), _optional(row.get("volCcy24h"), minimum=0)
        stamp = row.get("ts")
        # The service's time here is when it produced this ticker, not when the last trade happened.
        return {"source": OKX, "id": name, "observed_at": observed, "price": price, "bid": _optional(row.get("bidPx"), minimum=0),
                "ask": _optional(row.get("askPx"), minimum=0),
                "volume_24h_usd": None if shares is None else shares * price,      # shares traded times the last price: an approximation
                "venue_time": _moment(int(stamp)) if isinstance(stamp, str) and stamp.isdigit() else None, "venue_time_is": "ticker"}

    def okx_candles(self, name, interval, *, before=None, limit=100):
        """Up to ``limit`` FINISHED candles older than ``before`` (an aware datetime; default now), oldest first."""
        if interval not in INTERVALS or type(limit) is not int or not 1 <= limit <= 100:
            _fail("INVALID_EXTERNAL_ID")
        url = f"{_HOSTS[OKX]}/api/v5/market/history-candles?instId={self._okx_instrument(name)}&bar={_OKX_BAR[interval]}&limit={limit}"
        if before is not None:
            url += f"&after={int(before.timestamp() * 1000)}"
        value = self._read("GET", url)
        rows = value.get("data") if isinstance(value, dict) else None
        if value.get("code") != "0" or not isinstance(rows, list) or len(rows) > limit:
            _fail("EXTERNAL_RESPONSE_INVALID")
        result = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 9 or not isinstance(row[0], str) or not row[0].isdigit():
                _fail("EXTERNAL_RESPONSE_INVALID")
            if row[8] != "1":
                continue                                     # still forming
            result.append(_candle(_moment(int(row[0])), row[1], row[2], row[3], row[4], row[6], None))      # volume in shares
        return _ordered(sorted(result, key=lambda item: item["start"]))

    # ---- Kraken Futures ------------------------------------------------------------------------------------

    @staticmethod
    def _kraken_symbol(name):
        if name not in KRAKEN_PERPS:
            _fail("INVALID_EXTERNAL_ID")
        return name

    def kraken_ticker(self, name):
        value = self._read("GET", f"{_HOSTS[KRAKEN]}/derivatives/api/v3/tickers/{self._kraken_symbol(name)}")
        observed = self._observed()
        row = value.get("ticker") if isinstance(value, dict) else None
        if value.get("result") != "success" or not isinstance(row, dict) or row.get("symbol") != name:
            _fail("EXTERNAL_RESPONSE_INVALID")
        if row.get("suspended") is True:
            _fail("EXTERNAL_MARKET_SUSPENDED")
        traded = None
        if isinstance(row.get("lastTime"), str):
            try:
                # Nanoseconds are cut to microseconds; the rest is ISO time in UTC.
                traded = datetime.fromisoformat(re.sub(r"(\.[0-9]{6})[0-9]*Z\Z", r"\1+00:00", row["lastTime"]).replace("Z", "+00:00"))
            except ValueError:
                _fail("EXTERNAL_FIELD_INVALID")
        return {"source": KRAKEN, "id": name, "observed_at": observed, "price": _number(row.get("last"), minimum=0),
                "reference_price": _optional(row.get("markPrice"), minimum=0), "bid": _optional(row.get("bid"), minimum=0),
                "ask": _optional(row.get("ask"), minimum=0),
                # This venue's "fundingRate" is an amount of money per contract; the rate comparable with other venues is the relative one.
                "funding_rate": _optional(row.get("relativeFundingRate")),
                "open_interest": _optional(row.get("openInterest"), minimum=0),
                "volume_24h_usd": _optional(row.get("volumeQuote"), minimum=0), "venue_time": traded, "venue_time_is": "last trade"}

    def kraken_candles(self, name, interval, start, end):
        """Candles of one contract from ``start`` to ``end`` (aware datetimes), oldest first, and whether the service has more."""
        if interval not in INTERVALS:
            _fail("INVALID_EXTERNAL_ID")
        value = self._read("GET", f"{_HOSTS[KRAKEN]}/api/charts/v1/trade/{self._kraken_symbol(name)}/{interval}"
                                  f"?from={int(start.timestamp())}&to={int(end.timestamp())}")
        rows = value.get("candles") if isinstance(value, dict) else None
        if not isinstance(rows, list) or len(rows) > 20000:
            _fail("EXTERNAL_RESPONSE_INVALID")
        result = []
        for row in rows:
            if not isinstance(row, dict):
                _fail("EXTERNAL_RESPONSE_INVALID")
            result.append(_candle(_moment(row.get("time")), row.get("open"), row.get("high"), row.get("low"), row.get("close"),
                                  row.get("volume"), None))
        return _ordered(result), value.get("more_candles") is True

    # ---- Polymarket ---------------------------------------------------------------------------------------

    def _polymarket_row(self, row, observed):
        if not isinstance(row, dict) or not isinstance(row.get("slug"), str) or not _PM_SLUG.fullmatch(row["slug"]):
            _fail("EXTERNAL_RESPONSE_INVALID")
        try:
            outcomes, prices = json.loads(row.get("outcomes") or "[]"), json.loads(row.get("outcomePrices") or "[]")
        except (TypeError, ValueError):
            _fail("EXTERNAL_RESPONSE_INVALID")
        if not isinstance(outcomes, list) or not isinstance(prices, list) or len(outcomes) != len(prices) or not 1 <= len(outcomes) <= 20:
            _fail("EXTERNAL_RESPONSE_INVALID")
        table = {_text(name, 60): _number(price, minimum=0) for name, price in zip(outcomes, prices)}
        if any(price > 1 for price in table.values()):
            _fail("EXTERNAL_FIELD_INVALID")
        return {"source": POLYMARKET, "id": row["slug"], "observed_at": observed, "question": _text(row.get("question")),
                "probabilities": table, "price": table.get("Yes"), "bid": _optional(row.get("bestBid"), minimum=0),
                "ask": _optional(row.get("bestAsk"), minimum=0), "volume_24h_usd": _optional(row.get("volume24hr"), minimum=0),
                "liquidity_usd": _optional(row.get("liquidityNum"), minimum=0),
                "closes_at": _text(row.get("endDate") or "", 40) or None, "closed": row.get("closed") is True}

    def polymarket_market(self, slug):
        if not isinstance(slug, str) or not _PM_SLUG.fullmatch(slug):
            _fail("INVALID_EXTERNAL_ID")
        rows = self._read("GET", f"{_HOSTS[POLYMARKET]}/markets?slug={slug}")
        observed = self._observed()
        if not isinstance(rows, list) or len(rows) != 1:
            _fail("EXTERNAL_MARKET_NOT_FOUND")
        result = self._polymarket_row(rows[0], observed)
        if result["id"] != slug:
            _fail("EXTERNAL_RESPONSE_INVALID")
        return result

    def polymarket_most_traded(self, *, limit=100, offset=0):
        """Open markets, the most traded in the last 24 hours first. A market that cannot be read is left out."""
        if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or not 0 <= offset <= 5000:
            _fail("INVALID_EXTERNAL_ID")
        rows = self._read("GET", f"{_HOSTS[POLYMARKET]}/markets?limit={limit}&offset={offset}&closed=false&order=volume24hr&ascending=false")
        observed = self._observed()
        if not isinstance(rows, list) or len(rows) > limit:
            _fail("EXTERNAL_RESPONSE_INVALID")
        result = []
        for row in rows:
            try:
                result.append(self._polymarket_row(row, observed))
            except ExternalDataError:
                continue
        return result

    # ---- Kalshi -------------------------------------------------------------------------------------------

    def _kalshi_row(self, row, observed):
        if not isinstance(row, dict) or not isinstance(row.get("ticker"), str) or not _KALSHI_TICKER.fullmatch(row["ticker"]):
            _fail("EXTERNAL_RESPONSE_INVALID")
        prices = {key: _optional(row.get(key + "_dollars"), minimum=0) for key in ("yes_bid", "yes_ask", "last_price")}
        if any(value is not None and value > 1 for value in prices.values()):
            _fail("EXTERNAL_FIELD_INVALID")
        return {"source": KALSHI, "id": row["ticker"], "observed_at": observed, "question": _text(row.get("title") or ""),
                "price": prices["last_price"], "bid": prices["yes_bid"], "ask": prices["yes_ask"],
                "volume_24h_contracts": _optional(row.get("volume_24h_fp"), minimum=0),
                "open_interest": _optional(row.get("open_interest_fp"), minimum=0),
                "closes_at": _text(row.get("close_time") or "", 40) or None, "status": _text(row.get("status") or "", 20)}

    def kalshi_market(self, ticker):
        if not isinstance(ticker, str) or not _KALSHI_TICKER.fullmatch(ticker):
            _fail("INVALID_EXTERNAL_ID")
        value = self._read("GET", f"{_HOSTS[KALSHI]}/trade-api/v2/markets/{ticker}")
        observed = self._observed()
        if not isinstance(value, dict) or not isinstance(value.get("market"), dict):
            _fail("EXTERNAL_MARKET_NOT_FOUND")
        result = self._kalshi_row(value["market"], observed)
        if result["id"] != ticker:
            _fail("EXTERNAL_RESPONSE_INVALID")
        return result

    def kalshi_series(self, series, *, limit=1000):
        """The open markets of one series, such as KXFED, or of one event of it, such as KXFED-26DEC.

        One request, at most ``limit`` markets. If the service says there are more,
        the read fails: a list cut short would silently miss a whole meeting.
        """
        if not isinstance(series, str) or type(limit) is not int or not 1 <= limit <= 1000:
            _fail("INVALID_EXTERNAL_ID")
        if _KALSHI_EVENT.fullmatch(series):
            query = f"limit={limit}&event_ticker={series}"
        elif _KALSHI_SERIES.fullmatch(series):
            query = f"limit={limit}&status=open&series_ticker={series}"
        else:
            _fail("INVALID_EXTERNAL_ID")
        value = self._read("GET", f"{_HOSTS[KALSHI]}/trade-api/v2/markets?{query}")
        observed = self._observed()
        rows = value.get("markets") if isinstance(value, dict) else None
        if not isinstance(rows, list) or len(rows) > limit:
            _fail("EXTERNAL_RESPONSE_INVALID")
        if value.get("cursor"):
            _fail("EXTERNAL_LIST_INCOMPLETE")
        return sorted((self._kalshi_row(row, observed) for row in rows), key=lambda row: row["id"])

    # ---- one reading by source and id ----------------------------------------------------------------------

    def reading(self, source, identifier):
        if source == HYPERLIQUID:
            return self.hyperliquid_market(identifier)
        if source == BINANCE:
            return self.binance_ticker(identifier)
        if source == POLYMARKET:
            return self.polymarket_market(identifier)
        if source == KALSHI:
            return self.kalshi_market(identifier)
        if source == OKX:
            return self.okx_ticker(identifier)
        if source == KRAKEN:
            return self.kraken_ticker(identifier)
        _fail("INVALID_EXTERNAL_SOURCE")


def _candle(start, opening, high, low, close, volume, trades):
    values = [_number(value, minimum=0) for value in (opening, high, low, close, volume)]
    if not values[2] <= min(values[0], values[3]) <= max(values[0], values[3]) <= values[1] or values[2] <= 0:
        _fail("EXTERNAL_CANDLE_INVALID")
    return {"start": start, "open": values[0], "high": values[1], "low": values[2], "close": values[3], "volume": values[4],
            "trades": trades if type(trades) is int and trades >= 0 else None}


def _ordered(candles):
    if any(later["start"] <= earlier["start"] for earlier, later in zip(candles, candles[1:])):
        _fail("EXTERNAL_CANDLES_OUT_OF_ORDER")
    return candles


def source_of(identifier):
    """Which venue a perpetual or token code belongs to, from its form and the lists above. None when it is neither."""
    if not isinstance(identifier, str):
        return None
    if identifier in OKX_SWAPS:
        return OKX
    if identifier in KRAKEN_PERPS:
        return KRAKEN
    if identifier in BINANCE_STOCK_TOKENS + BINANCE_REFERENCE:
        return BINANCE
    if _HL_NAME.fullmatch(identifier):
        return HYPERLIQUID
    return None


def check_id(source, identifier):
    """Is this a code the reader would ever request from this venue? Raises with a static code when not."""
    patterns = {POLYMARKET: _PM_SLUG, KALSHI: _KALSHI_TICKER}
    if source in patterns:
        if not isinstance(identifier, str) or not patterns[source].fullmatch(identifier):
            _fail("INVALID_EXTERNAL_ID")
    elif source not in SOURCES or source_of(identifier) != source:
        _fail("INVALID_EXTERNAL_ID")
    return identifier
