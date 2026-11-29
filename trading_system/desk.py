"""Order tickets: any order type through one checked path, on the paper account only.

A ticket is one order the user asked for directly, as a validated ``OrderSpec``.
It is not produced by a strategy and never by a language model: whatever drafts
a ticket, what counts is the checked structure and the fixed text the person
confirms.

Life of a ticket:

  AWAITING_CONFIRMATION -> (confirmed)
      LIMIT:            PENDING_SEND -> SENT (from here the normal intent journal tracks it)
      STOP / TRAILING:  ARMED -> TRIGGERED -> child limit order SENT

Creating, confirming and cancelling a ticket only writes to the journal. Every
action that talks to the broker happens in the watch loop, which already owns
the account: ``run()`` sends pending limit orders and evaluates armed triggers.

The paper account takes only limit and market orders, so stops and trailing
stops are SYNTHETIC: this system watches quotes and sends a limit order when the
trigger fires. They protect nothing while the watch loop or its quotes are not
running, and they expire at the end of the trading day.

Not available yet: market orders (the execution path sends limits only), which
also means a fired stop needs the strategy's protected-limit setting; and
extended-hours orders.

A sell stop can carry a TARGET price as well: one ticket watching two levels,
the stop below and the target above. Whichever is reached first sends the one
sell order this ticket will ever have, so the two can never both sell. It can
also name a buy ticket to wait for (``after_ticket``): it then starts watching
only once that buy is filled in full, and says plainly if that never happens.
Like every stop here it is synthetic, works only while the watch loop and its
quotes run, and ends with the trading day.

Option tickets are limit orders only: buy to open, or sell to close contracts
this system itself bought. They take the same life as a stock limit ticket and
their own limits (the ``options`` part of the user's limits file). No stops, no
shorts, no multi-leg orders.
"""
from __future__ import annotations

from dataclasses import asdict
import re
from datetime import timedelta
from decimal import Decimal
import hashlib
import json
from zoneinfo import ZoneInfo

from .orders import OrderError, OrderSpec, parse_price
from .signals import DISPATCH_WINDOW_SECONDS
from .triggers import FIRED, MAX_CLOCK_SKEW_SECONDS, TriggerState, child_order, evaluate
from .veighna_bridge import BridgeError, _at


OPEN_STATES = ("AWAITING_CONFIRMATION", "PENDING_SEND", "ARMED", "WAITING_FOR_FILL")
# A buy ticket in one of these states can still be filled, so an exit may wait for it.
_PARENT_ALIVE = ("AWAITING_CONFIRMATION", "ALERT_ONLY_NOT_ACTIVE", "PENDING_SEND", "SENT")
_EXTRA_FIELDS = ("target_price", "after_ticket")
# A fired stop keeps trying to send its order for this long, then reports that it failed.
CHILD_RETRY_SECONDS = 60
_SPEC_FIELDS = ("symbol", "side", "quantity", "order_type", "max_notional", "limit_price", "stop_price",
                "trail_type", "trail_value", "limit_offset", "session", "instrument_type", "open_close")
UNPROTECTED_AFTER_SECONDS = 60
_NY = ZoneInfo("America/New_York")
_UNKNOWN_INTENT = ("SUBMITTING", "SUBMISSION_UNKNOWN", "PERSISTENCE_FAILED")
_WATCHING = "watching quotes; works only while the watch loop and its quotes run"
# An option premium as the broker command takes it: at most two decimals.
_OPTION_PRICE_TEXT = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,2})?\Z")
# The execution path keeps at least this much cash aside per contract, whatever the limits file says.
_MINIMUM_FEE_RESERVE = Decimal("1")


class OrderDesk:
    def __init__(self, runtime):
        self.rt = runtime
        self._last_run_at = None
        runtime.db.executescript("""
        CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
          spec TEXT NOT NULL,status TEXT NOT NULL,reason TEXT NOT NULL,trigger_state TEXT,child_id TEXT,
          confirmed_at TEXT,last_good_quote_at TEXT,context TEXT);
        """)
        present = {row["name"] for row in runtime.db.execute("PRAGMA table_info(tickets)")}
        for name in ("context", "target_price", "after_ticket"):
            if name not in present:
                runtime.db.execute(f"ALTER TABLE tickets ADD COLUMN {name} TEXT")

    # ---- journal-only operations: safe from any process -------------------------------------------

    def _stamp(self, value=None):
        return _at(value or self.rt.clock()).isoformat().replace("+00:00", "Z")

    def _row(self, ticket_id):
        row = self.rt.db.execute("SELECT * FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if row is None:
            raise BridgeError("Unknown ticket.")
        return dict(row)

    def _set(self, ticket_id, status, reason, **columns):
        names = "".join(f",{name}=?" for name in columns)
        self.rt.db.execute(f"UPDATE tickets SET status=?,reason=?,updated_at=?{names} WHERE id=?",
                           (status, reason, self._stamp(), *columns.values(), ticket_id))
        self.rt._audit("TICKET_STATUS", {"ticket_id": ticket_id, "status": status, "reason": reason})

    @staticmethod
    def _spec(row):
        return OrderSpec(**json.loads(row["spec"]))

    def _public(self, row):
        spec = self._spec(row)
        text, extra = spec.describe(), {}
        if row.get("target_price"):
            # Part of the fixed text the person confirms.
            text += f", or target {row['target_price']}: whichever is reached first, one sell only"
            extra["target_price"] = row["target_price"]
        if row.get("after_ticket"):
            text += f", starts only after buy ticket {row['after_ticket'][:10]} is filled in full"
            extra["after_ticket"] = row["after_ticket"]
        return {"ticket_id": row["id"], "status": row["status"], "reason": row["reason"], "order": text,
                "routing": spec.routing(), "created_at": row["created_at"], "child_order": row["child_id"], **extra}

    def _exit_extras(self, spec, target, after):
        """Check the target and the buy ticket an exit waits for. Raises OrderError."""
        if target is None and after is None:
            return
        if spec.instrument_type != "EQUITY" or spec.side != "SELL" or not spec.is_trigger:
            raise OrderError("TARGET_NEEDS_A_SELL_STOP")
        stop = Decimal(spec.stop_price) if spec.stop_price is not None else None
        if target is not None:
            level = parse_price(target, "INVALID_TARGET_PRICE")
            if stop is not None and level <= stop:
                raise OrderError("TARGET_NOT_ABOVE_STOP")
        if after is not None:
            if not isinstance(after, str):
                raise OrderError("UNKNOWN_PARENT_TICKET")
            parent = self.rt.db.execute("SELECT * FROM tickets WHERE id=?", (after,)).fetchone()
            if parent is None:
                raise OrderError("UNKNOWN_PARENT_TICKET")
            buy = self._spec(parent)
            if (buy.instrument_type != "EQUITY" or buy.side != "BUY" or buy.order_type != "LIMIT" or buy.symbol != spec.symbol):
                raise OrderError("PARENT_IS_NOT_A_BUY_LIMIT_OF_THIS_SYMBOL")
            if spec.quantity > buy.quantity:
                raise OrderError("QUANTITY_EXCEEDS_PARENT")
            if parent["status"] not in _PARENT_ALIVE or self._invalid(dict(parent), _at(self.rt.clock())):
                raise OrderError("PARENT_TICKET_IS_OVER")
            # A stop at or above the entry, or a target at or below it, would sell at once: almost always a typing mistake.
            entry = Decimal(buy.limit_price)
            if (stop is not None and stop >= entry) or (target is not None and Decimal(target) <= entry):
                raise OrderError("EXIT_PRICES_ON_WRONG_SIDE_OF_ENTRY")

    def submit(self, fields):
        """Record a ticket. Nothing is sent and nothing is armed until it is confirmed."""
        policy = self.rt.config.policy
        if policy is None:
            return {"status": "REJECTED", "reason": "A strategy policy with the user's limits is required for tickets."}
        if self.rt.policy()["environment"] != "BROKER_PAPER":
            return {"status": "REJECTED", "reason": "Tickets are only available for the paper broker environment."}
        try:
            if not isinstance(fields, dict) or not set(fields) <= set(_SPEC_FIELDS) | set(_EXTRA_FIELDS):
                raise OrderError("UNKNOWN_TICKET_FIELD")
            target, after = fields.get("target_price"), fields.get("after_ticket")
            everything, fields = fields, {key: value for key, value in fields.items() if key not in _EXTRA_FIELDS}
            created = self._stamp()
            digest = hashlib.sha256(json.dumps([everything, created], sort_keys=True).encode()).hexdigest()
            spec = OrderSpec(client_id="T" + digest[:40], origin="TICKET", **fields)
            if spec.order_type == "MARKET":
                raise OrderError("MARKET_ORDERS_NOT_AVAILABLE_YET")
            if spec.session != "RTH":
                raise OrderError("EXTENDED_HOURS_NOT_AVAILABLE_YET")
            if spec.position_effect == "OPEN" and self.rt.entries_blocked():
                raise OrderError("DAILY_LOSS_STOP")                   # nothing new is opened for the rest of this day
            if spec.instrument_type == "OPTION":
                self._option_static(spec, _at(self.rt.clock()))
            else:
                if spec.is_trigger and policy.stop_child != "PROTECTED_LIMIT":
                    raise OrderError("STOP_NEEDS_PROTECTED_LIMIT_SETTING")
                if spec.quantity > policy.max_quantity_per_order:
                    # The order gateway takes at most this many shares in one order, for sells as well.
                    raise OrderError("QUANTITY_EXCEEDS_POLICY")
                if spec.side == "BUY" and spec.symbol in self.rt.symbols:
                    # The strategy counts every share of its symbols as its own position and would
                    # later sell them. A ticket may sell such shares (a stop), never add to them.
                    raise OrderError("SYMBOL_IS_MANAGED_BY_THE_STRATEGY")
                policy.check_order(spec, working_buy_orders=self._working_buys())
            self._exit_extras(spec, target, after)
        except OrderError as error:
            return {"status": "REJECTED", "reason": error.code}
        except TypeError:
            return {"status": "REJECTED", "reason": "INVALID_TICKET_FIELDS"}
        mode = self.rt.policy()["mode"]
        status = "ALERT_ONLY_NOT_ACTIVE" if mode == "ALERT_ONLY" else "AWAITING_CONFIRMATION"
        with self.rt._transaction():
            self.rt.db.execute("INSERT INTO tickets(id,created_at,updated_at,spec,status,reason,target_price,after_ticket) "
                               "VALUES(?,?,?,?,?,?,?,?)",
                               (spec.client_id, created, created, json.dumps(asdict(spec), sort_keys=True), status,
                                "recorded; confirm it to make it active" if status == "AWAITING_CONFIRMATION"
                                else "alert-only mode: recorded, never sent or armed", target, after))
            self.rt._audit("TICKET_RECORDED", {"ticket_id": spec.client_id, "spec_id": spec.spec_id(), "status": status})
        result = self._public(self._row(spec.client_id))
        if mode == "AUTO_EXECUTE":
            return self.confirm(spec.client_id)
        return result

    def submit_with_exit(self, fields, *, stop_price, target_price=None):
        """Record a buy limit ticket and, waiting for it, one sell ticket with a stop and an optional target.

        Two tickets, each with its own fixed text to confirm. If the exit is
        refused the buy is withdrawn again, so no entry is left behind that the
        person believed was covered.
        """
        entry = self.submit(fields)
        if entry.get("status") == "REJECTED":
            return {"status": "REJECTED", "reason": entry["reason"]}
        exit_fields = {"symbol": fields.get("symbol"), "side": "SELL", "quantity": fields.get("quantity"), "order_type": "STOP",
                       "stop_price": stop_price, "max_notional": fields.get("max_notional"), "after_ticket": entry["ticket_id"]}
        if target_price is not None:
            exit_fields["target_price"] = target_price
        leaving = self.submit(exit_fields)
        if leaving.get("status") == "REJECTED":
            withdrawn = self.cancel(entry["ticket_id"]) if entry["status"] in OPEN_STATES else entry
            return {"status": "REJECTED", "reason": leaving["reason"], "entry": withdrawn,
                    "note": "the exit was refused, so the buy ticket was withdrawn as well" if withdrawn["status"] == "CANCELLED"
                            else "the exit was refused; look at the buy ticket, it is still there"}
        return {"status": "RECORDED", "entry": entry, "exit": leaving}

    def confirm(self, ticket_id):
        """The person confirms the fixed text of the order. Still nothing is sent from here."""
        row = self._row(ticket_id)
        if row["status"] != "AWAITING_CONFIRMATION":
            return {**self._public(row), "confirmation": "REJECTED: this ticket is not awaiting confirmation"}
        spec, now = self._spec(row), _at(self.rt.clock())
        invalid = self._invalid(row, now)
        if invalid:
            with self.rt._transaction():
                self._set(ticket_id, *invalid)
            return {**self._public(self._row(ticket_id)), "confirmation": "REJECTED: " + invalid[1]}
        # A buy whose exit is still unconfirmed could be filled with nothing watching it. The exit goes first.
        for leaving in self.rt.db.execute("SELECT * FROM tickets WHERE after_ticket=? AND status='AWAITING_CONFIRMATION'", (ticket_id,)).fetchall():
            if not self._invalid(dict(leaving), now):
                return {**self._public(row), "confirmation": f"REJECTED: its exit ticket {leaving['id'][:10]} is not confirmed yet: "
                                                             "confirm that one first, or withdraw it"}
        if self.rt.config.policy is None or self.rt.policy()["mode"] == "ALERT_ONLY":
            return {**self._public(row), "confirmation": "REJECTED: alert-only mode (or no limits file): tickets cannot be confirmed"}
        try:
            if spec.instrument_type == "OPTION":
                self._option_static(spec, now)
            else:
                # Counted again here: tickets recorded earlier but confirmed later must still fit the limit.
                self.rt.config.policy.check_order(spec, working_buy_orders=self._working_buys())
        except OrderError as error:
            return {**self._public(row), "confirmation": "REJECTED: " + error.code}
        with self.rt._transaction():
            if self._row(ticket_id)["status"] != "AWAITING_CONFIRMATION":
                return {**self._public(self._row(ticket_id)), "confirmation": "REJECTED: the ticket changed meanwhile"}
            if row.get("after_ticket"):
                self._set(ticket_id, "WAITING_FOR_FILL", "confirmed; starts watching once its buy ticket is filled in full: "
                          "NOT protecting until then", confirmed_at=self._stamp(now), context=self._context())
            elif spec.is_trigger:
                state = json.dumps(asdict(TriggerState()), default=str)
                self._set(ticket_id, "ARMED", _WATCHING, trigger_state=state, confirmed_at=self._stamp(now), context=self._context())
            else:
                self._set(ticket_id, "PENDING_SEND", "confirmed; the watch loop sends it", confirmed_at=self._stamp(now),
                          context=self._context())
        result = self._public(self._row(ticket_id))
        if not self.rt._watch_alive():
            # Confirming only writes the journal. Without a running watch loop nothing sends or watches.
            result["warning"] = ("NO WATCH LOOP IS RUNNING: this stop is NOT protecting until `watch` runs" if spec.is_trigger
                                 else "NO WATCH LOOP IS RUNNING: this order is not sent unless `watch` starts within 120 seconds")
        return result

    def _context(self):
        """What a confirmation is bound to. Pause and resume do not change it: a stop stays armed across them."""
        policy = self.rt.policy()
        return json.dumps({"mode": policy["mode"], "environment": policy["environment"], "account": policy["account"]}, sort_keys=True)

    def _invalid(self, row, now):
        """(status, reason) if this ticket may no longer act, else None. Does not depend on the close job having run."""
        protective = row["status"] in ("ARMED", "TRIGGERED")
        tail = ": this stop is NOT protecting" if protective else ""
        if _at(row["created_at"]).astimezone(_NY).date() != now.astimezone(_NY).date():
            return "EXPIRED", "day order: its trading day is over" + tail
        if row["status"] in ("PENDING_SEND", "ARMED", "TRIGGERED", "WAITING_FOR_FILL"):
            if self.rt.policy()["mode"] == "ALERT_ONLY" or row.get("context") != self._context():
                return "SUPERSEDED", "the mode, environment or account changed after confirmation: not active" + tail
        return None

    def _mirror(self, row, client_id, is_child):
        """If this ticket's own order already has a journal intent, show that instead of guessing. True if it had one."""
        intent = self.rt.db.execute("SELECT status FROM intents WHERE id=?", (client_id,)).fetchone()
        if intent is None:
            return False
        if intent["status"] in _UNKNOWN_INTENT:
            status, reason = "SUBMISSION_UNKNOWN", "this ticket's own order has an unknown outcome and may be at the broker; reconcile before anything else"
        elif intent["status"] in ("NOT_SENT", "CANCELLED_BEFORE_RPC"):
            status = "TRIGGERED_NOTHING_SENT" if is_child else "NOT_SENT"
            reason = "nothing reached the broker" + (": the position is NOT protected" if is_child else "")
        else:
            status, reason = ("TRIGGERED_ORDER_SENT" if is_child else "SENT"), "limit order sent; follow it with status and reconcile"
        if (row["status"], row["reason"]) != (status, reason):
            with self.rt._transaction():
                self._set(row["id"], status, reason)
        return True

    def cancel(self, ticket_id):
        """Withdraw a ticket that has not reached the broker. A sent order is cancelled with `cancel`."""
        row = self._row(ticket_id)
        if row["status"] not in OPEN_STATES:
            return {**self._public(row), "cancellation": "REJECTED: nothing to withdraw; use cancel <id> for a sent order"}
        with self.rt._transaction():
            # Once the order has a journal intent it may be on its way to the broker: that is not "withdrawn".
            if self.rt.db.execute("SELECT 1 FROM intents WHERE id IN (?,?)", (ticket_id, row["child_id"] or ticket_id)).fetchone():
                return {**self._public(row), "cancellation": "REJECTED: this order is being sent or was sent; look at its status, "
                                                             "and use cancel <id> for a sent order"}
            # Only if it is still in the state just read: the watch loop may be sending it right now.
            changed = self.rt.db.execute("UPDATE tickets SET status='CANCELLED',reason=?,updated_at=? WHERE id=? AND status=?",
                                         ("withdrawn by the user before anything was sent", self._stamp(), ticket_id, row["status"])).rowcount
            if changed:
                self.rt._audit("TICKET_STATUS", {"ticket_id": ticket_id, "status": "CANCELLED"})
        row = self._row(ticket_id)
        if not changed or row["status"] != "CANCELLED":
            return {**self._public(row), "cancellation": "REJECTED: the ticket changed meanwhile; look at its status"}
        return self._public(row)

    def list(self, *, limit=20):
        rows = self.rt.db.execute("SELECT * FROM tickets ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        alive = self.rt._watch_alive()
        return [{**self._public(dict(row)), **({"warning": "NO WATCH LOOP IS RUNNING: this ticket is not being watched or sent"}
                                               if not alive and row["status"] in ("PENDING_SEND", "ARMED", "TRIGGERED", "WAITING_FOR_FILL") else {})}
                for row in rows]

    def _working_buys(self):
        """Unfinished BUY orders at the broker plus BUY tickets that are confirmed or armed."""
        # Stock orders only: option orders have limits of their own, in contracts and premium.
        count = sum(1 for intent in self.rt._working_intents()
                    if (payload := json.loads(intent["payload"])).get("side") == "BUY" and payload.get("instrument") != "OPTION")
        for row in self.rt.db.execute("SELECT spec FROM tickets WHERE status IN ('PENDING_SEND','ARMED')"):
            spec = json.loads(row["spec"])
            count += spec["side"] == "BUY" and spec.get("instrument_type", "EQUITY") != "OPTION"
        return count

    def expire_day(self):
        """End of the trading day: every ticket that is still open stops being valid."""
        rows = self.rt.db.execute("SELECT id FROM tickets WHERE status IN ('AWAITING_CONFIRMATION','PENDING_SEND','ARMED','WAITING_FOR_FILL')").fetchall()
        with self.rt._transaction():
            for row in rows:
                if self._row(row["id"])["status"] in OPEN_STATES:
                    self._set(row["id"], "EXPIRED", "day order: not active after the close")
        return len(rows)

    # ---- broker actions: only from the watch loop ---------------------------------------------------

    def run(self):
        """One pass of the watch loop: send confirmed limit tickets, then evaluate armed triggers.

        One ticket that cannot be handled never stops the others from being handled.
        """
        now = _at(self.rt.clock())
        if self._last_run_at is not None and 0 <= (now - self._last_run_at).total_seconds() < 5:
            return {"status": "DESK_NOT_DUE"}
        self._last_run_at = now
        sent = fired = 0
        self._guard(None, self._sweep, now)
        for row in self.rt.db.execute("SELECT * FROM tickets WHERE status='PENDING_SEND' ORDER BY created_at").fetchall():
            sent += self._guard(row["id"], self._send_pending, dict(row)) or 0
        for row in self.rt.db.execute("SELECT * FROM tickets WHERE status='WAITING_FOR_FILL' ORDER BY created_at").fetchall():
            self._guard(row["id"], self._await_fill, dict(row))
        for row in self.rt.db.execute("SELECT * FROM tickets WHERE status='ARMED' ORDER BY created_at").fetchall():
            fired += self._guard(row["id"], self._evaluate, dict(row)) or 0
        for row in self.rt.db.execute("SELECT * FROM tickets WHERE status='TRIGGERED' ORDER BY updated_at").fetchall():
            self._guard(row["id"], self._send_child, dict(row))
        return {"status": "DESK_RAN", "limit_orders_sent": sent, "triggers_fired": fired}

    def _guard(self, ticket_id, step, argument):
        try:
            return step(argument)
        except OrderError as error:
            # The order itself cannot be evaluated (for example a trail larger than the price): end it, and say so.
            if ticket_id is not None:
                with self.rt._transaction():
                    self._set(ticket_id, "TRIGGER_INVALID", error.code + ": this ticket cannot be evaluated and is NOT protecting")
        except Exception as error:
            self.rt._audit("DESK_STEP_SKIPPED", {"ticket_id": ticket_id, "error_type": type(error).__name__, "reason": str(error)[:120]})
        return 0

    def _sweep(self, now):
        """End tickets from an earlier day or another mode/account; refresh tickets whose own order was unknown."""
        for row in self.rt.db.execute("SELECT * FROM tickets WHERE status IN ('AWAITING_CONFIRMATION','ALERT_ONLY_NOT_ACTIVE',"
                                      "'PENDING_SEND','ARMED','TRIGGERED','WAITING_FOR_FILL')").fetchall():
            invalid = self._invalid(dict(row), now)
            if invalid:
                with self.rt._transaction():
                    self._set(row["id"], *invalid)
                    if row["status"] in ("ARMED", "TRIGGERED"):
                        self.rt._audit("TRIGGER_UNPROTECTED", {"ticket_id": row["id"], "action": invalid[0]})
        for row in self.rt.db.execute("SELECT * FROM tickets WHERE status='SUBMISSION_UNKNOWN'").fetchall():
            self._mirror(dict(row), row["child_id"] or row["id"], row["child_id"] is not None)

    def _send_pending(self, row):
        if self._mirror(row, row["id"], False):
            return 0
        deadline = _at(row["confirmed_at"]) + timedelta(seconds=DISPATCH_WINDOW_SECONDS)
        if _at(self.rt.clock()) >= deadline:
            with self.rt._transaction():
                self._set(row["id"], "EXPIRED", "not sent within the time limit after confirmation")
            return 0
        spec = self._spec(row)
        if spec.instrument_type == "OPTION":
            return self._send_option(row["id"], spec, ticket_id=row["id"], deadline=deadline)
        return self._send(row["id"], spec, ticket_id=row["id"], deadline=deadline)

    def _quote(self, symbol):
        """A fresh quote for one symbol, or None. Never a bar close."""
        try:
            quote = self.rt.quote_provider([symbol], _at(self.rt.clock()))[symbol]
            return Decimal(str(quote["price"])), _at(quote["timestamp"]), quote
        except Exception:
            return None

    def _await_fill(self, row):
        """An exit that waits for its buy: start watching once the buy is filled in full, or say that it never will."""
        spec, parent_id = self._spec(row), row["after_ticket"]
        parent = self.rt.db.execute("SELECT status FROM tickets WHERE id=?", (parent_id,)).fetchone()
        filled = 0
        for record in self.rt.db.execute("SELECT payload FROM executions ORDER BY rowid"):
            execution = json.loads(record["payload"])
            if execution.get("client_id") == parent_id and execution.get("side") == "BUY" and type(execution.get("quantity")) is int:
                filled += execution["quantity"]
        if filled >= spec.quantity:
            with self.rt._transaction():
                if self._row(row["id"])["status"] != "WAITING_FOR_FILL":
                    return 0
                self._set(row["id"], "ARMED", _WATCHING, trigger_state=json.dumps(asdict(TriggerState()), default=str),
                          last_good_quote_at=self._stamp())
                self.rt._audit("EXIT_ARMED_AFTER_FILL", {"ticket_id": row["id"], "after_ticket": parent_id})
            return 0
        intent = self.rt.db.execute("SELECT status FROM intents WHERE id=?", (parent_id,)).fetchone()
        over = parent is None or (parent["status"] not in _PARENT_ALIVE and parent["status"] != "SUBMISSION_UNKNOWN") or (
            intent is not None and intent["status"] in rt_terminal())
        if over:
            with self.rt._transaction():
                if self._row(row["id"])["status"] != "WAITING_FOR_FILL":
                    return 0
                self._set(row["id"], "NOT_ARMED", f"its buy ended with {filled} of {spec.quantity} shares filled: this exit never "
                          "started" + (" and those shares are NOT protected; record a stop for them" if filled else ""))
                if filled:
                    self.rt._audit("TRIGGER_UNPROTECTED", {"ticket_id": row["id"], "action": "PARTIAL_FILL"})
        return 0

    def _evaluate(self, row):
        spec, now = self._spec(row), _at(self.rt.clock())
        saved = json.loads(row["trigger_state"])
        state = TriggerState(status=saved["status"], reference=saved["reference"], stop=saved["stop"])
        market = self.rt.market_state(now)
        session_active = bool(market.get("market_is_open", market.get("status") == "READY"
                              and market.get("session_open") is not None and market["session_open"] <= now < market["session_close"]))
        if self.rt.policy()["paused"]:
            # Paused: nothing new is sent, so nothing fires. The ticket must say so.
            if "paused" not in row["reason"]:
                with self.rt._transaction():
                    self._set(row["id"], "ARMED", "ARMED but the system is paused: this stop is NOT protecting right now")
                    self.rt._audit("TRIGGER_UNPROTECTED", {"ticket_id": row["id"], "action": "PAUSED"})
            return 0
        quote = self._quote(spec.symbol) if session_active else None
        # The quote is judged against the clock read after it arrived, never the one read before asking.
        now = _at(self.rt.clock())
        price, quote_at = (quote[0], quote[1]) if quote else (None, now)
        decision = evaluate(spec, state, quote_price=price, quote_at=quote_at, now=now, session_active=session_active)
        if decision.action in ("HOLD_STALE", "HOLD_FUTURE"):
            last = _at(row["last_good_quote_at"] or row["confirmed_at"])
            if (now - last).total_seconds() >= UNPROTECTED_AFTER_SECONDS and "no usable quote" not in row["reason"]:
                with self.rt._transaction():
                    self._set(row["id"], "ARMED", "ARMED but no usable quote for over a minute: this stop is NOT protecting right now")
                    self.rt._audit("TRIGGER_UNPROTECTED", {"ticket_id": row["id"], "action": decision.action})
            return 0
        if decision.action == "HOLD_OUT_OF_SESSION":
            return 0
        new_state = json.dumps({"status": decision.state.status, "reference": decision.state.reference,
                                "stop": decision.state.stop, "fired_price": decision.state.fired_price,
                                "fired_at": self._stamp(now) if decision.state.status == FIRED else None})
        hit_target = (decision.action == "HOLD" and row.get("target_price") is not None
                      and price >= Decimal(row["target_price"]))
        if hit_target:
            # The same single child as the stop would have had: sold once, whichever level came first.
            level = row["target_price"]
            new_state = json.dumps({"status": FIRED, "reference": decision.state.reference, "stop": level,
                                    "fired_price": format(price, "f"), "fired_at": self._stamp(now), "fired_by": "TARGET"})
            try:
                child, reason = child_order(spec, TriggerState(status=FIRED, reference=decision.state.reference, stop=level)), None
            except OrderError as error:
                child, reason = None, error.code
            fired_level = Decimal(level)
        elif decision.action == "HOLD":
            # The trailing level is saved before it is ever relied on.
            with self.rt._transaction():
                self.rt.db.execute("UPDATE tickets SET trigger_state=?,last_good_quote_at=?,reason=?,updated_at=? WHERE id=?",
                                   (new_state, self._stamp(min(quote_at, now)), _WATCHING + (
                                       "; another order of this system is working: if this stop fires, its order waits for that one"
                                       if self.rt._working_intents() else ""), self._stamp(), row["id"]))
            return 0
        # FIRE or FIRE_CHILD_REJECTED: the fired state is durable before anything is sent, so it can never fire twice.
        if not hit_target:
            child, reason, fired_level = decision.child, decision.warning, Decimal(decision.state.stop)
        if child is not None:
            try:
                child = self.rt.config.policy.stop_child_order(child, fired_level)
            except OrderError as error:
                child, reason = None, error.code
        with self.rt._transaction():
            self._set(row["id"], "TRIGGERED" if child is not None else "TRIGGERED_NOTHING_SENT",
                      ("reached the target" if hit_target else "fired at the trigger level") + (f"; warning {reason}" if reason else "")
                      + ("" if child is not None else ": no order could be built, the position is NOT protected"),
                      trigger_state=new_state, child_id=child.client_id if child is not None else None)
            self.rt._audit("TRIGGER_FIRED", {"ticket_id": row["id"], "child": child.client_id if child else None,
                                             "warning": reason, "by": "TARGET" if hit_target else "STOP"})
        # The child is sent by _send_child in the same pass, and retried for a short while.
        return 1

    def _send_child(self, row):
        """Send the limit order of one fired trigger; retry briefly, then say plainly that it failed."""
        now = _at(self.rt.clock())
        saved = json.loads(row["trigger_state"])
        if row["child_id"] and self._mirror(row, row["child_id"], True):
            return 0
        if (now - _at(saved.get("fired_at") or row["updated_at"])).total_seconds() >= CHILD_RETRY_SECONDS:
            with self.rt._transaction():
                self._set(row["id"], "TRIGGERED_NOTHING_SENT",
                          "the stop fired but its order could not be sent in time: the position is NOT protected")
                self.rt._audit("TRIGGER_CHILD_NOT_SENT", {"ticket_id": row["id"]})
            return 0
        try:
            state = TriggerState(status=FIRED, reference=saved["reference"], stop=saved["stop"])
            child = self.rt.config.policy.stop_child_order(child_order(self._spec(row), state), Decimal(saved["stop"]))
        except (OrderError, AttributeError):
            with self.rt._transaction():
                self._set(row["id"], "TRIGGERED_NOTHING_SENT", "the stop fired but no order could be built for it: the position is NOT protected")
            return 0
        if child.order_type != "LIMIT":
            with self.rt._transaction():
                self._set(row["id"], "TRIGGERED_NOTHING_SENT", "the stop fired but market orders cannot be sent yet: the position is NOT protected")
            return 0
        return self._send(child.client_id, child, ticket_id=row["id"])

    def _send(self, client_id, spec, *, ticket_id, quote=None, deadline=None):
        """One limit order through the normal execution path, with the intent saved first. Returns 1 if sent."""
        rt = self.rt
        is_child = spec.origin == "TRIGGER"

        def stop(status, reason, *, final=False):
            # A fired stop keeps trying for a short while unless the refusal is final;
            # an ordinary ticket that cannot be sent is simply not sent.
            with rt._transaction():
                if self._row(ticket_id)["status"] != ("TRIGGERED" if is_child else "PENDING_SEND"):
                    return 0                             # withdrawn or ended meanwhile: its own outcome stands
                if is_child and not final:
                    self._set(ticket_id, "TRIGGERED", "stop fired; its order is not sent yet: " + reason)
                else:
                    self._set(ticket_id, "TRIGGERED_NOTHING_SENT" if is_child else status,
                              (reason + ": the position is NOT protected") if is_child else reason)
            return 0

        try:
            with rt._lease():
                policy, adapter, dispatcher = rt.config.policy, rt.paper_adapter, rt.order_dispatcher
                now = _at(rt.clock())
                market = rt.market_state(now)
                if (policy is None or rt.policy()["environment"] != "BROKER_PAPER" or adapter is None or dispatcher is None
                        or getattr(adapter, "status", "NOT_CONFIGURED") != "READY" or rt.quote_provider is None):
                    return stop("NOT_SENT", "the paper backend is not ready")
                if rt.policy()["paused"]:
                    return stop("NOT_SENT", "new orders are paused")
                if spec.position_effect == "OPEN" and rt.entries_blocked():
                    return stop("NOT_SENT", "DAILY_LOSS_STOP: nothing new is opened today", final=True)
                row = self._row(ticket_id)
                if row["status"] != ("TRIGGERED" if is_child else "PENDING_SEND"):
                    return 0                             # withdrawn or ended meanwhile
                invalid = self._invalid(row, now)
                if invalid:
                    with rt._transaction():
                        self._set(ticket_id, *invalid)
                    return 0
                if market.get("status") != "READY" or not market["session_open"] <= now < market["session_close"]:
                    return stop("NOT_SENT", "regular trading hours only")
                near_close = rt.config.manage_order_expiry and rt._in_close_window(now, market)
                if rt.db.execute("SELECT 1 FROM intents WHERE status IN ('SUBMITTING','SUBMISSION_UNKNOWN','PERSISTENCE_FAILED') LIMIT 1").fetchone():
                    return stop("NOT_SENT", "an order with an unknown outcome blocks new orders until it is reconciled")
                try:
                    working = self._working_buys() - (1 if spec.side == "BUY" and spec.origin != "TRIGGER" else 0)
                    policy.check_order(spec, working_buy_orders=max(0, working), near_close=bool(near_close))
                    if spec.quantity > min(policy.max_quantity_per_order, int(getattr(dispatcher, "max_shares", spec.quantity))):
                        raise OrderError("QUANTITY_EXCEEDS_POLICY")
                    # The ticket may have been recorded by another process started with other --symbols.
                    if spec.side == "BUY" and spec.origin != "TRIGGER" and spec.symbol in rt.symbols:
                        raise OrderError("SYMBOL_IS_MANAGED_BY_THE_STRATEGY")
                    if Decimal(spec.limit_price) < Decimal("0.01"):
                        raise OrderError("LIMIT_PRICE_BELOW_GATEWAY_MINIMUM")
                    namespace = rt.bind_paper_adapter(adapter)
                    stored = rt.db.execute("SELECT payload FROM broker_states WHERE account=?", (namespace,)).fetchone()
                    if stored:
                        adapter.restore_state(json.loads(stored["payload"]))
                    reconciliation = adapter.reconcile()
                    if reconciliation.get("status") not in {"queried", "matched"} or getattr(adapter, "requires_reconciliation", True):
                        return stop("NOT_SENT", "the paper account has unresolved reconciliation state")
                    if any(str(order.get("order_status", "")) not in rt_terminal() for order in reconciliation.get("orders", [])):
                        return stop("NOT_SENT", "another order of this system is still working")
                    quote = quote or self._quote(spec.symbol)
                    now = _at(rt.clock())
                    if quote is None or not -MAX_CLOCK_SKEW_SECONDS <= (now - quote[1]).total_seconds() < 5:
                        return stop("NOT_SENT", "no fresh quote (under 5 seconds); a bar close is never used instead")
                    spec.check_notional(quote[0])
                    if spec.side == "SELL":
                        # Only shares this system bought and reconciled. Shares held by hand are never sold.
                        owned = getattr(adapter, "owned_quantity", None)
                        if owned is None or spec.quantity > owned(spec.symbol):
                            return stop("NOT_SENT", "the sell exceeds the shares this system itself bought", final=True)
                    funds = reconciliation.get("funds", [])
                    limit = Decimal(spec.limit_price)
                    if spec.side == "BUY" and (len(funds) != 1 or funds[0].get("us_cash") in (None, "")
                                               or limit * spec.quantity > Decimal(str(funds[0]["us_cash"]))):
                        return stop("NOT_SENT", "not enough USD cash; buying power is not used")
                except OrderError as error:
                    return stop("NOT_SENT", error.code, final=True)
                economics = {"symbol": spec.symbol, "side": spec.side, "quantity": spec.quantity, "price": spec.limit_price,
                             "quote_at": self._stamp(quote[1]), "broker_namespace": namespace, "origin": spec.origin,
                             "ticket_id": ticket_id}
                with rt._transaction():
                    if self._row(ticket_id)["status"] != ("TRIGGERED" if is_child else "PENDING_SEND"):
                        return 0                         # withdrawn while the checks ran: nothing is sent
                    if rt.db.execute("SELECT 1 FROM intents WHERE id=?", (client_id,)).fetchone():
                        self._set(ticket_id, "TRIGGERED_NOTHING_SENT" if is_child else "NOT_SENT",
                                  "this order already has an intent and is never sent twice")
                        return 0
                    rt.db.execute("INSERT INTO intents VALUES(?,NULL,?,?,?,?,NULL)",
                                  (client_id, self._stamp(now), rt.owner, "SUBMITTING", json.dumps(economics, sort_keys=True)))
                    rt._audit("INTENT_COMMITTED_BEFORE_RPC", {"intent_id": client_id, "ticket_id": ticket_id})
                try:
                    send_at = _at(rt.clock())
                    current, late = rt.policy(), deadline is not None and send_at >= deadline
                    if (not -MAX_CLOCK_SKEW_SECONDS <= (send_at - quote[1]).total_seconds() < 5 or current["paused"]
                            or current["mode"] == "ALERT_ONLY" or late):
                        with rt._transaction():
                            rt.db.execute("UPDATE intents SET status='CANCELLED_BEFORE_RPC' WHERE id=?", (client_id,))
                        return stop("EXPIRED" if late else "NOT_SENT", "not sent within the time limit after confirmation" if late
                                    else "the quote aged or the system was paused just before sending", final=True)
                    receipt = dispatcher(client_id=client_id, symbol=spec.symbol, side=spec.side, quantity=spec.quantity,
                                         price=spec.limit_price, quote_at=min(quote[1], send_at), as_of=send_at)
                    with rt._transaction():
                        rt.db.execute("UPDATE intents SET status=CASE WHEN status='SUBMITTING' THEN ? ELSE status END,receipt=? WHERE id=?",
                                      (receipt["status"], json.dumps(receipt, default=str), client_id))
                        self._set(ticket_id, "TRIGGERED_ORDER_SENT" if is_child else "SENT",
                                  "limit order sent; follow it with status and reconcile")
                    return 1
                except Exception as error:
                    known = getattr(adapter, "intents", {})
                    not_sent = known.get(client_id, {}).get("status") == "NOT_SENT" or (
                        getattr(error, "not_sent", False) is True and client_id not in known)
                    with rt._transaction():
                        rt.db.execute("UPDATE intents SET status=? WHERE id=?", ("NOT_SENT" if not_sent else "SUBMISSION_UNKNOWN", client_id))
                        if not_sent:
                            self._set(ticket_id, "TRIGGERED_NOTHING_SENT" if is_child else "NOT_SENT",
                                      "nothing reached the broker" + (": the position is NOT protected" if is_child else ""))
                        else:
                            self._set(ticket_id, "SUBMISSION_UNKNOWN", "outcome unknown; reconcile before anything else")
                    return 0
        except BridgeError as error:
            # Typically the lease was busy, or a broker read failed. Nothing was sent; the
            # next pass tries again until the ticket's own time limit ends it.
            rt._audit("DESK_STEP_SKIPPED", {"ticket_id": ticket_id, "reason": str(error)[:120]})
            return 0

    # ---- option tickets -------------------------------------------------------------------------------

    def _option_static(self, spec, now):
        """The option limits that need no account state: at record and at confirmation time.

        Holdings, open contracts and premium already at risk are only known with
        the account in hand, so the full check runs again when the order is sent.
        """
        options = self.rt.config.policy.options
        if options is None:
            raise OrderError("OPTION_LIMITS_REQUIRED")
        if spec.order_type != "LIMIT":
            raise OrderError("OPTION_STOPS_NOT_AVAILABLE_YET")
        if not _OPTION_PRICE_TEXT.fullmatch(spec.limit_price):
            raise OrderError("OPTION_PRICE_TOO_MANY_DECIMALS")
        if spec.quantity > options.max_contracts_per_order:
            # One order carries at most this many contracts, a closing order too: close a larger holding in several tickets.
            raise OrderError("CONTRACTS_EXCEED_POLICY")
        options.check_order(spec, today=now.astimezone(_NY).date(), open_contracts=0, premium_at_risk=Decimal(0),
                            held_contracts=spec.quantity)

    @staticmethod
    def _option_book(adapter, today):
        """Long contracts this system holds, and what it paid for them, from its own fills. (contracts, USD)

        A contract past its expiry is left out: it can no longer be held or
        traded, and without this it would use up the limits for ever. What
        became of it (worthless, or exercised into shares) is not known here.
        """
        from .options import OptionContract
        held, cost = {}, {}
        for row in getattr(adapter, "executions", []):
            if row.get("instrument") != "OPTION" or OptionContract.parse_symbol(row["symbol"]).is_expired(today):
                continue
            name, quantity = row["symbol"], row["quantity"]
            value = Decimal(row["notional"]) * row["multiplier"]
            if row["side"] == "BUY":
                held[name], cost[name] = held.get(name, 0) + quantity, cost.get(name, Decimal(0)) + value
            elif held.get(name, 0) > 0:
                # A sale releases the same share of what was paid as it removes of the holding.
                sold = min(quantity, held[name])
                held[name] -= sold
                # Nothing held means nothing at risk, exactly: no rounding residue may remain.
                cost[name] = max(Decimal(0), cost[name] - cost[name] * sold / (held[name] + sold)) if held[name] else Decimal(0)
        return sum(held.values()), sum(cost.values(), Decimal(0)).quantize(Decimal("0.01"))

    def _send_option(self, client_id, spec, *, ticket_id, deadline):
        """One option limit order, buy to open or sell to close, with the intent saved first. Returns 1 if sent."""
        rt = self.rt

        def stop(status, reason):
            with rt._transaction():
                if self._row(ticket_id)["status"] == "PENDING_SEND":     # a ticket withdrawn meanwhile keeps its own outcome
                    self._set(ticket_id, status, reason)
            return 0

        try:
            with rt._lease():
                policy, adapter, dispatcher = rt.config.policy, rt.paper_adapter, rt.order_dispatcher
                source = getattr(rt, "option_source", None)
                now = _at(rt.clock())
                market = rt.market_state(now)
                # First of all: an order whose fate is unknown stops everything, and the ticket must say that.
                if rt.db.execute("SELECT 1 FROM intents WHERE status IN ('SUBMITTING','SUBMISSION_UNKNOWN','PERSISTENCE_FAILED') LIMIT 1").fetchone():
                    return stop("NOT_SENT", "an order with an unknown outcome blocks new orders until it is reconciled")
                if (policy is None or policy.options is None or rt.policy()["environment"] != "BROKER_PAPER" or adapter is None
                        or getattr(adapter, "status", "NOT_CONFIGURED") != "READY"):
                    return stop("NOT_SENT", "the option path is not ready: option limits or the paper backend are missing")
                if getattr(adapter, "option_enabled", False) is not True:
                    return stop("NOT_SENT", "option orders have not been accepted on this computer; run paper-accept-option yourself first")
                if (source is None or not callable(getattr(dispatcher, "submit_option_limit", None))
                        or getattr(dispatcher, "max_contracts", 0) < 1):
                    return stop("NOT_SENT", "the option path is not ready: option quotes or the option route are missing")
                if rt.policy()["paused"]:
                    return stop("NOT_SENT", "new orders are paused")
                row = self._row(ticket_id)
                if row["status"] != "PENDING_SEND":
                    return 0                             # withdrawn or ended meanwhile
                invalid = self._invalid(row, now)
                if invalid:
                    with rt._transaction():
                        self._set(ticket_id, *invalid)
                    return 0
                if market.get("status") != "READY" or not market["session_open"] <= now < market["session_close"]:
                    return stop("NOT_SENT", "regular trading hours only")
                opening = spec.position_effect == "OPEN"
                if opening and rt.entries_blocked():
                    return stop("NOT_SENT", "DAILY_LOSS_STOP: nothing new is opened today")
                if opening and rt.config.manage_order_expiry and rt._in_close_window(now, market):
                    return stop("NOT_SENT", "NEW_ENTRY_REFUSED_NEAR_CLOSE")
                options, contract = policy.options, spec.contract
                try:
                    # Always from a fresh look at the account: the adapter compares what the
                    # account holds of this contract with what this system itself opened.
                    namespace = rt.bind_paper_adapter(adapter)
                    stored = rt.db.execute("SELECT payload FROM broker_states WHERE account=?", (namespace,)).fetchone()
                    if stored:
                        adapter.restore_state(json.loads(stored["payload"]))
                    reconciliation = adapter.reconcile()
                    if reconciliation.get("status") not in {"queried", "matched"} or getattr(adapter, "requires_reconciliation", True):
                        return stop("NOT_SENT", "the paper account has unresolved reconciliation state")
                    if any(str(order.get("order_status", "")) not in rt_terminal() for order in reconciliation.get("orders", [])):
                        return stop("NOT_SENT", "another order of this system is still working")
                    today = now.astimezone(_NY).date()
                    open_contracts, at_risk = self._option_book(adapter, today)
                    options.check_order(spec, today=today, open_contracts=open_contracts, premium_at_risk=at_risk,
                                        held_contracts=max(0, adapter.owned_quantity(contract.symbol)))
                    if spec.quantity > dispatcher.max_contracts:
                        raise OrderError("CONTRACTS_EXCEED_POLICY")
                    if opening:
                        # The contract must exist in the service's own chain, which also rules out an
                        # index option that the built-in list does not know.
                        chain = source.read_chain(contract.underlying, contract.expiry, contract.expiry)
                        if contract not in chain["contracts"]:
                            raise OrderError("CONTRACT_NOT_IN_THE_OPTION_CHAIN")
                        adapter.register_option_contracts([contract])
                    quote = source.read_quote(contract)
                    now = _at(rt.clock())
                    # A contract with no bid can still be offered for sale: a position must stay closable.
                    # "No bid" is only reported for a quote that is otherwise in session and fresh.
                    if not quote["usable"] and (opening or quote["reason"] != "NO_BID"):
                        return stop("NOT_SENT", f"no usable option quote ({quote['reason']}); a last price is never used instead")
                    options.check_quote(spec, bid=quote["bid"], ask=quote["ask"])
                    limit = Decimal(spec.limit_price)
                    if opening and limit > quote["ask"]:
                        raise OrderError("OPTION_BUY_LIMIT_ABOVE_ASK")       # the execution path refuses it too; said here, before any intent
                    funds = reconciliation.get("funds", [])
                    reserve = max(Decimal(options.fee_reserve_per_contract), _MINIMUM_FEE_RESERVE)
                    premium = contract.premium_value(limit, spec.quantity) + reserve * spec.quantity
                    if opening and (len(funds) != 1 or funds[0].get("us_cash") in (None, "") or premium > Decimal(str(funds[0]["us_cash"]))):
                        return stop("NOT_SENT", "not enough USD cash for the premium; buying power is not used")
                except OrderError as error:
                    return stop("NOT_SENT", error.code)
                except Exception as error:
                    code = getattr(error, "code", None)
                    if not isinstance(code, str):
                        raise
                    return stop("NOT_SENT", f"option data could not be read ({code})")
                economics = {"symbol": contract.symbol, "side": spec.side, "quantity": spec.quantity, "price": spec.limit_price,
                             "instrument": "OPTION", "effect": spec.position_effect, "quote_at": self._stamp(quote["event_time"]),
                             "broker_namespace": namespace, "origin": spec.origin, "ticket_id": ticket_id}
                with rt._transaction():
                    if self._row(ticket_id)["status"] != "PENDING_SEND":
                        return 0                         # withdrawn while the checks ran: nothing is sent
                    if rt.db.execute("SELECT 1 FROM intents WHERE id=?", (client_id,)).fetchone():
                        self._set(ticket_id, "NOT_SENT", "this order already has an intent and is never sent twice")
                        return 0
                    rt.db.execute("INSERT INTO intents VALUES(?,NULL,?,?,?,?,NULL)",
                                  (client_id, self._stamp(now), rt.owner, "SUBMITTING", json.dumps(economics, sort_keys=True)))
                    rt._audit("INTENT_COMMITTED_BEFORE_RPC", {"intent_id": client_id, "ticket_id": ticket_id, "instrument": "OPTION"})
                try:
                    send_at = _at(rt.clock())
                    current, late = rt.policy(), send_at >= deadline
                    if (not -MAX_CLOCK_SKEW_SECONDS <= (send_at - quote["event_time"]).total_seconds() < 5 or current["paused"]
                            or current["mode"] == "ALERT_ONLY" or late):
                        with rt._transaction():
                            rt.db.execute("UPDATE intents SET status='CANCELLED_BEFORE_RPC' WHERE id=?", (client_id,))
                        return stop("EXPIRED" if late else "NOT_SENT", "not sent within the time limit after confirmation" if late
                                    else "the quote aged or the system was paused just before sending")
                    receipt = dispatcher.submit_option_limit(
                        client_id=client_id, symbol=contract.symbol, side=spec.side, effect=spec.position_effect, quantity=spec.quantity,
                        price=spec.limit_price, bid=quote["bid"], ask=quote["ask"], quote_at=min(quote["event_time"], send_at), as_of=send_at,
                        penny=contract.underlying in options.penny_increment_underlyings)
                    with rt._transaction():
                        rt.db.execute("UPDATE intents SET status=CASE WHEN status='SUBMITTING' THEN ? ELSE status END,receipt=? WHERE id=?",
                                      (receipt["status"], json.dumps(receipt, default=str), client_id))
                        self._set(ticket_id, "SENT", "option limit order sent; follow it with status and reconcile")
                    return 1
                except Exception as error:
                    known = getattr(adapter, "intents", {})
                    not_sent = known.get(client_id, {}).get("status") == "NOT_SENT" or (
                        getattr(error, "not_sent", False) is True and client_id not in known)
                    with rt._transaction():
                        rt.db.execute("UPDATE intents SET status=? WHERE id=?", ("NOT_SENT" if not_sent else "SUBMISSION_UNKNOWN", client_id))
                        if not_sent:
                            self._set(ticket_id, "NOT_SENT", "nothing reached the broker: " + str(error)[:160])
                        else:
                            self._set(ticket_id, "SUBMISSION_UNKNOWN", "outcome unknown; reconcile before anything else")
                    return 0
        except BridgeError as error:
            rt._audit("DESK_STEP_SKIPPED", {"ticket_id": ticket_id, "reason": str(error)[:120]})
            return 0


def rt_terminal():
    from .runtime import TERMINAL
    return TERMINAL
