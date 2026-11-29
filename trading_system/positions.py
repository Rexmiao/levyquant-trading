"""The position book: what this system holds and what it has made or lost. Pure logic.

Built only from this system's own fills, the same records that decide what it
may sell. It is therefore a book of what THIS SYSTEM did, not of the account:
positions opened by hand are not in it.

Rules, stated because results depend on them:
- Average cost. A buy adds to quantity and cost; a sell releases cost in
  proportion and realises the difference to the sale price.
- Stocks are counted in shares. Options are counted in contracts and every
  amount is multiplied by the contract multiplier.
- Fees are NOT included: the paper account's fees have not been measured.
- Unrealised profit needs a current price ("mark") for each position. A
  position without one is listed with no unrealised figure, and the total says
  how many are missing. A mark is never guessed.
- An option past its expiry is no longer a position. What became of it
  (expired worthless, or exercised into shares) is not recorded anywhere yet,
  so it is listed separately with what was paid for it, and that amount is not
  booked as a loss or as anything else.
- A day is a New York calendar day, taken from the moment this system first
  recorded the fill, which can be up to a minute after the fill itself. Fills
  recorded before that moment was kept have no day.

Nothing here reads a file, a clock or a broker.
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

_NY = ZoneInfo("America/New_York")
_CENT = Decimal("0.01")


class BookError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _amount(value, code):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise BookError(code) from None
    if not number.is_finite() or number < 0:
        raise BookError(code)
    return number


def _money(value):
    return format(value.quantize(_CENT), "f")


def _day(recorded_at):
    if recorded_at in (None, ""):
        return None
    try:
        moment = datetime.fromisoformat(str(recorded_at).replace("Z", "+00:00"))
    except ValueError:
        raise BookError("INVALID_EXECUTION_TIME") from None
    if moment.tzinfo is None:
        raise BookError("INVALID_EXECUTION_TIME")
    return moment.astimezone(_NY).date()


def build_book(executions, *, today, marks=None):
    """The book as of ``today`` (a New York date) from fills in the order they were recorded.

    ``marks`` maps a symbol to its current price per share (for an option: the
    premium per share), as a Decimal or text. Symbols not in it have no mark.
    """
    if type(today) is not date:
        raise BookError("INVALID_BOOK_DATE")
    marks = dict(marks or {})
    held, by_day, expired, trades = {}, {}, {}, 0
    realized = Decimal(0)
    for row in executions:
        if not isinstance(row, dict) or row.get("side") not in ("BUY", "SELL") or not isinstance(row.get("symbol"), str):
            raise BookError("INVALID_EXECUTION")
        quantity = row.get("quantity")
        if type(quantity) is not int or quantity <= 0:
            raise BookError("INVALID_EXECUTION")
        option = row.get("instrument") == "OPTION"
        multiplier = row.get("multiplier") if option else 1
        if type(multiplier) is not int or multiplier <= 0:
            raise BookError("INVALID_EXECUTION")
        price = _amount(row.get("price"), "INVALID_EXECUTION")
        value = price * quantity * multiplier
        symbol, day = row["symbol"], _day(row.get("recorded_at"))
        trades += 1
        position = held.setdefault(symbol, {"quantity": 0, "cost": Decimal(0), "option": option, "multiplier": multiplier})
        if position["option"] != option or position["multiplier"] != multiplier:
            raise BookError("INSTRUMENT_CHANGED_FOR_A_SYMBOL")
        entry = by_day.setdefault(day, {"realized": Decimal(0), "bought": Decimal(0), "sold": Decimal(0), "fills": 0})
        entry["fills"] += 1
        if row["side"] == "BUY":
            position["quantity"] += quantity
            position["cost"] += value
            entry["bought"] += value
            continue
        if quantity > position["quantity"]:
            # This system is long only and sells only what it bought. A sale beyond that means the records are wrong.
            raise BookError("SOLD_MORE_THAN_HELD")
        released = position["cost"] * quantity / position["quantity"]
        position["quantity"] -= quantity
        position["cost"] = position["cost"] - released if position["quantity"] else Decimal(0)
        gain = value - released
        realized += gain
        entry["realized"] += gain
        entry["sold"] += value
    positions, unrealized, missing = [], Decimal(0), []
    for symbol in sorted(held):
        position = held[symbol]
        if not position["quantity"]:
            continue
        cost, quantity, multiplier = position["cost"], position["quantity"], position["multiplier"]
        if position["option"] and _expiry(symbol) < today:
            expired[symbol] = {"symbol": symbol, "contracts": quantity, "paid_usd": _money(cost),
                               "outcome": "not recorded: it expired worthless or was exercised; check the app"}
            continue
        item = {"symbol": symbol, "instrument": "OPTION" if position["option"] else "EQUITY", "quantity": quantity,
                "unit": "contracts" if position["option"] else "shares", "cost_usd": _money(cost),
                "average_cost": format((cost / (quantity * multiplier)).quantize(Decimal("0.0001")), "f"),
                "mark": None, "market_value_usd": None, "unrealized_usd": None}
        if symbol in marks and marks[symbol] is not None:
            mark = _amount(marks[symbol], "INVALID_MARK")
            worth = mark * quantity * multiplier
            item.update(mark=format(mark, "f"), market_value_usd=_money(worth), unrealized_usd=_money(worth - cost))
            unrealized += worth - cost
        else:
            missing.append(symbol)
        positions.append(item)
    days = {("unknown" if day is None else day.isoformat()): {"realized_usd": _money(entry["realized"]), "bought_usd": _money(entry["bought"]),
                                                               "sold_usd": _money(entry["sold"]), "fills": entry["fills"]}
            for day, entry in sorted(by_day.items(), key=lambda pair: (pair[0] is not None, pair[0] or date.min))}
    return {"as_of": today.isoformat(), "positions": positions, "expired_options": list(expired.values()), "fills": trades,
            "realized_usd": _money(realized), "unrealized_usd": _money(unrealized), "positions_without_a_price": missing,
            "today": days.get(today.isoformat(), {"realized_usd": "0.00", "bought_usd": "0.00", "sold_usd": "0.00", "fills": 0}),
            "by_day": days, "fees_included": False,
            "scope": "this system's own fills only; positions opened by hand are not in this book"}


def day_result(book):
    """What the system is up or down today: realised today, plus the unrealised result of everything it still holds.

    Positions carried from earlier days count with their whole unrealised
    result, not only today's change: yesterday's prices are not kept. Positions
    without a price count as zero, and the book says which ones those are.
    """
    return Decimal(book["today"]["realized_usd"]) + Decimal(book["unrealized_usd"])


def _expiry(symbol):
    from .options import OptionContract
    try:
        return OptionContract.parse_symbol(symbol).expiry
    except ValueError:
        raise BookError("INVALID_EXECUTION") from None


def daily_report(book):
    """The day's result in Chinese, for the daily report file. Says plainly what it does not know."""
    today, lines = book["today"], []
    lines.append(f"{book['as_of']} 本系统当日成交 {today['fills']} 笔：买入 {today['bought_usd']} 美元，卖出 {today['sold_usd']} 美元，"
                 f"已实现盈亏 {today['realized_usd']} 美元。")
    lines.append(f"累计已实现盈亏 {book['realized_usd']} 美元（共 {book['fills']} 笔成交）。未计入任何费用。")
    if book["positions"]:
        lines.append("本系统当前持仓：")
        for item in book["positions"]:
            unit = "张（期权）" if item["instrument"] == "OPTION" else "股"
            text = f"- {item['symbol']} {item['quantity']} {unit}，成本 {item['cost_usd']} 美元（均价 {item['average_cost']}）"
            text += (f"，现价 {item['mark']}，浮动盈亏 {item['unrealized_usd']} 美元" if item["mark"] is not None else "，没有可用报价，浮动盈亏未知")
            lines.append(text)
        if book["positions_without_a_price"]:
            lines.append(f"浮动盈亏合计 {book['unrealized_usd']} 美元，其中 {len(book['positions_without_a_price'])} 个持仓没有报价、未计入。")
        else:
            lines.append(f"浮动盈亏合计 {book['unrealized_usd']} 美元。")
    else:
        lines.append("本系统当前没有持仓。")
    for item in book["expired_options"]:
        lines.append(f"注意：{item['symbol']} {item['contracts']} 张已过到期日，买入时付出 {item['paid_usd']} 美元；"
                     "它是作废了还是被行权成了股票，系统没有记录，请在 App 中核对。")
    lines.append("这是本系统自己成交的账，不是整个账户的账：手工建立的持仓不在其中。")
    return "\n".join(lines)
