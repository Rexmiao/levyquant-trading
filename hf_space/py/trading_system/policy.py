"""Per-strategy execution policy: limits and behaviours the user decides.

Pure code: no I/O, no clock reads, no broker. Decided with the user on
2026-11-28:

- Order size, notional and the number of working orders are set per strategy by
  the user. They have no defaults here; a policy without them cannot be built.
- Whether a strategy flattens before the close is part of the strategy.
- The system manages order lifetime itself: unfilled orders are cancelled
  shortly before the close, and a report is produced every trading day, also on
  days when nothing was cancelled.
- What a fired stop sends (a market order or a protected limit), and whether
  extended hours are used, is chosen per strategy.

The runtime does not consume this module yet.
"""
from __future__ import annotations

from dataclasses import dataclass, fields, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
import hashlib
import json
import re

from .orders import MAX_NOTIONAL, MAX_QUANTITY, OrderError, OrderSpec, tick_size


STOP_CHILD_MODES = ("MARKET", "PROTECTED_LIMIT")
_STRATEGY = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,159}\Z")
_DECIMAL = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,6})?\Z")
_REPORT_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")


def _fail(code):
    raise OrderError(code) from None


@dataclass(frozen=True)
class StrategyPolicy:
    strategy_id: str
    max_quantity_per_order: int
    max_notional_per_order: str
    max_working_orders: int
    flatten_before_close: bool
    # User decision 2026-11-28: a fired stop sends a protected limit by default,
    # 0.5% through the trigger level. A strategy on a very liquid symbol may
    # choose stop_child="MARKET" with stop_protection_bps=None instead.
    stop_child: str = "PROTECTED_LIMIT"
    stop_protection_bps: int | None = 50
    allow_extended_hours: bool = False
    allow_short: bool = False
    cancel_unfilled_before_close: bool = True
    close_lead_minutes: int = 5
    # How many shares the strategy holds when it is "in". At most max_quantity_per_order.
    order_quantity: int = 1

    def __post_init__(self):
        if (type(self.order_quantity) is not int or type(self.max_quantity_per_order) is not int
                or not 1 <= self.order_quantity <= self.max_quantity_per_order):
            _fail("INVALID_POLICY_QUANTITY")
        if not isinstance(self.strategy_id, str) or not _STRATEGY.fullmatch(self.strategy_id):
            _fail("INVALID_STRATEGY_ID")
        if type(self.max_quantity_per_order) is not int or not 1 <= self.max_quantity_per_order <= MAX_QUANTITY:
            _fail("INVALID_POLICY_QUANTITY")
        if (not isinstance(self.max_notional_per_order, str) or not _DECIMAL.fullmatch(self.max_notional_per_order)
                or not 0 < Decimal(self.max_notional_per_order) <= MAX_NOTIONAL):
            _fail("INVALID_POLICY_NOTIONAL")
        if type(self.max_working_orders) is not int or not 1 <= self.max_working_orders <= 100:
            _fail("INVALID_POLICY_WORKING_ORDERS")
        for name in ("flatten_before_close", "allow_extended_hours", "allow_short", "cancel_unfilled_before_close"):
            if type(getattr(self, name)) is not bool:
                _fail("INVALID_POLICY_FLAG")
        if self.stop_child not in STOP_CHILD_MODES:
            _fail("INVALID_STOP_CHILD_MODE")
        if self.stop_child == "PROTECTED_LIMIT":
            if type(self.stop_protection_bps) is not int or not 1 <= self.stop_protection_bps <= 1000:
                _fail("INVALID_STOP_PROTECTION")
        elif self.stop_protection_bps is not None:
            _fail("INVALID_STOP_PROTECTION")
        if self.allow_short:
            # The order model is long only. Recording the wish is not enough to act on it.
            _fail("SHORT_SELLING_NOT_IMPLEMENTED")
        if type(self.close_lead_minutes) is not int or not 3 <= self.close_lead_minutes <= 60:
            _fail("INVALID_CLOSE_LEAD")
        # Flattening while orders still rest could sell more than is held, or
        # let a resting buy fill after the flatten. Flatten therefore needs cancel.
        if self.flatten_before_close and not self.cancel_unfilled_before_close:
            _fail("FLATTEN_REQUIRES_CANCEL")

    @classmethod
    def from_dict(cls, value):
        names = {field.name for field in fields(cls)}
        if not isinstance(value, dict) or not set(value) <= names:
            _fail("INVALID_POLICY_FIELDS")
        try:
            return cls(**value)
        except TypeError:
            _fail("INVALID_POLICY_FIELDS")

    def to_dict(self):
        return {field.name: getattr(self, field.name) for field in fields(self)}

    def policy_id(self):
        """Changes whenever any limit changes, so an approval binds to one version."""
        encoded = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("ascii")).hexdigest()

    def check_order(self, spec, *, working_buy_orders, near_close=False):
        """Refuse an order that exceeds what the user allowed this strategy.

        The size, notional and working-order limits bound new exposure, so they
        apply to BUY orders. A SELL only closes a position this system holds: a
        protective exit or a flatten is never refused by them. ``working_buy_orders``
        counts this strategy's unfinished BUY orders at the broker plus its armed
        BUY triggers. ``near_close`` is true once the close actions have started;
        from then on no new BUY is accepted.
        """
        if not isinstance(spec, OrderSpec):
            _fail("INVALID_ORDER")
        if type(working_buy_orders) is not int or working_buy_orders < 0:
            _fail("INVALID_WORKING_ORDER_COUNT")
        if type(near_close) is not bool:
            _fail("INVALID_POLICY_FLAG")
        if spec.session == "EXTENDED" and not self.allow_extended_hours:
            _fail("EXTENDED_HOURS_NOT_ALLOWED")
        if spec.side == "SELL":
            return spec
        if near_close and (self.cancel_unfilled_before_close or self.flatten_before_close):
            _fail("NEW_ENTRY_REFUSED_NEAR_CLOSE")
        if spec.quantity > self.max_quantity_per_order:
            _fail("QUANTITY_EXCEEDS_POLICY")
        if Decimal(spec.max_notional) > Decimal(self.max_notional_per_order):
            _fail("NOTIONAL_CAP_EXCEEDS_POLICY")
        # The child of a fired BUY trigger replaces its parent, which was
        # already counted, so it does not need a free slot of its own.
        if spec.origin != "TRIGGER" and working_buy_orders >= self.max_working_orders:
            _fail("TOO_MANY_WORKING_ORDERS")
        return spec

    def stop_child_order(self, child, fired_stop):
        """Apply this strategy's choice to the child of a fired stop.

        MARKET sends the child unchanged. PROTECTED_LIMIT turns a market child
        into a limit a fixed distance through the trigger level: it bounds the
        price paid or received, at the cost that it may not fill.

        A SELL child is never capped, so this cannot fail for a protective exit.
        A BUY child whose protected limit would exceed the order's notional cap
        raises NOTIONAL_EXCEEDS_CAP: the entry is skipped, and the caller must
        record that the fired trigger sent nothing.
        """
        if not isinstance(child, OrderSpec) or child.origin != "TRIGGER":
            _fail("NOT_A_TRIGGER_CHILD")
        if self.stop_child == "MARKET" or child.order_type != "MARKET":
            return child
        if not isinstance(fired_stop, Decimal) or fired_stop <= 0:
            _fail("INVALID_REFERENCE_PRICE")
        band = fired_stop * Decimal(self.stop_protection_bps) / Decimal(10000)
        raw = fired_stop - band if child.side == "SELL" else fired_stop + band
        if raw <= 0:
            _fail("INVALID_REFERENCE_PRICE")
        limit = raw.quantize(tick_size(raw), rounding=ROUND_FLOOR if child.side == "SELL" else ROUND_CEILING)
        return replace(child, order_type="LIMIT", limit_price=format(limit, "f"))

    def close_actions(self, *, now, session_close):
        """What must happen now because the close is near. Empty outside the window."""
        for moment in (now, session_close):
            if not isinstance(moment, datetime) or moment.tzinfo is None or moment.utcoffset() is None:
                _fail("INVALID_TIME")
        if not session_close - timedelta(minutes=self.close_lead_minutes) <= now < session_close:
            return ()
        actions = []
        if self.cancel_unfilled_before_close:
            actions.append("CANCEL_UNFILLED")
        if self.flatten_before_close:
            actions.append("FLATTEN")
        return tuple(actions)


def daily_cancel_report(session_date, cancelled, *, policies=()):
    """The reminder the user asked for: produced every trading day.

    ``cancelled`` holds only this system's own orders, as dicts with strategy_id,
    symbol, side, quantity and filled_quantity. Manual or pre-existing orders
    must not be passed in. A day with nothing cancelled still yields a report.
    """
    if not isinstance(session_date, date) or isinstance(session_date, datetime):
        _fail("INVALID_REPORT_DATE")
    rows = []
    for row in cancelled:
        # A fully filled order cannot have been cancelled as unfilled; names are
        # pattern-checked because they are written into the reminder text.
        if (not isinstance(row, dict) or not isinstance(row.get("strategy_id"), str)
                or not _STRATEGY.fullmatch(row["strategy_id"])
                or not isinstance(row.get("symbol"), str) or not _REPORT_SYMBOL.fullmatch(row["symbol"])
                or row.get("side") not in ("BUY", "SELL")
                or type(row.get("quantity")) is not int or type(row.get("filled_quantity")) is not int
                or row["quantity"] < 1 or not 0 <= row["filled_quantity"] < row["quantity"]):
            _fail("INVALID_REPORT_ROW")
        rows.append({key: row[key] for key in ("strategy_id", "symbol", "side", "quantity", "filled_quantity")})
    rows.sort(key=lambda row: (row["strategy_id"], row["symbol"], row["side"]))
    flatten = sorted(policy.strategy_id for policy in policies if policy.flatten_before_close)
    stamp = session_date.isoformat()
    if rows:
        lines = [f"{stamp} 收盘前系统撤掉了 {len(rows)} 张未成交订单："]
        for row in rows:
            side = "买入" if row["side"] == "BUY" else "卖出"
            lines.append(f"- {row['strategy_id']}：{side} {row['symbol']} {row['quantity']} 股，已成交 {row['filled_quantity']} 股")
    else:
        lines = [f"{stamp} 收盘前没有需要撤掉的未成交订单。"]
    if flatten:
        lines.append("按策略设定收盘前平仓的策略：" + "、".join(flatten))
    lines.append("手工下的订单和账户里原有的持仓不在本报告内，系统不处理。")
    return {"date": stamp, "cancelled_orders": len(rows), "rows": rows, "text": "\n".join(lines)}
