"""What the owner may read from their phone: short texts about this system's own book. Reading only.

The Telegram listener runs in the collector, which has no order path and
no broker adapter. This module opens the local journal the way the panel does
(mode, environment and account left exactly as saved), reads, and closes it
again. It changes nothing a person would notice and it cannot send, confirm or
cancel anything.

The texts never carry an account number or an amount reported by the broker:
they are built from the system's own tickets and fills, like the panel.
"""
from __future__ import annotations

from .runtime import RuntimeConfig, TradingRuntime, resolve_runtime_dir

KINDS = ("positions", "tickets", "ideas", "system", "prices", "stops", "overnight")
MAX_ROWS = 8
_VIEW = {"LONG": "看多", "EXIT": "退出", "WATCH": "关注"}


NO_LEDGER = "这台电脑上还没有交易账本。先在电脑上运行一次 status 或启动面板。"


def _opener(runtime_dir, *, with_limits=False):
    """How to open the ledger as the panel does, or None when there is none. Never creates one."""
    folder = resolve_runtime_dir(runtime_dir)
    if not (folder / "journal.sqlite3").is_file():
        return None
    from .ui import panel_config
    policy = None
    if with_limits:
        # A confirmation is checked against the owner's limits, so they are loaded where the panel launcher looks for them.
        import os
        from pathlib import Path
        from . import limits_file
        path = Path(os.environ["TRADING_LIMITS_FILE"]) if os.environ.get("TRADING_LIMITS_FILE") else limits_file.default_path()
        try:
            policy = limits_file.load(path) if path is not None else None
        except limits_file.LimitsError:
            policy = None
    config = panel_config(RuntimeConfig(runtime_dir=folder, policy=policy))
    return lambda: TradingRuntime(config)


def text(runtime_dir, what, *, open_runtime=None):
    """One short text. ``what`` is one of KINDS."""
    if what not in KINDS:
        raise ValueError("unknown view")
    open_runtime = open_runtime or _opener(runtime_dir)
    if open_runtime is None:
        # Reading must never create a ledger: an empty one would look like "no positions".
        return NO_LEDGER
    with open_runtime() as runtime:
        return _TEXTS[what](runtime)


def set_price_alert(runtime_dir, symbol, side, price, *, open_runtime=None):
    """A price alert asked for from the phone. A reminder; the same note the panel and the command write."""
    from .price_alerts import PriceAlerts
    open_runtime = open_runtime or _opener(runtime_dir)
    if open_runtime is None:
        return NO_LEDGER
    with open_runtime() as runtime:
        alerts = PriceAlerts(runtime)
        result = alerts.add(symbol=symbol, side=side, price=price, note="from the phone")
        if result["status"] == "REJECTED":
            reasons = {"ALERT_ALREADY_SET": "这个提醒已经设过了。", "TOO_MANY_ALERTS": "价格提醒太多了，先删掉几个。",
                       "INVALID_ALERT_SYMBOL": "代码写法不对。", "INVALID_ALERT_PRICE": "价格写法不对。"}
            return "没有设置：" + reasons.get(result["reason"], result["reason"])
        words = f"已设置：{symbol} {'高于' if side == 'ABOVE' else '低于'} {price} 时提醒。这只是提醒，不是订单。"
        return words + ("" if alerts.watched() else "\n注意：盯盘循环现在没有运行，它运行并有行情时才会盯这个价位。")


def overnight_symbols(runtime_dir, *, open_runtime=None):
    """What the collector reads in the overnight session beside the two index funds: active price alerts, shares held, the strategy's symbols."""
    from .price_alerts import PriceAlerts
    open_runtime = open_runtime or _opener(runtime_dir)
    if open_runtime is None:
        return []
    with open_runtime() as runtime:
        names = [alert["symbol"] for alert in PriceAlerts(runtime).active()]
        names += [position["symbol"] for position in runtime.position_book()["positions"] if position["instrument"] == "EQUITY"]
        return list(dict.fromkeys([*names, *runtime.symbols]))


def overnight_alerts(runtime_dir, *, open_runtime=None):
    from .price_alerts import PriceAlerts
    open_runtime = open_runtime or _opener(runtime_dir)
    if open_runtime is None:
        return []
    with open_runtime() as runtime:
        return PriceAlerts(runtime).active()


def overnight_reached(runtime_dir, alert_id, seen_price, *, open_runtime=None):
    """Record an alert the collector saw reached overnight. A note in the ledger; nothing is bought or sold."""
    from .price_alerts import PriceAlerts
    open_runtime = open_runtime or _opener(runtime_dir)
    if open_runtime is None:
        return False
    with open_runtime() as runtime:
        return PriceAlerts(runtime).reach_overnight(alert_id, seen_price)


def confirm(runtime_dir, code, *, open_runtime=None):
    """The owner's "confirm" from the phone: without a code, what waits; with one, yes to that item. Off unless switched on."""
    from .phone_confirm import PhoneConfirm
    open_runtime = open_runtime or _opener(runtime_dir, with_limits=True)
    if open_runtime is None:
        return NO_LEDGER
    with open_runtime() as runtime:
        gate = PhoneConfirm(runtime)
        return gate.offer() if code is None else gate.redeem(code)


def _positions(runtime):
    from .positions import daily_report
    return daily_report(runtime.position_book()) + "\n手机上看到的是账本里的记录，不含实时报价。"


def _tickets(runtime):
    rows = runtime.desk.list(limit=MAX_ROWS)
    if not rows:
        return "还没有票据。"
    lines = ["最近的票据（最新在前）："]
    for row in rows:
        lines.append(f"- {row['status']}：{row['order']}" + ("\n  ⚠ " + row["warning"] if row.get("warning") else ""))
    lines.append("确认和撤回要在电脑上做。")
    return "\n".join(lines)


def _ideas(runtime):
    from .ideas import IdeaBook
    rows = [idea for idea in IdeaBook(runtime).list(limit=40) if idea["status"] == "NEW"][:MAX_ROWS]
    if not rows:
        return "没有待定的研究想法。"
    lines = ["待定的研究想法："]
    for idea in rows:
        levels = "，".join(f"{label} {idea[name]}" for name, label in (("entry", "入场"), ("stop", "止损"), ("target", "目标")) if idea.get(name))
        lines.append(f"- {idea['symbol']} {_VIEW[idea['direction']]}（{idea['source']}，到 {idea['valid_until']}）：{idea['thesis'][:160]}"
                     + (f"\n  {levels}" if levels else ""))
    lines.append("想法只是记录，不是订单。")
    return "\n".join(lines)


def _system(runtime):
    status = runtime.status()
    policy = status["policy"]
    block = runtime.entries_blocked()
    lines = [f"运行方式：{policy['mode']}，环境：{policy['environment']}" + ("，已暂停" if policy["paused"] else ""),
             "盯盘循环：" + ("在运行" if runtime._watch_alive() else "没有运行（确认过的订单不会发出，止损不在保护）"),
             f"结果不明的订单：{status['unresolved_intents']}", f"在途订单：{len(runtime._working_intents())}"]
    if block:
        lines.append("今天的亏损已到你设的上限：新买入已停止，卖出、撤单和止损照常。")
    return "\n".join(lines)


def _prices(runtime):
    from .price_alerts import PriceAlerts
    alerts = PriceAlerts(runtime)
    rows = alerts.list(limit=MAX_ROWS * 2)
    if not rows:
        return "没有价格提醒。发“价格 NVDA 高于 200”可以设一个。"
    lines, watched = ["价格提醒："], alerts.watched()
    for row in rows[:MAX_ROWS * 2]:
        side = "高于" if row["side"] == "ABOVE" else "低于"
        if row["status"] == "ACTIVE":
            lines.append(f"- {'在盯' if watched else '已设'}：{row['symbol']} {side} {row['price']}")
        else:
            lines.append(f"- 已到：{row['symbol']} {side} {row['price']}（当时 {row['seen_price']}）")
    if not watched:
        lines.append("盯盘循环现在没有运行，白天的价位暂时没有人盯。")
    lines.append("夜盘（纽约时间 20:00 到 04:00）由采集窗口盯着，用的是 moomoo 夜盘价。")
    return "\n".join(lines)


def _overnight(runtime):
    from . import overnight
    from .veighna_bridge import _at
    return overnight.text(runtime.runtime_dir, now=_at(runtime.clock()))


def _stops(runtime):
    """Shares this system holds that no stop of today is watching. Empty when every share is covered.

    A stop here lasts one trading day, so shares held overnight start the next
    day with none. Only stops that are armed today count as watching.
    """
    import json
    from .veighna_bridge import _at
    now = _at(runtime.clock())
    armed, unconfirmed = {}, set()
    for row in runtime.db.execute("SELECT * FROM tickets WHERE status IN ('ARMED','AWAITING_CONFIRMATION')").fetchall():
        row, spec = dict(row), json.loads(row["spec"])
        if (spec.get("side") != "SELL" or spec.get("order_type") not in ("STOP", "TRAILING_STOP")
                or spec.get("instrument_type", "EQUITY") != "EQUITY" or runtime.desk._invalid(row, now)):
            continue
        if row["status"] == "ARMED":
            armed[spec["symbol"]] = armed.get(spec["symbol"], 0) + int(spec["quantity"])
        else:
            unconfirmed.add(spec["symbol"])
    lines = []
    for position in runtime.position_book()["positions"]:
        symbol, held = position["symbol"], position["quantity"]
        covered = min(held, armed.get(symbol, 0))
        if position["instrument"] != "EQUITY" or covered >= held:
            continue
        words = "今天没有止损在盯" if not covered else f"只有 {covered} 股有止损在盯"
        lines.append(f"- {symbol} 持有 {held} 股：{words}" + ("（有一张止损票据还没确认）" if symbol in unconfirmed else "")
                     + ("；它由策略管理，策略按信号卖出，不设止损" if symbol in runtime.symbols else ""))
    if not lines:
        return ""
    return "\n".join(["⚠ 没有止损的持仓：", *lines[:MAX_ROWS], "止损只在当天有效，隔夜的持仓要重新记一张。记录和确认要在电脑上做。"])


_TEXTS = {"positions": _positions, "tickets": _tickets, "ideas": _ideas, "system": _system, "prices": _prices, "stops": _stops, "overnight": _overnight}
