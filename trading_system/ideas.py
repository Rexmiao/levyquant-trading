"""Ideas: where a research conclusion lands before a person decides what to do with it. Never an order.

An idea is a note: "this symbol, this direction, for this reason, according to
this source, good until this date". It comes from research done elsewhere (a
language-model research tool, the quantitative research project, the user's
own reading) and is recorded here so that it is in one place, dated, and shown
beside the system's state.

What an idea can do: be shown, be dismissed, be marked as taken up, expire.
What it cannot do: become an order. Nothing in this module can reach the order
desk, the adapter or a broker. A person who wants to act on an idea records a
ticket in the usual way, and that ticket passes every usual check and limit.

Why so strict: the sources of ideas include language models, whose answers can
be wrong and can differ from one asking to the next. Their output is kept two
steps away from an order: the person's own decision, and the system's limits.

An idea always has an end date, at most 90 days ahead. An idea without one
would sit in the list long after its reasons stopped being true.
"""
from __future__ import annotations

from datetime import date, timedelta
import hashlib
import json
import re
from zoneinfo import ZoneInfo

from .veighna_bridge import BridgeError, _at

DIRECTIONS = ("LONG", "EXIT", "WATCH")              # buy or hold; get out; keep an eye on it. The system is long only.
CONFIDENCE = ("LOW", "MEDIUM", "HIGH")
OPEN, TAKEN, DISMISSED, EXPIRED = "NEW", "TAKEN", "DISMISSED", "EXPIRED"
MAX_DAYS = 90
MAX_OPEN = 200
_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_SOURCE = re.compile(r"[a-z][a-z0-9_-]{1,39}\Z")
_FIELDS = {"symbol", "direction", "thesis", "source", "valid_until", "reference", "confidence"}
_NY = ZoneInfo("America/New_York")


class IdeaError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _text(value, limit, code, *, required):
    if value in (None, "") and not required:
        return None
    if not isinstance(value, str):
        raise IdeaError(code)
    # Kept for display: control characters are dropped, the length is bounded, and it is never run or interpreted.
    cleaned = " ".join("".join(ch for ch in value if ch.isprintable() or ch in "\n\t").split())
    if not cleaned or len(cleaned) > limit:
        raise IdeaError(code)
    return cleaned


def validate(fields, *, today):
    """A checked idea from loose fields. Unknown fields are refused, so that nothing unread rides along."""
    if not isinstance(fields, dict) or not set(fields) <= _FIELDS:
        raise IdeaError("UNKNOWN_IDEA_FIELD")
    symbol, direction, source = fields.get("symbol"), fields.get("direction"), fields.get("source")
    if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol):
        raise IdeaError("INVALID_IDEA_SYMBOL")
    if direction not in DIRECTIONS:
        raise IdeaError("INVALID_IDEA_DIRECTION")
    if not isinstance(source, str) or not _SOURCE.fullmatch(source):
        raise IdeaError("INVALID_IDEA_SOURCE")
    until = fields.get("valid_until")
    try:
        until = date.fromisoformat(until) if isinstance(until, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", until) else None
    except ValueError:
        until = None
    if until is None:
        raise IdeaError("IDEA_NEEDS_AN_END_DATE")
    if not today <= until <= today + timedelta(days=MAX_DAYS):
        raise IdeaError("IDEA_END_DATE_OUT_OF_RANGE")
    confidence = fields.get("confidence")
    if confidence not in (None, "") and confidence not in CONFIDENCE:
        raise IdeaError("INVALID_IDEA_CONFIDENCE")
    return {"symbol": symbol, "direction": direction, "source": source, "valid_until": until.isoformat(),
            "thesis": _text(fields.get("thesis"), 600, "INVALID_IDEA_THESIS", required=True),
            "reference": _text(fields.get("reference"), 240, "INVALID_IDEA_REFERENCE", required=False),
            "confidence": confidence or None}


class IdeaBook:
    """The ideas of one runtime, in its journal. Journal reads and writes only."""

    def __init__(self, runtime):
        self.rt = runtime
        runtime.db.executescript("""
        CREATE TABLE IF NOT EXISTS ideas(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,payload TEXT NOT NULL,
          status TEXT NOT NULL,status_at TEXT NOT NULL,note TEXT NOT NULL);
        """)

    def _now(self):
        return _at(self.rt.clock())

    def _stamp(self):
        return self._now().isoformat().replace("+00:00", "Z")

    def _today(self):
        return self._now().astimezone(_NY).date()

    def _expire(self):
        today = self._today().isoformat()
        rows = [row["id"] for row in self.rt.db.execute("SELECT id,payload FROM ideas WHERE status=?", (OPEN,))
                if json.loads(row["payload"])["valid_until"] < today]
        if rows:
            with self.rt._transaction():
                for idea_id in rows:
                    self.rt.db.execute("UPDATE ideas SET status=?,status_at=?,note=? WHERE id=? AND status=?",
                                       (EXPIRED, self._stamp(), "its end date has passed", idea_id, OPEN))

    @staticmethod
    def _public(row):
        return {"idea_id": row["id"], "created_at": row["created_at"], "status": row["status"], "status_at": row["status_at"],
                "note": row["note"], **json.loads(row["payload"])}

    def _answer(self, status, idea_id):
        # `status` says what this call did; the note's own state is given beside it as `idea_status`.
        idea = self._public(dict(self.rt.db.execute("SELECT * FROM ideas WHERE id=?", (idea_id,)).fetchone()))
        return {**idea, "idea_status": idea["status"], "status": status, "orders_submitted": False}

    def add(self, fields):
        """Record one idea. The same idea from the same source on the same day is recorded once."""
        try:
            idea = validate(fields, today=self._today())
        except IdeaError as error:
            return {"status": "REJECTED", "reason": error.code}
        self._expire()
        if self.rt.db.execute("SELECT COUNT(*) FROM ideas WHERE status=?", (OPEN,)).fetchone()[0] >= MAX_OPEN:
            return {"status": "REJECTED", "reason": "TOO_MANY_OPEN_IDEAS"}
        created = self._stamp()
        digest = hashlib.sha256(json.dumps([idea, created[:10]], sort_keys=True).encode()).hexdigest()
        idea_id = "D" + digest[:24]
        with self.rt._transaction():
            if self.rt.db.execute("SELECT 1 FROM ideas WHERE id=?", (idea_id,)).fetchone():
                return self._answer("ALREADY_RECORDED", idea_id)
            self.rt.db.execute("INSERT INTO ideas VALUES(?,?,?,?,?,?)", (idea_id, created, json.dumps(idea, sort_keys=True, ensure_ascii=False),
                                                                        OPEN, created, "recorded; it is a note, not an order"))
            self.rt._audit("IDEA_RECORDED", {"idea_id": idea_id, "symbol": idea["symbol"], "direction": idea["direction"], "source": idea["source"],
                                             "valid_until": idea["valid_until"]})
        return self._answer("IDEA_RECORDED", idea_id)

    def add_many(self, items):
        """Record several ideas, as read from a file a research tool wrote. Each is checked on its own; one bad idea does not stop the rest."""
        if not isinstance(items, list) or not items or len(items) > 50:
            return {"status": "REJECTED", "reason": "IDEA_FILE_MUST_HOLD_1_TO_50_IDEAS"}
        results = [self.add(item) for item in items]
        return {"status": "IDEAS_IMPORTED", "recorded": sum(result["status"] == "IDEA_RECORDED" for result in results),
                "already_recorded": sum(result["status"] == "ALREADY_RECORDED" for result in results),
                "rejected": [{"index": index, "reason": result["reason"]} for index, result in enumerate(results) if result["status"] == "REJECTED"],
                "orders_submitted": False}

    def _close(self, idea_id, status, note):
        if not isinstance(idea_id, str):
            raise BridgeError("Unknown idea.")
        self._expire()
        with self.rt._transaction():
            row = self.rt.db.execute("SELECT * FROM ideas WHERE id=?", (idea_id,)).fetchone()
            if row is None:
                raise BridgeError("Unknown idea.")
            if row["status"] != OPEN:
                return {**self._public(dict(row)), "change": "REJECTED: this idea is no longer open"}
            self.rt.db.execute("UPDATE ideas SET status=?,status_at=?,note=? WHERE id=?", (status, self._stamp(), note, idea_id))
            self.rt._audit("IDEA_STATUS", {"idea_id": idea_id, "status": status})
        return self._public(dict(self.rt.db.execute("SELECT * FROM ideas WHERE id=?", (idea_id,)).fetchone()))

    def dismiss(self, idea_id):
        return self._close(idea_id, DISMISSED, "set aside by the user")

    def take(self, idea_id):
        """The user says they took this idea up. It records that and nothing else: no ticket is made here."""
        return self._close(idea_id, TAKEN, "taken up by the user; any order is a ticket of its own")

    def list(self, *, limit=50):
        self._expire()
        rows = self.rt.db.execute("SELECT * FROM ideas ORDER BY (status='NEW') DESC, created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._public(dict(row)) for row in rows]
