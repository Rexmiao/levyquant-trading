"""Composite readings and alerts while the US stock market is closed. Reminders only: never a signal, never an order.

Several venues list a perpetual or a token for the same US stock or index. A
"group" puts them together. For each group, each pass:

1. Every member's move is measured from that member's OWN price at the last
   regular US close (the close of its last five-minute candle that ended by
   then; read once per close and kept). Moves, not prices, are compared, so an
   index quoted in points and an ETF quoted in dollars can sit in one group.
2. A member is left out when it is not timely:
   - its last trade, where the venue says when that was, is older than
     ``max_trade_age_seconds`` (a thinly traded venue shows an old price);
   - it was read more than ``max_read_span_seconds`` before the newest member
     of the group (readings taken at different moments are not one picture);
   - it has no price at the close.
3. The composite move is the MEDIAN of the members that remain. A member more
   than ``inconsistent_points`` away from that median is left out as an outlier
   and the median is taken again; the group is then marked inconsistent.
   Averaging was not chosen: venues differ in volume by a factor of fifty and a
   thin one would pull an average. Combining venues buys robustness against one
   venue being wrong, not accuracy.

Alerts:
- MOVE when the composite first reaches the group's threshold, and again only
  at the next whole multiple of it, up and down apart.
- INCONSISTENT when members disagree by more than ``inconsistent_points``. It
  says something is off with the data or the liquidity. It says nothing about
  direction.

When alerts apply (``when``):
- ``weekend_windows`` (the starting value): only in a closed period longer than
  a day (a weekend or a holiday). An index group from the close until 18:00 New
  York time on the day before the next session, when index futures reopen and
  say the same thing. A stock group from 20:00 on the day of the close until
  20:00 on the day before the next session, when the stock's own overnight
  session opens. On ordinary weeknights nothing is alerted.
- ``whenever_closed``: any time no session is open.

Where the numbers come from: the starting thresholds and windows follow a study
by the research project on 29 weekends (May to November 2026), which itself
states an uncertainty of 10 to 20 percent and found the alerts useful as a sign
that something big happened, not as a direction signal. They are the user's to
change in ``<runtime>/external/alerts.json``.

Each alert is appended to ``<runtime>/external/alerts/<UTC date>.jsonl`` and, if
notices are set up, sent to the user's phone with sound.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import json
import math
import os
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from .external_markets import BINANCE, HYPERLIQUID, KRAKEN, OKX, ExternalDataError

_NY = ZoneInfo("America/New_York")
SCHEMA = 2
DEFAULT_RULES = {
    "schema": SCHEMA, "enabled": True, "when": "weekend_windows",
    "max_trade_age_seconds": 300, "max_read_span_seconds": 20, "inconsistent_points": 0.5,
    "groups": {
        "NASDAQ100": {"kind": "index", "move_percent": 1.2, "members": ["xyz:XYZ100", "QQQ-USDT-SWAP", "PF_QQQXUSD", "QQQBUSDT"]},
        "SP500": {"kind": "index", "move_percent": 1.0, "members": ["xyz:SP500", "SPY-USDT-SWAP", "PF_SPYXUSD", "SPYBUSDT"]},
        "NVDA": {"kind": "stock", "move_percent": 2.3, "members": ["xyz:NVDA", "io:NVDA", "NVDA-USDT-SWAP", "PF_NVDAXUSD", "NVDABUSDT"]},
    }}
# What the first version of this file looked like; a copy the user never changed is replaced by the new starting values.
_FIRST_VERSION = {"enabled": True, "move_percent": {"xyz:XYZ100": 1.0, "xyz:SP500": 1.0}, "default_move_percent": 3.0, "gap_percent": 1.0,
                  "pairs": [["xyz:XYZ100", "QQQBUSDT"], ["xyz:SP500", "SPYBUSDT"], ["xyz:NVDA", "NVDABUSDT"]]}
_WITH_CANDLES = (HYPERLIQUID, OKX, KRAKEN, BINANCE)


def _folder(runtime_dir):
    return Path(runtime_dir) / "external"


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def _between(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ExternalDataError("INVALID_ALERT_RULES")
    return float(value)


def load_rules(runtime_dir):
    """The user's groups and thresholds. Created with starting values when missing; a malformed file is refused, not ignored."""
    path = _folder(runtime_dir) / "alerts.json"
    if not path.exists():
        _write(path, DEFAULT_RULES)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ExternalDataError("INVALID_ALERT_RULES") from None
    if value == _FIRST_VERSION:
        _write(path, DEFAULT_RULES)
        value = json.loads(json.dumps(DEFAULT_RULES))
    if isinstance(value, dict) and "schema" not in value and "pairs" in value:
        raise ExternalDataError("ALERT_RULES_FROM_AN_OLDER_VERSION")     # edited by the user: not overwritten, and not guessed at
    if (not isinstance(value, dict) or set(value) != set(DEFAULT_RULES) or value["schema"] != SCHEMA or type(value["enabled"]) is not bool
            or value["when"] not in ("weekend_windows", "whenever_closed") or not isinstance(value["groups"], dict) or len(value["groups"]) > 40):
        raise ExternalDataError("INVALID_ALERT_RULES")
    groups, seen = {}, set()
    for name, group in value["groups"].items():
        if (not isinstance(name, str) or not name or len(name) > 30 or not isinstance(group, dict)
                or set(group) != {"kind", "move_percent", "members"} or group["kind"] not in ("index", "stock")
                or not isinstance(group["members"], list) or not 1 <= len(group["members"]) <= 12
                or not all(isinstance(member, str) and member for member in group["members"]) or seen & set(group["members"])
                or len(set(group["members"])) != len(group["members"])):
            raise ExternalDataError("INVALID_ALERT_RULES")
        seen |= set(group["members"])
        groups[name] = {"kind": group["kind"], "move_percent": _between(group["move_percent"], 0.05, 50), "members": tuple(group["members"])}
    return {"enabled": value["enabled"], "when": value["when"], "groups": groups,
            "max_trade_age_seconds": _between(value["max_trade_age_seconds"], 10, 86400),
            "max_read_span_seconds": _between(value["max_read_span_seconds"], 1, 600),
            "inconsistent_points": _between(value["inconsistent_points"], 0.05, 20)}


def closed_period(now):
    """(close of the latest finished XNYS session, open of the next one, whether a session is open right now), in UTC."""
    from . import marketdata
    stamp = marketdata._utc(now)
    calendar = marketdata._calendar(stamp)
    day = stamp.tz_convert(marketdata._NY).date()
    sessions = list(calendar.sessions)                    # the calendar is built around today: ten days back, sixty ahead
    finished = [calendar.session_close(session) for session in sessions if calendar.session_close(session) <= stamp]
    coming = [calendar.session_open(session) for session in sessions if calendar.session_open(session) > stamp]
    if not finished or not coming:
        raise ExternalDataError("NO_SESSION_IN_CALENDAR")
    open_now = any(calendar.session_open(session) <= stamp < calendar.session_close(session) for session in sessions)
    as_utc = lambda moment: moment.to_pydatetime().astimezone(timezone.utc)
    return as_utc(finished[-1]), as_utc(coming[0]), bool(open_now)


def last_close(now):
    close, _, open_now = closed_period(now)
    return close, open_now


def window(kind, close, next_open):
    """When alerts of this kind apply inside a long closed period, or None on an ordinary weeknight."""
    if next_open - close < timedelta(hours=30):
        return None
    eve = (next_open.astimezone(_NY) - timedelta(days=1)).date()            # the day before the next session, in New York
    at = lambda day, hour: datetime.combine(day, time(hour), tzinfo=_NY).astimezone(timezone.utc)
    if kind == "index":
        return close, at(eve, 18)                                            # until index futures reopen
    return max(close, at(close.astimezone(_NY).date(), 20)), at(eve, 20)    # between the two overnight sessions of the stock


def _reference(markets, source, name, close):
    """The instrument's own price at the US close: the close of its last five-minute candle that ended by then."""
    start, five = close - timedelta(minutes=30), timedelta(minutes=5)
    if source == HYPERLIQUID:
        candles = markets.hyperliquid_candles(name, "5m", start, close)
    elif source == OKX:
        candles = markets.okx_candles(name, "5m", before=close, limit=6)
    elif source == KRAKEN:
        candles, _ = markets.kraken_candles(name, "5m", start, close)
    else:
        candles = markets.binance_candles(name, "5m", start=start, limit=12)
    ended = [row for row in candles if row["start"] + five <= close]
    if not ended or close - (ended[-1]["start"] + five) > timedelta(minutes=15):
        raise ExternalDataError("NO_REFERENCE_AT_THE_CLOSE")
    return ended[-1]["close"]


def _moment(value):
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None


def composite(members, *, max_trade_age_seconds, max_read_span_seconds, inconsistent_points):
    """One number from several venues. ``members`` is a list of dicts with id, move (percent), observed_at, and venue_time / venue_time_is.

    Returns the composite move (None when nobody is left), who was used, and who was left out and why.
    """
    used, excluded = [], []
    newest = max((member["observed_at"] for member in members), default=None)
    for member in members:
        traded = member.get("venue_time")
        if member.get("venue_time_is") == "last trade" and traded is not None and \
                (member["observed_at"] - traded).total_seconds() > max_trade_age_seconds:
            excluded.append({"id": member["id"], "why": "STALE_LAST_TRADE", "age_seconds": int((member["observed_at"] - traded).total_seconds())})
        elif (newest - member["observed_at"]).total_seconds() > max_read_span_seconds:
            excluded.append({"id": member["id"], "why": "READ_TOO_EARLY", "age_seconds": int((newest - member["observed_at"]).total_seconds())})
        else:
            used.append(member)
    inconsistent = False
    while len(used) >= 3:
        middle = median(member["move"] for member in used)
        worst = max(used, key=lambda member: abs(member["move"] - middle))
        if abs(worst["move"] - middle) <= inconsistent_points:
            break
        used.remove(worst)
        excluded.append({"id": worst["id"], "why": "FAR_FROM_THE_OTHERS", "points": round(worst["move"] - middle, 3)})
        inconsistent = True
    spread = max((member["move"] for member in used), default=0) - min((member["move"] for member in used), default=0)
    if len(used) == 2 and spread > inconsistent_points:
        inconsistent = True                                  # two that disagree: neither can be called the outlier
    return {"move": median(member["move"] for member in used) if used else None, "used": [member["id"] for member in used],
            "excluded": excluded, "spread_points": spread, "inconsistent": inconsistent}


def check(runtime_dir, readings, *, markets, send=None):
    """Build the composite of every group from the readings just taken and alert on it. Never raises for one instrument."""
    rules = load_rules(runtime_dir)
    now = markets.clock().astimezone(timezone.utc)
    if not rules["enabled"]:
        return {"status": "ALERTS_OFF", "alerts": [], "composites": []}
    close, next_open, open_now = closed_period(now)
    if open_now:
        return {"status": "US_MARKET_OPEN", "alerts": [], "composites": []}
    state_path = _folder(runtime_dir) / "alerts-state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    key = close.isoformat()
    if state.get("schema") != SCHEMA or state.get("close") != key:
        state = {"schema": SCHEMA, "close": key, "references": {}, "steps": {}}     # a new close: earlier references and steps no longer apply
    by_id = {reading["id"]: reading for reading in readings
             if reading.get("source") in _WITH_CANDLES and isinstance(reading.get("price"), (int, float)) and reading["price"] > 0}
    raised, composites, skipped = [], [], []

    def consider(kind, label, magnitude, threshold, text):
        step = int(magnitude / threshold + 1e-9)
        if step >= 1 and step > state["steps"].get(label, 0):
            state["steps"][label] = step
            raised.append({"at": now.isoformat().replace("+00:00", "Z"), "kind": kind, "subject": label, "threshold": threshold,
                           "since_close": key, "text": text})

    for group_name, group in rules["groups"].items():
        members = []
        for name in group["members"]:
            reading = by_id.get(name)
            if reading is None:
                continue
            try:
                if name not in state["references"]:
                    state["references"][name] = _reference(markets, reading["source"], name, close)
                members.append({"id": name, "move": (reading["price"] / state["references"][name] - 1) * 100,
                                "observed_at": _moment(reading["observed_at"]), "venue_time": _moment(reading.get("venue_time")),
                                "venue_time_is": reading.get("venue_time_is")})
            except ExternalDataError as error:
                skipped.append({"id": name, "code": error.code})
        if not members:
            continue
        result = composite(members, max_trade_age_seconds=rules["max_trade_age_seconds"],
                           max_read_span_seconds=rules["max_read_span_seconds"], inconsistent_points=rules["inconsistent_points"])
        period = window(group["kind"], close, next_open) if rules["when"] == "weekend_windows" else (close, next_open)
        in_window = period is not None and period[0] <= now < period[1]
        line = {"source": "composite", "id": group_name, "observed_at": now.isoformat().replace("+00:00", "Z"),
                "move_percent": None if result["move"] is None else round(result["move"], 3), "venues_used": result["used"],
                "venues_excluded": result["excluded"], "spread_points": round(result["spread_points"], 3),
                "inconsistent": result["inconsistent"], "alerts_apply_now": in_window, "since_close": key,
                "member_moves_percent": {member["id"]: round(member["move"], 3) for member in members}}
        composites.append(line)
        if not in_window or result["move"] is None:
            continue
        move, used = result["move"], len(result["used"])
        left_out = "".join(f"；未用 {item['id']}（{_WHY[item['why']]}）" for item in result["excluded"])
        consider("MOVE", f"{group_name}:{'up' if move > 0 else 'down'}", abs(move), group["move_percent"],
                 f"{'📈' if move > 0 else '📉'} 休市读数：{group_name} 较上个美股收盘 {move:+.2f}%（{used} 家平台的中位数，你设的阈值 "
                 f"{group['move_percent']:g}%）{left_out}。这是其他市场的读数，不是美股价格。")
        if result["inconsistent"]:
            consider("INCONSISTENT", f"{group_name}:inconsistent", 1, 1,
                     f"↔️ {group_name} 各平台读数不一致（相差超过 {rules['inconsistent_points']:g} 个百分点）{left_out}。"
                     "这说明数据或流动性有异常，不表示方向。")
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
    return {"status": "ALERTS_CHECKED", "since_close": key, "next_open": next_open.isoformat(), "alerts": raised, "skipped": skipped,
            "composites": composites}


_WHY = {"STALE_LAST_TRADE": "最后成交太久以前", "READ_TOO_EARLY": "读取时刻相差太远", "FAR_FROM_THE_OTHERS": "与其他平台相差太大"}


def change_rules(runtime_dir, *, thresholds=None, when=None, enabled=None, inconsistent_points=None, max_trade_age_seconds=None):
    """Change the user's alert settings without editing the file by hand. Everything is checked before anything is written.

    ``thresholds`` maps a group name to its new move threshold in percent. A
    change that would leave the file invalid is refused and the file stays as
    it was.
    """
    load_rules(runtime_dir)                                   # creates the file when missing, and refuses to build on a broken one
    path = _folder(runtime_dir) / "alerts.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    for name, percent in (thresholds or {}).items():
        if name not in value["groups"]:
            raise ExternalDataError("UNKNOWN_ALERT_GROUP")
        value["groups"][name]["move_percent"] = _between(percent, 0.05, 50)
    if when is not None:
        if when not in ("weekend_windows", "whenever_closed"):
            raise ExternalDataError("INVALID_ALERT_RULES")
        value["when"] = when
    if enabled is not None:
        if type(enabled) is not bool:
            raise ExternalDataError("INVALID_ALERT_RULES")
        value["enabled"] = enabled
    if inconsistent_points is not None:
        value["inconsistent_points"] = _between(inconsistent_points, 0.05, 20)
    if max_trade_age_seconds is not None:
        value["max_trade_age_seconds"] = _between(max_trade_age_seconds, 10, 86400)
    _write(path, value)
    return load_rules(runtime_dir)                            # read back through the same checks every snapshot uses


def describe(runtime_dir, *, now):
    """The settings in force, and for each group the newest saved composite beside its threshold. Reads files only."""
    from .external_store import latest_readings
    rules = load_rules(runtime_dir)
    saved = {row["id"]: row for row in latest_readings(runtime_dir, now=now) if row.get("source") == "composite"}
    groups = []
    for name, group in rules["groups"].items():
        row = saved.get(name, {})
        move = row.get("move_percent")
        groups.append({"group": name, "kind": group["kind"], "threshold_percent": group["move_percent"], "members": list(group["members"]),
                       "latest_move_percent": move, "latest_age_seconds": row.get("age_seconds"),
                       "venues_used": row.get("venues_used"), "alerts_apply_now": row.get("alerts_apply_now"),
                       "would_alert_at_this_level": None if move is None else abs(move) >= group["move_percent"]})
    return {"status": "EXTERNAL_ALERT_SETTINGS", "enabled": rules["enabled"], "when": rules["when"],
            "inconsistent_points": rules["inconsistent_points"], "max_trade_age_seconds": rules["max_trade_age_seconds"], "groups": groups,
            "settings_file": str(_folder(runtime_dir) / "alerts.json"), "orders_submitted": False,
            "note": "A change takes effect at the next snapshot. An alert already raised for this close is not raised again at the same level."}


def add_group(runtime_dir, *, name, kind, move_percent, members):
    """Add a group, or replace one of the same name. Its members are added to the watchlist so that they are read.

    Members must be perpetual or token codes the reader knows; each names its own venue.
    """
    import re
    from .external_markets import source_of
    from .external_store import change_watchlist
    load_rules(runtime_dir)
    if not isinstance(name, str) or not re.fullmatch(r"[A-Z][A-Z0-9]{0,19}", name) or kind not in ("index", "stock"):
        raise ExternalDataError("INVALID_ALERT_GROUP")
    members = list(members) if isinstance(members, (list, tuple)) else None
    if not members or len(members) > 12 or len(set(members)) != len(members) or any(source_of(member) is None for member in members):
        raise ExternalDataError("INVALID_ALERT_GROUP_MEMBERS")
    path = _folder(runtime_dir) / "alerts.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    taken = {member for other, group in value["groups"].items() if other != name for member in group["members"]}
    if taken & set(members):
        raise ExternalDataError("MEMBER_ALREADY_IN_ANOTHER_GROUP")
    value["groups"][name] = {"kind": kind, "move_percent": _between(move_percent, 0.05, 50), "members": members}
    if len(value["groups"]) > 40:
        raise ExternalDataError("INVALID_ALERT_RULES")
    change_watchlist(runtime_dir, add=[(None, member) for member in members])      # first: a group nobody reads would be silent
    _write(path, value)
    return load_rules(runtime_dir)


def remove_group(runtime_dir, name):
    """Remove a group. Its members stay in the watchlist and go on being recorded."""
    load_rules(runtime_dir)
    path = _folder(runtime_dir) / "alerts.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    if name not in value["groups"]:
        raise ExternalDataError("UNKNOWN_ALERT_GROUP")
    del value["groups"][name]
    _write(path, value)
    return load_rules(runtime_dir)
