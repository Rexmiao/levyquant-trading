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

from .options import INDEX_ROOTS
from .orders import MAX_CONTRACTS, MAX_NOTIONAL, MAX_QUANTITY, OrderError, OrderSpec, option_tick_size, tick_size


STOP_CHILD_MODES = ("MARKET", "PROTECTED_LIMIT")
# The only ways a short option may ever be opened: each has a loss that is known and covered in
# advance. There is deliberately no entry for a naked short call or an uncovered short put.
SHORT_MODES = ("CASH_SECURED_PUT", "COVERED_CALL", "VERTICAL_SPREAD")
OPTION_STRUCTURES = ("VERTICAL_SPREAD",)
_UNDERLYING = re.compile(r"[A-Z]{1,6}\Z")
_STRATEGY = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,159}\Z")
_DECIMAL = re.compile(r"[0-9]{1,12}(?:\.[0-9]{1,6})?\Z")
_REPORT_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_REPORT_CONTRACT = re.compile(r"[A-Z]{1,6}[0-9]{6}[CP][1-9][0-9]{0,9}\Z")


def _fail(code):
    raise OrderError(code) from None


def _amount(value, code, *, zero=False):
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value):
        _fail(code)
    amount = Decimal(value)
    if not (0 <= amount if zero else 0 < amount) or amount > MAX_NOTIONAL:
        _fail(code)
    return amount


@dataclass(frozen=True)
class OptionPolicy:
    """The user's limits for options. Every field must be written by the user: there are no defaults.

    Without these limits a strategy cannot trade options at all. Selling to
    open and multi-leg structures are off unless the user lists them, and in
    this version they are refused in code even when listed.
    """
    allowed_underlyings: tuple
    penny_increment_underlyings: tuple
    max_contracts_per_order: int
    max_open_contracts: int
    max_premium_per_order: str
    max_total_premium_at_risk: str
    min_days_to_expiry: int
    max_days_to_expiry: int
    no_open_within_days_of_expiry: int
    max_spread_fraction: str
    min_bid: str
    fee_reserve_per_contract: str
    short_modes: tuple
    max_short_contracts: int
    max_defined_risk_per_position: str
    max_total_defined_risk: str
    allowed_structures: tuple
    auto_short_open: bool

    def __post_init__(self):
        for name, allowed in (("allowed_underlyings", None), ("penny_increment_underlyings", None),
                              ("short_modes", SHORT_MODES), ("allowed_structures", OPTION_STRUCTURES)):
            value = getattr(self, name)
            if isinstance(value, list):
                value = tuple(value)
                object.__setattr__(self, name, value)
            if not isinstance(value, tuple) or len(set(value)) != len(value) or not all(isinstance(item, str) for item in value):
                _fail("INVALID_OPTION_POLICY_LIST")
            if allowed is None:
                if not all(_UNDERLYING.fullmatch(item) for item in value) or any(item in INDEX_ROOTS for item in value):
                    _fail("INVALID_OPTION_UNDERLYING")
            elif not set(value) <= set(allowed):
                _fail("INVALID_OPTION_POLICY_LIST")
        if not self.allowed_underlyings or not set(self.penny_increment_underlyings) <= set(self.allowed_underlyings):
            _fail("INVALID_OPTION_UNDERLYING")
        if type(self.max_contracts_per_order) is not int or not 1 <= self.max_contracts_per_order <= MAX_CONTRACTS:
            _fail("INVALID_OPTION_POLICY_QUANTITY")
        if type(self.max_open_contracts) is not int or not self.max_contracts_per_order <= self.max_open_contracts <= 10_000:
            _fail("INVALID_OPTION_POLICY_QUANTITY")
        if type(self.max_short_contracts) is not int or not 0 <= self.max_short_contracts <= 10_000:
            _fail("INVALID_OPTION_POLICY_QUANTITY")
        per_order = _amount(self.max_premium_per_order, "INVALID_OPTION_POLICY_AMOUNT")
        if _amount(self.max_total_premium_at_risk, "INVALID_OPTION_POLICY_AMOUNT") < per_order:
            _fail("INVALID_OPTION_POLICY_AMOUNT")
        for name in ("min_bid", "fee_reserve_per_contract", "max_defined_risk_per_position", "max_total_defined_risk"):
            _amount(getattr(self, name), "INVALID_OPTION_POLICY_AMOUNT", zero=True)
        if not 0 < _amount(self.max_spread_fraction, "INVALID_OPTION_POLICY_SPREAD") <= 1:
            _fail("INVALID_OPTION_POLICY_SPREAD")
        days = (self.min_days_to_expiry, self.max_days_to_expiry, self.no_open_within_days_of_expiry)
        if any(type(value) is not int for value in days) or not 0 <= self.min_days_to_expiry <= self.max_days_to_expiry <= 1100:
            _fail("INVALID_OPTION_POLICY_DAYS")
        # How the paper account treats a contract on its expiry day is not measured,
        # so nothing may be opened on that day: the margin must be at least one day.
        if not 1 <= self.no_open_within_days_of_expiry <= 60:
            _fail("INVALID_OPTION_POLICY_DAYS")
        if type(self.auto_short_open) is not bool:
            _fail("INVALID_POLICY_FLAG")
        # Limits that contradict each other describe a policy that can never do what it seems to allow.
        if self.no_open_within_days_of_expiry > self.max_days_to_expiry:
            _fail("INVALID_OPTION_POLICY_DAYS")
        if Decimal(self.max_defined_risk_per_position) > Decimal(self.max_total_defined_risk):
            _fail("INVALID_OPTION_POLICY_AMOUNT")
        if not self.short_modes and (self.max_short_contracts or Decimal(self.max_total_defined_risk) or self.auto_short_open):
            _fail("SHORT_LIMITS_WITHOUT_A_SHORT_MODE")

    @classmethod
    def from_dict(cls, value):
        names = {field.name for field in fields(cls)}
        if not isinstance(value, dict) or set(value) != names:      # every limit must be stated: nothing is assumed
            _fail("INVALID_OPTION_POLICY_FIELDS")
        try:
            return cls(**value)
        except TypeError:
            _fail("INVALID_OPTION_POLICY_FIELDS")

    def to_dict(self):
        return {field.name: (list(value) if isinstance(value := getattr(self, field.name), tuple) else value) for field in fields(self)}

    def tick(self, contract, price):
        return option_tick_size(price, contract.underlying in self.penny_increment_underlyings)

    def check_order(self, spec, *, today, open_contracts, premium_at_risk, held_contracts):
        """Refuse an option order that exceeds what the user allowed.

        ``open_contracts`` is how many long contracts this system holds or has
        working to open; ``premium_at_risk`` is the premium already paid or
        committed for them, in USD. ``held_contracts`` is how many long
        contracts of THIS exact contract the system itself owns and has not
        already committed to a working sell.

        The broker's interface has no open/close flag, so "CLOSE" is only this
        system's own statement. It is believed only as far as the system's own
        holdings prove it: a sell to close may not exceed ``held_contracts``.
        Within that, a closing order is never refused for size or value, and
        it stays possible when the underlying is no longer allowed or the
        contract is cheap: a position must always be closable.
        """
        if not isinstance(spec, OrderSpec) or spec.instrument_type != "OPTION":
            _fail("INVALID_ORDER")
        if type(today) is not date or type(open_contracts) is not int or open_contracts < 0:
            _fail("INVALID_OPTION_STATE")
        if type(held_contracts) is not int or held_contracts < 0:
            _fail("INVALID_OPTION_STATE")
        if not isinstance(premium_at_risk, Decimal) or not premium_at_risk.is_finite() or premium_at_risk < 0:
            _fail("INVALID_OPTION_STATE")
        contract = spec.contract
        limit = Decimal(spec.limit_price)
        if contract.is_expired(today):
            _fail("OPTION_CONTRACT_EXPIRED")
        if spec.position_effect == "CLOSE":
            if spec.side == "BUY":
                # Buying to close needs a short position, and none can exist yet. Without this
                # refusal the label alone would let an unlimited opening buy through.
                _fail("SHORT_OPTIONS_NOT_AVAILABLE_YET")
            if spec.quantity > held_contracts:
                _fail("SELL_EXCEEDS_CONTRACTS_HELD")           # beyond the holding it would open a short
            return spec
        if contract.underlying not in self.allowed_underlyings:
            _fail("OPTION_UNDERLYING_NOT_ALLOWED")
        if limit % self.tick(contract, limit) != 0:
            _fail("OPTION_PRICE_OFF_TICK")
        if spec.side == "SELL":
            # Selling to open. Off unless the user listed a covered form, and not built yet even then.
            _fail("SHORT_OPTIONS_NOT_AVAILABLE_YET" if self.short_modes else "SHORT_OPTIONS_NOT_ALLOWED")
        if spec.quantity > self.max_contracts_per_order:
            _fail("CONTRACTS_EXCEED_POLICY")
        if open_contracts + spec.quantity > self.max_open_contracts:
            _fail("TOO_MANY_OPEN_CONTRACTS")
        remaining = contract.days_to_expiry(today)
        if remaining < self.no_open_within_days_of_expiry or not self.min_days_to_expiry <= remaining <= self.max_days_to_expiry:
            _fail("EXPIRY_OUTSIDE_POLICY")
        premium = contract.premium_value(limit, spec.quantity) + Decimal(self.fee_reserve_per_contract) * spec.quantity
        if premium > Decimal(self.max_premium_per_order) or premium > Decimal(spec.max_notional):
            _fail("PREMIUM_EXCEEDS_POLICY")
        if premium_at_risk + premium > Decimal(self.max_total_premium_at_risk):
            _fail("TOTAL_PREMIUM_EXCEEDS_POLICY")
        return spec

    def check_quote(self, spec, *, bid, ask):
        """Refuse to act on a quote that is unusable or too far from the order's limit.

        The width and minimum-bid rules apply to opening orders only. A closing
        order must stay possible in a cheap contract, where even a one-increment
        market is wide in relative terms and the bid may be zero.
        """
        if not isinstance(spec, OrderSpec) or spec.instrument_type != "OPTION":
            _fail("INVALID_ORDER")
        for value in (bid, ask):
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                _fail("INVALID_OPTION_QUOTE")
        opening = spec.position_effect == "OPEN"
        if ask <= 0 or ask < bid or opening and bid <= 0:
            _fail("OPTION_QUOTE_ONE_SIDED")
        if opening and (ask - bid) / ((ask + bid) / 2) > Decimal(self.max_spread_fraction):
            _fail("OPTION_SPREAD_TOO_WIDE")
        if opening and bid < Decimal(self.min_bid):
            _fail("OPTION_BID_BELOW_MINIMUM")
        # The increment is taken at the price it is applied to.
        limit, tick = Decimal(spec.limit_price), self.tick(spec.contract, ask if spec.side == "BUY" else max(bid, Decimal("0.01")))
        # A buy may not bid more than one increment above the offer, a sell not less than one below the bid:
        # a mistyped limit must not trade far through the market.
        if spec.side == "BUY" and limit > ask + tick or spec.side == "SELL" and limit < bid - tick:
            _fail("OPTION_LIMIT_THROUGH_THE_MARKET")
        return spec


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
    # The user's option limits. None means this strategy does not trade options.
    options: OptionPolicy | None = None
    # The most this system may be down in one New York day, in USD, before it stops opening
    # anything new for the rest of that day. None means no such stop.
    max_daily_loss: str | None = None
    # User decision 2026-11-30: off unless the user switches it on. When on, a stock buy from a ticket is checked
    # against the long buying power the broker states for the paper account instead of against cash. Every other
    # limit stays as it is. Options and the strategy's own sizing use cash either way.
    use_margin: bool = False
    # User decision 2026-11-30. When a sell stop fires after the price has already fallen through the usual protected
    # limit (a gap), the sell is priced from the price then seen instead of from the stop, as long as that price is no
    # more than this many percent under the stop. Further down nothing is sold and the owner is told. None keeps the
    # earlier behaviour: the limit is always set from the stop, and after a gap it does not fill.
    stop_gap_percent: str | None = None

    def __post_init__(self):
        if isinstance(self.options, dict):
            object.__setattr__(self, "options", OptionPolicy.from_dict(self.options))
        if self.options is not None and not isinstance(self.options, OptionPolicy):
            _fail("INVALID_OPTION_POLICY_FIELDS")
        if self.max_daily_loss is not None and (not isinstance(self.max_daily_loss, str) or not _DECIMAL.fullmatch(self.max_daily_loss)
                                                or not 0 < Decimal(self.max_daily_loss) <= MAX_NOTIONAL):
            _fail("INVALID_DAILY_LOSS_LIMIT")
        if self.stop_gap_percent is not None and (not isinstance(self.stop_gap_percent, str) or not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,2})?", self.stop_gap_percent)
                                                  or not 0 < Decimal(self.stop_gap_percent) <= 20):
            _fail("INVALID_STOP_GAP_PERCENT")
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
        for name in ("flatten_before_close", "allow_extended_hours", "allow_short", "cancel_unfilled_before_close", "use_margin"):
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
        result = {field.name: getattr(self, field.name) for field in fields(self) if field.name not in ("options", "max_daily_loss", "use_margin", "stop_gap_percent")}
        if self.stop_gap_percent is not None:
            result["stop_gap_percent"] = self.stop_gap_percent       # left out when absent, like the others
        if self.use_margin:
            result["use_margin"] = True                              # left out when off, so every policy without it keeps its identity
        if self.max_daily_loss is not None:
            result["max_daily_loss"] = self.max_daily_loss           # left out when absent, like the options part
        if self.options is not None:
            # Left out when absent, so the identity of every policy without options is unchanged.
            result["options"] = self.options.to_dict()
        return result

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
        if spec.instrument_type != "EQUITY":
            # Options have limits of their own (OptionPolicy.check_order); the stock limits say nothing about them.
            _fail("OPTIONS_NOT_ENABLED" if self.options is None else "USE_OPTION_LIMITS")
        if spec.position_effect == "CLOSE":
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
                or not isinstance(row.get("symbol"), str)
                or not (_REPORT_SYMBOL.fullmatch(row["symbol"]) or _REPORT_CONTRACT.fullmatch(row["symbol"]))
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
            unit = "张（期权）" if _REPORT_CONTRACT.fullmatch(row["symbol"]) else "股"
            lines.append(f"- {row['strategy_id']}：{side} {row['symbol']} {row['quantity']} {unit}，已成交 {row['filled_quantity']} {unit}")
    else:
        lines = [f"{stamp} 收盘前没有需要撤掉的未成交订单。"]
    if flatten:
        lines.append("按策略设定收盘前平仓的策略：" + "、".join(flatten))
    lines.append("手工下的订单和账户里原有的持仓不在本报告内，系统不处理。")
    return {"date": stamp, "cancelled_orders": len(rows), "rows": rows, "text": "\n".join(lines)}
