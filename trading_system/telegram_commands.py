"""A few commands the owner may send to their own Telegram bot. Reminder settings and reading only: never an order.

What can be done from the phone, and nothing else:
- ask for the current readings and settings;
- change the alert threshold of a group;
- turn the alerts on or off, and choose when they apply.

- read this system's own book (positions, tickets, ideas, state), through a
  function the caller passes in; this module cannot open the ledger itself.

What cannot be done from the phone, by design: recording, confirming or
cancelling an order or a ticket, changing the mode, pausing or resuming
trading, changing limits. A Telegram account can be lost or taken over; whoever
holds it can then change when reminders ring, and nothing about the account.

Who is listened to: only messages from the one chat written in the local
settings file, in a private chat, sent by that same person. Anything else is
dropped without an answer. A message older than two minutes is not carried out:
after the program was off, yesterday's "turn alerts off" must not act today.
The first time the listener runs, everything already waiting is skipped.

The commands are fixed words, in English or Chinese. There is no free
conversation here: a sentence that is not one of them gets the list of what can
be said.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

from . import external_alerts, notify
from .external_markets import ExternalDataError

MAX_COMMAND_AGE_SECONDS = 120
MAX_COMMANDS_PER_POLL = 5
HELP = ("可以发这些（中英文都行）：\n"
        "状态 / status：提醒设置和各组现在的读数\n"
        "阈值 NVDA 1.5 / set NVDA 1.5：把一个组的提醒阈值改成 1.5%\n"
        "提醒 开 / 提醒 关 / alerts on / alerts off\n"
        "时段 周末 / 时段 休市 / when weekend / when closed：只在周末和假期提醒，或美股休市时都提醒\n"
        "帮助 / help\n"
        "这里只能改提醒，不能下单、确认订单或暂停交易。")
HELP_VIEW = ("还可以查看（只读）：\n"
             "持仓 / positions：本系统的持仓和盈亏\n"
             "票据 / tickets：最近的票据和状态\n"
             "想法 / ideas：待定的研究想法\n"
             "系统 / system：运行方式、盯盘是否在运行")
# What "help" answers when the system's book can be read: everything the phone can do, and what it cannot.
GUIDE = ("📖 LevyTrade 使用指南（发给机器人的话，中英文都行）\n\n"
         "【查看，只读】\n"
         "系统 / system：运行方式、盯盘是否在运行、有没有结果不明的订单\n"
         "持仓 / positions：本系统的持仓和盈亏（账本里的持仓，加一次行情读到的现价）\n"
         "票据 / tickets：最近的票据和状态\n"
         "想法 / ideas：待定的研究想法（含入场、止损、目标价）\n"
         "状态 / status：各组现在的涨跌和提醒阈值\n"
         "价格 / prices：你设的价格提醒\n"
         "止损 / stops：哪些持仓今天没有止损在盯\n"
         "夜盘 / overnight：夜盘（纽约时间 20:00 到 04:00）最近读到的价格\n"
         "复盘 / review：今天账本里发生了什么，哪些事需要看\n"
         "成交质量 / tca：今天成交的订单相对到达价、之后走势和成交量加权均价怎么样\n\n"
         "【改提醒设置】\n"
         "阈值 NVDA 1.5 / set NVDA 1.5：把一个组的提醒阈值改成 1.5%\n"
         "提醒 开 / 提醒 关：打开或关闭提醒（读数照常记录）\n"
         "时段 周末 / 时段 休市：只在周末和假期提醒，或美股休市时都提醒\n"
         "价格 NVDA 高于 200 / price NVDA below 150：某只股票到价时提醒（白天要盯盘循环在运行；夜盘由采集窗口盯）\n\n"
         "【给持仓设止损】\n"
         "止损 MU 673 / stop MU 673：按每股止损价，给本系统持有的 MU 记一张卖出止损\n"
         "止损 MU 亏 10000 / stop MU loss 10000：按最多亏多少美元（从成本算），系统换算成止损价\n"
         "确认：点回复下面的“确认这张止损”按钮，或只回四位确认码（例如 4821），之后才开始盯盘。跨日有效，直到触发或你在电脑上撤回；只在常规时段、盯盘循环运行时盯着\n\n"
         "【改两个“什么时候停”的数】\n"
         "亏损上限 15000 / loss limit 15000：当天亏到这个数就不再开新仓（不会自动卖出）。亏损上限 关：不设\n"
         "跳空 5 / gap 5：止损触发时价格已经跳空，比止损价低 5% 以内照样按当时价格卖，超过就不卖并响铃。跳空 关：不设\n"
         "这两个也要点回复下面的按钮（或回四位确认码）才生效\n\n"
         "【确认订单（默认关闭，要先在电脑上打开）】\n"
         "确认 / confirm：列出等你确认的订单，每个带一个四位确认码\n"
         "确认 4821：同意那一笔。确认码五分钟内有效，只能用一次\n\n"
         "【会自动推送给你的】\n"
         "会响：订单结果不明、当日亏损到线、止损没有在保护、盯盘停止（包括被强行关掉或电脑死机）、休市时某组涨跌超过阈值\n"
         "静音：开盘前一小时内的简报、订单发出、成交、每日结果、记下一条研究想法\n\n"
         "【手机上不能做的】\n"
         "买入、撤回订单、暂停或恢复交易、改每单股数和金额。这些要在电脑的面板上做。\n\n"
         "电脑上的采集窗口开着，这些才有回复；发出超过两分钟还没被处理的指令不会补执行。")
# Words that only read. They are answered by a function the caller passes in; this module cannot open the ledger itself.
_VIEWS = {"positions": "positions", "position": "positions", "持仓": "positions", "仓位": "positions", "盈亏": "positions", "pnl": "positions",
          "tickets": "tickets", "票据": "tickets", "订单": "tickets", "ideas": "ideas", "想法": "ideas",
          "system": "system", "系统": "system", "prices": "prices", "price": "prices", "价格": "prices", "价格提醒": "prices",
          "stops": "stops", "stop": "stops", "止损": "stops",
          "overnight": "overnight", "夜盘": "overnight", "review": "review", "复盘": "review",
          "tca": "fills", "fills": "fills", "成交质量": "fills", "滑点": "fills"}
_PRICE = re.compile(r"(?:price|价格)\s+([A-Za-z][A-Za-z0-9.\-]{0,11})\s+(above|below|高于|低于|>=?|<=?)\s*([0-9]{1,6}(?:\.[0-9]{1,4})?)\Z", re.IGNORECASE)
# Typed on a phone or dictated: with or without spaces, with a comma in the number, a currency word or a full stop at the end.
_STOP = re.compile(r"(?:stop|止损)\s*([A-Za-z]{1,6}(?:[.\-][A-Za-z]{1,2})?)\s*(?:(loss|max\s*loss|最多亏损|最多亏|亏损|亏)\s*)?[$＄]?\s*"
                   r"([0-9][0-9,]{0,11}(?:\.[0-9]{1,4})?)\s*(?:美元|美金|块钱|块|刀|usd|dollars?)?\s*[。.！!]?\Z", re.IGNORECASE)
_OFF = r"(关|关闭|取消|不设|off|none)"
_LOSS_LIMIT = re.compile(r"(?:当日亏损上限|亏损上限|daily\s*loss\s*limit|loss\s*limit)\s*[:：]?\s*(?:" + _OFF + r"|[$＄]?\s*([0-9][0-9,]{0,9}(?:\.[0-9]{1,2})?))"
                         r"\s*(?:美元|美金|块|usd|dollars?)?\s*[。.！!]?\Z", re.IGNORECASE)
_GAP = re.compile(r"(?:跳空下限|跳空|gap)\s*[:：]?\s*(?:" + _OFF + r"|([0-9]{1,2}(?:\.[0-9]{1,2})?))\s*[%％]?\s*[。.！!]?\Z", re.IGNORECASE)
_CODE_ALONE = re.compile(r"([0-9]{4})\Z")
# The code in the answer to a stop request, and what the button under that answer sends back.
_STOP_OFFER = re.compile(r"确认码 ([0-9]{4})")
_STOP_BUTTON = re.compile(r"(?:stop|limit):([0-9]{4})\Z")
_STOP_CONFIRM = re.compile(r"(?:confirm\s*stop|确认止损)\s*[:：]?\s*([0-9]{4})\s*[。.！!]?\Z", re.IGNORECASE)
_CONFIRM = re.compile(r"(?:confirm|确认)(?:\s+([0-9]{4}))?\Z", re.IGNORECASE)
_SET = re.compile(r"(?:/?set|阈值|门槛)\s+([A-Za-z][A-Za-z0-9]{0,19})\s*=?\s*([0-9]{1,2}(?:\.[0-9]{1,2})?)\s*%?\Z", re.IGNORECASE)
_SWITCH = {"on": True, "开": True, "打开": True, "开启": True, "off": False, "关": False, "关闭": False}
_WHEN = {"weekend": "weekend_windows", "周末": "weekend_windows", "closed": "whenever_closed", "休市": "whenever_closed"}


def describe(runtime_dir, now):
    """The settings and the latest reading of each group, as a short text."""
    shown = external_alerts.describe(runtime_dir, now=now)
    lines = ["提醒：" + ("开" if shown["enabled"] else "关") + "，" + ("只在周末和假期" if shown["when"] == "weekend_windows" else "美股休市时都提醒")]
    for group in shown["groups"]:
        move = group["latest_move_percent"]
        if move is None:
            reading = "还没有读数"
        else:
            reading = f"{move:+.2f}%"
            if group["latest_age_seconds"] is not None:
                minutes = group["latest_age_seconds"] // 60
                reading += f"（{minutes} 分钟前）" if minutes else "（刚刚）"
            if group["latest_age_seconds"] is not None and group["latest_age_seconds"] > 900:
                reading += "，读数已过时，采集程序可能没在运行"
        lines.append(f"{group['group']}：{reading}，阈值 {group['threshold_percent']:g}%")
    return "\n".join(lines)


def handle(runtime_dir, text, *, now, view=None, price_alert=None, confirm=None, stop=None, stop_confirm=None, limit=None):
    """Carry out one command and return the answer. Never raises: a refusal is an answer too.

    ``view`` reads the system's own book for the read-only words. Without it
    those words are not understood, as before.
    """
    words = text.strip() if isinstance(text, str) else ""
    if not words or len(words) > 200:
        return HELP
    lowered = words.casefold().lstrip("/")
    if view is not None:
        if lowered in _VIEWS:
            try:
                return str(view(_VIEWS[lowered])) or "本系统的每一股持仓今天都有止损在盯，或者现在没有持仓。"
            except Exception:
                return "现在读不到账本，稍后再试。"
        if lowered in ("help", "帮助", "start", "?", "？"):
            return GUIDE
    wanted = _PRICE.fullmatch(words.lstrip("/")) if price_alert is not None else None
    if wanted:
        # A reminder about a price: within what the phone may set. The caller's function writes it; this module cannot.
        side = "ABOVE" if wanted.group(2).lower() in ("above", "高于", ">", ">=") else "BELOW"
        try:
            return str(price_alert(wanted.group(1).upper(), side, wanted.group(3)))
        except Exception:
            return "现在写不了账本，稍后再试。"
    if limit is not None:
        # The two numbers that only say when to stop. The caller's function asks for the change; a code makes it.
        for pattern, name in ((_LOSS_LIMIT, "max_daily_loss"), (_GAP, "stop_gap_percent")):
            asked_limit = pattern.fullmatch(words.lstrip("/"))
            if asked_limit:
                try:
                    return str(limit(name, None if asked_limit.group(1) else asked_limit.group(2).replace(",", "")))
                except Exception:
                    return "现在读不到账本，稍后再试。"
    guard = _STOP.fullmatch(words.lstrip("/")) if stop is not None else None
    if guard:
        # A sell stop for shares the system already holds: recorded by the caller's function, active only after its code.
        try:
            return str(stop(guard.group(1).upper(), "LOSS" if guard.group(2) else "PRICE", guard.group(3).replace(",", "")))
        except Exception:
            return "现在写不了账本，稍后再试。"
    # The four digits alone are enough: easier on a phone than the whole sentence.
    sure = (_STOP_CONFIRM.fullmatch(words.lstrip("/")) or _CODE_ALONE.fullmatch(words)) if stop_confirm is not None else None
    if sure:
        try:
            return str(stop_confirm(sure.group(1)))
        except Exception:
            return "现在读不到账本，稍后再试。"
    asked = _CONFIRM.fullmatch(words.lstrip("/")) if confirm is not None else None
    if asked:
        # "Yes" to something that already waits, and only when the owner switched this on at the computer.
        try:
            return str(confirm(asked.group(1)))
        except Exception:
            return "现在读不到账本，稍后再试。"
    try:
        if lowered in ("status", "状态", "读数", "readings", "alerts", "提醒"):
            return describe(runtime_dir, now)
        if lowered in ("help", "帮助", "start", "?", "？"):
            return HELP
        match = _SET.fullmatch(words)
        if match:
            name, percent = match.group(1).upper(), float(match.group(2))
            external_alerts.change_rules(runtime_dir, thresholds={name: percent})
            return f"已把 {name} 的提醒阈值改成 {percent:g}%，下一次读数时生效。\n" + describe(runtime_dir, now)
        parts = lowered.split()
        if len(parts) == 2 and parts[0] in ("alerts", "提醒") and parts[1] in _SWITCH:
            external_alerts.change_rules(runtime_dir, enabled=_SWITCH[parts[1]])
            return ("提醒已开启。" if _SWITCH[parts[1]] else "提醒已关闭。读数照常记录。") + "\n" + describe(runtime_dir, now)
        if len(parts) == 2 and parts[0] in ("when", "时段") and parts[1] in _WHEN:
            external_alerts.change_rules(runtime_dir, when=_WHEN[parts[1]])
            return "提醒时段已修改。\n" + describe(runtime_dir, now)
    except ExternalDataError as error:
        reasons = {"UNKNOWN_ALERT_GROUP": "没有这个组。发“状态”可以看到有哪些组。", "INVALID_ALERT_RULES": "这个数值不在允许的范围内（0.05 到 50）。"}
        return "没有修改：" + reasons.get(error.code, error.code)
    if stop is not None and lowered.startswith(("止损", "stop", "确认止损", "confirm stop")):
        # Close to a stop sentence but not one: say how it is written, rather than the general help.
        return ("没有听懂这句止损。写法：\n止损 MU 673（每股止损价）\n止损 MU 亏 10000（最多亏多少美元）\n确认：点回复下面的按钮，或只回四位确认码\n"
                "只发“止损”两个字是查看哪些持仓没有止损。")
    return "没有听懂。\n" + HELP


def _state_path():
    path = notify.settings_path()
    return None if path is None else Path(path).with_name("telegram-commands.json")


def poll(runtime_dir, *, settings, wait_seconds=0, post=None, clock=None, view=None, price_alert=None, confirm=None, stop=None, stop_confirm=None,
         limit=None):
    """Read the messages waiting for the bot once, carry out the owner's commands, answer each. Returns a small summary.

    ``wait_seconds`` asks Telegram to hold the request open until a message
    arrives (long polling), so that an answer comes within seconds.
    """
    clock = clock or (lambda: datetime.now(timezone.utc))
    state_file = _state_path()
    if state_file is None:
        return {"status": "TELEGRAM_COMMANDS_OFF"}
    try:
        offset = json.loads(state_file.read_text(encoding="utf-8"))["next_update"]
        if type(offset) is not int:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        offset = None
    body = {"timeout": int(wait_seconds) if offset is not None else 0, "allowed_updates": ["message", "callback_query"], "limit": 20}
    if offset is not None:
        body["offset"] = offset
    caller = post or (lambda token, method, payload: notify._post(token, method, payload, timeout=int(wait_seconds) + 15))
    answer = caller(settings["bot_token"], "getUpdates", body)
    updates = answer.get("result") if isinstance(answer, dict) else None
    if not isinstance(updates, list):
        raise notify.NotifyError("NOTIFY_ANSWER_UNREADABLE")
    handled = ignored = skipped = 0
    newest = offset - 1 if offset is not None else None
    now = clock()
    for update in updates:
        if not isinstance(update, dict) or type(update.get("update_id")) is not int:
            continue
        newest = update["update_id"] if newest is None else max(newest, update["update_id"])
        pressed = update.get("callback_query")
        if isinstance(pressed, dict):
            # A button under one of the bot's own answers. Only the owner's own tap in the private chat counts, and
            # the only button there is carries a stop's one-time code: tapping it is the same "yes" as typing the code.
            origin, who = pressed.get("message") or {}, pressed.get("from") or {}
            place = origin.get("chat") if isinstance(origin, dict) else None
            own = (isinstance(who, dict) and isinstance(place, dict) and str(who.get("id")) == settings["chat_id"] and who.get("is_bot") is not True
                   and str(place.get("id")) == settings["chat_id"] and place.get("type") == "private")
            wanted = _STOP_BUTTON.fullmatch(pressed["data"]) if isinstance(pressed.get("data"), str) else None
            if not own or wanted is None or stop_confirm is None:
                ignored += 1
                continue
            if offset is None or handled >= MAX_COMMANDS_PER_POLL:
                skipped += 1
                continue
            try:
                reply = str(stop_confirm(wanted.group(1)))
            except Exception:
                reply = "现在读不到账本，稍后再试。"
            handled += 1
            try:
                if isinstance(pressed.get("id"), str):
                    caller(settings["bot_token"], "answerCallbackQuery", {"callback_query_id": pressed["id"]})     # ends the button's spinner
                notify.send(settings, reply, urgent=False, post=post)
            except notify.NotifyError:
                pass
            continue
        message = update.get("message") if isinstance(update.get("message"), dict) else {}
        chat, sender = message.get("chat") or {}, message.get("from") or {}
        mine = (isinstance(chat, dict) and isinstance(sender, dict) and str(chat.get("id")) == settings["chat_id"]
                and chat.get("type") == "private" and str(sender.get("id")) == settings["chat_id"] and sender.get("is_bot") is not True)
        if not mine or not isinstance(message.get("text"), str):
            ignored += 1                                     # somebody else, a group, a bot, or not text: no answer at all
            continue
        sent = message.get("date")
        too_old = type(sent) is not int or (now - datetime.fromtimestamp(sent, tz=timezone.utc)).total_seconds() > MAX_COMMAND_AGE_SECONDS
        if offset is None or too_old or handled >= MAX_COMMANDS_PER_POLL:
            skipped += 1                                     # waiting from before the listener ran, or too many at once: not carried out
            continue
        reply = handle(runtime_dir, message["text"], now=now, view=view, price_alert=price_alert, confirm=confirm, stop=stop, stop_confirm=stop_confirm,
                       limit=limit)
        handled += 1
        said = message["text"].strip().lstrip("/")
        offered = _STOP_OFFER.search(reply)
        buttons = None
        if offered and stop is not None and _STOP.fullmatch(said):
            buttons = [("✅ 确认这张止损", "stop:" + offered.group(1))]
        elif offered and limit is not None and (_LOSS_LIMIT.fullmatch(said) or _GAP.fullmatch(said)):
            buttons = [("✅ 确认修改", "limit:" + offered.group(1))]
        try:
            notify.send(settings, reply, urgent=False, post=post, buttons=buttons)
        except notify.NotifyError:
            pass                                             # the change, if any, was made; the answer could not be delivered
    if newest is not None:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = state_file.with_name(state_file.name + ".tmp")
        temporary.write_text(json.dumps({"next_update": newest + 1}), encoding="utf-8")
        os.replace(temporary, state_file)
    elif offset is None:
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({"next_update": 0}), encoding="utf-8")       # nothing was waiting: start from the next message
    return {"status": "TELEGRAM_COMMANDS_POLLED", "handled": handled, "ignored": ignored, "skipped": skipped}


def listen(runtime_dir, seconds, *, settings, post=None, clock=None, monotonic=None, view=None, price_alert=None, confirm=None, stop=None, stop_confirm=None,
           limit=None):
    """Listen for commands for about ``seconds`` seconds, then return. Used by the collector between two snapshots."""
    import time
    monotonic = monotonic or time.monotonic
    until, handled = monotonic() + seconds, 0
    while True:
        remaining = until - monotonic()
        if remaining <= 0:
            return handled
        try:
            handled += poll(runtime_dir, settings=settings, wait_seconds=max(1, min(20, int(remaining))), post=post, clock=clock, view=view, price_alert=price_alert, confirm=confirm, stop=stop, stop_confirm=stop_confirm, limit=limit).get("handled", 0)
        except notify.NotifyError:
            time.sleep(min(5, max(0, remaining)))            # Telegram unreachable: wait a little, the snapshot schedule goes on
