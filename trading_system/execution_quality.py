"""How well the system's own orders were filled: each filled order against the prices around it. Reading only.

For every stock order of one New York date that has a fill, from the ledger
and from the quotes the quote recorder kept:

- **arrival price**: the quote the order was sent on. Kept with the order since
  2026-11-30; for older orders the recorded quote nearest before the send, at
  most 15 seconds old; otherwise unknown, and said so.
- **slippage against arrival** (implementation shortfall of that order): what
  the fill cost beyond the arrival price, in USD and in basis points. Positive
  is a cost: a buy filled above arrival, a sell below it.
- **against the limit**: how much better than its limit the order filled.
- **markout**: where the price was 1, 5 and 30 minutes after the order was
  sent, measured from the fill. Positive means the price then moved in the
  order's favour.
- **VWAP**: the fill against the volume-weighted average price of the five
  minutes after the send, and of the day up to the last regular quote, both
  worked out from the cumulative volume and turnover in the recorded quotes.

What this cannot say, and why:

- The ledger does not know when a fill happened, only that it happened between
  the send and the next reconciliation. Markouts are counted from the send.
- The recorded quotes are one look about every five seconds, not every trade.
- The fills are those of a paper account: the simulator decides them. There is
  no queue and no market impact in them, so these numbers describe the
  simulator and the timing of the orders, not what a real market would have
  given. Fees are not in the ledger and not in these numbers.

Nothing here reads a market or an account, and nothing here can record,
confirm or send an order.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import sqlite3
from zoneinfo import ZoneInfo

from .runtime import resolve_runtime_dir

_NY = ZoneInfo("America/New_York")
MAX_QUOTE_AGE_SECONDS = 15          # a recorded quote further away than this says nothing about that moment
MARKOUTS = (("1m", 60), ("5m", 300), ("30m", 1800))
VWAP_SECONDS = 300
MAX_ORDERS = 12


def _moment(stamp):
    return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone(timezone.utc)


def _decimal(value):
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


class _Quotes:
    """The recorded quotes of some UTC days, per symbol, in time order. Only looks whose price was current are kept."""

    def __init__(self, folder, days):
        self.rows, self.final = {}, {}
        for day in days:
            path = folder / (day.isoformat() + ".csv")
            if not path.is_file():
                continue
            with open(path, encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    try:
                        seen, event = _moment(row["observed_at"]), _moment(row["data_time"])
                    except (KeyError, ValueError):
                        continue
                    price, volume, turnover = _decimal(row.get("last_price")), _decimal(row.get("volume")), _decimal(row.get("turnover"))
                    if price is not None and price > 0:
                        # The day's last word on the regular session, however late it was read: the closing print arrives after the close.
                        key = (row.get("symbol"), event.astimezone(_NY).date())
                        if key not in self.final or event >= self.final[key][0]:
                            self.final[key] = (event, price, volume, turnover)
                    # After the close the regular price stands still while the looks go on: those are not prices of that moment.
                    if price is None or price <= 0 or not 0 <= (seen - event).total_seconds() <= MAX_QUOTE_AGE_SECONDS:
                        continue
                    self.rows.setdefault(row.get("symbol"), []).append((seen, price, volume, turnover))
        for rows in self.rows.values():
            rows.sort(key=lambda item: item[0])
        self.times = {symbol: [item[0] for item in rows] for symbol, rows in self.rows.items()}

    def before(self, symbol, when):
        """The last look at or before ``when``, if it is near enough."""
        times = self.times.get(symbol, [])
        index = bisect_right(times, when) - 1
        if index < 0 or (when - times[index]).total_seconds() > MAX_QUOTE_AGE_SECONDS:
            return None
        return self.rows[symbol][index]

    def after(self, symbol, when):
        """The first look at or after ``when``, if it is near enough."""
        times = self.times.get(symbol, [])
        index = bisect_left(times, when)
        if index >= len(times) or (times[index] - when).total_seconds() > MAX_QUOTE_AGE_SECONDS:
            return None
        return self.rows[symbol][index]

    def last(self, symbol, day):
        """The newest regular-session figures of a New York date: last price, and the day's volume and turnover so far."""
        return self.final.get((symbol, day))


def _vwap(first, second):
    if first is None or second is None or None in (first[2], first[3], second[2], second[3]) or second[2] <= first[2]:
        return None
    return (second[3] - first[3]) / (second[2] - first[2])


def _bps(amount, base):
    return None if amount is None or not base else float((amount / base * 10000).quantize(Decimal("0.1")))


def _text(value, places="0.0001"):
    return None if value is None else format(value.quantize(Decimal(places)), "f")


def analyse(runtime_dir, *, day=None, now=None):
    """The filled stock orders of one New York date, each with its measurements. ``day`` is a date or 'YYYY-MM-DD'."""
    now = (now or datetime.now(timezone.utc)).astimezone(_NY)
    day = now.date() if day is None else (datetime.strptime(day, "%Y-%m-%d").date() if isinstance(day, str) else day)
    folder = resolve_runtime_dir(runtime_dir)
    journal = folder / "journal.sqlite3"
    if not journal.is_file():
        return {"status": "NO_LEDGER", "date": day.isoformat(), "orders_submitted": False}
    connection = sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        fills = {}
        for row in connection.execute("SELECT payload,recorded_at FROM executions ORDER BY rowid"):
            try:
                item, recorded = json.loads(row["payload"]), _moment(row["recorded_at"])
            except (ValueError, TypeError):
                continue
            price, quantity = _decimal(item.get("price")), item.get("quantity")
            if item.get("instrument") == "OPTION" or price is None or type(quantity) is not int or quantity <= 0 or not item.get("client_id"):
                continue
            entry = fills.setdefault(item["client_id"], {"quantity": 0, "value": Decimal(0), "recorded": recorded, "symbol": item.get("symbol"),
                                                         "side": item.get("side")})
            entry["quantity"] += quantity
            entry["value"] += price * quantity
            entry["recorded"] = max(entry["recorded"], recorded)
        intents = {}
        for row in connection.execute("SELECT id,created_at,payload FROM intents"):
            try:
                intents[row["id"]] = (_moment(row["created_at"]), json.loads(row["payload"]))
            except (ValueError, TypeError):
                continue
    finally:
        connection.close()

    quotes = _Quotes(folder / "quotes", {day - timedelta(days=1), day, day + timedelta(days=1)})
    orders = []
    for client_id, fill in fills.items():
        sent, payload = intents.get(client_id, (None, {}))
        moment = sent or fill["recorded"]
        if moment.astimezone(_NY).date() != day or fill["side"] not in ("BUY", "SELL"):
            continue
        symbol, sign = fill["symbol"], (1 if fill["side"] == "BUY" else -1)
        average = fill["value"] / fill["quantity"]
        limit = _decimal(payload.get("price"))
        arrival, source = _decimal(payload.get("quote_price")), "ORDER"
        if arrival is None:
            look = quotes.before(symbol, sent) if sent is not None else None
            arrival, source = (look[1], "RECORDED_QUOTE") if look is not None else (None, None)
        cost = None if arrival is None else sign * (average - arrival)              # per share; positive is worse than arrival
        markouts = {}
        for name, seconds in MARKOUTS:
            look = quotes.after(symbol, sent + timedelta(seconds=seconds)) if sent is not None else None
            markouts[name] = None if look is None else _bps(sign * (look[1] - average), average)
        window = _vwap(quotes.before(symbol, sent), quotes.after(symbol, sent + timedelta(seconds=VWAP_SECONDS))) if sent is not None else None
        close = quotes.last(symbol, day)
        day_vwap = (close[3] / close[2]) if close is not None and close[2] and close[3] else None
        orders.append({
            "symbol": symbol, "side": fill["side"], "quantity": fill["quantity"], "origin": payload.get("origin"),
            "sent_at": sent.isoformat().replace("+00:00", "Z") if sent else None,
            "fill_known_by": fill["recorded"].isoformat().replace("+00:00", "Z"),
            "seconds_until_fill_was_known": int((fill["recorded"] - sent).total_seconds()) if sent else None,
            "average_fill_price": _text(average), "limit_price": _text(limit) if limit is not None else None,
            "arrival_price": _text(arrival), "arrival_source": source,
            "slippage_per_share": _text(cost), "slippage_usd": _text(cost * fill["quantity"], "0.01") if cost is not None else None,
            "slippage_bps": _bps(cost, arrival),
            "better_than_limit_bps": _bps(sign * (limit - average), limit) if limit is not None else None,
            "markout_bps": markouts,
            "vwap_5m_after_send": _text(window), "against_vwap_5m_bps": _bps(sign * (average - window), window) if window is not None else None,
            "day_vwap": _text(day_vwap), "against_day_vwap_bps": _bps(sign * (average - day_vwap), day_vwap) if day_vwap is not None else None,
            "last_regular_price": _text(close[1]) if close is not None else None,
            "against_last_price_bps": _bps(sign * (close[1] - average), average) if close is not None else None})
    orders.sort(key=lambda item: item["sent_at"] or item["fill_known_by"])
    known = [Decimal(item["slippage_usd"]) for item in orders if item["slippage_usd"] is not None]
    return {"status": "EXECUTION_QUALITY", "date": day.isoformat(), "orders": orders,
            "total_slippage_usd": _text(sum(known, Decimal(0)), "0.01") if known else None, "orders_without_an_arrival_price": len(orders) - len(known),
            "fills_are_simulated": True, "fees_included": False, "orders_submitted": False}


def text(runtime_dir, *, day=None, now=None):
    """The same in words, in Chinese, short enough for a phone."""
    seen = analyse(runtime_dir, day=day, now=now)
    if seen["status"] == "NO_LEDGER":
        return "这台电脑上还没有交易账本。"
    lines = [f"📐 {seen['date']} 成交质量（本系统自己的股票订单，纽约日期）"]
    if not seen["orders"]:
        return lines[0] + "\n这一天没有成交的订单。"
    part = lambda value, unit="个基点": "未知" if value is None else f"{value:+g} {unit}"
    for item in seen["orders"][:MAX_ORDERS]:
        when = _moment(item["sent_at"]).astimezone(_NY).strftime("%H:%M:%S") if item["sent_at"] else "时间未知"
        side = "买入" if item["side"] == "BUY" else "卖出"
        lines.append(f"{when} {side} {item['symbol']} {item['quantity']} 股，成交均价 {item['average_fill_price'].rstrip('0').rstrip('.')}"
                     + ("（止损触发的卖单）" if item["origin"] == "TRIGGER" else ""))
        if item["arrival_price"] is None:
            lines.append("  到达价：未知（订单里没有记，发单前后 15 秒内也没有报价记录），所以算不出滑点")
        else:
            cost = Decimal(item["slippage_usd"])
            lines.append(f"  到达价 {item['arrival_price'].rstrip('0').rstrip('.')}：" + ("比到达价多花" if cost > 0 else "比到达价省下" if cost < 0 else "和到达价一样，")
                         + (f" {abs(cost)} 美元（{abs(item['slippage_bps']):g} 个基点）" if cost else ""))
        if item["better_than_limit_bps"] is not None:
            lines.append(f"  限价 {item['limit_price'].rstrip('0').rstrip('.')}：成交比限价好 {item['better_than_limit_bps']:g} 个基点")
        marks = item["markout_bps"]
        if any(value is not None for value in marks.values()):
            lines.append("  发单后的走势（正数＝对这笔有利）：" + "，".join(f"{name} {part(marks[key])}" for key, name in (("1m", "1 分钟"), ("5m", "5 分钟"), ("30m", "30 分钟"))))
        else:
            lines.append("  发单后的走势：没有那段时间的报价记录")
        if item["against_vwap_5m_bps"] is not None:
            lines.append(f"  发单后 5 分钟的成交量加权均价 {item['vwap_5m_after_send'].rstrip('0').rstrip('.')}：" + _versus(item["against_vwap_5m_bps"], item["side"]))
        if item["against_day_vwap_bps"] is not None:
            lines.append(f"  全天成交量加权均价 {item['day_vwap'].rstrip('0').rstrip('.')}：" + _versus(item["against_day_vwap_bps"], item["side"]))
        if item["against_last_price_bps"] is not None:
            lines.append(f"  最后一个常规时段价 {item['last_regular_price'].rstrip('0').rstrip('.')}：到那时这笔{'浮盈' if item['against_last_price_bps'] >= 0 else '浮亏'} "
                         f"{abs(item['against_last_price_bps']):g} 个基点")
        if item["seconds_until_fill_was_known"] is not None:
            lines.append(f"  发单后 {item['seconds_until_fill_was_known']} 秒内成交（账本只知道这个上限，不知道确切的成交时刻）")
    if len(seen["orders"]) > MAX_ORDERS:
        lines.append(f"另有 {len(seen['orders']) - MAX_ORDERS} 笔，在电脑上运行 tca --json 看全部。")
    if seen["total_slippage_usd"] is not None:
        total = Decimal(seen["total_slippage_usd"])
        lines.append(f"合计：相对到达价{'多花' if total > 0 else '省下' if total < 0 else '持平'}" + (f" {abs(total)} 美元" if total else "")
                     + (f"（另有 {seen['orders_without_an_arrival_price']} 笔没有到达价，未计入）" if seen["orders_without_an_arrival_price"] else "") + "。")
    lines.append("这是模拟账户的成交：成交价由模拟器决定，没有排队和冲击成本，也不含费用。报价是约每 5 秒看一次，不是逐笔。")
    return "\n".join(lines)


def _versus(bps, side):
    """Positive bps means the fill cost more than that average: a buy above it, a sell below it."""
    if bps == 0:
        return "和它一样"
    worse = bps > 0
    word = ("买得比它贵" if worse else "买得比它便宜") if side == "BUY" else ("卖得比它低" if worse else "卖得比它高")
    return f"{word} {abs(bps):g} 个基点"
