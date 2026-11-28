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


def _ticket(fields, policy, working_buy_orders):
    if not isinstance(fields, dict) or not set(fields) <= set(TICKET_FIELDS):
        raise OrderError("UNKNOWN_TICKET_FIELD")
    spec = OrderSpec(client_id="DEMO0001", origin="TICKET", **fields)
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
