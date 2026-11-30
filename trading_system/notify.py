"""Notices to the user's own phone through a Telegram bot.

What this is for: the user is away from the computer and something needs to be
known (an order with an unknown outcome, the daily loss stop, a stop that is
not protecting) or is worth knowing (an order sent, a fill, the day's result).

What it is not: a way to trade. This module only sends. A separate module,
``telegram_commands``, lets the owner change reminder settings from the phone;
nothing reachable from Telegram can place, change or cancel an order.

Safety properties:
- The bot token and the chat it writes to come from one local file in the
  user's own folder, outside the repository and outside any synced folder. They
  are never printed, logged, put in an error text or sent anywhere but to
  Telegram's own address.
- One fixed address, HTTPS, one request per message, a time limit, no redirect,
  no retry inside a call. A failure returns a static code.
- A message is built from chosen fields of a journal event. Account numbers,
  order numbers and broker answers are never part of it.
- Sending can fail or be slow without touching trading: the watch loop treats
  it like any other step that may be skipped.

A process that has died cannot say so. A notice that the system stopped is sent
only when it stops in an orderly way.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import urllib.error
import urllib.request

SETTINGS_FILE = "notify.json"
_TOKEN = re.compile(r"[0-9]{6,12}:[A-Za-z0-9_-]{30,60}\Z")
_CHAT = re.compile(r"-?[0-9]{1,20}\Z")
MAX_TEXT = 3500
TIMEOUT_SECONDS = 10
MAX_PER_PASS = 8


class NotifyError(Exception):
    """Static code only: never the token, the address or the service's answer."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def settings_path():
    from . import cli_paper_exec
    folder = cli_paper_exec.acceptance_dir()          # the per-user local folder, refused when it is cloud-synced
    return None if folder is None else Path(folder) / SETTINGS_FILE


def load_settings():
    """The user's Telegram settings, or None when notices are not set up. A malformed file is an error, not 'off'."""
    path = settings_path()
    if path is None or not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        telegram = value["telegram"]
        token, chat = telegram["bot_token"], str(telegram["chat_id"])
    except (OSError, ValueError, KeyError, TypeError):
        raise NotifyError("NOTIFY_SETTINGS_INVALID") from None
    if not isinstance(token, str) or not _TOKEN.fullmatch(token) or not _CHAT.fullmatch(chat):
        raise NotifyError("NOTIFY_SETTINGS_INVALID")
    return {"bot_token": token, "chat_id": chat}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _post(token, method, body, timeout=TIMEOUT_SECONDS):
    """The one place that touches the network. Returns Telegram's decoded answer."""
    request = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            raw = response.read(1_000_000)
    except urllib.error.HTTPError as error:
        raise NotifyError("NOTIFY_REFUSED_BY_TELEGRAM" if error.code in (400, 401, 403, 404) else "NOTIFY_RATE_LIMITED"
                          if error.code == 429 else "NOTIFY_HTTP_STATUS") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise NotifyError("NOTIFY_UNREACHABLE") from None
    try:
        answer = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise NotifyError("NOTIFY_ANSWER_UNREADABLE") from None
    if not isinstance(answer, dict) or answer.get("ok") is not True:
        raise NotifyError("NOTIFY_REFUSED_BY_TELEGRAM")
    return answer


def send(settings, text, *, urgent=False, post=None, buttons=None):
    """Send one notice. ``urgent`` rings; anything else arrives silently.

    ``buttons`` puts buttons under the message: [(label, data)]. Tapping one
    sends ``data`` back to the bot, which the command listener reads.
    """
    if not isinstance(text, str) or not text.strip():
        raise NotifyError("NOTIFY_EMPTY_MESSAGE")
    body = {"chat_id": settings["chat_id"], "text": text[:MAX_TEXT], "disable_notification": not urgent,
            "disable_web_page_preview": True}
    if buttons:
        body["reply_markup"] = {"inline_keyboard": [[{"text": str(label)[:40], "callback_data": str(data)[:60]} for label, data in buttons]]}
    (post or _post)(settings["bot_token"], "sendMessage", body)
    return True


def recent_chats(settings_or_token, *, post=None):
    """Chats that wrote to the bot lately: how the user finds the chat id after saying hello to their bot.

    Returns only the id, the kind of chat and the first name: never the text of a message.
    """
    token = settings_or_token["bot_token"] if isinstance(settings_or_token, dict) else settings_or_token
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        raise NotifyError("NOTIFY_SETTINGS_INVALID")
    answer = (post or _post)(token, "getUpdates", {"limit": 20, "timeout": 0})
    seen = {}
    for update in answer.get("result") or []:
        chat = ((update.get("message") or {}).get("chat") or {}) if isinstance(update, dict) else {}
        if isinstance(chat.get("id"), int):
            name = chat.get("first_name") if isinstance(chat.get("first_name"), str) else ""
            seen[str(chat["id"])] = {"chat_id": str(chat["id"]), "kind": str(chat.get("type", ""))[:20], "first_name": name[:40]}
    return list(seen.values())


# ---- what is worth a notice --------------------------------------------------------------------------------

def _clip(value, limit=160):
    return "".join(ch for ch in str(value) if ch.isprintable() or ch == "\n")[:limit]


def message_for(kind, payload):
    """(urgent, text) for a journal event, or None when it is not worth a notice. Text in Chinese, no identifiers of accounts or orders."""
    if not isinstance(payload, dict):
        return None
    status, reason = payload.get("status"), _clip(payload.get("reason", ""))
    if kind == "DAILY_LOSS_STOP":
        if payload.get("reason") == "BOOK_UNREADABLE":
            return True, "⛔ 成交记录不自洽，无法算出今日盈亏，今天不再开新仓。需要你核对。"
        return True, (f"⛔ 今日亏损达到上限：当日结果 {_clip(payload.get('result'), 20)} 美元，上限 {_clip(payload.get('limit'), 20)} 美元。"
                      "今天不再开新仓；卖出、平仓和止损照常，系统没有自动平仓。")
    if kind == "RECOVERY_SUBMISSION_UNKNOWN" or (kind in ("TICKET_STATUS", "PROPOSAL_STATUS") and status == "SUBMISSION_UNKNOWN"):
        return True, "⚠️ 有一张订单结果不明，可能已经在券商那里。在核对清楚之前系统不会再发任何订单，请打开 App 和面板核对。"
    if kind == "OMS_SYNC_FAILED":
        return True, "⚠️ 订单视图与账本不同步，新订单已被阻断，需要对账。"
    if kind == "CLOSE_OF_DAY_FAILED":
        return True, "⚠️ 收盘前的撤单作业出错，系统的挂单可能没有撤掉，请在 App 中核对。"
    if kind == "CLOSE_OF_DAY_PENDING":
        return True, f"⚠️ 收盘前仍有 {_clip(payload.get('unconfirmed'), 6)} 张本系统的订单没有确认结束，请在 App 中核对。"
    if kind == "TICKET_STATUS" and status == "CANCELLED":
        gone = payload.get("stop_withdrawn")
        if not isinstance(gone, dict):
            return None
        what = f"{_clip(gone.get('symbol'), 16)} {_clip(gone.get('quantity'), 8)} 股"
        if gone.get("was_watching") is True:
            return True, f"🔓 一张止损被撤回了：{what}现在没有止损在盯。如果这不是你想要的，请在电脑上重新记一张。"
        return False, f"🔓 一张还在等买入成交的止损被撤回了（{what}）：买入成交后不会有止损。"
    if kind == "TICKET_STATUS" and status == "NOT_ARMED":
        if "NOT protected" in reason:
            return True, "⚠️ 买入只成交了一部分就结束了，配套的止损和目标价没有启动：这些股票现在没有在保护（没有止损），请查看面板。"
        return False, "📭 买入没有成交，配套的止损和目标价票据没有启动。没有因此产生持仓。"
    if kind == "TRIGGER_UNPROTECTED" and payload.get("action") == "PARTIAL_FILL":
        return None                                    # said once, by the ticket's own NOT_ARMED notice
    if kind == "EXIT_ARMED_AFTER_FILL":
        return False, "🛡 买入已全部成交，配套的止损（和目标价，如果设了）现在开始盯盘。它由本机盯着，当天收盘后失效。"
    if kind in ("TRIGGER_UNPROTECTED", "TRIGGER_CHILD_NOT_SENT") or (kind == "TICKET_STATUS" and status in ("TRIGGERED_NOTHING_SENT", "TRIGGER_INVALID", "NOT_ARMED")):
        return True, "⚠️ 有一张止损单目前没有在保护持仓" + (f"（{reason}）" if reason else "") + "，请查看面板。"
    if kind == "TRIGGER_FIRED":
        return True, ("🔔 一张票据到了目标价" if payload.get("by") == "TARGET" else "🔔 一张止损单触发了") + (f"，警告：{_clip(payload.get('warning'), 80)}" if payload.get("warning") else "") + "。"
    if kind == "PROPOSAL_STATUS" and status == "AWAITING_CONFIRMATION":
        return True, "🔔 策略有一条建议在等你确认，请打开面板。过时不候。"
    if kind == "TICKET_STATUS" and status in ("SENT", "TRIGGERED_ORDER_SENT"):
        return False, "📤 一张订单已发出。"
    if kind == "TICKET_STATUS" and status == "NOT_SENT":
        return False, "📭 一张已确认的票据没有发出" + (f"：{reason}" if reason else "。")
    if kind == "PROPOSAL_STATUS" and status in ("DISPATCHED", "RISK_BLOCKED"):
        return False, "📤 策略的订单已发出。" if status == "DISPATCHED" else "📭 策略的一条建议被风控拦下，没有下单。"
    if kind == "FILL_RECORDED":
        unit = "张（期权）" if payload.get("instrument") == "OPTION" else "股"
        side = "买入" if payload.get("side") == "BUY" else "卖出"
        return False, f"✅ 成交：{side} {_clip(payload.get('symbol'), 24)} {_clip(payload.get('quantity'), 8)} {unit}，价格 {_clip(payload.get('price'), 16)}。"
    if kind in ("DAILY_RESULT_REPORT", "DAILY_CANCEL_REPORT") and isinstance(payload.get("text"), str):
        if kind == "DAILY_CANCEL_REPORT" and payload.get("final") is not True:
            return None                                # the provisional versions would repeat; the final one is sent
        return False, ("📊 " if kind == "DAILY_RESULT_REPORT" else "🧾 ") + _clip(payload["text"], MAX_TEXT)
    if kind == "PRICE_ALERT":
        side = "高于" if payload.get("side") == "ABOVE" else "低于"
        note = _clip(payload.get("note", ""), 120)
        return True, (f"🔔 {_clip(payload.get('symbol'), 16)} 现价 {_clip(payload.get('seen_price'), 16)}，已{side}你设的 {_clip(payload.get('price'), 16)}。"
                      + (f"备注：{note}。" if note else "") + "这只是提醒，不是订单。")
    if kind == "IDEA_RECORDED":
        direction = {"LONG": "看多", "EXIT": "退出", "WATCH": "关注"}.get(payload.get("direction"), "")
        return False, (f"💡 记下一条研究想法：{_clip(payload.get('symbol'), 16)} {direction}，来源 {_clip(payload.get('source'), 40)}，"
                       f"有效期到 {_clip(payload.get('valid_until'), 10)}。这只是一条记录，不是订单。")
    if kind == "PAUSED_NO_CANCEL_NO_FLATTEN":
        return False, "⏸ 系统已暂停：不再发新订单，止损也不会触发。没有撤单，也没有平仓。"
    if kind == "RESUMED_NEW_SIGNALS_ONLY":
        return False, "▶️ 系统已恢复。暂停期间的旧建议不会补发。"
    if kind == "WATCH_STARTED":
        return False, "🟢 盯盘已启动。"
    if kind == "WATCH_STOPPED":
        return True, "🔴 盯盘已停止：止损不再盯着，已确认的订单不会发出。如果这不是你停的，请查看电脑。"
    if kind == "NOTIFY_BACKLOG_SKIPPED":
        return True, f"⚠️ 有 {_clip(payload.get('skipped'), 8)} 条较早的事件没有逐条通知，请打开面板查看。"
    return None
