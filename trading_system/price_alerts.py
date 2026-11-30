"""Price alerts: "tell me when this stock is at or beyond this price". A reminder, never an order.

An alert names a symbol, a side (ABOVE or BELOW) and a price. While the watch
loop runs with quotes, it looks at the active alerts every few seconds; when a
fresh quote is at or beyond the price, the alert is marked as reached and the
phone rings once. Nothing is bought or sold.

What an alert needs to work: the watch loop running with a broker connection
for quotes, inside trading hours. Without it an alert is only stored, and the
list says so. A quote older than a minute never triggers anything.

During the overnight session (20:00 to 04:00 New York) the collector looks at
the same alerts with overnight prices, see ``overnight.py``. It tells the phone
itself and records the alert as reached with ``reach_overnight``.
"""
from __future__ import annotations

from decimal import Decimal
import re
import secrets

from .veighna_bridge import BridgeError, _at

SIDES = ("ABOVE", "BELOW")
ACTIVE, REACHED, REMOVED = "ACTIVE", "REACHED", "REMOVED"
MAX_ACTIVE = 50
MAX_QUOTE_AGE_SECONDS = 60
CHECK_EVERY_SECONDS = 10
_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,4})?\Z")


class AlertError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class PriceAlerts:
    """The price alerts of one runtime, in its journal."""

    def __init__(self, runtime):
        self.rt = runtime
        runtime.db.executescript("""
        CREATE TABLE IF NOT EXISTS price_alerts(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,symbol TEXT NOT NULL,side TEXT NOT NULL,
          price TEXT NOT NULL,note TEXT NOT NULL,status TEXT NOT NULL,status_at TEXT NOT NULL,seen_price TEXT);
        """)

    def _stamp(self):
        return _at(self.rt.clock()).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _public(row):
        return {"alert_id": row["id"], "created_at": row["created_at"], "symbol": row["symbol"], "side": row["side"], "price": row["price"],
                "note": row["note"], "status": row["status"], "status_at": row["status_at"], "seen_price": row["seen_price"]}

    def add(self, *, symbol, side, price, note=""):
        if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
            return {"status": "REJECTED", "reason": "INVALID_ALERT_SYMBOL"}
        if side not in SIDES:
            return {"status": "REJECTED", "reason": "INVALID_ALERT_SIDE"}
        if not isinstance(price, str) or not _PRICE.fullmatch(price) or Decimal(price) <= 0:
            return {"status": "REJECTED", "reason": "INVALID_ALERT_PRICE"}
        if note is None:
            note = ""
        if not isinstance(note, str) or len(note) > 120:
            return {"status": "REJECTED", "reason": "INVALID_ALERT_NOTE"}
        note = " ".join("".join(ch for ch in note if ch.isprintable()).split())
        created = self._stamp()
        alert_id = "A" + secrets.token_hex(10)               # a name for this alert; setting the same one again later is a new alert
        with self.rt._transaction():
            if self.rt.db.execute("SELECT 1 FROM price_alerts WHERE status=? AND symbol=? AND side=? AND price=?", (ACTIVE, symbol, side, price)).fetchone():
                return {"status": "REJECTED", "reason": "ALERT_ALREADY_SET"}
            if self.rt.db.execute("SELECT COUNT(*) FROM price_alerts WHERE status=?", (ACTIVE,)).fetchone()[0] >= MAX_ACTIVE:
                return {"status": "REJECTED", "reason": "TOO_MANY_ALERTS"}
            self.rt.db.execute("INSERT INTO price_alerts VALUES(?,?,?,?,?,?,?,?,NULL)", (alert_id, created, symbol, side, price, note, ACTIVE, created))
            self.rt._audit("PRICE_ALERT_SET", {"alert_id": alert_id, "symbol": symbol, "side": side, "price": price})
        return {**self._public(dict(self.rt.db.execute("SELECT * FROM price_alerts WHERE id=?", (alert_id,)).fetchone())),
                "alert_status": ACTIVE, "status": "PRICE_ALERT_SET", "watched": self.watched(), "orders_submitted": False}

    def remove(self, alert_id):
        with self.rt._transaction():
            row = self.rt.db.execute("SELECT * FROM price_alerts WHERE id=?", (alert_id,)).fetchone() if isinstance(alert_id, str) else None
            if row is None:
                raise BridgeError("Unknown price alert.")
            if row["status"] != ACTIVE:
                return {**self._public(dict(row)), "change": "REJECTED: this alert is no longer active"}
            self.rt.db.execute("UPDATE price_alerts SET status=?,status_at=? WHERE id=?", (REMOVED, self._stamp(), alert_id))
            self.rt._audit("PRICE_ALERT_REMOVED", {"alert_id": alert_id})
        return self._public(dict(self.rt.db.execute("SELECT * FROM price_alerts WHERE id=?", (alert_id,)).fetchone()))

    def watched(self):
        """Whether a watch loop is running that could notice the price. It still needs quotes from the broker to do so."""
        return bool(self.rt._watch_alive())

    def list(self, *, limit=40):
        rows = self.rt.db.execute("SELECT * FROM price_alerts WHERE status!=? ORDER BY (status='ACTIVE') DESC, status_at DESC LIMIT ?",
                                  (REMOVED, limit)).fetchall()
        return [self._public(dict(row)) for row in rows]

    def active(self):
        return [self._public(dict(row)) for row in self.rt.db.execute("SELECT * FROM price_alerts WHERE status=?", (ACTIVE,))]

    def reach_overnight(self, alert_id, seen_price):
        """Record that the collector saw this alert reached in the overnight session and has told the phone. True if it was still active."""
        with self.rt._transaction():
            row = self.rt.db.execute("SELECT * FROM price_alerts WHERE id=? AND status=?", (alert_id, ACTIVE)).fetchone()
            if row is None:
                return False
            self.rt.db.execute("UPDATE price_alerts SET status=?,status_at=?,seen_price=? WHERE id=?", (REACHED, self._stamp(), str(seen_price), alert_id))
            # Its own kind: the watch loop's notifier has nothing to say about it, the collector already told the phone.
            self.rt._audit("PRICE_ALERT_OVERNIGHT", {"alert_id": alert_id, "symbol": row["symbol"], "side": row["side"], "price": row["price"],
                                                     "seen_price": str(seen_price)})
        return True

    def check(self):
        """One look at the active alerts, by the watch loop. Reads quotes; marks what was reached; never an order."""
        now = _at(self.rt.clock())
        last = getattr(self.rt, "_last_price_alert_check", None)
        if last is not None and 0 <= (now - last).total_seconds() < CHECK_EVERY_SECONDS:
            return {"status": "PRICE_ALERTS_NOT_DUE"}
        self.rt._last_price_alert_check = now
        rows = [dict(row) for row in self.rt.db.execute("SELECT * FROM price_alerts WHERE status=?", (ACTIVE,))]
        if not rows:
            return {"status": "NO_PRICE_ALERTS"}
        provider = getattr(self.rt, "quote_provider", None)
        if provider is None:
            return {"status": "NO_QUOTES", "active": len(rows)}
        quotes = provider(sorted({row["symbol"] for row in rows}), now)
        reached = []
        for row in rows:
            quote = quotes.get(row["symbol"]) if isinstance(quotes, dict) else None
            try:
                price = Decimal(str(quote["price"]))
                age = (now - _at(quote["timestamp"])).total_seconds()
            except (TypeError, KeyError, ArithmeticError, ValueError):
                continue
            if not 0 <= age < MAX_QUOTE_AGE_SECONDS or price <= 0:
                continue                                    # a stale quote, or one from the future, says nothing about now
            level = Decimal(row["price"])
            if (row["side"] == "ABOVE" and price >= level) or (row["side"] == "BELOW" and price <= level):
                with self.rt._transaction():
                    changed = self.rt.db.execute("UPDATE price_alerts SET status=?,status_at=?,seen_price=? WHERE id=? AND status=?",
                                                 (REACHED, self._stamp(), format(price, "f"), row["id"], ACTIVE)).rowcount
                    if changed:
                        self.rt._audit("PRICE_ALERT", {"alert_id": row["id"], "symbol": row["symbol"], "side": row["side"], "price": row["price"],
                                                       "seen_price": format(price, "f"), "note": row["note"]})
                        reached.append(row["id"])
        return {"status": "PRICE_ALERTS_CHECKED", "active": len(rows), "reached": reached}
