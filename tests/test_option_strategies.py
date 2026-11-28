"""Offline-only: option structures and their exact gain, loss and break-evens at expiry. Pure logic."""
from datetime import date
from decimal import Decimal as D

import pytest

from trading_system import option_strategies as s
from trading_system.options import OptionContract
from trading_system.orders import OrderError

EXPIRY = date(2026, 12, 18)


def code(right, strike):
    return OptionContract("SPY", EXPIRY, right, strike).code


def prices(**by_leg):
    """prices(C100="3.00", P95="1.20") -> {contract code: premium}"""
    return {code("CALL" if name[0] == "C" else "PUT", int(name[1:])): D(value) for name, value in by_leg.items()}


def refused(code_, function, *args, **kwargs):
    with pytest.raises(OrderError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code_


# ---- each structure, with numbers worked out by hand ---------------------------------------------------

def test_single_legs():
    call = s.long_call("SPY", EXPIRY, 100).risk(prices(C100="3.00"))
    assert (call["net_debit"], call["max_loss"], call["max_gain"], call["breakevens"]) == (D("300"), D("300"), None, (D("103"),))
    put = s.long_put("SPY", EXPIRY, 100).risk(prices(P100="2.50"))
    assert (put["max_loss"], put["max_gain"], put["breakevens"]) == (D("250"), D("9750"), (D("97.5"),))     # best at zero: 100 - 2.50


def test_vertical_spreads_debit_and_credit():
    debit = s.vertical("SPY", EXPIRY, "CALL", 100, 105)
    assert debit.kind == "DEBIT_CALL_SPREAD"
    risk = debit.risk(prices(C100="3.00", C105="1.00"))
    assert (risk["net_debit"], risk["max_loss"], risk["max_gain"], risk["breakevens"]) == (D("200"), D("200"), D("300"), (D("102"),))
    credit = s.vertical("SPY", EXPIRY, "PUT", 95, 100)                       # buy the 95 put, sell the 100 put
    assert credit.kind == "CREDIT_PUT_SPREAD"
    risk = credit.risk(prices(P95="1.00", P100="2.50"))
    assert (risk["net_debit"], risk["max_loss"], risk["max_gain"], risk["breakevens"]) == (D("-150"), D("350"), D("150"), (D("98.5"),))
    assert s.vertical("SPY", EXPIRY, "PUT", 100, 95).kind == "DEBIT_PUT_SPREAD"
    bear = s.vertical("SPY", EXPIRY, "CALL", 105, 100)
    assert bear.kind == "CREDIT_CALL_SPREAD" and bear.risk(prices(C100="3.00", C105="1.00"))["max_loss"] == D("300")


def test_straddle_and_strangle_lose_the_premium_at_most():
    straddle = s.straddle("SPY", EXPIRY, 100).risk(prices(C100="3.00", P100="2.50"))
    assert (straddle["max_loss"], straddle["max_gain"], straddle["breakevens"]) == (D("550"), None, (D("94.5"), D("105.5")))
    strangle = s.strangle("SPY", EXPIRY, 95, 105)
    assert strangle.kind == "LONG_STRANGLE"
    risk = strangle.risk(prices(P95="1.20", C105="1.10"))
    assert (risk["max_loss"], risk["max_gain"], risk["breakevens"]) == (D("230"), None, (D("92.7"), D("107.3")))


def test_butterflies():
    fly = s.butterfly("SPY", EXPIRY, "CALL", 95, 100, 105)
    risk = fly.risk(prices(C95="6.00", C100="3.00", C105="1.00"))             # 6 - 2x3 + 1 = 1 debit
    assert (risk["net_debit"], risk["max_loss"], risk["max_gain"], risk["breakevens"]) == (D("100"), D("100"), D("400"), (D("96"), D("104")))
    put_fly = s.butterfly("SPY", EXPIRY, "PUT", 95, 100, 105)
    assert put_fly.kind == "LONG_PUT_BUTTERFLY"
    assert put_fly.risk(prices(P95="1.00", P100="3.00", P105="6.00"))["max_gain"] == D("400")
    refused("NOT_A_SUPPORTED_BOUNDED_STRUCTURE", s.butterfly, "SPY", EXPIRY, "CALL", 95, 100, 110)       # uneven wings


def test_iron_condor_and_iron_butterfly():
    condor = s.iron_condor("SPY", EXPIRY, 90, 95, 105, 110)
    assert condor.kind == "IRON_CONDOR"
    risk = condor.risk(prices(P90="0.40", P95="1.20", C105="1.10", C110="0.30"))          # credit 1.60
    assert (risk["net_debit"], risk["max_gain"], risk["max_loss"], risk["breakevens"]) == (D("-160"), D("160"), D("340"), (D("93.4"), D("106.6")))
    iron_fly = s.iron_condor("SPY", EXPIRY, 95, 100, 100, 105)
    assert iron_fly.kind == "IRON_BUTTERFLY"
    risk = iron_fly.risk(prices(P95="1.00", P100="2.50", C100="3.00", C105="1.00"))        # credit 3.50
    assert (risk["max_gain"], risk["max_loss"], risk["breakevens"]) == (D("350"), D("150"), (D("96.5"), D("103.5")))


def test_covered_call_and_cash_secured_put_carry_their_collateral():
    covered = s.covered_call("SPY", EXPIRY, 105)
    risk = covered.risk(prices(C105="2.00"), stock_cost=D("100"))
    assert (risk["max_loss"], risk["max_gain"], risk["breakevens"], risk["collateral_shares"]) == (D("9800"), D("700"), (D("98"),), 100)
    refused("STOCK_COST_REQUIRED", covered.risk, prices(C105="2.00"))
    secured = s.cash_secured_put("SPY", EXPIRY, 95)
    risk = secured.risk(prices(P95="1.50"), contracts=2)
    assert (risk["max_loss"], risk["max_gain"], risk["breakevens"], risk["collateral_cash"]) == (D("18700"), D("300"), (D("93.5"),), D("19000"))


def test_contracts_scale_every_amount_and_the_payoff_is_exact_at_any_price():
    spread = s.vertical("SPY", EXPIRY, "CALL", 100, 105)
    premiums = prices(C100="3.00", C105="1.00")
    assert spread.risk(premiums, contracts=3)["max_loss"] == D("600") and spread.risk(premiums, contracts=3)["max_gain"] == D("900")
    assert [spread.payoff_at(D(p), premiums) for p in ("90", "100", "102", "103.5", "105", "200")] == [D("-2"), D("-2"), D("0"), D("1.5"), D("3"), D("3")]
    for bad in (0, 101, 1.0, True):
        refused("INVALID_CONTRACT_COUNT", spread.risk, premiums, contracts=bad)


# ---- sending one leg at a time -------------------------------------------------------------------------

def test_every_buy_is_sent_before_any_sell_so_a_half_built_structure_is_only_long():
    for strategy in (s.vertical("SPY", EXPIRY, "CALL", 105, 100), s.vertical("SPY", EXPIRY, "PUT", 95, 100),
                     s.butterfly("SPY", EXPIRY, "CALL", 95, 100, 105), s.iron_condor("SPY", EXPIRY, 90, 95, 105, 110)):
        sides = [leg.side for leg in strategy.opening_order()]
        assert sides == sorted(sides) and sides[0] == "BUY"                    # "BUY" sorts before "SELL"
        closing = [leg.side for leg in strategy.closing_order()]
        assert closing == sorted(closing, reverse=True) and closing[0] == "SELL"   # shorts are bought back first
    assert "IRON CONDOR on SPY, expiry 2026-12-18" in s.iron_condor("SPY", EXPIRY, 90, 95, 105, 110).describe()
    assert "secured by 9500 USD cash" in s.cash_secured_put("SPY", EXPIRY, 95).describe()


# ---- what cannot be built ------------------------------------------------------------------------------

def leg(right, strike, side, ratio=1, underlying="SPY", expiry=EXPIRY):
    return s.Leg(OptionContract(underlying, expiry, right, strike), side, ratio)


@pytest.mark.parametrize("legs", [
    [leg("CALL", 105, "SELL")],                                              # a naked short call
    [leg("PUT", 95, "SELL")],                                                # a short put with no cash set aside
    [leg("CALL", 100, "SELL"), leg("PUT", 100, "SELL")],                     # a short straddle
    [leg("PUT", 95, "SELL"), leg("CALL", 105, "SELL")],                      # a short strangle
    [leg("CALL", 100, "BUY"), leg("CALL", 105, "SELL", 2)],                  # a ratio spread: one short call uncovered
    [leg("CALL", 95, "SELL"), leg("CALL", 100, "BUY", 2), leg("CALL", 105, "SELL")],     # a short butterfly
    [leg("PUT", 90, "SELL"), leg("PUT", 95, "BUY"), leg("CALL", 105, "BUY"), leg("CALL", 110, "SELL")],   # wings sold, body bought
    [leg("CALL", 105, "BUY"), leg("PUT", 110, "BUY")]])                      # not one of the named structures
def test_structures_with_an_uncovered_short_or_no_name_are_refused(legs):
    refused("NOT_A_SUPPORTED_BOUNDED_STRUCTURE", s.classify, legs)


def test_collateral_must_be_exactly_what_makes_the_short_safe():
    call, put = [leg("CALL", 105, "SELL")], [leg("PUT", 95, "SELL")]
    assert s.classify(call, shares_per_unit=100).kind == "COVERED_CALL"
    assert s.classify(put, cash_per_unit=D("95")).kind == "CASH_SECURED_PUT"
    refused("NOT_A_SUPPORTED_BOUNDED_STRUCTURE", s.classify, put, cash_per_unit=D("50"))            # half secured is not secured
    refused("NOT_A_SUPPORTED_BOUNDED_STRUCTURE", s.classify, put, shares_per_unit=100)
    refused("NOT_A_SUPPORTED_BOUNDED_STRUCTURE", s.classify, call, cash_per_unit=D("105"))          # cash does not cover a call
    refused("NOT_A_SUPPORTED_BOUNDED_STRUCTURE", s.classify, [leg("CALL", 105, "SELL", 2)], shares_per_unit=100)


def test_legs_must_share_underlying_and_expiry_and_be_well_formed():
    refused("LEGS_ON_DIFFERENT_UNDERLYINGS", s.classify, [leg("CALL", 100, "BUY"), leg("CALL", 105, "SELL", underlying="QQQ")])
    refused("LEGS_WITH_DIFFERENT_EXPIRIES", s.classify, [leg("CALL", 100, "BUY"), leg("CALL", 105, "SELL", expiry=date(2027, 1, 15))])
    refused("INVALID_LEGS", s.classify, [])
    refused("INVALID_LEGS", s.classify, [leg("CALL", 90 + n, "BUY") for n in range(5)])
    refused("INVALID_LEGS", s.classify, ["SPY261218C100000"])
    refused("INVALID_LEG_RATIO", leg, "CALL", 100, "BUY", 3)
    refused("INVALID_SIDE", leg, "CALL", 100, "SHORT")
    refused("LEGS_DO_NOT_FORM_THIS_STRUCTURE", s.Strategy, "LONG_PUT", "SPY", (leg("CALL", 100, "BUY"),))
    refused("DUPLICATE_LEG", s.vertical, "SPY", EXPIRY, "CALL", 100, 100)


def test_premiums_must_be_given_for_exactly_the_legs():
    spread = s.vertical("SPY", EXPIRY, "CALL", 100, 105)
    refused("PREMIUMS_DO_NOT_MATCH_LEGS", spread.risk, prices(C100="3.00"))
    refused("PREMIUMS_DO_NOT_MATCH_LEGS", spread.risk, prices(C100="3.00", C105="1.00", C110="0.50"))
    refused("INVALID_PREMIUM", spread.risk, {code("CALL", 100): 3.0, code("CALL", 105): D("1")})
    refused("INVALID_PREMIUM", spread.risk, {code("CALL", 100): D("-1"), code("CALL", 105): D("1")})
    refused("INVALID_REFERENCE_PRICE", spread.payoff_at, D("NaN"), prices(C100="3.00", C105="1.00"))


def test_every_structure_that_can_be_built_has_a_bounded_loss():
    premium = lambda strategy: {l.contract.code: D("1.00") for l in strategy.legs}
    built = [s.long_call("SPY", EXPIRY, 100), s.long_put("SPY", EXPIRY, 100), s.vertical("SPY", EXPIRY, "CALL", 100, 105),
             s.vertical("SPY", EXPIRY, "CALL", 105, 100), s.vertical("SPY", EXPIRY, "PUT", 100, 95), s.vertical("SPY", EXPIRY, "PUT", 95, 100),
             s.straddle("SPY", EXPIRY, 100), s.strangle("SPY", EXPIRY, 95, 105), s.butterfly("SPY", EXPIRY, "CALL", 95, 100, 105),
             s.butterfly("SPY", EXPIRY, "PUT", 95, 100, 105), s.iron_condor("SPY", EXPIRY, 95, 100, 100, 105),
             s.iron_condor("SPY", EXPIRY, 90, 95, 105, 110), s.covered_call("SPY", EXPIRY, 105), s.cash_secured_put("SPY", EXPIRY, 95)]
    assert {strategy.kind for strategy in built} == set(s.STRUCTURES)                          # every named structure is covered here
    for strategy in built:
        risk = strategy.risk(premium(strategy), stock_cost=D("100") if strategy.shares_per_unit else None)
        assert risk["max_loss"].is_finite() and risk["max_loss"] >= 0
        # Far above every strike the loss is still within the stated worst case.
        far = strategy.payoff_at(D("100000"), premium(strategy), stock_cost=D("100") if strategy.shares_per_unit else None)
        assert -far * 100 <= risk["max_loss"]
