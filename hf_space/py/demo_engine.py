"""Glue between the demo page and the real order logic. Runs in the visitor's browser.

It imports the same three modules the trading system ships (orders, triggers,
policy), copied here unchanged by scripts/build_space.py. Nothing in this file
talks to a broker, a network or a clock: prices are whatever the page passes in,
and time is a fixed demo clock advancing five seconds per step.

Two rules below are restated from trading_system/desk.py, which cannot run in
a browser because it needs the local ledger: which tickets the desk refuses,
and after how long without a usable quote a stop is marked as not protecting.
tests/test_space_demo.py fails if they drift from the desk.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json

from trading_system.orders import OrderError, OrderSpec
from trading_system.policy import StrategyPolicy
from trading_system.triggers import TriggerState, evaluate

STEP_SECONDS = 5                    # the watch loop looks at armed stops about every 5 seconds
UNPROTECTED_AFTER_SECONDS = 60      # same value as trading_system/desk.py
MAX_STEPS = 400
START = datetime(2026, 1, 5, 15, 0, tzinfo=timezone.utc)   # a fixed demo clock, not the real time
TICKET_FIELDS = ("symbol", "side", "quantity", "order_type", "max_notional", "limit_price", "stop_price",
                 "trail_type", "trail_value", "limit_offset")


def _policy(limits):
    return StrategyPolicy(strategy_id="demo", max_quantity_per_order=limits["max_quantity_per_order"],
                          max_notional_per_order=str(limits["max_notional_per_order"]),
                          max_working_orders=limits["max_working_orders"], flatten_before_close=False)


def _ticket(fields, policy, working_buy_orders, *, client_id="DEMO0001", strategy_symbols=()):
    if not isinstance(fields, dict) or not set(fields) <= set(TICKET_FIELDS):
        raise OrderError("UNKNOWN_TICKET_FIELD")
    spec = OrderSpec(client_id=client_id, origin="TICKET", **fields)
    # The order desk's refusals that need neither the ledger nor the strategy's symbol
    # list, in the same order. One refusal is therefore absent here: the real desk
    # also refuses a BUY ticket for a symbol its strategy manages.
    if spec.order_type == "MARKET":
        raise OrderError("MARKET_ORDERS_NOT_AVAILABLE_YET")
    if spec.session != "RTH":
        raise OrderError("EXTENDED_HOURS_NOT_AVAILABLE_YET")
    if spec.is_trigger and policy.stop_child != "PROTECTED_LIMIT":
        raise OrderError("STOP_NEEDS_PROTECTED_LIMIT_SETTING")
    if spec.quantity > policy.max_quantity_per_order:
        raise OrderError("QUANTITY_EXCEEDS_POLICY")
    if spec.side == "BUY" and spec.symbol in strategy_symbols:
        raise OrderError("SYMBOL_IS_MANAGED_BY_THE_STRATEGY")
    policy.check_order(spec, working_buy_orders=working_buy_orders)
    return spec


def _load(payload):
    request = json.loads(payload)
    policy = _policy(request["limits"])
    working = request.get("working_buy_orders", 0)
    if type(working) is not int or working < 0:
        raise OrderError("INVALID_WORKING_ORDER_COUNT")
    return request, policy, _ticket(request["ticket"], policy, working)


def check(payload):
    """Validate one ticket against the limits. Returns the exact text a person would confirm."""
    try:
        _, _, spec = _load(payload)
    except OrderError as error:
        return json.dumps({"ok": False, "code": error.code})
    except (TypeError, ValueError, KeyError):
        return json.dumps({"ok": False, "code": "INVALID_TICKET_FIELDS"})
    return json.dumps({"ok": True, "text": spec.describe(), "routing": spec.routing(), "trigger": spec.is_trigger,
                       "spec_id": spec.spec_id()[:12]})


def simulate(payload):
    """Walk a stop or trailing stop through a list of quotes, one evaluation per step.

    Each point is {"price": "101.25" or null, "age": seconds the quote is old}.
    The walk ends when the trigger fires.
    """
    try:
        request, policy, spec = _load(payload)
        if not spec.is_trigger:
            raise OrderError("NOT_A_TRIGGER_ORDER")
        path = request["path"]
        if not isinstance(path, list) or not 1 <= len(path) <= MAX_STEPS:
            raise OrderError("INVALID_PRICE_PATH")
        quotes = []
        for point in path:
            if not isinstance(point, dict):
                raise OrderError("INVALID_PRICE_PATH")
            try:
                price = Decimal(str(point["price"])) if point.get("price") is not None else None
                age = float(point.get("age", 0))
            except (ArithmeticError, TypeError, ValueError):
                raise OrderError("INVALID_PRICE_PATH") from None
            if age != age or abs(age) > 86400:
                raise OrderError("INVALID_PRICE_PATH")
            quotes.append((price, age))
    except OrderError as error:
        return json.dumps({"ok": False, "code": error.code})
    except (TypeError, ValueError, KeyError):
        return json.dumps({"ok": False, "code": "INVALID_TICKET_FIELDS"})

    state, rows, without_quote = TriggerState(), [], 0
    result = {"ok": True, "fired": False, "rows": rows, "step_seconds": STEP_SECONDS}
    for index, (price, age) in enumerate(quotes):
        now = START + timedelta(seconds=STEP_SECONDS * index)
        try:
            decision = evaluate(spec, state, quote_price=price, quote_at=now - timedelta(seconds=age), now=now,
                                session_active=True)
        except OrderError as error:
            # For example a trail larger than the price: the real desk ends such a ticket.
            result.update(error=error.code)
            break
        state = decision.state
        usable = decision.action not in ("HOLD_STALE", "HOLD_FUTURE")
        without_quote = 0 if usable else without_quote + STEP_SECONDS
        row = {"t": STEP_SECONDS * index, "price": None if price is None else format(price, "f"), "age": age,
               "action": decision.action, "reference": state.reference, "stop": state.stop,
               "unprotected": without_quote >= UNPROTECTED_AFTER_SECONDS}
        rows.append(row)
        if decision.action in ("FIRE", "FIRE_CHILD_REJECTED"):
            result["fired"] = True
            row["fired_price"] = state.fired_price
            child, problem = decision.child, decision.warning
            if child is not None:
                try:
                    # The strategy's choice for a fired stop: by default a limit a fixed distance through the stop.
                    child = policy.stop_child_order(child, Decimal(state.stop))
                    row.update(child=child.describe(), child_limit=child.limit_price, child_side=child.side)
                    limit = Decimal(child.limit_price)
                    marketable = price >= limit if child.side == "SELL" else price <= limit
                    row["child_marketable"] = bool(marketable)
                except OrderError as error:
                    problem = error.code
            if problem and "child" not in row:
                row["child_error"] = problem
            break
    return json.dumps(result)


# ---- the ticket commands, as the command line answers them -------------------------------------------

STRATEGY_SYMBOLS = ("NVDA",)        # the command line's default --symbols: the strategy manages NVDA
_WATCHING = "watching quotes; works only while the watch loop and its quotes run"
_OPEN = ("AWAITING_CONFIRMATION", "PENDING_SEND", "ARMED")


class DemoDesk:
    """The ticket commands with the real desk's answers, kept in this browser tab only.

    The checks are the real ones. What is different, and said on the page:
    nothing is stored outside the tab, and no watch loop exists here, so a
    confirmed ticket is never sent and a confirmed stop never watches a quote.
    The answers therefore always carry the real "NO WATCH LOOP IS RUNNING"
    warning. tests/test_space_demo.py compares these answers with the real
    desk's, field by field.
    """

    def __init__(self):
        self.tickets, self.count = {}, 0

    @staticmethod
    def _public(ticket):
        spec = ticket["spec"]
        return {"ticket_id": spec.client_id, "status": ticket["status"], "reason": ticket["reason"], "order": spec.describe(),
                "routing": spec.routing(), "created_at": ticket["created_at"], "child_order": None}

    def _working_buys(self):
        return sum(1 for ticket in self.tickets.values() if ticket["status"] in ("PENDING_SEND", "ARMED") and ticket["spec"].side == "BUY")

    def _checked(self, fields, limits, number, already_working=0):
        """The ticket the command would record as number ``number``, or the refusal it would print."""
        try:
            policy = _policy(limits)
            if type(already_working) is not int or already_working < 0:
                raise OrderError("INVALID_WORKING_ORDER_COUNT")
            created = (START + timedelta(seconds=number)).isoformat().replace("+00:00", "Z")
            digest = hashlib.sha256(json.dumps([fields, created], sort_keys=True, default=str).encode()).hexdigest()
            spec = _ticket(fields, policy, self._working_buys() + already_working, client_id="T" + digest[:40],
                           strategy_symbols=STRATEGY_SYMBOLS)
        except OrderError as error:
            return None, {"status": "REJECTED", "reason": error.code}
        except (TypeError, ValueError, KeyError):
            return None, {"status": "REJECTED", "reason": "INVALID_TICKET_FIELDS"}
        return {"spec": spec, "status": "AWAITING_CONFIRMATION", "created_at": created, "reason": "recorded; confirm it to make it active"}, None

    def submit(self, fields, limits):
        self.count += 1
        ticket, refusal = self._checked(fields, limits, self.count)
        if ticket is None:
            return refusal
        self.tickets[ticket["spec"].client_id] = ticket
        return self._public(ticket)

    def preview(self, fields, limits, already_working=0):
        """What `ticket` would print if it were run now. Records nothing, so it can follow the form as it is edited.

        ``already_working`` is the form's what-if number of buy orders working elsewhere.
        """
        ticket, refusal = self._checked(fields, limits, self.count + 1, already_working)
        return refusal if ticket is None else self._public(ticket)

    def _find(self, ticket_id):
        ticket = self.tickets.get(ticket_id) if isinstance(ticket_id, str) else None
        if ticket is None:
            # What the command line prints when the desk raises for an id that is not in the ledger.
            raise LookupError("Unknown ticket.")
        return ticket

    def confirm(self, ticket_id, limits):
        ticket = self._find(ticket_id)
        if ticket["status"] != "AWAITING_CONFIRMATION":
            return {**self._public(ticket), "confirmation": "REJECTED: this ticket is not awaiting confirmation"}
        spec = ticket["spec"]
        try:
            _policy(limits).check_order(spec, working_buy_orders=self._working_buys())
        except OrderError as error:
            return {**self._public(ticket), "confirmation": "REJECTED: " + error.code}
        if spec.is_trigger:
            ticket.update(status="ARMED", reason=_WATCHING)
            warning = "NO WATCH LOOP IS RUNNING: this stop is NOT protecting until `watch` runs"
        else:
            ticket.update(status="PENDING_SEND", reason="confirmed; the watch loop sends it")
            warning = "NO WATCH LOOP IS RUNNING: this order is not sent unless `watch` starts within 120 seconds"
        return {**self._public(ticket), "warning": warning}

    def cancel(self, ticket_id):
        ticket = self._find(ticket_id)
        if ticket["status"] not in _OPEN:
            return {**self._public(ticket), "cancellation": "REJECTED: nothing to withdraw; use cancel <id> for a sent order"}
        ticket.update(status="CANCELLED", reason="withdrawn by the user before anything was sent")
        return self._public(ticket)

    def list(self):
        rows = sorted(self.tickets.values(), key=lambda ticket: ticket["created_at"], reverse=True)[:20]
        return [{**self._public(ticket), **({"warning": "NO WATCH LOOP IS RUNNING: this ticket is not being watched or sent"}
                                            if ticket["status"] in ("PENDING_SEND", "ARMED", "TRIGGERED") else {})} for ticket in rows]


DESK = DemoDesk()


def desk(payload):
    """One terminal command for the page: ticket, ticket-preview, ticket-confirm, ticket-cancel, tickets or reset."""
    global DESK
    try:
        request = json.loads(payload)
        action = request.get("action")
        if action == "ticket":
            result = DESK.submit(request.get("ticket"), request["limits"])
        elif action == "ticket-preview":
            result = DESK.preview(request.get("ticket"), request["limits"], request.get("working_buy_orders", 0))
        elif action == "ticket-confirm":
            result = DESK.confirm(request.get("id"), request["limits"])
        elif action == "ticket-cancel":
            result = DESK.cancel(request.get("id"))
        elif action == "tickets":
            result = {"status": "OK", "tickets": DESK.list()}
        elif action == "reset":
            DESK = DemoDesk()
            result = {"status": "OK"}
        else:
            result = {"status": "FAILED", "error_type": "ValueError", "reason": "Unknown command."}
    except LookupError as error:
        result = {"status": "FAILED", "error_type": "BridgeError", "reason": str(error)}
    except OrderError as error:
        result = {"status": "REJECTED", "reason": error.code}
    except (TypeError, ValueError, KeyError):
        result = {"status": "REJECTED", "reason": "INVALID_TICKET_FIELDS"}
    return json.dumps(result)
