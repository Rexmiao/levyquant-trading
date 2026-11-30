"""Confirming an order from the phone. Off unless the owner turns it on, and never more than "yes" to what already waits.

What it can do: say yes to a ticket the owner recorded, or to a proposal the
strategy made, that is waiting for confirmation right now. That is the same
"yes" the panel gives. The order is then sent by the running watch loop, with
every usual check and limit.

What it cannot do: record a buy, change an order, cancel, pause, change the
mode or the limits.

One thing can be started from the phone since 2026-11-30, at the owner's
request: a sell stop for shares this system already holds (``stop_code`` and
``redeem_stop``). It needs a code of its own, works whether this switch is on
or off, and can only ever sell what is held, at a level under the last price.

How it is kept narrow:
- It is off until the owner runs ``phone-confirm on`` on the computer.
- A confirmation needs a four-digit code. Codes are made only when the owner
  asks for them, each belongs to one waiting item, works once and for five
  minutes. Asking again replaces all earlier codes.
- Five wrong codes within ten minutes close it for fifteen minutes.

The risk that remains, and the reason it is a switch: whoever holds the
owner's Telegram account while this is on can say yes to an order that is
already waiting. They cannot create one, and cannot exceed the limits file.
"""
from __future__ import annotations

from datetime import timedelta
import json
import secrets

from .veighna_bridge import _at

CODE_SECONDS = 300
MAX_WRONG, WRONG_WINDOW_SECONDS, LOCK_SECONDS = 5, 600, 900
MAX_OFFERED = 6
OFF_TEXT = "手机确认没有打开。想用的话，在电脑上运行一次 phone-confirm on（或在面板上打开）。"


class PhoneConfirm:
    def __init__(self, runtime):
        self.rt = runtime
        runtime.db.executescript("""
        CREATE TABLE IF NOT EXISTS phone_confirm(id INTEGER PRIMARY KEY CHECK(id=1),enabled INTEGER NOT NULL,changed_at TEXT NOT NULL,
          locked_until TEXT);
        CREATE TABLE IF NOT EXISTS phone_codes(code TEXT PRIMARY KEY,kind TEXT NOT NULL,target TEXT NOT NULL,label TEXT NOT NULL,
          expires TEXT NOT NULL,used INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS phone_wrong(at TEXT NOT NULL);
        """)

    def _now(self):
        return _at(self.rt.clock())

    @staticmethod
    def _text(moment):
        return moment.isoformat().replace("+00:00", "Z")

    def enabled(self):
        row = self.rt.db.execute("SELECT enabled FROM phone_confirm WHERE id=1").fetchone()
        return bool(row and row["enabled"])

    def set(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("on or off")
        with self.rt._transaction():
            self.rt.db.execute("INSERT INTO phone_confirm VALUES(1,?,?,NULL) ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,"
                               "changed_at=excluded.changed_at,locked_until=NULL", (int(enabled), self._text(self._now())))
            self.rt.db.execute("DELETE FROM phone_codes")           # no code survives a change of the switch
            self.rt._audit("PHONE_CONFIRM_SWITCH", {"enabled": enabled})
        return {"status": "PHONE_CONFIRM_ON" if enabled else "PHONE_CONFIRM_OFF", "orders_submitted": False}

    def _waiting(self):
        """What waits for the owner's yes right now: (kind, id, text)."""
        items = []
        for ticket in self.rt.desk.list(limit=50):
            if ticket["status"] == "AWAITING_CONFIRMATION":
                items.append(("TICKET", ticket["ticket_id"], "票据：" + ticket["order"]))
        for row in self.rt.db.execute("SELECT id,payload FROM proposals WHERE status='AWAITING_CONFIRMATION' AND mode='CONFIRM_BEFORE_SEND' "
                                      "ORDER BY created_at DESC LIMIT 10"):
            try:
                payload = json.loads(row["payload"])
            except ValueError:
                payload = {}
            words = " ".join(str(payload[key]) for key in ("side", "quantity", "symbol") if payload.get(key) is not None)
            items.append(("PROPOSAL", row["id"], "策略建议" + ("：" + words[:60] if words else "")))
        return items[:MAX_OFFERED]

    def _locked(self):
        row = self.rt.db.execute("SELECT locked_until FROM phone_confirm WHERE id=1").fetchone()
        return bool(row and row["locked_until"] and row["locked_until"] > self._text(self._now()))

    def offer(self):
        """List what waits, each with a fresh code. Earlier codes stop working."""
        if not self.enabled():
            return OFF_TEXT
        if self._locked():
            return "错误的确认码太多，手机确认已暂时关闭十五分钟。可以在电脑上确认。"
        waiting = self._waiting()
        with self.rt._transaction():
            self.rt.db.execute("DELETE FROM phone_codes")
            if not waiting:
                return "现在没有等你确认的订单。"
            lines, used, expires = ["等你确认的（每个确认码五分钟内有效，只能用一次）："], set(), self._text(self._now() + timedelta(seconds=CODE_SECONDS))
            for kind, target, label in waiting:
                code = f"{secrets.randbelow(10000):04d}"
                while code in used:
                    code = f"{secrets.randbelow(10000):04d}"
                used.add(code)
                self.rt.db.execute("INSERT INTO phone_codes VALUES(?,?,?,?,?,0)", (code, kind, target, label, expires))
                lines.append(f"确认 {code} → {label}")
            self.rt._audit("PHONE_CONFIRM_OFFERED", {"items": len(waiting)})
        lines.append("发“确认”加四位数字就是同意这一笔。订单由电脑上的盯盘循环发出，照常过所有检查。")
        return "\n".join(lines)

    def stop_code(self, ticket_id, label):
        """One fresh code for a stop ticket recorded from the phone, or None while codes are locked. Earlier stop codes end."""
        if self._locked():
            return None
        with self.rt._transaction():
            self.rt.db.execute("DELETE FROM phone_codes WHERE kind='STOP'")
            code = f"{secrets.randbelow(10000):04d}"
            while self.rt.db.execute("SELECT 1 FROM phone_codes WHERE code=?", (code,)).fetchone():
                code = f"{secrets.randbelow(10000):04d}"
            self.rt.db.execute("INSERT INTO phone_codes VALUES(?,?,?,?,?,0)",
                               (code, "STOP", ticket_id, label, self._text(self._now() + timedelta(seconds=CODE_SECONDS))))
            self.rt._audit("PHONE_STOP_OFFERED", {"ticket_id": ticket_id})
        return code

    def waiting_stops(self):
        """Tickets a stop code still points at: the stops recorded from the phone and not yet confirmed."""
        return [row["target"] for row in self.rt.db.execute("SELECT target FROM phone_codes WHERE kind='STOP' AND used=0")]

    def limit_code(self, change, label):
        """One fresh code for a change of the daily loss limit or the gap rule asked for from the phone. None while locked."""
        if self._locked():
            return None
        with self.rt._transaction():
            self.rt.db.execute("DELETE FROM phone_codes WHERE kind='LIMIT'")
            code = f"{secrets.randbelow(10000):04d}"
            while self.rt.db.execute("SELECT 1 FROM phone_codes WHERE code=?", (code,)).fetchone():
                code = f"{secrets.randbelow(10000):04d}"
            self.rt.db.execute("INSERT INTO phone_codes VALUES(?,?,?,?,?,0)",
                               (code, "LIMIT", json.dumps(change, sort_keys=True), label, self._text(self._now() + timedelta(seconds=CODE_SECONDS))))
            self.rt._audit("PHONE_LIMIT_OFFERED", {"names": sorted(change)})
        return code

    def _change_limit(self, target, label):
        """Write the change a LIMIT code stands for into the owner's limits file. Only the two numbers that say when to stop."""
        import os
        from pathlib import Path
        from . import limits_file
        try:
            change = json.loads(target)
            if not isinstance(change, dict) or not change or not set(change) <= set(limits_file.SOFT):
                raise ValueError
            path = Path(os.environ["TRADING_LIMITS_FILE"]) if os.environ.get("TRADING_LIMITS_FILE") else limits_file.default_path()
            limits_file.change(path, change)
        except limits_file.LimitsError as error:
            return "没有修改：" + error.code
        except (ValueError, TypeError):
            return "没有修改：这个确认码对应的内容读不出来。"
        with self.rt._transaction():
            self.rt._audit("LIMITS_FILE_CHANGED", {**change, "from": "phone"})
        return f"已修改：{label}\n盯盘循环会在半分钟内用上新数字，不用重启。"

    def redeem_stop(self, code):
        """Yes to what this code of the phone's own belongs to: a stop for shares held, or a change of the two soft limits.

        Does not need the switch. A stop only sells what is already held, and
        the two limits only say when to stop.
        """
        return self.redeem(code, only=("STOP", "LIMIT"))

    def redeem(self, code, *, only=None):
        """Say yes to the one item this code belongs to."""
        if only is None and not self.enabled():
            return OFF_TEXT
        if self._locked():
            return "错误的确认码太多，手机确认已暂时关闭十五分钟。可以在电脑上确认。"
        now = self._now()
        with self.rt._transaction():
            row = self.rt.db.execute("SELECT * FROM phone_codes WHERE code=?", (code,)).fetchone() if isinstance(code, str) else None
            if row is None or row["used"] or row["expires"] <= self._text(now) or (only is not None and row["kind"] not in only):
                self.rt.db.execute("DELETE FROM phone_wrong WHERE at<?", (self._text(now - timedelta(seconds=WRONG_WINDOW_SECONDS)),))
                self.rt.db.execute("INSERT INTO phone_wrong VALUES(?)", (self._text(now),))
                if self.rt.db.execute("SELECT COUNT(*) FROM phone_wrong").fetchone()[0] >= MAX_WRONG:
                    self.rt.db.execute("UPDATE phone_confirm SET locked_until=? WHERE id=1", (self._text(now + timedelta(seconds=LOCK_SECONDS)),))
                    self.rt.db.execute("DELETE FROM phone_codes")
                    self.rt.db.execute("DELETE FROM phone_wrong")
                    self.rt._audit("PHONE_CONFIRM_LOCKED", {"seconds": LOCK_SECONDS})
                    return "错误的确认码太多，手机确认已暂时关闭十五分钟。可以在电脑上确认。"
                return "这个确认码不对、已用过或已过期。发“确认”重新取一次。"
            self.rt.db.execute("UPDATE phone_codes SET used=1 WHERE code=?", (code,))
            self.rt._audit("PHONE_CONFIRM_USED", {"kind": row["kind"], "target": row["target"]})
        kind, target, label = row["kind"], row["target"], row["label"]
        if kind == "LIMIT":
            return self._change_limit(target, label)
        if kind in ("TICKET", "STOP"):
            result = self.rt.desk.confirm(target)
            if result.get("confirmation"):
                return f"没有确认：{result['confirmation']}"
            return f"已确认：{label}\n状态 {result['status']}。" + (("\n⚠ " + result["warning"]) if result.get("warning") else "")
        result = self.rt.request_confirmation(target)
        if result.get("status") == "CONFIRMATION_QUEUED":
            return f"已确认：{label}\n已交给盯盘循环处理。"
        return "没有确认：" + str(result.get("reason") or result.get("status"))[:200]
