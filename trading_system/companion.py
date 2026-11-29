"""Two jobs the collector does beside its readings: notice a watch loop that died, and send a brief before the open.

Both only read the local ledger and send a message to the owner's own chat.
Neither can send, confirm or cancel an order.

Why the collector does them: a watch loop that was killed, or whose computer
froze, cannot say that it stopped. Another process has to notice. The collector
is the one that is meant to stay open, also when no watch loop runs.

What each one remembers is kept in a small file beside the readings, so that
the same thing is not told twice.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3
from zoneinfo import ZoneInfo

from .runtime import resolve_runtime_dir

GRACE_SECONDS = 180                 # a heartbeat this far in the past means the loop is gone, not late
BRIEF_LEAD_SECONDS = 3600           # the brief goes out in the hour before the open
MAX_TEXT = 3800
_NY = ZoneInfo("America/New_York")


def _state_path(runtime_dir):
    return resolve_runtime_dir(runtime_dir) / "external" / "companion.json"


def _state(runtime_dir):
    try:
        value = json.loads(_state_path(runtime_dir).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember(runtime_dir, **changes):
    path = _state_path(runtime_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps({**_state(runtime_dir), **changes}), encoding="utf-8")
    os.replace(temporary, path)


def _utc(value):
    if value.tzinfo is None:
        raise ValueError("a time zone is needed")
    return value.astimezone(timezone.utc)


def watchdog(runtime_dir, *, now, send):
    """Ring once when a watch loop stopped beating without stopping in an orderly way.

    An orderly stop removes the loop's heartbeat from the ledger. A heartbeat
    that is still there and has run out therefore means the loop was killed, or
    its computer slept or froze. The ledger is opened read-only.
    """
    now = _utc(now)
    journal = resolve_runtime_dir(runtime_dir) / "journal.sqlite3"
    if not journal.is_file():
        return {"status": "NO_LEDGER"}
    try:
        connection = sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            row = connection.execute("SELECT expires FROM leases WHERE name='watch'").fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return {"status": "LEDGER_NOT_READ"}
    if row is None:
        return {"status": "WATCH_NOT_RUNNING"}             # never started, or stopped in an orderly way
    try:
        expires = _utc(datetime.fromisoformat(str(row[0]).replace("Z", "+00:00")))
    except ValueError:
        return {"status": "LEDGER_NOT_READ"}
    if expires >= now - timedelta(seconds=GRACE_SECONDS):
        return {"status": "WATCH_ALIVE"}
    stamp = expires.isoformat()
    if _state(runtime_dir).get("watchdog_told") == stamp:
        return {"status": "ALREADY_TOLD", "last_beat": stamp}
    if send is None:
        return {"status": "WATCH_DIED_NOT_TOLD", "last_beat": stamp}
    text = ("🛑 盯盘循环没有正常停止，但已经不在运行了。最后一次心跳："
            + expires.astimezone(_NY).strftime("%m-%d %H:%M") + "（纽约时间）。\n"
            "确认过的订单不会发出，止损不在保护。请在电脑上重新启动盯盘循环；重新启动后它会先和券商对账。")
    send(text, True)                                        # if this raises, nothing is remembered and the next round tries again
    _remember(runtime_dir, watchdog_told=stamp)
    return {"status": "WATCH_DIED_TOLD", "last_beat": stamp}


def morning_brief(runtime_dir, *, now, send, sections, closed_period=None):
    """Once per session, in the hour before the open: what the system holds and what is waiting. Silent.

    ``sections`` are functions that each return a text; one that fails is left
    out, so that a locked ledger does not cost the whole brief.
    """
    now = _utc(now)
    if closed_period is None:
        from .external_alerts import closed_period
    _, next_open, open_now = closed_period(now)
    ahead = (next_open - now).total_seconds()
    if open_now or not 0 < ahead <= BRIEF_LEAD_SECONDS:
        return {"status": "BRIEF_NOT_DUE"}
    stamp = _utc(next_open).isoformat()
    if _state(runtime_dir).get("brief_sent") == stamp:
        return {"status": "BRIEF_ALREADY_SENT", "session_open": stamp}
    if send is None:
        return {"status": "BRIEF_NOT_SENT", "session_open": stamp}
    parts = []
    for section in sections:
        try:
            text = section()
        except Exception:
            continue
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
    if not parts:
        return {"status": "BRIEF_NOTHING_TO_SAY", "session_open": stamp}
    head = "☀️ 开盘前简报 · " + next_open.astimezone(_NY).strftime("%m-%d") + "，" + str(max(1, round(ahead / 60))) + " 分钟后开盘"
    send((head + "\n\n" + "\n\n".join(parts))[:MAX_TEXT], False)
    _remember(runtime_dir, brief_sent=stamp)
    return {"status": "BRIEF_SENT", "session_open": stamp, "sections": len(parts)}
