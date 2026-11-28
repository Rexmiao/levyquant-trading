"""Option strategies: what each one is made of, and what it can gain or lose. Pure logic.

A strategy here is a set of legs on one underlying, checked for its shape, with
its worst loss, best gain and break-even prices at expiry computed exactly. No
broker, no quote, no clock: premiums are whatever the caller states.

Why this exists before any multi-leg order can be sent: the paper account's
order interface has no combination order, so a spread is sent one leg at a
time and is only as safe as the order of its legs. ``opening_order`` therefore
always buys before it sells, so that a structure that is only half built is a
long position whose loss is limited to the premium paid, never a naked short.

What is deliberately absent: any structure whose loss is not bounded by the
legs themselves and the collateral named with it. A short call must be covered
by a long call of the same expiry or by shares; a short put by a long put of
the same expiry or by cash. Ratio spreads, short straddles and short strangles
cannot be built.

Everything is stated per share and per one unit of the structure; ``contracts``
scales it, and one contract is 100 shares.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from .options import OptionContract
from .orders import OrderError

STRUCTURES = ("LONG_CALL", "LONG_PUT", "DEBIT_CALL_SPREAD", "DEBIT_PUT_SPREAD", "CREDIT_CALL_SPREAD", "CREDIT_PUT_SPREAD",
              "LONG_STRADDLE", "LONG_STRANGLE", "LONG_CALL_BUTTERFLY", "LONG_PUT_BUTTERFLY", "IRON_BUTTERFLY", "IRON_CONDOR",
              "COVERED_CALL", "CASH_SECURED_PUT")
MAX_LEGS = 4
MAX_RATIO = 2


def _fail(code):
    raise OrderError(code) from None


def _premium(value):
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0 or value > 100_000:
        _fail("INVALID_PREMIUM")
    return value


@dataclass(frozen=True)
class Leg:
    """One option leg: buy or sell ``ratio`` contracts of ``contract`` per unit of the structure."""
    contract: OptionContract
    side: str            # BUY or SELL, to open
    ratio: int = 1

    def __post_init__(self):
        if not isinstance(self.contract, OptionContract):
            _fail("INVALID_LEG")
        if self.side not in ("BUY", "SELL"):
            _fail("INVALID_SIDE")
        if type(self.ratio) is not int or not 1 <= self.ratio <= MAX_RATIO:
            _fail("INVALID_LEG_RATIO")

    @property
    def sign(self):
        return 1 if self.side == "BUY" else -1


@dataclass(frozen=True)
class Strategy:
    """A checked structure. Build one with the functions below, or with ``classify`` from raw legs."""
    kind: str
    underlying: str
    legs: tuple
    # Collateral that makes a short leg safe when no long option does: shares held or cash set aside.
    shares_per_unit: int = 0
    cash_per_unit: Decimal = Decimal(0)

    def __post_init__(self):
        if self.kind not in STRUCTURES:
            _fail("UNKNOWN_STRUCTURE")
        if not isinstance(self.legs, tuple) or not 1 <= len(self.legs) <= MAX_LEGS or not all(isinstance(leg, Leg) for leg in self.legs):
            _fail("INVALID_LEGS")
        if any(leg.contract.underlying != self.underlying for leg in self.legs):
            _fail("LEGS_ON_DIFFERENT_UNDERLYINGS")
        if len({leg.contract.code for leg in self.legs}) != len(self.legs):
            _fail("DUPLICATE_LEG")
        if len({leg.contract.expiry for leg in self.legs}) != 1:
            # Calendars and diagonals need the value of the far leg at the near expiry, which
            # depends on a pricing model. Nothing here depends on a model.
            _fail("LEGS_WITH_DIFFERENT_EXPIRIES")
        if type(self.shares_per_unit) is not int or self.shares_per_unit not in (0, 100):
            _fail("INVALID_COLLATERAL")
        if not isinstance(self.cash_per_unit, Decimal) or self.cash_per_unit < 0:
            _fail("INVALID_COLLATERAL")
        if _shape(self.legs, self.shares_per_unit, self.cash_per_unit) != self.kind:
            _fail("LEGS_DO_NOT_FORM_THIS_STRUCTURE")

    @property
    def expiry(self):
        return self.legs[0].contract.expiry

    # ---- money at expiry -------------------------------------------------------------------------

    def net_debit(self, premiums):
        """Premium paid minus premium received, per share. Negative for a credit."""
        if not isinstance(premiums, dict) or set(premiums) != {leg.contract.code for leg in self.legs}:
            _fail("PREMIUMS_DO_NOT_MATCH_LEGS")
        return sum((_premium(premiums[leg.contract.code]) * leg.sign * leg.ratio for leg in self.legs), Decimal(0))

    def payoff_at(self, price, premiums, *, stock_cost=None):
        """Profit or loss per share if the underlying is at ``price`` at expiry.

        For a covered call ``stock_cost`` is what the shares cost per share;
        the result then includes the shares.
        """
        if not isinstance(price, Decimal) or not price.is_finite() or price < 0:
            _fail("INVALID_REFERENCE_PRICE")
        value = -self.net_debit(premiums)
        for leg in self.legs:
            contract = leg.contract
            intrinsic = max(price - contract.strike, Decimal(0)) if contract.right == "CALL" else max(contract.strike - price, Decimal(0))
            value += intrinsic * leg.sign * leg.ratio
        if self.shares_per_unit:
            if not isinstance(stock_cost, Decimal) or not stock_cost.is_finite() or stock_cost <= 0:
                _fail("STOCK_COST_REQUIRED")
            value += price - stock_cost
        return value

    def _corners(self):
        strikes = sorted({leg.contract.strike for leg in self.legs})
        return [Decimal(0), *strikes]

    def risk(self, premiums, *, contracts=1, stock_cost=None):
        """Worst loss, best gain and break-evens at expiry, exactly.

        The payoff is a straight line between strikes, so its extremes lie at a
        strike, at zero, or out towards infinity. ``max_gain`` is None when it
        has no bound. Amounts are in USD for ``contracts`` units; break-evens
        are prices of the underlying.
        """
        if type(contracts) is not int or not 1 <= contracts <= 100:
            _fail("INVALID_CONTRACT_COUNT")
        corners = self._corners()
        values = [self.payoff_at(price, premiums, stock_cost=stock_cost) for price in corners]
        # Above the highest strike the payoff rises by this much per dollar: calls bought minus sold, plus shares.
        slope = sum(leg.sign * leg.ratio for leg in self.legs if leg.contract.right == "CALL") + (1 if self.shares_per_unit else 0)
        if slope < 0:
            _fail("UNBOUNDED_LOSS")                  # cannot happen for the structures built here; a last check
        worst, best = min(values), max(values)
        scale = 100 * contracts
        breakevens = []
        for (left, low), (right, high) in zip(zip(corners, values), zip(corners[1:], values[1:])):
            if low == 0:
                breakevens.append(left)
            elif (low < 0 < high) or (high < 0 < low):
                breakevens.append(left + (right - left) * (-low) / (high - low))
        last_price, last_value = corners[-1], values[-1]
        if last_value == 0:
            breakevens.append(last_price)
        elif last_value < 0 and slope > 0:
            breakevens.append(last_price + (-last_value) / slope)
        debit = self.net_debit(premiums)
        return {"kind": self.kind, "contracts": contracts, "net_debit": debit * scale, "max_loss": max(-worst, Decimal(0)) * scale,
                "max_gain": None if slope > 0 else max(best, Decimal(0)) * scale,
                "breakevens": tuple(sorted(set(breakevens))),
                "collateral_shares": self.shares_per_unit * contracts, "collateral_cash": self.cash_per_unit * scale}

    def opening_order(self):
        """The legs in the order they must be sent: every buy before any sell.

        If the sequence stops half way, what exists is long options only.
        Among the buys, the leg that protects a short leg comes first.
        """
        return tuple(sorted(self.legs, key=lambda leg: (leg.side != "BUY", leg.contract.right, leg.contract.strike)))

    def closing_order(self):
        """To take the structure off: buy back every short leg before selling any long leg."""
        return tuple(sorted(self.legs, key=lambda leg: (leg.side != "SELL", leg.contract.right, leg.contract.strike)))

    def describe(self):
        legs = ", ".join(f"{leg.side} {leg.ratio} {leg.contract.right} {format(leg.contract.strike.normalize(), 'f')}" for leg in self.legs)
        cover = f", covered by {self.shares_per_unit} shares" if self.shares_per_unit else (
            f", secured by {format(self.cash_per_unit * 100, 'f')} USD cash" if self.cash_per_unit else "")
        return f"{self.kind.replace('_', ' ')} on {self.underlying}, expiry {self.expiry.isoformat()}: {legs}{cover}"


def _shape(legs, shares, cash):
    """The name of the structure these legs form, or None. Every short leg must be covered."""
    calls = sorted((leg for leg in legs if leg.contract.right == "CALL"), key=lambda leg: leg.contract.strike)
    puts = sorted((leg for leg in legs if leg.contract.right == "PUT"), key=lambda leg: leg.contract.strike)
    pattern = (tuple((leg.side, leg.ratio) for leg in calls), tuple((leg.side, leg.ratio) for leg in puts))
    strike = lambda leg: leg.contract.strike
    B, S = ("BUY", 1), ("SELL", 1)
    if shares or cash:
        if pattern == ((S,), ()) and shares == 100 and not cash:
            return "COVERED_CALL"
        if pattern == ((), (S,)) and not shares and cash == strike(puts[0]):
            return "CASH_SECURED_PUT"            # the whole strike is set aside: the put can be assigned in full
        return None
    if pattern == ((B,), ()):
        return "LONG_CALL"
    if pattern == ((), (B,)):
        return "LONG_PUT"
    if pattern == ((B, S), ()):
        return "DEBIT_CALL_SPREAD"               # buy the lower strike, sell the higher
    if pattern == ((S, B), ()):
        return "CREDIT_CALL_SPREAD"
    if pattern == ((), (S, B)):
        return "DEBIT_PUT_SPREAD"                # buy the higher strike, sell the lower
    if pattern == ((), (B, S)):
        return "CREDIT_PUT_SPREAD"
    if pattern == ((B,), (B,)):
        return "LONG_STRADDLE" if strike(calls[0]) == strike(puts[0]) else ("LONG_STRANGLE" if strike(puts[0]) < strike(calls[0]) else None)
    wings_even = lambda group: strike(group[1]) - strike(group[0]) == strike(group[2]) - strike(group[1])
    if pattern == ((B, ("SELL", 2), B), ()) and wings_even(calls):
        return "LONG_CALL_BUTTERFLY"
    if pattern == ((), (B, ("SELL", 2), B)) and wings_even(puts):
        return "LONG_PUT_BUTTERFLY"
    if pattern == ((S, B), (B, S)):
        # Long put below, short put, short call, long call above. The wings bound the loss on both sides.
        if strike(puts[0]) < strike(puts[1]) <= strike(calls[0]) < strike(calls[1]):
            return "IRON_BUTTERFLY" if strike(puts[1]) == strike(calls[0]) else "IRON_CONDOR"
    return None


def classify(legs, *, shares_per_unit=0, cash_per_unit=Decimal(0)):
    """Build a Strategy from raw legs, or refuse them. Nothing that is not a known, bounded structure passes."""
    legs = tuple(legs) if isinstance(legs, (list, tuple)) else ()
    if not 1 <= len(legs) <= MAX_LEGS or not all(isinstance(leg, Leg) for leg in legs):
        _fail("INVALID_LEGS")
    if len({leg.contract.underlying for leg in legs}) != 1:
        _fail("LEGS_ON_DIFFERENT_UNDERLYINGS")
    if len({leg.contract.expiry for leg in legs}) != 1:
        _fail("LEGS_WITH_DIFFERENT_EXPIRIES")
    kind = _shape(legs, shares_per_unit, cash_per_unit)
    if kind is None:
        _fail("NOT_A_SUPPORTED_BOUNDED_STRUCTURE")
    return Strategy(kind, legs[0].contract.underlying, legs, shares_per_unit, cash_per_unit)


# ---- builders: say what you want in strikes, get a checked structure ----------------------------------

def _contract(underlying, expiry, right, strike):
    return OptionContract(underlying, expiry, right, strike)


def long_call(underlying, expiry, strike):
    return classify([Leg(_contract(underlying, expiry, "CALL", strike), "BUY")])


def long_put(underlying, expiry, strike):
    return classify([Leg(_contract(underlying, expiry, "PUT", strike), "BUY")])


def vertical(underlying, expiry, right, buy_strike, sell_strike):
    """A two-leg spread of one right. Which strike is bought decides whether it is a debit or a credit spread."""
    return classify([Leg(_contract(underlying, expiry, right, buy_strike), "BUY"), Leg(_contract(underlying, expiry, right, sell_strike), "SELL")])


def straddle(underlying, expiry, strike):
    return classify([Leg(_contract(underlying, expiry, "CALL", strike), "BUY"), Leg(_contract(underlying, expiry, "PUT", strike), "BUY")])


def strangle(underlying, expiry, put_strike, call_strike):
    return classify([Leg(_contract(underlying, expiry, "PUT", put_strike), "BUY"), Leg(_contract(underlying, expiry, "CALL", call_strike), "BUY")])


def butterfly(underlying, expiry, right, low, middle, high):
    """Buy the two outer strikes, sell two of the middle one. The wings must be the same width."""
    make = lambda strike, side, ratio=1: Leg(_contract(underlying, expiry, right, strike), side, ratio)
    return classify([make(low, "BUY"), make(middle, "SELL", 2), make(high, "BUY")])


def iron_condor(underlying, expiry, long_put, short_put, short_call, long_call_strike):
    """Sell a put and a call, buy a further put and a further call. With equal short strikes it is an iron butterfly."""
    return classify([Leg(_contract(underlying, expiry, "PUT", long_put), "BUY"), Leg(_contract(underlying, expiry, "PUT", short_put), "SELL"),
                     Leg(_contract(underlying, expiry, "CALL", short_call), "SELL"), Leg(_contract(underlying, expiry, "CALL", long_call_strike), "BUY")])


def covered_call(underlying, expiry, strike):
    """Sell one call against 100 shares already held."""
    return classify([Leg(_contract(underlying, expiry, "CALL", strike), "SELL")], shares_per_unit=100)


def cash_secured_put(underlying, expiry, strike):
    """Sell one put with the whole strike set aside in cash."""
    contract = _contract(underlying, expiry, "PUT", strike)
    return classify([Leg(contract, "SELL")], cash_per_unit=contract.strike)
