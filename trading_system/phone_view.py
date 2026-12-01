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

KINDS = ("positions", "tickets", "ideas", "system", "prices", "stops", "overnight", "review", "fills")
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


def text(runtime_dir, what, *, open_runtime=None, quotes=None):
    """One short text. ``what`` is one of KINDS. ``quotes`` reads last prices for the positions view: symbols -> {symbol: {"price", "at"}}."""
    if what not in KINDS:
        raise ValueError("unknown view")
    open_runtime = open_runtime or _opener(runtime_dir)
    if open_runtime is None:
        # Reading must never create a ledger: an empty one would look like "no positions".
        return NO_LEDGER
    with open_runtime() as runtime:
        return _positions(runtime, quotes) if what == "positions" else _TEXTS[what](runtime)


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


STOP_LEVEL_MAX_AGE_SECONDS = 4 * 24 * 3600          # a stop of Friday still speaks on Sunday night; an older one says nothing


def overnight_stop_levels(runtime_dir, *, open_runtime=None):
    """The stop of the last trading day for each stock still held: [{"symbol", "price", "quantity"}]. Reading only.

    Only a stop that was confirmed and then ended with the day counts. One
    that was withdrawn, fired or never confirmed says nothing about where the
    owner wants to be told, so it is left out.
    """
    import json
    from datetime import datetime
    from .veighna_bridge import _at
    open_runtime = open_runtime or _opener(runtime_dir)
    if open_runtime is None:
        return []
    with open_runtime() as runtime:
        held = {position["symbol"]: position["quantity"] for position in runtime.position_book()["positions"] if position["instrument"] == "EQUITY"}
        now, levels = _at(runtime.clock()), {}
        if not held:
            return []
        for row in runtime.db.execute("SELECT spec,updated_at FROM tickets WHERE status='EXPIRED' AND confirmed_at IS NOT NULL "
                                      "ORDER BY updated_at DESC LIMIT 200"):
            try:
                spec = json.loads(row["spec"])
                age = (now - _at(datetime.fromisoformat(row["updated_at"].replace("Z", "+00:00")))).total_seconds()
            except (ValueError, TypeError, AttributeError):
                continue
            symbol = spec.get("symbol")
            if (spec.get("side") != "SELL" or spec.get("order_type") != "STOP" or symbol not in held or symbol in levels
                    or not spec.get("stop_price") or not 0 <= age <= STOP_LEVEL_MAX_AGE_SECONDS):
                continue
            levels[symbol] = {"symbol": symbol, "price": str(spec["stop_price"]), "quantity": held[symbol]}
        # A stop that is kept across days is still there tonight: its own level speaks, and says that it is still armed.
        for row in runtime.db.execute("SELECT spec FROM tickets WHERE status='ARMED' AND keep IS NOT NULL ORDER BY updated_at DESC LIMIT 200"):
            try:
                spec = json.loads(row["spec"])
            except (ValueError, TypeError):
                continue
            symbol = spec.get("symbol")
            if spec.get("side") == "SELL" and spec.get("order_type") == "STOP" and symbol in held and spec.get("stop_price"):
                levels[symbol] = {"symbol": symbol, "price": str(spec["stop_price"]), "quantity": held[symbol], "armed": True}
        return list(levels.values())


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


_STOP_REASONS = {"NOTHING_HELD_OF_THIS_SYMBOL": "本系统没有持有这只股票。", "EVERY_SHARE_ALREADY_HAS_A_STOP_TICKET": "这只股票的每一股今天都已经有止损票据了。发“止损”可以看。",
                 "TODAYS_SESSION_IS_OVER": "今天已经收盘了。止损只在记下它的那个交易日有效，请在下一个交易日开盘前再发。",
                 "STOP_NOT_UNDER_THE_LAST_PRICE": "这个止损价不低于最新价，一生效就会立刻卖出，所以没有记。",
                 "LARGEST_LOSS_EXCEEDS_THE_COST": "这个亏损额比这些股票的成本还大。", "INVALID_LARGEST_LOSS": "亏损额写法不对。", "INVALID_STOP_PRICE": "止损价写法不对。",
                 "QUANTITY_EXCEEDS_POLICY": "持有的股数超过了你限额里的每单最多股数，要在电脑上分开记。",
                 "STOP_NEEDS_PROTECTED_LIMIT_SETTING": "限额文件里止损的发出方式不是保护限价，手机上不能设。"}


def set_stop(runtime_dir, symbol, basis, value, *, quotes, open_runtime=None):
    """A sell stop asked for from the phone, for shares this system holds. Recorded only; a code makes it active.

    ``basis`` is "PRICE" (``value`` is the stop price per share) or "LOSS"
    (``value`` is the most the shares may lose in USD from their cost).
    ``quotes`` reads the last price; without one nothing is recorded, because
    a stop that is not under the market would sell at once.
    """
    from .phone_confirm import PhoneConfirm
    open_runtime = open_runtime or _opener(runtime_dir, with_limits=True)
    if open_runtime is None:
        return NO_LEDGER
    symbol = str(symbol).upper()
    try:
        last = quotes([symbol]).get(symbol, {}).get("price")
    except Exception:
        last = None
    if last is None:
        return "现在读不到这只股票的价格，无法核对止损价是否低于市价，所以没有记。稍后再试，或在电脑上记。"
    with open_runtime() as runtime:
        gate = PhoneConfirm(runtime)
        for earlier in gate.waiting_stops():
            runtime.desk.drop_unconfirmed_stop(earlier)     # an earlier try that was never confirmed makes way for this one
        ticket = runtime.desk.protect(symbol, **({"max_loss": value} if basis == "LOSS" else {"stop_price": value}), last_price=last)
        if ticket.get("status") == "REJECTED":
            return "没有记：" + _STOP_REASONS.get(ticket["reason"], str(ticket["reason"]))
        if ticket.get("status") != "AWAITING_CONFIRMATION":
            return "记下了，但现在的运行方式下它不会生效（状态 " + str(ticket.get("status")) + "）。请在电脑上看。"
        shown = ticket["protects"]
        loss = shown["loss_at_stop_usd"]
        result = f"触发时大约亏 {loss} 美元" if not loss.startswith("-") else f"触发时大约赚 {loss[1:]} 美元"
        label = f"卖出止损 {symbol} {shown['shares']} 股，止损价 {shown['stop_price']}"
        code = gate.stop_code(ticket["ticket_id"], label)
        if code is None:
            return "已记下，但错误的确认码太多，手机确认暂时关闭了。请在电脑的面板上确认这张止损。"
        average = shown["average_cost"].rstrip("0").rstrip(".") if "." in shown["average_cost"] else shown["average_cost"]
        return (f"已记下，还没有生效：\n{label}（成本均价 {average}，最新价 {last}，{result}）。\n"
                + (f"注意：本系统持有 {shown['shares_held']} 股，其余的已经有止损票据。\n" if shown["shares"] != shown["shares_held"] else "")
                + f"点下面的按钮确认，或者只回这四位确认码 {code}，它才开始盯盘。五分钟内有效，不确认就不会生效。\n"
                "确认后它一直有效，直到触发或你在电脑上撤回；只在常规交易时段、电脑上的盯盘循环运行时盯着。"
                "触发后发出的是保护限价单，成交价可能比止损价差，也可能不成交；隔夜跳空低开时尤其如此。")


def request_limit(runtime_dir, name, value, *, open_runtime=None, limits_path=None):
    """A change of the daily loss limit or of the gap rule asked for from the phone. Nothing changes until its code comes back.

    ``value`` is the new number as text, or None to switch that limit off.
    """
    import os
    from pathlib import Path
    from . import limits_file
    from .orders import OrderError
    from .phone_confirm import PhoneConfirm
    from .policy import StrategyPolicy
    if name not in limits_file.SOFT:
        return "这个数不能在手机上改。"
    open_runtime = open_runtime or _opener(runtime_dir, with_limits=True)
    if open_runtime is None:
        return NO_LEDGER
    path = limits_path or (Path(os.environ["TRADING_LIMITS_FILE"]) if os.environ.get("TRADING_LIMITS_FILE") else limits_file.default_path())
    try:
        current = limits_file.load(path)
        wanted = {key: item for key, item in {**current.to_dict(), name: value}.items() if item is not None}
        StrategyPolicy.from_dict(wanted)
    except limits_file.LimitsError:
        return "这台电脑上没有可用的限额文件，手机上改不了。"
    except OrderError:
        return ("没有修改：亏损上限要写成大于零的美元数，例如 15000。" if name == "max_daily_loss"
                else "没有修改：跳空要写成 0 到 20 之间的百分数，例如 5。")
    before = getattr(current, name)
    if before == value:
        return "现在已经是这个数了，没有需要改的。"
    unit = (lambda item: "不设" if item is None else f"{item} 美元") if name == "max_daily_loss" else (lambda item: "不设" if item is None else f"{item}%")
    label = ("当日亏损上限 " if name == "max_daily_loss" else "跳空下限 ") + unit(before) + " → " + unit(value)
    with open_runtime() as runtime:
        code = PhoneConfirm(runtime).limit_code({name: value}, label)
    if code is None:
        return "错误的确认码太多，手机确认暂时关闭了。请在电脑的面板上改。"
    meaning = ("当天亏到这个数，系统就不再开新仓；卖出和止损照常，不会自动平仓。今天如果已经触发过，改了也要到明天才重新计算。"
               if name == "max_daily_loss" else
               "卖出止损触发时，如果价格已经跌过了止损价下方的保护限价（跳空），只要比止损价低不超过这个百分比，就按当时的价格挂卖单；"
               "跌得更多就不卖，手机会响。不设的话，跳空时卖单按止损价挂，可能不成交。")
    return f"要修改：{label}。\n{meaning}\n点下面的按钮确认，或者只回这四位确认码 {code}。五分钟内有效，不确认就不会改。"


def confirm_stop(runtime_dir, code, *, open_runtime=None):
    """The code for a stop recorded from the phone: it starts watching."""
    from .phone_confirm import PhoneConfirm
    open_runtime = open_runtime or _opener(runtime_dir, with_limits=True)
    if open_runtime is None:
        return NO_LEDGER
    with open_runtime() as runtime:
        answer = PhoneConfirm(runtime).redeem_stop(code)
        if answer.startswith("这个确认码不对"):
            return "这个确认码不对、已用过或已过期。重新发一次“止损 MU 673”那样的话，取一个新的确认码。"
        if answer.startswith("已确认"):
            # In the owner's words: the state names of the ledger mean nothing on a phone.
            answer = answer.replace("\n状态 ARMED。", "\n已开始盯盘。").replace("NO WATCH LOOP IS RUNNING: this stop is NOT protecting until `watch` runs",
                                                                         "电脑上的盯盘循环现在没有运行：它启动之后这张止损才在保护。")
            return "🛡 " + answer
        return answer


def confirm(runtime_dir, code, *, open_runtime=None):
    """The owner's "confirm" from the phone: without a code, what waits; with one, yes to that item. Off unless switched on."""
    from .phone_confirm import PhoneConfirm
    open_runtime = open_runtime or _opener(runtime_dir, with_limits=True)
    if open_runtime is None:
        return NO_LEDGER
    with open_runtime() as runtime:
        gate = PhoneConfirm(runtime)
        return gate.offer() if code is None else gate.redeem(code)


def _positions(runtime, quotes=None):
    """The book, with a price for each stock when one can be read. Options get no price here."""
    from zoneinfo import ZoneInfo
    from .positions import BookError, daily_report
    book = runtime.position_book()
    stocks = [item["symbol"] for item in book["positions"] if item["instrument"] == "EQUITY"]
    found = {}
    if quotes is not None and stocks:
        try:
            found = {symbol: entry for symbol, entry in quotes(stocks).items() if symbol in stocks and entry.get("at") is not None}
        except Exception:
            found = {}                                     # no price is better than no answer
    if not found:
        return daily_report(book) + "\n手机上看到的是账本里的记录，不含实时报价。"
    try:
        book = runtime.position_book(marks={symbol: entry["price"] for symbol, entry in found.items()})
    except BookError:
        return daily_report(book) + "\n手机上看到的是账本里的记录，不含实时报价。"
    oldest = min(entry["at"] for entry in found.values()).astimezone(ZoneInfo("America/New_York"))
    return (daily_report(book) + f"\n现价是 moomoo 报价里常规时段的最新成交价（最早一个的报价时间：纽约 {oldest.strftime('%m-%d %H:%M')}），"
            "不是盘前、盘后或夜盘的价格。其余来自账本。")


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


def _review(runtime):
    from . import day_review
    from .veighna_bridge import _at
    return day_review.text(runtime.runtime_dir, now=_at(runtime.clock()))


def _fills(runtime):
    from . import execution_quality
    from .veighna_bridge import _at
    return execution_quality.text(runtime.runtime_dir, now=_at(runtime.clock()))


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
    return "\n".join(["⚠ 没有止损的持仓：", *lines[:MAX_ROWS], "可以在手机上发“止损 MU 673”（每股止损价）或“止损 MU 亏 10000”（最多亏多少美元），也可以在面板“给持仓设止损”里记：这样设的止损跨日有效，直到触发或撤回。"
                      "在票据表单里记的止损只在当天有效，隔夜的持仓要重新记一张。"])


_TEXTS = {"positions": _positions, "tickets": _tickets, "ideas": _ideas, "system": _system, "prices": _prices, "stops": _stops, "overnight": _overnight, "review": _review, "fills": _fills}
