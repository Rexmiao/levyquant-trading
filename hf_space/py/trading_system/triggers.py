"""Pure trigger logic for synthetic STOP and TRAILING orders.

The paper account cannot hold a stop or trailing order, so this system must
decide the trigger itself from quotes. This module is that decision and nothing
else: no I/O, no persistence, no broker call, no clock read. The caller supplies
a quote and the current time, stores the returned state before acting on it, and
submits the child order through the normal execution path.

Rules:
- A missing, future or stale quote never fires and never moves a trailing level.
- Nothing fires outside the order's own trading session.
- A trailing level only ever tightens.
- A trigger fires at most once. A fired state is final.
- Bar closes are never a substitute for a fresh quote.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import hashlib

from .orders import OrderError, OrderSpec, tick_size


MAX_QUOTE_AGE_SECONDS = 5
# A quote stamped slightly ahead of the local clock is normal clock skew. More
# than this is reported as HOLD_FUTURE, which the caller must alarm on: while it
# lasts, no stop can fire.
MAX_CLOCK_SKEW_SECONDS = 1
MAX_QUOTE_PRICE = Decimal("1000000")
ARMED, FIRED = "ARMED", "FIRED"


@dataclass(frozen=True)
class TriggerState:
    status: str = ARMED
    reference: str | None = None   # best price seen since arming (trailing only)
    stop: str | None = None        # current trigger level
    fired_price: str | None = None
    fired_at: datetime | None = None


@dataclass(frozen=True)
class Decision:
    # HOLD, HOLD_STALE, HOLD_FUTURE, HOLD_OUT_OF_SESSION, FIRE, FIRE_CHILD_REJECTED, ALREADY_FIRED
    action: str
    state: TriggerState
    child: OrderSpec | None = None
    # CHILD_LIMIT_NOT_MARKETABLE: the price gapped through the child's limit, so
    # it will probably not fill. A static OrderError code on FIRE_CHILD_REJECTED.
    warning: str | None = None


def _fail(code):
    raise OrderError(code) from None


def _on_tick(price, rounding):
    return price.quantize(tick_size(price), rounding=rounding)


def _trailing_stop(spec, reference):
    distance = (Decimal(spec.trail_value) if spec.trail_type == "AMOUNT"
                else reference * Decimal(spec.trail_value) / Decimal(100))
    if spec.side == "SELL":
        # Round a sell stop down and a buy stop up, so rounding never makes
        # the trigger tighter than the order asked for.
        level = _on_tick(reference - distance, ROUND_FLOOR)
        if level <= 0:
            _fail("TRAIL_EXCEEDS_PRICE")
        return level
    return _on_tick(reference + distance, ROUND_CEILING)


def child_client_id(parent_client_id):
    """Deterministic and unique per trigger, so a trigger has one child ever."""
    return "C" + hashlib.sha256(parent_client_id.encode("ascii")).hexdigest()[:40]


def child_order(spec, state):
    """The native order sent once the trigger has fired."""
    if state.status != FIRED or state.stop is None:
        _fail("TRIGGER_NOT_FIRED")
    common = dict(client_id=child_client_id(spec.client_id), symbol=spec.symbol, side=spec.side,
                  quantity=spec.quantity, max_notional=spec.max_notional, time_in_force=spec.time_in_force,
                  origin="TRIGGER", parent_id=spec.client_id)
    if spec.order_type in ("STOP", "TRAILING_STOP"):
        return OrderSpec(order_type="MARKET", session="RTH", **common)
    if spec.order_type == "STOP_LIMIT":
        return OrderSpec(order_type="LIMIT", limit_price=spec.limit_price, session=spec.session, **common)
    stop, offset = Decimal(state.stop), Decimal(spec.limit_offset)
    limit = stop - offset if spec.side == "SELL" else stop + offset
    if limit <= 0:
        _fail("LIMIT_OFFSET_EXCEEDS_STOP")
    limit = _on_tick(limit, ROUND_FLOOR if spec.side == "SELL" else ROUND_CEILING)
    return OrderSpec(order_type="LIMIT", limit_price=format(limit, "f"), session=spec.session, **common)


def evaluate(spec, state, *, quote_price, quote_at, now, session_active, max_age_seconds=MAX_QUOTE_AGE_SECONDS):
    """One evaluation step. Returns the state to persist and what to do.

    ``session_active`` is the caller's statement that the order's own session
    (regular hours for RTH, pre/post included for EXTENDED) is open right now.
    Outside it nothing fires and no trailing level moves.

    After the trigger decision this never raises: if the child order cannot be
    built, the fired state is still returned with FIRE_CHILD_REJECTED so the
    caller can persist it and alarm, instead of re-firing on every quote.
    """
    if not isinstance(spec, OrderSpec) or not spec.is_trigger:
        _fail("NOT_A_TRIGGER_ORDER")
    if not isinstance(state, TriggerState) or state.status not in (ARMED, FIRED):
        _fail("INVALID_TRIGGER_STATE")
    if type(session_active) is not bool:
        _fail("INVALID_SESSION_STATE")
    if state.status == FIRED:
        return Decision("ALREADY_FIRED", state)
    for moment in (quote_at, now):
        if not isinstance(moment, datetime) or moment.tzinfo is None or moment.utcoffset() is None:
            _fail("INVALID_TIME")
    if not session_active:
        return Decision("HOLD_OUT_OF_SESSION", state)
    age = (now - quote_at).total_seconds()
    if (not isinstance(quote_price, Decimal) or not quote_price.is_finite()
            or not 0 < quote_price <= MAX_QUOTE_PRICE or age >= max_age_seconds):
        return Decision("HOLD_STALE", state)
    if age < -MAX_CLOCK_SKEW_SECONDS:
        return Decision("HOLD_FUTURE", state)

    if spec.order_type in ("STOP", "STOP_LIMIT"):
        stop = Decimal(spec.stop_price)
        new_state = replace(state, stop=spec.stop_price)
    else:
        previous = Decimal(state.reference) if state.reference is not None else None
        if spec.side == "SELL":
            reference = quote_price if previous is None else max(previous, quote_price)
        else:
            reference = quote_price if previous is None else min(previous, quote_price)
        stop = _trailing_stop(spec, reference)
        if state.stop is not None:
            # Never loosen: a sell stop only rises, a buy stop only falls.
            held = Decimal(state.stop)
            stop = max(stop, held) if spec.side == "SELL" else min(stop, held)
        new_state = replace(state, reference=format(reference, "f"), stop=format(stop, "f"))

    crossed = quote_price <= stop if spec.side == "SELL" else quote_price >= stop
    if not crossed:
        return Decision("HOLD", new_state)
    fired = replace(new_state, status=FIRED, fired_price=format(quote_price, "f"), fired_at=now)
    try:
        child = child_order(spec, fired)
    except OrderError as error:
        return Decision("FIRE_CHILD_REJECTED", fired, None, error.code)
    warning = None
    if child.limit_price is not None:
        limit = Decimal(child.limit_price)
        if child.side == "SELL" and quote_price < limit or child.side == "BUY" and quote_price > limit:
            warning = "CHILD_LIMIT_NOT_MARKETABLE"
    return Decision("FIRE", fired, child, warning)
