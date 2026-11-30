"""The review of one trading day, from the system's own ledger. Reading only.

What happened on one New York date: when the watch loop ran, which tickets
were recorded and what became of them, the fills, the stops, how the strategy's
captures went, the close-of-day job, and the things that need a look. The
ledger is opened read-only, no market and no account is read, and nothing here
can record, confirm or send an order.

It says what the ledger says. It does not judge whether a trade was good, and
it knows nothing of orders placed by hand in the broker's app.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import sqlite3
from zoneinfo import ZoneInfo

from .runtime import resolve_runtime_dir

_NY = ZoneInfo("America/New_York")
MAX_LINES = 8
# Events that always deserve a look, with what to say. The time is put in front.
_LOOK = {"RECOVERY_SUBMISSION_UNKNOWN": "有一张订单结果不明", "OMS_SYNC_FAILED": "订单视图与账本不同步，新订单被阻断",
         "CLOSE_OF_DAY_FAILED": "收盘前的撤单作业出错", "CLOSE_OF_DAY_PENDING": "收盘前仍有订单没有确认结束",
         "TRIGGER_UNPROTECTED": "有一张止损没有在保护持仓", "TRIGGER_CHILD_NOT_SENT": "止损触发了，但卖单没有发出",
         "DESK_STEP_SKIPPED": "票据处理有一步被跳过", "WATCH_STEP_SKIPPED": "盯盘循环有一步被跳过",
         "NOTIFY_BACKLOG_SKIPPED": "有一批较早的事件没有逐条通知"}
_BAD_TICKET = {"NOT_SENT": "已确认的票据没有发出", "SUBMISSION_UNKNOWN": "订单结果不明", "TRIGGERED_NOTHING_SENT": "止损触发了但什么都没发出",
               "TRIGGER_INVALID": "止损触发时条件不成立", "NOT_ARMED": "配套的止损没有启动"}
_CAPTURE_BAD = {"DATA_REVISION_BLOCKED": "行情方改了已记录的 K 线，被拦", "CAPTURE_FAILED": "读取失败"}


def _moment(stamp):
    return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone(_NY)


def _order(spec):
    if not isinstance(spec, dict):
        return "一张票据"
    side = "买入" if spec.get("side") == "BUY" else "卖出"
    kind = {"LIMIT": "限价", "STOP": "止损", "TRAILING_STOP": "跟踪止损"}.get(spec.get("order_type"), str(spec.get("order_type") or ""))
    return f"{side} {spec.get('symbol')} {spec.get('quantity')} 股（{kind}）"


def review(runtime_dir, *, day=None, now=None):
    """The facts of one New York date as a dict. ``day`` is a date or 'YYYY-MM-DD'; default is today in New York."""
    now = (now or datetime.now(timezone.utc)).astimezone(_NY)
    day = now.date() if day is None else (datetime.strptime(day, "%Y-%m-%d").date() if isinstance(day, str) else day)
    journal = resolve_runtime_dir(runtime_dir) / "journal.sqlite3"
    if not journal.is_file():
        return {"status": "NO_LEDGER", "date": day.isoformat(), "orders_submitted": False}
    connection = sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        events = []
        for row in connection.execute("SELECT at,kind,payload FROM audit ORDER BY id"):
            try:
                at = _moment(row["at"])
                payload = json.loads(row["payload"])
            except (ValueError, TypeError):
                continue
            if at.date() == day and isinstance(payload, dict):
                events.append((at, row["kind"], payload))
        specs = {}
        for row in connection.execute("SELECT id,spec FROM tickets"):
            try:
                specs[row["id"]] = json.loads(row["spec"])
            except (ValueError, TypeError):
                pass
    finally:
        connection.close()

    clock = lambda at: at.strftime("%H:%M")
    counts = Counter(kind for _, kind, _ in events)
    watch = [(clock(at), "started" if kind == "WATCH_STARTED" else "stopped") for at, kind, _ in events if kind in ("WATCH_STARTED", "WATCH_STOPPED")]
    recorded = [(clock(at), _order(specs.get(payload.get("ticket_id")))) for at, kind, payload in events if kind == "TICKET_RECORDED"]
    fills = [(clock(at), payload) for at, kind, payload in events if kind == "FILL_RECORDED"]
    fired = [(clock(at), payload) for at, kind, payload in events if kind == "TRIGGER_FIRED"]
    withdrawn, look = [], []
    for at, kind, payload in events:
        status = payload.get("status")
        order = _order(specs.get(payload.get("ticket_id")))
        if kind == "TICKET_STATUS" and status == "CANCELLED":
            spec = specs.get(payload.get("ticket_id")) or {}
            stop = spec.get("side") == "SELL" and spec.get("order_type") in ("STOP", "TRAILING_STOP")
            # Older ledgers do not say what state the ticket was in: a withdrawn sell stop is shown either way.
            guarded = payload.get("stop_withdrawn") is not None or (stop and "was" not in payload)
            withdrawn.append((clock(at), order, guarded))
            if guarded:
                look.append((clock(at), f"止损被撤回：{order}，之后这些股票没有止损"))
        elif kind == "TICKET_STATUS" and status in _BAD_TICKET:
            look.append((clock(at), f"{_BAD_TICKET[status]}：{order}"))
        elif kind == "DAILY_LOSS_STOP":
            look.append((clock(at), "成交记录不自洽，当天不再开新仓" if payload.get("reason") == "BOOK_UNREADABLE" else
                         f"当日亏损到线（当日结果 {payload.get('result')} 美元，上限 {payload.get('limit')} 美元），之后不再开新仓"))
        elif kind in _LOOK:
            look.append((clock(at), _LOOK[kind]))
    captures = {"committed": counts["CAPTURE_COMMITTED"], **{kind: counts[kind] for kind in _CAPTURE_BAD if counts[kind]},
                "volume_corrections_kept_first": counts["BAR_VOLUME_REVISION_KEPT_FIRST"]}
    first_bad = {kind: next(clock(at) for at, name, _ in events if name == kind) for kind in _CAPTURE_BAD if counts[kind]}
    for kind, at in first_bad.items():
        look.append((at, f"策略采集从这时起出问题（{_CAPTURE_BAD[kind]}），当天共 {counts[kind]} 次"))
    look.sort(key=lambda item: item[0])
    close = {"entered": next((clock(at) for at, kind, _ in events if kind == "CLOSE_WINDOW_ENTERED"), None),
             "cancelled_orders": next((payload.get("cancelled_orders") for _, kind, payload in reversed(events) if kind == "DAILY_CANCEL_REPORT"), None),
             "result_written": counts["DAILY_RESULT_REPORT"] > 0}
    return {"status": "DAY_REVIEW", "date": day.isoformat(), "events": len(events), "watch": watch, "tickets_recorded": recorded,
            "tickets_withdrawn": withdrawn, "fills": fills, "stops_fired": fired, "captures": captures, "captures_first_problem_at": first_bad,
            "close_of_day": close, "needs_a_look": look, "orders_submitted": False}


def text(runtime_dir, *, day=None, now=None):
    """The same in words, in Chinese, short enough for a phone."""
    seen = review(runtime_dir, day=day, now=now)
    if seen["status"] == "NO_LEDGER":
        return "这台电脑上还没有交易账本。"
    lines = [f"📋 {seen['date']} 复盘（本系统自己的账本，纽约时间）"]
    if not seen["events"]:
        return lines[0] + "\n这一天账本里没有任何记录：盯盘循环没有运行过。"
    starts = [at for at, what in seen["watch"] if what == "started"]
    stops = [at for at, what in seen["watch"] if what == "stopped"]
    lines.append("盯盘：" + (f"{'、'.join(starts[:4])} 启动" if starts else "这一天没有启动记录")
                 + (f"，{'、'.join(stops[:4])} 停止" if stops else ("，之后没有停止记录" if starts else "")) + "。")
    lines.append(f"票据：记录 {len(seen['tickets_recorded'])} 张，撤回 {len(seen['tickets_withdrawn'])} 张。")
    for at, order in seen["tickets_recorded"][:MAX_LINES]:
        lines.append(f"  {at} 记录 {order}")
    lines.append(f"成交：{len(seen['fills'])} 笔。")
    for at, fill in seen["fills"][:MAX_LINES]:
        lines.append(f"  {at} {'买入' if fill.get('side') == 'BUY' else '卖出'} {fill.get('symbol')} {fill.get('quantity')}，价格 {fill.get('price')}")
    lines.append(f"止损触发：{len(seen['stops_fired'])} 次。")
    captures = seen["captures"]
    bad = [f"{_CAPTURE_BAD[kind]} {captures[kind]} 次（第一次 {seen['captures_first_problem_at'][kind]}）" for kind in _CAPTURE_BAD if kind in captures]
    lines.append(f"策略采集：成功 {captures['committed']} 次" + ("；" + "；".join(bad) if bad else "")
                 + (f"；成交量小幅修正 {captures['volume_corrections_kept_first']} 处，沿用首次读到的值" if captures["volume_corrections_kept_first"] else "") + "。")
    close = seen["close_of_day"]
    if close["entered"]:
        lines.append(f"收盘前任务：{close['entered']} 运行" + (f"，撤掉 {close['cancelled_orders']} 张未成交订单" if close["cancelled_orders"] is not None else "")
                     + ("，当日结果已写出。" if close["result_written"] else "，当日结果还没有写出。"))
    else:
        lines.append("收盘前任务：这一天没有运行记录。")
    if seen["needs_a_look"]:
        lines.append("⚠ 需要看的：")
        lines += [f"  {at} {what}" for at, what in seen["needs_a_look"][:MAX_LINES]]
        if len(seen["needs_a_look"]) > MAX_LINES:
            lines.append(f"  另有 {len(seen['needs_a_look']) - MAX_LINES} 条，在电脑上运行 review 看全部。")
    else:
        lines.append("没有需要特别看的事。")
    lines.append("这是账本里记下的事，不含手工在 App 里下的单，也不评价交易好坏。")
    return "\n".join(lines)
