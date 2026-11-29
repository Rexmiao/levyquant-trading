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

KINDS = ("positions", "tickets", "ideas", "system")
MAX_ROWS = 8
_VIEW = {"LONG": "看多", "EXIT": "退出", "WATCH": "关注"}


def text(runtime_dir, what, *, open_runtime=None):
    """One short text. ``what`` is one of KINDS."""
    if what not in KINDS:
        raise ValueError("unknown view")
    if open_runtime is None:
        folder = resolve_runtime_dir(runtime_dir)
        if not (folder / "journal.sqlite3").is_file():
            # Reading must never create a ledger: an empty one would look like "no positions".
            return "这台电脑上还没有交易账本。先在电脑上运行一次 status 或启动面板。"
        from .ui import panel_config
        config = panel_config(RuntimeConfig(runtime_dir=folder))
        open_runtime = lambda: TradingRuntime(config)
    with open_runtime() as runtime:
        return _TEXTS[what](runtime)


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


_TEXTS = {"positions": _positions, "tickets": _tickets, "ideas": _ideas, "system": _system}
