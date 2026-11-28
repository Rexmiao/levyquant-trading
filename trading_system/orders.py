"""Order model: every order this system may express, validated in pure code.

No I/O, no broker, no clock reads. An ``OrderSpec`` is an immutable, checked
description of one order. It is not a submission: nothing here talks to an
adapter, and the runtime does not consume this module yet.

The moomoo paper account accepts only LIMIT and MARKET on the wire. STOP,
STOP_LIMIT, TRAILING_STOP and TRAILING_STOP_LIMIT are therefore SYNTHETIC on
paper: the local system watches quotes and, when the trigger fires, sends a
native child order (see ``triggers``). A synthetic order does not rest at the
broker and protects nothing while the local process or its quote feed is down.

Long only: BUY opens, SELL closes. Whole shares. DAY only until order duration
on the paper account is proven.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re


ORDER_TYPES = ("LIMIT", "MARKET", "STOP", "STOP_LIMIT", "TRAILING_STOP", "TRAILING_STOP_LIMIT")
SIDES = ("BUY", "SELL")
SESSIONS = ("RTH", "EXTENDED")
TRAIL_TYPES = ("AMOUNT", "PERCENT")
ORIGINS = ("SIGNAL", "TICKET", "PLAN", "TRIGGER")
TIME_IN_FORCE = ("DAY",)
MAX_QUANTITY = 10_000
MAX_NOTIONAL = Decimal("1000000")
MAX_TRAIL_PERCENT = Decimal("50")

# What each venue can send directly. Anything else is handled by triggers.
PAPER_NATIVE_TYPES = frozenset({"LIMIT", "MARKET"})

_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{1,48}\Z")
_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_DECIMAL = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,6})?\Z")

# Required and forbidden price fields per order type.
_MATRIX = {
    "LIMIT": ({"limit_price"}, {"stop_price", "trail_type", "trail_value", "limit_offset"}),
    "MARKET": (set(), {"limit_price", "stop_price", "trail_type", "trail_value", "limit_offset"}),
    "STOP": ({"stop_price"}, {"limit_price", "trail_type", "trail_value", "limit_offset"}),
    "STOP_LIMIT": ({"stop_price", "limit_price"}, {"trail_type", "trail_value", "limit_offset"}),
    "TRAILING_STOP": ({"trail_type", "trail_value"}, {"limit_price", "stop_price", "limit_offset"}),
    "TRAILING_STOP_LIMIT": ({"trail_type", "trail_value", "limit_offset"}, {"limit_price", "stop_price"}),
}


class OrderError(ValueError):
    """Static code only, so a rejected order never echoes free text."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _fail(code):
    raise OrderError(code) from None


def tick_size(price):
    """US equity minimum increment: one cent at or above 1 USD, else 0.0001."""
    return Decimal("0.01") if price >= 1 else Decimal("0.0001")


def parse_price(value, code="INVALID_PRICE"):
    """A positive decimal string on the tick grid. Floats are refused."""
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value):
        _fail(code)
    try:
        price = Decimal(value)
    except InvalidOperation:
        _fail(code)
    if price <= 0 or price % tick_size(price) != 0:
        _fail(code)
    return price


@dataclass(frozen=True)
class OrderSpec:
    client_id: str
    symbol: str
    side: str
    quantity: int
    order_type: str
    max_notional: str
    limit_price: str | None = None
    stop_price: str | None = None
    trail_type: str | None = None
    trail_value: str | None = None
    limit_offset: str | None = None
    time_in_force: str = "DAY"
    session: str = "RTH"
    origin: str = "TICKET"
    parent_id: str | None = None

    def __post_init__(self):
        if not isinstance(self.client_id, str) or not _CLIENT_ID.fullmatch(self.client_id):
            _fail("INVALID_CLIENT_ID")
        if self.parent_id is not None and (not isinstance(self.parent_id, str) or not _CLIENT_ID.fullmatch(self.parent_id)
                                           or self.parent_id == self.client_id):
            _fail("INVALID_PARENT_ID")
        if not isinstance(self.symbol, str) or not _SYMBOL.fullmatch(self.symbol):
            _fail("INVALID_SYMBOL")
        if self.side not in SIDES:
            _fail("INVALID_SIDE")
        if type(self.quantity) is not int or not 1 <= self.quantity <= MAX_QUANTITY:
            _fail("INVALID_QUANTITY")
        if self.order_type not in ORDER_TYPES:
            _fail("INVALID_ORDER_TYPE")
        if self.time_in_force not in TIME_IN_FORCE:
            _fail("UNSUPPORTED_TIME_IN_FORCE")
        if self.session not in SESSIONS:
            _fail("INVALID_SESSION")
        if self.origin not in ORIGINS:
            _fail("INVALID_ORIGIN")
        required, forbidden = _MATRIX[self.order_type]
        if any(getattr(self, name) is None for name in required):
            _fail("MISSING_FIELD_FOR_ORDER_TYPE")
        if any(getattr(self, name) is not None for name in forbidden):
            _fail("FIELD_NOT_ALLOWED_FOR_ORDER_TYPE")
        limit = parse_price(self.limit_price, "INVALID_LIMIT_PRICE") if self.limit_price is not None else None
        stop = parse_price(self.stop_price, "INVALID_STOP_PRICE") if self.stop_price is not None else None
        if limit is not None and stop is not None:
            # A sell stop-limit may not ask for more than its trigger; a buy may not bid less.
            if self.side == "SELL" and limit > stop or self.side == "BUY" and limit < stop:
                _fail("LIMIT_ON_WRONG_SIDE_OF_STOP")
        if self.trail_type is not None:
            if self.trail_type not in TRAIL_TYPES:
                _fail("INVALID_TRAIL_TYPE")
            if self.trail_type == "AMOUNT":
                parse_price(self.trail_value, "INVALID_TRAIL_VALUE")
            else:
                if not isinstance(self.trail_value, str) or not _DECIMAL.fullmatch(self.trail_value):
                    _fail("INVALID_TRAIL_VALUE")
                if not 0 < Decimal(self.trail_value) <= MAX_TRAIL_PERCENT:
                    _fail("INVALID_TRAIL_VALUE")
        if self.limit_offset is not None:
            parse_price(self.limit_offset, "INVALID_LIMIT_OFFSET")
        if not isinstance(self.max_notional, str) or not _DECIMAL.fullmatch(self.max_notional):
            _fail("INVALID_MAX_NOTIONAL")
        cap = Decimal(self.max_notional)
        if not 0 < cap <= MAX_NOTIONAL:
            _fail("INVALID_MAX_NOTIONAL")
        # The cap limits what a BUY may spend. A SELL only closes a position, so
        # it is never capped: a protective exit must not be refused because the
        # position gained value. Only a price the order itself fixes can be
        # checked now; the rest is checked against a fresh quote later.
        if self.side == "BUY":
            known = limit if limit is not None else stop
            if known is not None and known * self.quantity > cap:
                _fail("NOTIONAL_EXCEEDS_CAP")
        if self.order_type == "MARKET" and self.session != "RTH":
            _fail("MARKET_ORDER_REQUIRES_RTH")
        # STOP and TRAILING_STOP send a market child, and a market order exists
        # only in the regular session, so these triggers cannot be EXTENDED.
        if self.order_type in ("STOP", "TRAILING_STOP") and self.session != "RTH":
            _fail("MARKET_CHILD_REQUIRES_RTH")

    @property
    def position_effect(self):
        """Long only: a BUY opens or adds, a SELL only ever closes."""
        return "OPEN" if self.side == "BUY" else "CLOSE"

    @property
    def is_trigger(self):
        return self.order_type not in ("LIMIT", "MARKET")

    def routing(self, native_types=PAPER_NATIVE_TYPES):
        """NATIVE if the venue can send this type itself, else SYNTHETIC."""
        return "NATIVE" if self.order_type in native_types else "SYNTHETIC"

    def economics(self):
        """Canonical content used for idempotency and for matching a broker row."""
        # Decimal strings are normalised so that "120.50" and "120.5" are one order.
        numeric = {"max_notional", "limit_price", "stop_price", "trail_value", "limit_offset"}
        result = {}
        for field in fields(self):
            if field.name in ("client_id", "origin"):
                continue
            value = getattr(self, field.name)
            if field.name in numeric and value is not None:
                value = format(Decimal(value).normalize(), "f")
            result[field.name] = value
        return result

    def spec_id(self):
        encoded = json.dumps(self.economics(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("ascii")).hexdigest()

    def check_notional(self, reference_price):
        """Worst-case value against the cap, given a fresh reference price."""
        if not isinstance(reference_price, Decimal) or reference_price <= 0:
            _fail("INVALID_REFERENCE_PRICE")
        # A buy limit can never pay more than its limit; everything else is
        # valued at the reference price supplied by the caller. Only a BUY is
        # capped: a SELL closes a position and is never refused for its value.
        worst = Decimal(self.limit_price) if self.limit_price is not None and self.side == "BUY" else reference_price
        if self.side == "BUY" and worst * self.quantity > Decimal(self.max_notional):
            _fail("NOTIONAL_EXCEEDS_CAP")
        return worst * self.quantity

    def describe(self):
        """Deterministic one-line text a person confirms; built only from fields."""
        parts = [self.side, str(self.quantity), self.symbol, self.order_type]
        if self.limit_price is not None:
            parts.append("limit " + self.limit_price)
        if self.stop_price is not None:
            parts.append("stop " + self.stop_price)
        if self.trail_type is not None:
            parts.append("trail " + self.trail_value + ("%" if self.trail_type == "PERCENT" else " USD"))
        if self.limit_offset is not None:
            parts.append("limit offset " + self.limit_offset)
        parts += [self.time_in_force, self.session, "cap " + self.max_notional + " USD", self.routing().lower() + " on paper"]
        if self.routing() == "SYNTHETIC":
            parts.append("works only while this system and its quotes are running")
        return ", ".join(parts)
