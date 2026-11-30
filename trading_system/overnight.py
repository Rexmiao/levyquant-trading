"""Prices of the US overnight session (20:00 to 04:00 New York), for reminders. Read-only, never an order.

The collector reads them once per round from the official moomoo CLI, with the
same quote-only token check as every other market-data read here: a token that
carries a trade permission or an account scope is refused. Nothing here reads an
account and nothing here can send, confirm or cancel an order.

What was seen on the real service on 2026-11-29:
- ``quote <US.SYM>...`` returns, beside the regular fields, an ``overnight``
  object with ``price``, ``volume`` and ``change_rate`` (percent against the
  previous regular close). At 20:09, 20:10 and 20:12 New York time price and
  volume changed between reads. How many seconds the feed lags was not measured.
- That object is NOT cleared when the session ends and has no time of its own:
  two days later it still showed the last session. ``data_time`` stays at the
  last regular close, and ``market-state`` still said the after-hours session
  had ended while the overnight session was trading.

So a price is used only when both hold:
1. this computer's clock and the exchange calendar say an overnight session is
   on: from 20:00 New York time on the day before a trading day until 04:00 of
   that trading day;
2. the overnight volume has grown since the reading of the round before, in the
   same session. A price whose volume did not move is kept as "not confirmed"
   and triggers nothing. A quiet stock can therefore miss a round; a stale
   number is never taken for a current one.

Not seen yet: the hours after midnight, nights around holidays, the lag.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import math
import os
import re
from zoneinfo import ZoneInfo

from .cli_paper_read import CliReadError, OfficialCliReader
from .paper_oauth_read import OAuthReadError
from .runtime import resolve_runtime_dir

ALWAYS = ("SPY", "QQQ")             # read every night, so that the brief has something to say
MAX_SYMBOLS = 12
MAX_GAP_SECONDS = 900               # a reading older than this cannot confirm the next one
BRIEF_MAX_AGE_SECONDS = 16 * 3600   # the brief speaks of last night only
_NY = ZoneInfo("America/New_York")
_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_CODE = re.compile(r"US\.[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_LOGIN = "需要在电脑上重新登录 moomoo 命令行（只要行情权限）。"
_REASONS = {"NOT_CONFIGURED": "这台电脑上没有找到 moomoo 命令行，或者它的登录带有交易权限，所以没有读夜盘。",
            "TOKEN_EXPIRED": "moomoo 命令行的登录过期了。" + _LOGIN,
            "READ_FAILED": "moomoo 夜盘行情这一轮没有读到。"}


class OvernightError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class _Reader(OfficialCliReader):
    """The token check and the quote command. No account or order command."""

    def _permitted(self, args):
        if args == ("auth", "status"):
            return True
        return (2 <= len(args) <= MAX_SYMBOLS + 1 and args[0] == "quote" and len(set(args[1:])) == len(args) - 1
                and all(_CODE.fullmatch(code) is not None for code in args[1:]))


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("a time zone is needed")
    return value.astimezone(timezone.utc)


def _text(moment):
    return moment.isoformat().replace("+00:00", "Z")


def session(now, *, closed_period=None):
    """(start, end) in UTC of the overnight session that is on right now, or None."""
    now = _utc(now)
    if closed_period is None:
        from .external_alerts import closed_period
    _, next_open, open_now = closed_period(now)
    if open_now:
        return None
    day = next_open.astimezone(_NY).date()                 # the trading day this night leads into
    start = datetime.combine(day - timedelta(days=1), time(20), tzinfo=_NY).astimezone(timezone.utc)
    end = datetime.combine(day, time(4), tzinfo=_NY).astimezone(timezone.utc)
    return (start, end) if start <= now < end else None


def _quote_rows(executable, symbols, runner, clock):
    """(symbols asked for, the provider's quote rows) from one quote command, after the token check."""
    symbols = [symbol for symbol in dict.fromkeys(symbols) if isinstance(symbol, str) and _SYMBOL.fullmatch(symbol)][:MAX_SYMBOLS]
    if not symbols:
        return [], []
    try:
        reader = _Reader(executable, runner=runner, clock=clock)
        grant = reader.verify_grant()
        if grant["quote_permission"] is not True:
            raise OvernightError("NOT_CONFIGURED")
        try:
            rows = reader._json("quote", *["US." + symbol for symbol in symbols], expect=list)
        except CliReadError as error:
            raise OvernightError("TOKEN_EXPIRED" if error.code == "CLI_COMMAND_FAILED" and grant["local_token_expired"] else "READ_FAILED") from None
    except (CliReadError, OAuthReadError) as error:
        configured = error.code in ("CLI_PATH_NOT_EXPLICIT", "CLI_PATH_REFUSED", "CLI_NOT_FOUND", "CLI_UNAVAILABLE", "TRADE_PERMISSION_PRESENT",
                                    "TRADE_OR_ACCOUNT_SCOPE_PRESENT", "UNEXPECTED_SCOPE", "CLI_STATUS_INVALID")
        raise OvernightError("NOT_CONFIGURED" if configured else "READ_FAILED") from None
    return symbols, rows


def last_prices(executable, symbols, *, runner=None, clock=None):
    """One read of the last regular-session price and the provider's time for it: {symbol: {"price", "at"}}.

    This is the price of the regular session, not of the pre-market, the
    after-hours or the overnight session. ``at`` is None when the provider
    gave no usable time.
    """
    symbols, rows = _quote_rows(executable, symbols, runner, clock)
    found = {}
    for row in rows:
        code = row.get("code") if isinstance(row, dict) else None
        symbol = code[3:] if isinstance(code, str) and code.startswith("US.") else None
        price = row.get("last_price") if symbol in symbols and symbol not in found else None
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
            continue
        stamp = row.get("data_time")
        at = datetime.fromtimestamp(stamp / 1000, timezone.utc) if type(stamp) is int and 946684800000 <= stamp <= 4102444800000 else None
        found[symbol] = {"price": format(Decimal(str(price)), "f"), "at": at}
    return found


def read(executable, symbols, *, runner=None, clock=None):
    """One read of the overnight fields: {symbol: {"price", "volume", "change_percent"}}. Symbols without a price are left out."""
    symbols, rows = _quote_rows(executable, symbols, runner, clock)
    found = {}
    for row in rows:
        code = row.get("code") if isinstance(row, dict) else None
        symbol = code[3:] if isinstance(code, str) and code.startswith("US.") else None
        night = row.get("overnight") if symbol in symbols else None
        if not isinstance(night, dict) or symbol in found:
            continue
        price, volume, change = night.get("price"), night.get("volume"), night.get("change_rate")
        if (isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0
                or isinstance(volume, bool) or not isinstance(volume, (int, float)) or not math.isfinite(volume) or volume < 0):
            continue
        change = float(change) if isinstance(change, (int, float)) and not isinstance(change, bool) and math.isfinite(change) else None
        found[symbol] = {"price": format(Decimal(str(price)), "f"), "volume": int(volume), "change_percent": change}
    return found


def _path(runtime_dir):
    return resolve_runtime_dir(runtime_dir) / "external" / "overnight.json"


def _load(runtime_dir):
    try:
        value = json.loads(_path(runtime_dir).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) and isinstance(value.get("symbols", {}), dict) else {}
    except (OSError, ValueError):
        return {}


def _save(runtime_dir, state):
    path = _path(runtime_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def _reached(alert, price):
    try:
        level, seen = Decimal(alert["price"]), Decimal(price)
    except (InvalidOperation, KeyError, TypeError):
        return False
    return (alert["side"] == "ABOVE" and seen >= level) or (alert["side"] == "BELOW" and seen <= level)


def alert_text(alert, price):
    side = "高于" if alert["side"] == "ABOVE" else "低于"
    note = "".join(ch for ch in str(alert.get("note") or "") if ch.isprintable())[:120]
    return (f"🌙 {alert['symbol']} 夜盘价 {price}，已{side}你设的 {alert['price']}。" + (f"备注：{note}。" if note else "")
            + "夜盘成交少、买卖价差大。这只是提醒，不是订单。")


def stop_text(level, price):
    if level.get("armed"):
        return (f"🌙 {level['symbol']} 夜盘价 {price}，已经低于你的止损价 {level['price']}（本系统持有 {level['quantity']} 股）。"
                "这张止损跨日有效，但只在常规交易时段盯盘，夜盘里系统不会卖出：模拟账户不能在夜盘下单。"
                "如果开盘时价格仍在止损价之下，止损会在开盘时触发，成交价是当时的市价附近，可能比止损价低很多，也可能不成交。这只是提醒。")
    return (f"🌙 {level['symbol']} 夜盘价 {price}，已经低于你上一个交易日的止损价 {level['price']}（本系统持有 {level['quantity']} 股）。"
            "那张止损收盘后已经失效，夜盘里系统不会卖出：模拟账户不能在夜盘下单。夜盘成交少、买卖价差大。"
            "这只是提醒；开盘后要不要卖、要不要重新记一张止损，由你决定。")


def round_once(runtime_dir, *, now, symbols, reader, send, active_alerts=None, mark_reached=None, closed_period=None, stop_levels=None):
    """One round of the collector. Reads only while an overnight session is on.

    ``stop_levels`` returns the stops of the last trading day for shares still
    held: {"symbol", "price", "quantity"}. A confirmed overnight price at or
    under one of them rings the phone once that night. Nothing is sold: the
    stop ended with the day and the paper account takes no overnight order.

    ``symbols`` returns what to read, ``reader`` reads it, ``active_alerts``
    returns the active price alerts and ``mark_reached`` records one as reached.
    The phone is told first and the alert marked after it: if telling fails,
    the alert stays active and the next round tries again.
    """
    now = _utc(now)
    on = session(now, closed_period=closed_period)
    if on is None:
        return {"status": "NOT_OVERNIGHT"}
    start = _text(on[0])
    state = _load(runtime_dir)
    if state.get("session") != start:
        state = {"session": start, "symbols": {}}            # a new night: nothing of the last one confirms anything
    wanted = [symbol for symbol in dict.fromkeys([*ALWAYS, *symbols()]) if _SYMBOL.fullmatch(symbol)][:MAX_SYMBOLS]
    try:
        readings = reader(wanted)
    except OvernightError as error:
        state.update(last_error=error.code, last_error_at=_text(now))
        told = state.get("error_told") == error.code
        if not told and send is not None:
            send("🌙 " + _REASONS.get(error.code, _REASONS["READ_FAILED"]) + "夜盘价格提醒现在不在工作。", False)
            state["error_told"] = error.code                 # once per night and kind of failure
        _save(runtime_dir, state)
        return {"status": "OVERNIGHT_NOT_READ", "code": error.code}
    state.pop("last_error", None)
    state.pop("last_error_at", None)
    state.pop("error_told", None)
    confirmed = {}
    for symbol in wanted:
        seen, before = readings.get(symbol), state["symbols"].get(symbol, {})
        if seen is None:
            continue
        try:
            fresh = (seen["volume"] > before["volume"]
                     and 0 <= (now - _utc(datetime.fromisoformat(before["at"].replace("Z", "+00:00")))).total_seconds() <= MAX_GAP_SECONDS)
        except (KeyError, TypeError, ValueError):
            fresh = False                                    # the first reading of a night confirms nothing
        entry = {"price": seen["price"], "volume": seen["volume"], "change_percent": seen["change_percent"], "at": _text(now),
                 "confirmed": bool(fresh), "last_confirmed": before.get("last_confirmed")}
        if fresh:
            entry["last_confirmed"] = {"price": seen["price"], "change_percent": seen["change_percent"], "at": _text(now)}
            confirmed[symbol] = seen["price"]
        state["symbols"][symbol] = entry
    state["read_at"] = _text(now)
    _save(runtime_dir, state)
    reached = []
    if confirmed and active_alerts is not None and mark_reached is not None and send is not None:
        for alert in active_alerts():
            price = confirmed.get(alert.get("symbol"))
            if price is None or not _reached(alert, price):
                continue
            send(alert_text(alert, price), True)             # if this raises, the alert stays active for the next round
            mark_reached(alert["alert_id"], price)
            reached.append(alert["alert_id"])
    under = []
    if confirmed and stop_levels is not None and send is not None:
        told = state.setdefault("stops_told", {})
        for level in stop_levels():
            symbol, price = level.get("symbol"), confirmed.get(level.get("symbol"))
            try:
                below = price is not None and Decimal(price) <= Decimal(str(level["price"]))
            except (InvalidOperation, KeyError, TypeError):
                below = False
            if not below or told.get(symbol) == str(level["price"]):
                continue
            send(stop_text(level, price), True)              # if this raises, nothing is remembered and the next round tries again
            told[symbol] = str(level["price"])
            _save(runtime_dir, state)
            under.append(symbol)
    return {"status": "OVERNIGHT_READ", "session_start": start, "read": sorted(readings), "confirmed": sorted(confirmed), "reached": reached,
            "under_last_stop": under}


def describe(runtime_dir, *, now, closed_period=None):
    """What is known of the current or the last overnight session, from the collector's own file. Reads no market."""
    now = _utc(now)
    state = _load(runtime_dir)
    try:
        on = session(now, closed_period=closed_period)
    except Exception:
        on = None
    rows = []
    for symbol, entry in sorted(state.get("symbols", {}).items()):
        last = entry.get("last_confirmed") if isinstance(entry, dict) else None
        rows.append({"symbol": symbol, "confirmed": isinstance(last, dict), **({"price": last.get("price"), "change_percent": last.get("change_percent"),
                                                                                 "at": last.get("at")} if isinstance(last, dict) else {})})
    return {"in_session": on is not None, "session_start": state.get("session"), "read_at": state.get("read_at"), "last_error": state.get("last_error"),
            "readings": rows, "orders_submitted": False}


def _clock(stamp):
    try:
        return _utc(datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))).astimezone(_NY)
    except ValueError:
        return None


def text(runtime_dir, *, now, brief=False, closed_period=None):
    """The same in words, in Chinese. For the brief: empty unless there is a confirmed price from last night."""
    now = _utc(now)
    shown = describe(runtime_dir, now=now, closed_period=closed_period)
    started = _clock(shown["session_start"]) if shown["session_start"] else None
    rows = [row for row in shown["readings"] if row["confirmed"] and _clock(row.get("at")) is not None]
    recent = started is not None and (now - started.astimezone(timezone.utc)).total_seconds() <= BRIEF_MAX_AGE_SECONDS
    if brief and (not rows or not recent):
        return ""
    lines = []
    if shown["in_session"]:
        lines.append("🌙 夜盘进行中（纽约时间 20:00 到次日 04:00）：")
    elif started is not None:
        lines.append(f"🌙 上一场夜盘（{started.strftime('%m-%d')} 20:00 开始）最后读到的价格：")
    if not rows:
        lines.append("还没有确认过的夜盘价格。" if started is not None else "还没有夜盘读数。采集窗口开着、夜盘开始后才会有。")
    for row in rows:
        change = row.get("change_percent")
        lines.append(f"- {row['symbol']} {row['price']}" + (f"（较上一收盘 {change:+.2f}%）" if isinstance(change, (int, float)) else "")
                     + f"，读于 {_clock(row['at']).strftime('%H:%M')}")
    waiting = [row["symbol"] for row in shown["readings"] if not row["confirmed"]]
    if waiting and not brief:
        lines.append("读到了但成交量没有变、所以不采用：" + "、".join(waiting[:MAX_SYMBOLS]))
    if shown["last_error"] and not brief:
        lines.append("⚠ " + _REASONS.get(shown["last_error"], _REASONS["READ_FAILED"]))
    lines.append("夜盘成交少、价差大；价格来自 moomoo，只在成交量有变化时才采用。")
    return "\n".join(lines)
