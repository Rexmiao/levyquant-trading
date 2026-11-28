"""Offline-only: option orders and the user's option limits. Pure logic; nothing here can reach a broker."""
from datetime import date
from decimal import Decimal

import pytest

from trading_system.orders import OrderError, OrderSpec, option_tick_size
from trading_system.policy import OptionPolicy, StrategyPolicy

TODAY = date(2026, 11, 2)
CALL = "SPY261130C475000"                  # 28 days out on TODAY


def order(**changes):
    fields = dict(client_id="O1", symbol=CALL, side="BUY", quantity=2, order_type="LIMIT", max_notional="600",
                  limit_price="2.50", instrument_type="OPTION", open_close="OPEN")
    return OrderSpec(**{**fields, **changes})


def limits(**changes):
    fields = dict(allowed_underlyings=["SPY", "QQQ"], penny_increment_underlyings=["SPY"], max_contracts_per_order=5,
                  max_open_contracts=10, max_premium_per_order="1000", max_total_premium_at_risk="3000", min_days_to_expiry=7,
                  max_days_to_expiry=45, no_open_within_days_of_expiry=1, max_spread_fraction="0.2", min_bid="0.10",
                  fee_reserve_per_contract="1", short_modes=[], max_short_contracts=0, max_defined_risk_per_position="0",
                  max_total_defined_risk="0", allowed_structures=[], auto_short_open=False)
    return OptionPolicy(**{**fields, **changes})


def refused(code, function, *args, **kwargs):
    with pytest.raises(OrderError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code


def check(spec, policy=None, **state):
    state = {"today": TODAY, "open_contracts": 0, "premium_at_risk": Decimal(0), "held_contracts": 0, **state}
    return (policy or limits()).check_order(spec, **state)


# ---- stock orders are exactly what they were -----------------------------------------------------------

def test_stock_orders_keep_their_identity_text_and_rules():
    golden = [(dict(client_id="A1", symbol="NVDA", side="BUY", quantity=3, order_type="LIMIT", max_notional="500", limit_price="99.50"),
               "0daa7a1ada3e2bfa98b98949d9b2add11ca5782c6148a986a54e0f04e2b3fd6c",
               "BUY, 3, NVDA, LIMIT, limit 99.50, DAY, RTH, cap 500 USD, native on paper"),
              (dict(client_id="A2", symbol="NVDA", side="SELL", quantity=3, order_type="TRAILING_STOP", max_notional="2000",
                    trail_type="AMOUNT", trail_value="2"),
               "ef4af470771da77a42c81f453120406efdf4b6e157d28b4d551ada7cafc07b08", None),
              (dict(client_id="A3", symbol="BRK.B", side="SELL", quantity=1, order_type="STOP_LIMIT", max_notional="900", stop_price="95",
                    limit_price="94.50", session="EXTENDED"),
               "51671b4fc4e14cb566630bd01e834ce8a67b116f98653a86557c0f6cc3a45323", None)]
    for fields, spec_id, text in golden:
        spec = OrderSpec(**fields)
        assert spec.spec_id() == spec_id and spec.multiplier == 1 and spec.contract is None        # computed before options existed
        assert "instrument_type" not in spec.economics() and "open_close" not in spec.economics()
        if text:
            assert spec.describe() == text
    refused("OPEN_CLOSE_NOT_ALLOWED", OrderSpec, **{**golden[0][0], "open_close": "OPEN"})
    refused("INVALID_INSTRUMENT_TYPE", OrderSpec, **{**golden[0][0], "instrument_type": "FUTURE"})
    refused("INVALID_SYMBOL", OrderSpec, **{**golden[0][0], "symbol": CALL})                   # an option code is not a stock symbol


def test_a_policy_without_option_limits_is_unchanged_and_refuses_option_orders():
    policy = StrategyPolicy(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000", max_working_orders=2,
                            flatten_before_close=False, order_quantity=3)
    assert policy.policy_id() == "002ca7f9ac105556455189f746f3966c82f84c2eb349a1e2e51010951f400e8c" and "options" not in policy.to_dict()
    refused("OPTIONS_NOT_ENABLED", policy.check_order, order(), working_buy_orders=0)
    with_options = StrategyPolicy.from_dict({**policy.to_dict(), "options": limits().to_dict()})
    assert with_options.options == limits() and with_options.policy_id() != policy.policy_id()
    refused("USE_OPTION_LIMITS", with_options.check_order, order(), working_buy_orders=0)       # stock limits never judge an option
    assert StrategyPolicy.from_dict(with_options.to_dict()) == with_options


# ---- the option order itself ---------------------------------------------------------------------------

def test_an_option_order_says_in_words_what_it_does_and_counts_in_contracts():
    spec = order()
    assert spec.multiplier == 100 and spec.position_effect == "OPEN" and spec.contract.strike == Decimal("475")
    assert spec.describe() == ("BUY TO OPEN, 2 contracts, SPY 2026-11-30 475 CALL (100 shares per contract), LIMIT, limit 2.50 per share, "
                               "pays at most 500.00 USD, DAY, RTH, cap 600 USD, native on paper")
    assert spec.check_notional(Decimal("2.40")) == Decimal("500.00")                            # 2.50 x 2 x 100
    short = order(side="SELL", quantity=1)
    assert "SELL TO OPEN, 1 contract," in short.describe() and "OPENS A SHORT OPTION POSITION" in short.describe()
    assert "SELL TO CLOSE" in order(side="SELL", open_close="CLOSE").describe()
    # The same side with a different effect is a different order.
    assert order(side="SELL", open_close="OPEN").spec_id() != order(side="SELL", open_close="CLOSE").spec_id()


@pytest.mark.parametrize("change,code", [
    ({"open_close": None}, "OPEN_CLOSE_REQUIRED"), ({"open_close": "open"}, "OPEN_CLOSE_REQUIRED"),
    ({"symbol": "SPY"}, "INVALID_OPTION_SYMBOL"), ({"symbol": "US." + CALL}, "INVALID_OPTION_SYMBOL"),
    ({"symbol": "SPY261130C0475000"}, "INVALID_OPTION_SYMBOL"), ({"symbol": "SPY261330C475000"}, "INVALID_OPTION_SYMBOL"),
    ({"symbol": "SPXW261130C5000000"}, "INDEX_OPTIONS_NOT_SUPPORTED"), ({"symbol": "VIX261216C20000"}, "INDEX_OPTIONS_NOT_SUPPORTED"),
    ({"quantity": 101}, "INVALID_QUANTITY"), ({"quantity": 0}, "INVALID_QUANTITY"), ({"quantity": 1.0}, "INVALID_QUANTITY"),
    ({"order_type": "MARKET", "limit_price": None}, "OPTION_ORDER_TYPE_NOT_AVAILABLE"),
    ({"order_type": "STOP", "limit_price": None, "stop_price": "2.00"}, "OPTION_TRIGGERS_NOT_AVAILABLE_YET"),
    ({"order_type": "TRAILING_STOP", "limit_price": None, "trail_type": "AMOUNT", "trail_value": "1"}, "OPTION_TRIGGERS_NOT_AVAILABLE_YET"),
    ({"session": "EXTENDED"}, "OPTION_SESSION_RTH_ONLY"), ({"limit_price": "2.505"}, "INVALID_LIMIT_PRICE"),
    ({"limit_price": "0.005"}, "INVALID_LIMIT_PRICE"), ({"limit_price": 2.5}, "INVALID_LIMIT_PRICE"),
    ({"limit_price": "3.50"}, "NOTIONAL_EXCEEDS_CAP")])                                         # 3.50 x 2 x 100 = 700 > 600
def test_an_option_order_that_is_incomplete_or_not_available_yet_cannot_be_built(change, code):
    refused(code, order, **change)


def test_the_cap_binds_what_opens_a_long_and_never_what_closes():
    assert order(limit_price="3.00").check_notional(Decimal("3.00")) == Decimal("600.00")        # exactly at the cap
    closing = order(side="SELL", open_close="CLOSE", limit_price="30.00", max_notional="100")    # worth 6000, cap 100
    assert closing.check_notional(Decimal("30.00")) == Decimal("6000.00")
    covering = order(side="BUY", open_close="CLOSE", limit_price="30.00", max_notional="100")    # buying back a short
    assert covering.check_notional(Decimal("30.00")) == Decimal("6000.00")


def test_option_and_stock_symbols_can_never_be_confused():
    for symbol in ("SPY", "NVDA", "BRK.B", "A", "GOOGL", "ABCDEFGHIJ"):
        OrderSpec(client_id="S", symbol=symbol, side="BUY", quantity=1, order_type="LIMIT", max_notional="100", limit_price="1.00")
        refused("INVALID_OPTION_SYMBOL", order, symbol=symbol)
    for symbol in (CALL, "F261218C500", "GOOGL261218P2500000", "NVDA270115P137500"):
        order(symbol=symbol, limit_price="0.10")
        refused("INVALID_SYMBOL", OrderSpec, client_id="S", symbol=symbol, side="BUY", quantity=1, order_type="LIMIT",
                max_notional="100", limit_price="1.00")


def test_premium_increments():
    assert option_tick_size(Decimal("2.99")) == Decimal("0.05") and option_tick_size(Decimal("3.00")) == Decimal("0.10")
    assert option_tick_size(Decimal("2.99"), penny=True) == option_tick_size(Decimal("12"), penny=True) == Decimal("0.01")


# ---- the user's option limits --------------------------------------------------------------------------

def test_every_option_limit_must_be_written_by_the_user():
    complete = limits().to_dict()
    assert OptionPolicy.from_dict(complete) == limits()
    for name in complete:
        refused("INVALID_OPTION_POLICY_FIELDS", OptionPolicy.from_dict, {key: value for key, value in complete.items() if key != name})
    refused("INVALID_OPTION_POLICY_FIELDS", OptionPolicy.from_dict, {**complete, "allow_naked_calls": True})   # no such switch exists


@pytest.mark.parametrize("change,code", [
    ({"allowed_underlyings": []}, "INVALID_OPTION_UNDERLYING"), ({"allowed_underlyings": ["SPX"]}, "INVALID_OPTION_UNDERLYING"),
    ({"allowed_underlyings": ["spy"]}, "INVALID_OPTION_UNDERLYING"), ({"penny_increment_underlyings": ["IWM"]}, "INVALID_OPTION_UNDERLYING"),
    ({"allowed_underlyings": ["SPY", "SPY"]}, "INVALID_OPTION_POLICY_LIST"), ({"short_modes": ["NAKED_CALL"]}, "INVALID_OPTION_POLICY_LIST"),
    ({"allowed_structures": ["STRADDLE"]}, "INVALID_OPTION_POLICY_LIST"), ({"allowed_underlyings": "SPY"}, "INVALID_OPTION_POLICY_LIST"),
    ({"max_contracts_per_order": 0}, "INVALID_OPTION_POLICY_QUANTITY"), ({"max_contracts_per_order": 101}, "INVALID_OPTION_POLICY_QUANTITY"),
    ({"max_open_contracts": 4}, "INVALID_OPTION_POLICY_QUANTITY"), ({"max_short_contracts": -1}, "INVALID_OPTION_POLICY_QUANTITY"),
    ({"max_premium_per_order": "0"}, "INVALID_OPTION_POLICY_AMOUNT"), ({"max_premium_per_order": 1000}, "INVALID_OPTION_POLICY_AMOUNT"),
    ({"max_total_premium_at_risk": "500"}, "INVALID_OPTION_POLICY_AMOUNT"), ({"max_spread_fraction": "0"}, "INVALID_OPTION_POLICY_SPREAD"),
    ({"max_spread_fraction": "1.5"}, "INVALID_OPTION_POLICY_SPREAD"), ({"min_days_to_expiry": 50}, "INVALID_OPTION_POLICY_DAYS"),
    ({"no_open_within_days_of_expiry": 0}, "INVALID_OPTION_POLICY_DAYS"), ({"auto_short_open": "no"}, "INVALID_POLICY_FLAG"),
    ({"max_days_to_expiry": 10, "no_open_within_days_of_expiry": 30}, "INVALID_OPTION_POLICY_DAYS"),      # could never open anything
    ({"short_modes": ["COVERED_CALL"], "max_defined_risk_per_position": "500", "max_total_defined_risk": "100"}, "INVALID_OPTION_POLICY_AMOUNT"),
    ({"max_short_contracts": 5}, "SHORT_LIMITS_WITHOUT_A_SHORT_MODE"), ({"auto_short_open": True}, "SHORT_LIMITS_WITHOUT_A_SHORT_MODE"),
    ({"max_total_defined_risk": "100"}, "SHORT_LIMITS_WITHOUT_A_SHORT_MODE")])
def test_option_limits_that_make_no_sense_cannot_be_built(change, code):
    refused(code, limits, **change)


def test_a_long_option_inside_the_limits_is_accepted_and_a_change_to_any_limit_changes_the_policy_identity():
    assert check(order()) == order()
    base = StrategyPolicy(strategy_id="s", max_quantity_per_order=1, max_notional_per_order="1000", max_working_orders=1,
                          flatten_before_close=False, options=limits())
    changed = StrategyPolicy(strategy_id="s", max_quantity_per_order=1, max_notional_per_order="1000", max_working_orders=1,
                             flatten_before_close=False, options=limits(max_open_contracts=11))
    assert base.policy_id() != changed.policy_id()


@pytest.mark.parametrize("spec_change,state,code", [
    ({"symbol": "IWM261130C200000"}, {}, "OPTION_UNDERLYING_NOT_ALLOWED"),
    ({"quantity": 6, "max_notional": "2000"}, {}, "CONTRACTS_EXCEED_POLICY"),
    ({}, {"open_contracts": 9}, "TOO_MANY_OPEN_CONTRACTS"),
    ({"limit_price": "4.95", "max_notional": "1000"}, {}, "PREMIUM_EXCEEDS_POLICY"),              # 990 + 2 fee reserve = 992... see below
    ({}, {"premium_at_risk": Decimal("2600")}, "TOTAL_PREMIUM_EXCEEDS_POLICY"),                    # 2600 + 502 > 3000
    ({}, {"today": date(2026, 11, 30)}, "EXPIRY_OUTSIDE_POLICY"),                                  # expiry day: nothing is opened
    ({}, {"today": date(2026, 11, 25)}, "EXPIRY_OUTSIDE_POLICY"),                                  # 5 days: under the minimum of 7
    ({}, {"today": date(2026, 10, 1)}, "EXPIRY_OUTSIDE_POLICY"),                                   # 60 days: over the maximum of 45
    ({}, {"today": date(2026, 12, 1)}, "OPTION_CONTRACT_EXPIRED")])
def test_a_long_option_outside_the_limits_is_refused(spec_change, state, code):
    spec = order(**spec_change)
    if code == "PREMIUM_EXCEEDS_POLICY":
        # 4.95 x 2 x 100 = 990 plus 2 USD fee reserve fits 1000; one more contract of reserve does not.
        assert check(spec) == spec
        refused(code, check, spec, limits(fee_reserve_per_contract="6"))
        return
    refused(code, check, spec, **state)


def test_the_premium_must_also_fit_the_cap_written_on_the_order_itself_including_the_fee_reserve():
    refused("PREMIUM_EXCEEDS_POLICY", check, order(limit_price="3.00"))        # 600 + 2 reserve > the order's own cap of 600


def test_price_increments_follow_what_the_user_declared():
    assert check(order(limit_price="2.37")) is not None                                            # SPY is declared a penny name
    qqq = dict(symbol="QQQ261130C400000")
    refused("OPTION_PRICE_OFF_TICK", check, order(**qqq, limit_price="2.37"))                       # 0.05 steps below 3
    assert check(order(**qqq, limit_price="2.35")) is not None
    refused("OPTION_PRICE_OFF_TICK", check, order(**qqq, quantity=1, limit_price="3.05", max_notional="400"))   # 0.10 steps from 3
    assert check(order(**qqq, quantity=1, limit_price="3.10", max_notional="400")) is not None


def test_selling_to_open_is_refused_whatever_the_limits_say_and_closing_is_never_limited():
    short = order(side="SELL", quantity=1)
    refused("SHORT_OPTIONS_NOT_ALLOWED", check, short)                                             # the user listed no covered form
    refused("SHORT_OPTIONS_NOT_AVAILABLE_YET", check, short, limits(short_modes=["COVERED_CALL"], max_short_contracts=1))
    big_close = order(side="SELL", open_close="CLOSE", quantity=50, limit_price="30.00", max_notional="100")
    assert check(big_close, open_contracts=10, premium_at_risk=Decimal("3000"), today=date(2026, 11, 30), held_contracts=50) == big_close
    refused("OPTION_CONTRACT_EXPIRED", check, big_close, today=date(2026, 12, 1), held_contracts=50)


def test_the_word_close_is_believed_only_as_far_as_the_systems_own_holdings_prove_it():
    # The broker has no open/close flag. A sell "to close" beyond what is held would open a short,
    # and a buy "to close" with no short to close is an opening buy with every limit switched off.
    closing = order(side="SELL", open_close="CLOSE", quantity=3)
    assert check(closing, held_contracts=3) == closing
    refused("SELL_EXCEEDS_CONTRACTS_HELD", check, closing, held_contracts=2)
    refused("SELL_EXCEEDS_CONTRACTS_HELD", check, closing)                                         # nothing held at all
    cover = order(side="BUY", open_close="CLOSE", quantity=100, limit_price="999.90", max_notional="1")
    refused("SHORT_OPTIONS_NOT_AVAILABLE_YET", check, cover, held_contracts=100)
    assert "cap" not in closing.describe() and "cap 600 USD" in order().describe()                 # no cap is claimed where none applies


def test_a_position_stays_closable_when_its_underlying_is_no_longer_allowed_or_its_price_is_off_the_coarse_grid():
    narrowed = limits(allowed_underlyings=["QQQ"], penny_increment_underlyings=[])
    closing = order(side="SELL", open_close="CLOSE", quantity=1, limit_price="2.37")               # SPY, and not on the 0.05 grid
    assert check(closing, narrowed, held_contracts=1) == closing
    refused("OPTION_UNDERLYING_NOT_ALLOWED", check, order(quantity=1, limit_price="2.35"), narrowed)


def test_stock_symbols_shaped_like_an_option_code_are_refused():
    for symbol in ("F261130C5", "F261130C50", "AB261130P9", "A991231P99", "A261130C50"):
        refused("INVALID_SYMBOL", OrderSpec, client_id="S", symbol=symbol, side="BUY", quantity=1, order_type="LIMIT",
                max_notional="100", limit_price="0.05")


def test_a_reference_price_that_is_not_a_finite_number_is_refused_for_stocks_and_options():
    stock = OrderSpec(client_id="S", symbol="SPY", side="SELL", quantity=1, order_type="LIMIT", max_notional="1000", limit_price="500.00")
    for spec in (stock, order(side="SELL", open_close="CLOSE")):
        for bad in (Decimal("NaN"), Decimal("Infinity"), Decimal("0")):
            refused("INVALID_REFERENCE_PRICE", spec.check_notional, bad)


def test_quotes_that_are_one_sided_too_wide_or_far_from_the_limit_are_refused():
    policy, spec = limits(), order()
    assert policy.check_quote(spec, bid=Decimal("2.45"), ask=Decimal("2.50")) == spec
    for bid, ask, code in ((Decimal("0"), Decimal("2.50"), "OPTION_QUOTE_ONE_SIDED"), (Decimal("2.60"), Decimal("2.50"), "OPTION_QUOTE_ONE_SIDED"),
                           (Decimal("2.00"), Decimal("2.60"), "OPTION_SPREAD_TOO_WIDE"), (Decimal("2.40"), Decimal("2.44"), "OPTION_LIMIT_THROUGH_THE_MARKET"),
                           (2.45, Decimal("2.50"), "INVALID_OPTION_QUOTE"), (Decimal("NaN"), Decimal("2.50"), "INVALID_OPTION_QUOTE")):
        refused(code, policy.check_quote, spec, bid=bid, ask=ask)
    cheap = order(limit_price="0.06", quantity=1)
    refused("OPTION_BID_BELOW_MINIMUM", policy.check_quote, cheap, bid=Decimal("0.05"), ask=Decimal("0.06"))
    # Closing is allowed below the minimum bid, on a wide market and with no bid at all: a position must always be closable.
    closing = order(side="SELL", open_close="CLOSE", limit_price="0.05", quantity=1)
    assert policy.check_quote(closing, bid=Decimal("0.05"), ask=Decimal("0.06")) == closing
    assert policy.check_quote(closing, bid=Decimal("0.05"), ask=Decimal("0.10")) == closing        # one increment wide, 67% in relative terms
    assert policy.check_quote(closing, bid=Decimal("0"), ask=Decimal("0.05")) == closing
    refused("OPTION_QUOTE_ONE_SIDED", policy.check_quote, closing, bid=Decimal("0"), ask=Decimal("0"))
    stock = OrderSpec(client_id="S", symbol="SPY", side="BUY", quantity=1, order_type="LIMIT", max_notional="1000", limit_price="500.00")
    refused("INVALID_ORDER", policy.check_quote, stock, bid=Decimal("1"), ask=Decimal("2"))
    # The allowed distance through the bid is one increment AT THE BID, also when the ask sits on the next grid.
    qqq_close = order(symbol="QQQ261130C400000", side="SELL", open_close="CLOSE", quantity=1, limit_price="2.85")
    refused("OPTION_LIMIT_THROUGH_THE_MARKET", policy.check_quote, qqq_close, bid=Decimal("2.95"), ask=Decimal("3.00"))
    refused("OPTION_LIMIT_THROUGH_THE_MARKET", policy.check_quote, order(side="SELL", open_close="CLOSE", limit_price="2.30"),
            bid=Decimal("2.45"), ask=Decimal("2.50"))


def test_wrong_kinds_of_input_to_the_limit_check_are_refused():
    stock = OrderSpec(client_id="S", symbol="SPY", side="BUY", quantity=1, order_type="LIMIT", max_notional="1000", limit_price="500.00")
    refused("INVALID_ORDER", check, stock)
    refused("INVALID_OPTION_STATE", check, order(), today="2026-11-02")
    refused("INVALID_OPTION_STATE", check, order(), open_contracts=-1)
    refused("INVALID_OPTION_STATE", check, order(), premium_at_risk=10.0)
    refused("INVALID_OPTION_STATE", check, order(), held_contracts=-1)
    refused("INVALID_OPTION_STATE", check, order(), held_contracts=True)
