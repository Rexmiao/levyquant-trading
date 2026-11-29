"""Alerts on the external readings while the US stock market is closed. Reminders only: never a signal, never an order.

Two kinds, both measured from the last regular US close:
- MOVE: an instrument has moved more than its threshold since that close.
- GAP: two instruments that track the same thing (a perpetual and a token)
  disagree about that move by more than a threshold.

The thresholds are the user's, in ``<runtime>/external/alerts.json``. The file is
written with starting values on first use. Those starting values are
placeholders chosen by the author, not the result of a study: what the right
numbers are is a research question.

How a move is measured:
- "The last close" is the close of the latest finished XNYS session, from the
  exchange calendar. While a session is open nothing is alerted: the stock
  itself is trading then.
- The reference is the instrument's OWN price at that close: the close of its
  last five-minute candle that ended by then. It is read once per close and
  kept. An instrument without such a candle is left out, not estimated.
- The current price is the reading just taken.

An alert is raised when a move first reaches its threshold, and again only if
it reaches the next whole multiple of it (twice, three times the threshold), so
a move that hovers at the line does not repeat. Each alert is appended to
``<runtime>/external/alerts/<UTC date>.jsonl`` and, if notices are set up, sent
to the user's phone with sound.

These are readings of other markets: a perpetual or a token can trade away from
the share it names, and thin weekend trading can exaggerate a move.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path

from .external_markets import BINANCE, BINANCE_STOCK_TOKENS, HYPERLIQUID, ExternalDataError

DEFAULT_RULES = {"enabled": True,
                 "move_percent": {"xyz:XYZ100": 1.0, "xyz:SP500": 1.0},
                 "default_move_percent": 3.0,
                 "gap_percent": 1.0,
                 "pairs": [["xyz:XYZ100", "QQQBUSDT"], ["xyz:SP500", "SPYBUSDT"], ["xyz:NVDA", "NVDABUSDT"]]}
_LIMITS = (0.05, 50.0)


def _folder(runtime_dir):
    return Path(runtime_dir) / "external"


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def _percent(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not _LIMITS[0] <= value <= _LIMITS[1]:
        raise ExternalDataError("INVALID_ALERT_RULES")
    return float(value)


def load_rules(runtime_dir):
    """The user's thresholds. Created with starting values when missing; a malformed file is refused, not ignored."""
    path = _folder(runtime_dir) / "alerts.json"
    if not path.exists():
        _write(path, DEFAULT_RULES)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ExternalDataError("INVALID_ALERT_RULES") from None
    if not isinstance(value, dict) or set(value) != set(DEFAULT_RULES) or type(value["enabled"]) is not bool:
        raise ExternalDataError("INVALID_ALERT_RULES")
    moves, pairs = value["move_percent"], value["pairs"]
    if (not isinstance(moves, dict) or not all(isinstance(key, str) for key in moves) or not isinstance(pairs, list) or len(pairs) > 40
            or any(not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(name, str) for name in pair) or pair[0] == pair[1]
                   for pair in pairs)):
        raise ExternalDataError("INVALID_ALERT_RULES")
    return {"enabled": value["enabled"], "move_percent": {key: _percent(item) for key, item in moves.items()},
            "default_move_percent": _percent(value["default_move_percent"]), "gap_percent": _percent(value["gap_percent"]),
            "pairs": [tuple(pair) for pair in pairs]}


def last_close(now):
    """(close of the latest finished XNYS session, whether a session is open right now)."""
    from . import marketdata
    stamp = marketdata._utc(now)
    calendar = marketdata._calendar(stamp)
    day = stamp.tz_convert(marketdata._NY).date()
    closes = [calendar.session_close(session) for session in calendar.sessions_in_range(str(day - timedelta(days=9)), str(day))]
    finished = [close for close in closes if close <= stamp]
    if not finished:
        raise ExternalDataError("NO_FINISHED_SESSION_IN_CALENDAR")
    open_now = calendar.is_session(str(day)) and calendar.session_open(str(day)) <= stamp < calendar.session_close(str(day))
    return finished[-1].to_pydatetime().astimezone(timezone.utc), bool(open_now)


def _reference(markets, source, name, close):
    """The instrument's own price at the US close: the close of its last five-minute candle that ended by then."""
    start = close - timedelta(minutes=30)
    if source == HYPERLIQUID:
        candles = markets.hyperliquid_candles(name, "5m", start, close)
    else:
        candles = markets.binance_candles(name, "5m", start=start, limit=12)
    ended = [row for row in candles if row["start"] + timedelta(minutes=5) <= close]
    if not ended or close - (ended[-1]["start"] + timedelta(minutes=5)) > timedelta(minutes=15):
        raise ExternalDataError("NO_REFERENCE_AT_THE_CLOSE")
    return ended[-1]["close"]


def _step(magnitude, threshold):
    """How many whole thresholds the magnitude has reached."""
    return int(magnitude / threshold + 1e-9)


def check(runtime_dir, readings, *, markets, send=None):
    """Compare the readings just taken with the user's thresholds. Returns what was alerted; never raises for one instrument."""
    rules = load_rules(runtime_dir)
    now = markets.clock().astimezone(timezone.utc)
    if not rules["enabled"]:
        return {"status": "ALERTS_OFF", "alerts": []}
    close, open_now = last_close(now)
    if open_now:
        return {"status": "US_MARKET_OPEN", "alerts": []}
    state_path = _folder(runtime_dir) / "alerts-state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    key = close.isoformat()
    if state.get("close") != key:
        state = {"close": key, "references": {}, "steps": {}}          # a new close: earlier references and steps no longer apply
    moves, skipped = {}, []
    for reading in readings:
        source, name, price = reading.get("source"), reading.get("id"), reading.get("price")
        if source not in (HYPERLIQUID, BINANCE) or not isinstance(price, (int, float)) or price <= 0:
            continue
        if source == BINANCE and name not in BINANCE_STOCK_TOKENS:
            continue                                         # BTC and ETH have no US close to be measured from
        try:
            if name not in state["references"]:
                state["references"][name] = _reference(markets, source, name, close)
            moves[name] = (price / state["references"][name] - 1) * 100
        except ExternalDataError as error:
            skipped.append({"id": name, "code": error.code})
    raised = []

    def consider(kind, label, magnitude, threshold, text):
        step = _step(magnitude, threshold)
        if step >= 1 and step > state["steps"].get(label, 0):
            state["steps"][label] = step
            raised.append({"at": now.isoformat().replace("+00:00", "Z"), "kind": kind, "subject": label, "threshold_percent": threshold,
                           "since_close": key, "text": text})

    for name, move in sorted(moves.items()):
        threshold = rules["move_percent"].get(name, rules["default_move_percent"] if name.startswith("xyz:") else None)
        if threshold is not None:
            # Up and down are told apart, so a fall after a rise is a new alert.
            consider("MOVE", f"{name}:{'up' if move > 0 else 'down'}", abs(move), threshold,
                     f"{'📈' if move > 0 else '📉'} 休市读数：{name} 较上个美股收盘 {move:+.2f}%（你设的阈值 {threshold:g}%）。"
                     "这是其他市场的读数，不是美股价格。")
    for first, second in rules["pairs"]:
        if first in moves and second in moves:
            gap = moves[first] - moves[second]
            consider("GAP", f"{first}|{second}", abs(gap), rules["gap_percent"],
                     f"↔️ 两个来源不一致：{first} {moves[first]:+.2f}%，{second} {moves[second]:+.2f}%，相差 {abs(gap):.2f} 个百分点"
                     f"（你设的阈值 {rules['gap_percent']:g}）。至少有一边不可靠，或成交太少。")
    if raised:
        path = _folder(runtime_dir) / "alerts" / (now.strftime("%Y-%m-%d") + ".jsonl")
        path.parent.mkdir(parents=True, exist_ok=True)
        for alert in raised:
            alert["sent"] = False
            if send is not None:
                try:
                    alert["sent"] = bool(send(alert["text"]))
                except Exception:
                    alert["sent"] = False                    # recorded all the same; the file is the record
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            for alert in raised:
                handle.write(json.dumps(alert, ensure_ascii=False, sort_keys=True) + "\n")
    _write(state_path, state)
    return {"status": "ALERTS_CHECKED", "since_close": key, "alerts": raised, "skipped": skipped,
            "moves_percent": {name: round(move, 3) for name, move in sorted(moves.items())}}
