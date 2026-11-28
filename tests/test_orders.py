"""Offline-only: the order model and the synthetic trigger decisions."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from trading_system import orders, triggers
from trading_system.orders import OrderError, OrderSpec
from trading_system.triggers import TriggerState, child_client_id, evaluate


AT = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)
BASE = dict(client_id="ticket-1", symbol="NVDA", side="SELL", quantity=2, max_notional="1000")


def spec(order_type, **changes):
    return OrderSpec(**{**BASE, "order_type": order_type, **changes})


def step(order, state, price, *, age=1, now=AT, session_active=True):
    return evaluate(order, state, quote_price=Decimal(price), quote_at=now - timedelta(seconds=age), now=now,
                    session_active=session_active)


VALID = [("LIMIT", {"limit_price": "120.50"}), ("MARKET", {}), ("STOP", {"stop_price": "110"}),
         ("STOP_LIMIT", {"stop_price": "110", "limit_price": "109.50"}),
         ("TRAILING_STOP", {"trail_type": "PERCENT", "trail_value": "2.5"}),
         ("TRAILING_STOP", {"trail_type": "AMOUNT", "trail_value": "3"}),
         ("TRAILING_STOP_LIMIT", {"trail_type": "AMOUNT", "trail_value": "3", "limit_offset": "0.50"})]


@pytest.mark.parametrize("order_type,fields", VALID)
def test_every_supported_order_type_can_be_expressed(order_type, fields):
    order = spec(order_type, **fields)
    assert order.position_effect == "CLOSE" and order.time_in_force == "DAY" and order.session == "RTH"
    assert order.routing() == ("NATIVE" if order_type in ("LIMIT", "MARKET") else "SYNTHETIC")
    assert order.is_trigger == (order.routing() == "SYNTHETIC")
    assert order.describe().startswith("SELL, 2, NVDA, " + order_type)
    assert ("works only while" in order.describe()) == order.is_trigger


def test_only_limit_and_market_are_native_on_paper_and_venue_table_decides():
    assert orders.PAPER_NATIVE_TYPES == {"LIMIT", "MARKET"}
    stop = spec("STOP", stop_price="110")
    assert stop.routing() == "SYNTHETIC" and stop.routing(frozenset(orders.ORDER_TYPES)) == "NATIVE"


@pytest.mark.parametrize("order_type,fields,code", [
    ("LIMIT", {}, "MISSING_FIELD_FOR_ORDER_TYPE"), ("LIMIT", {"limit_price": "1", "stop_price": "1"}, "FIELD_NOT_ALLOWED_FOR_ORDER_TYPE"),
    ("MARKET", {"limit_price": "1"}, "FIELD_NOT_ALLOWED_FOR_ORDER_TYPE"), ("MARKET", {"session": "EXTENDED"}, "MARKET_ORDER_REQUIRES_RTH"),
    ("STOP", {}, "MISSING_FIELD_FOR_ORDER_TYPE"), ("STOP_LIMIT", {"stop_price": "110"}, "MISSING_FIELD_FOR_ORDER_TYPE"),
    ("STOP_LIMIT", {"stop_price": "110", "limit_price": "111"}, "LIMIT_ON_WRONG_SIDE_OF_STOP"),
    ("TRAILING_STOP", {"trail_type": "PERCENT"}, "MISSING_FIELD_FOR_ORDER_TYPE"),
    ("TRAILING_STOP", {"trail_type": "RATIO", "trail_value": "2"}, "INVALID_TRAIL_TYPE"),
    ("TRAILING_STOP", {"trail_type": "PERCENT", "trail_value": "0"}, "INVALID_TRAIL_VALUE"),
    ("TRAILING_STOP", {"trail_type": "PERCENT", "trail_value": "51"}, "INVALID_TRAIL_VALUE"),
    ("TRAILING_STOP", {"trail_type": "AMOUNT", "trail_value": "0.00001"}, "INVALID_TRAIL_VALUE"),
    ("TRAILING_STOP", {"trail_type": "AMOUNT", "trail_value": "3.005"}, "INVALID_TRAIL_VALUE"),
    ("TRAILING_STOP_LIMIT", {"trail_type": "AMOUNT", "trail_value": "3"}, "MISSING_FIELD_FOR_ORDER_TYPE"),
    ("TRAILING_STOP", {"trail_type": "AMOUNT", "trail_value": "3", "limit_offset": "1"}, "FIELD_NOT_ALLOWED_FOR_ORDER_TYPE"),
    ("ICEBERG", {}, "INVALID_ORDER_TYPE")])
def test_field_matrix_rejects_missing_extra_or_contradictory_fields(order_type, fields, code):
    with pytest.raises(OrderError, match=code):
        spec(order_type, **fields)


@pytest.mark.parametrize("fields,code", [({"quantity": 0}, "INVALID_QUANTITY"), ({"quantity": 1.0}, "INVALID_QUANTITY"),
    ({"quantity": True}, "INVALID_QUANTITY"), ({"quantity": 10_001}, "INVALID_QUANTITY"), ({"side": "SELL_SHORT"}, "INVALID_SIDE"),
    ({"symbol": "nvda"}, "INVALID_SYMBOL"), ({"symbol": "US.NVDA"}, "INVALID_SYMBOL"), ({"client_id": "bad id"}, "INVALID_CLIENT_ID"),
    ({"client_id": "x" * 49}, "INVALID_CLIENT_ID"), ({"parent_id": "ticket-1"}, "INVALID_PARENT_ID"),
    ({"time_in_force": "GTC"}, "UNSUPPORTED_TIME_IN_FORCE"), ({"session": "OVERNIGHT"}, "INVALID_SESSION"),
    ({"origin": "LLM"}, "INVALID_ORIGIN"), ({"limit_price": 120.5}, "INVALID_LIMIT_PRICE"),
    ({"limit_price": "120.505"}, "INVALID_LIMIT_PRICE"), ({"limit_price": "0"}, "INVALID_LIMIT_PRICE"),
    ({"limit_price": "-1"}, "INVALID_LIMIT_PRICE"), ({"limit_price": "1e2"}, "INVALID_LIMIT_PRICE"),
    ({"limit_price": "NaN"}, "INVALID_LIMIT_PRICE"), ({"max_notional": "0"}, "INVALID_MAX_NOTIONAL"),
    ({"max_notional": "1000001"}, "INVALID_MAX_NOTIONAL"), ({"max_notional": 1000}, "INVALID_MAX_NOTIONAL"),
    ({"limit_price": "600", "side": "BUY"}, "NOTIONAL_EXCEEDS_CAP")])
def test_common_fields_fail_closed(fields, code):
    with pytest.raises(OrderError, match=code):
        spec("LIMIT", **{"limit_price": "120.50", **fields})


def test_sub_dollar_prices_use_the_finer_tick_and_buy_opens():
    order = spec("LIMIT", side="BUY", limit_price="0.1234")
    assert order.position_effect == "OPEN"
    with pytest.raises(OrderError, match="INVALID_LIMIT_PRICE"):
        spec("LIMIT", limit_price="0.12345")


def test_identity_ignores_client_id_and_changes_with_any_economic_field():
    first = spec("LIMIT", limit_price="120.50")
    assert first.spec_id() == spec("LIMIT", limit_price="120.50", client_id="other", origin="PLAN").spec_id()
    for change in ({"limit_price": "120.51"}, {"quantity": 3}, {"side": "BUY"}, {"session": "EXTENDED"}, {"symbol": "AMD"}):
        assert first.spec_id() != spec("LIMIT", **{"limit_price": "120.50", **change}).spec_id()
    assert "client_id" not in first.economics()


def test_notional_check_uses_the_limit_for_buys_and_the_reference_otherwise():
    buy = spec("LIMIT", side="BUY", limit_price="400", max_notional="1000")
    assert buy.check_notional(Decimal("900")) == Decimal("800")
    market = spec("MARKET", side="BUY", max_notional="1000")
    assert market.check_notional(Decimal("499")) == Decimal("998")
    with pytest.raises(OrderError, match="NOTIONAL_EXCEEDS_CAP"):
        market.check_notional(Decimal("501"))
    with pytest.raises(OrderError, match="INVALID_REFERENCE_PRICE"):
        market.check_notional(501.0)
    with pytest.raises(OrderError, match="NOTIONAL_EXCEEDS_CAP"):
        spec("STOP", side="BUY", stop_price="600")


def test_sell_stop_holds_above_and_fires_a_market_child_at_or_below():
    order = spec("STOP", stop_price="110")
    held = step(order, TriggerState(), "110.01")
    assert held.action == "HOLD" and held.child is None and held.state.stop == "110"
    fired = step(order, held.state, "110")
    assert fired.action == "FIRE" and fired.state.status == "FIRED" and fired.state.fired_price == "110"
    child = fired.child
    assert (child.order_type, child.side, child.quantity, child.symbol) == ("MARKET", "SELL", 2, "NVDA")
    assert child.origin == "TRIGGER" and child.parent_id == "ticket-1" and child.routing() == "NATIVE"
    assert child.client_id == child_client_id("ticket-1") and len(child.client_id) == 41


def test_buy_stop_fires_at_or_above_and_stop_limit_sends_the_stated_limit():
    buy = spec("STOP", side="BUY", stop_price="130", quantity=1)
    assert step(buy, TriggerState(), "129.99").action == "HOLD"
    assert step(buy, TriggerState(), "130").child.order_type == "MARKET"
    stop_limit = spec("STOP_LIMIT", stop_price="110", limit_price="109.50", session="EXTENDED")
    child = step(stop_limit, TriggerState(), "109").child
    assert (child.order_type, child.limit_price, child.session) == ("LIMIT", "109.50", "EXTENDED")


def test_trailing_sell_stop_ratchets_up_never_down_and_fires_on_the_pullback():
    order = spec("TRAILING_STOP", trail_type="AMOUNT", trail_value="3")
    first = step(order, TriggerState(), "120")
    assert first.action == "HOLD" and (first.state.reference, first.state.stop) == ("120", "117.00")
    higher = step(order, first.state, "125")
    assert (higher.state.reference, higher.state.stop) == ("125", "122.00")
    dip = step(order, higher.state, "123")
    assert dip.action == "HOLD" and (dip.state.reference, dip.state.stop) == ("125", "122.00")
    fired = step(order, dip.state, "121.99")
    assert fired.action == "FIRE" and fired.child.order_type == "MARKET" and fired.state.stop == "122.00"


def test_percent_trail_rounds_away_from_tightening_and_buy_trail_mirrors():
    sell = spec("TRAILING_STOP", trail_type="PERCENT", trail_value="2.5")
    assert step(sell, TriggerState(), "123.45").state.stop == "120.36"   # 120.36375 floored
    buy = spec("TRAILING_STOP", side="BUY", quantity=1, trail_type="PERCENT", trail_value="2.5")
    low = step(buy, TriggerState(), "123.45")
    assert low.state.stop == "126.54"                                     # 126.53625 raised
    lower = step(buy, low.state, "100")
    assert (lower.state.reference, lower.state.stop) == ("100", "102.50")
    assert step(buy, lower.state, "101").state.stop == "102.50"
    assert step(buy, lower.state, "102.50").action == "FIRE"


def test_trailing_stop_limit_child_is_offset_from_the_fired_level():
    order = spec("TRAILING_STOP_LIMIT", trail_type="AMOUNT", trail_value="3", limit_offset="0.50")
    armed = step(order, TriggerState(), "120")
    child = step(order, armed.state, "116").child
    assert (child.order_type, child.limit_price) == ("LIMIT", "116.50")


@pytest.mark.parametrize("age,action", [(5, "HOLD_STALE"), (6, "HOLD_STALE"), (3600, "HOLD_STALE"),
                                        (-1.5, "HOLD_FUTURE"), (-3600, "HOLD_FUTURE")])
def test_stale_or_future_quotes_never_fire_and_never_move_a_trailing_level(age, action):
    order = spec("TRAILING_STOP", trail_type="AMOUNT", trail_value="3")
    armed = step(order, TriggerState(), "120")
    held = step(order, armed.state, "200", age=age)
    assert held.action == action and held.state == armed.state and held.child is None
    assert step(order, armed.state, "1", age=age).action == action
    assert step(spec("STOP", stop_price="110"), TriggerState(), "1", age=age).action == action


def test_small_clock_skew_does_not_disable_a_stop():
    order = spec("STOP", stop_price="110")
    assert step(order, TriggerState(), "109", age=-1).action == "FIRE"
    assert step(order, TriggerState(), "109", age=-0.2).action == "FIRE"


def test_nothing_fires_or_moves_outside_the_orders_session():
    stop = spec("STOP", stop_price="110")
    assert step(stop, TriggerState(), "1", session_active=False).action == "HOLD_OUT_OF_SESSION"
    trail = spec("TRAILING_STOP", trail_type="AMOUNT", trail_value="3")
    armed = step(trail, TriggerState(), "120")
    closed = step(trail, armed.state, "200", session_active=False)
    assert closed.action == "HOLD_OUT_OF_SESSION" and closed.state == armed.state
    with pytest.raises(OrderError, match="INVALID_SESSION_STATE"):
        step(stop, TriggerState(), "1", session_active=None)


@pytest.mark.parametrize("order_type,fields", [("STOP", {"stop_price": "110"}),
                                               ("TRAILING_STOP", {"trail_type": "AMOUNT", "trail_value": "3"})])
def test_triggers_with_a_market_child_cannot_be_extended_hours(order_type, fields):
    with pytest.raises(OrderError, match="MARKET_CHILD_REQUIRES_RTH"):
        spec(order_type, session="EXTENDED", **fields)
    assert spec("STOP_LIMIT", stop_price="110", limit_price="109", session="EXTENDED").session == "EXTENDED"


def test_a_protective_sell_is_never_refused_because_the_position_gained_value():
    # Position bought under the cap, now worth more than the cap.
    order = spec("TRAILING_STOP_LIMIT", trail_type="AMOUNT", trail_value="3", limit_offset="0.50", max_notional="1000")
    state = TriggerState()
    for price in ("400", "600"):
        state = step(order, state, price).state
    fired = step(order, state, "596")
    assert fired.action == "FIRE" and fired.child.limit_price == "596.50" and fired.child.side == "SELL"
    assert spec("LIMIT", limit_price="900").quantity == 2          # a sell limit above the cap is allowed
    assert spec("STOP", stop_price="900").check_notional(Decimal("900")) == Decimal("1800")


def test_a_child_that_cannot_be_built_still_returns_the_fired_state_once():
    order = spec("TRAILING_STOP_LIMIT", side="BUY", trail_type="AMOUNT", trail_value="3", limit_offset="0.50",
                 max_notional="500")
    armed = step(order, TriggerState(), "400")
    rejected = step(order, armed.state, "403")
    assert rejected.action == "FIRE_CHILD_REJECTED" and rejected.child is None
    assert rejected.state.status == "FIRED" and rejected.warning == "NOTIONAL_EXCEEDS_CAP"
    assert step(order, rejected.state, "500").action == "ALREADY_FIRED"


def test_a_gap_through_the_child_limit_is_flagged():
    order = spec("STOP_LIMIT", stop_price="110", limit_price="109.50")
    assert step(order, TriggerState(), "109.80").warning is None
    gapped = step(order, TriggerState(), "100")
    assert gapped.action == "FIRE" and gapped.warning == "CHILD_LIMIT_NOT_MARKETABLE"
    assert step(spec("STOP", stop_price="110"), TriggerState(), "100").warning is None


def test_equal_prices_written_differently_are_one_order():
    assert spec("LIMIT", limit_price="120.50").spec_id() == spec("LIMIT", limit_price="120.5").spec_id()
    assert spec("LIMIT", limit_price="120", max_notional="1000.00").spec_id() == spec("LIMIT", limit_price="120.00").spec_id()
    assert spec("STOP", stop_price="110").spec_id() != spec("STOP", stop_price="110.01").spec_id()
    assert spec("LIMIT", limit_price="100").economics()["limit_price"] == "100"


def test_bad_quotes_hold_and_a_fired_trigger_never_fires_again():
    order = spec("STOP", stop_price="110")
    for price in (Decimal("0"), Decimal("-5"), Decimal("NaN"), Decimal("1E+30"), 109.0, None):
        assert evaluate(order, TriggerState(), quote_price=price, quote_at=AT, now=AT,
                        session_active=True).action == "HOLD_STALE"
    fired = step(order, TriggerState(), "109")
    again = step(order, fired.state, "50")
    assert again.action == "ALREADY_FIRED" and again.child is None and again.state == fired.state


def test_trigger_misuse_fails_closed():
    with pytest.raises(OrderError, match="NOT_A_TRIGGER_ORDER"):
        step(spec("LIMIT", limit_price="120"), TriggerState(), "120")
    order = spec("STOP", stop_price="110")
    with pytest.raises(OrderError, match="INVALID_TIME"):
        evaluate(order, TriggerState(), quote_price=Decimal("1"), quote_at=AT.replace(tzinfo=None), now=AT,
                 session_active=True)
    with pytest.raises(OrderError, match="INVALID_TRIGGER_STATE"):
        step(order, TriggerState(status="PAUSED"), "1")
    with pytest.raises(OrderError, match="TRIGGER_NOT_FIRED"):
        triggers.child_order(order, TriggerState())
    wide = spec("TRAILING_STOP", trail_type="AMOUNT", trail_value="500")
    with pytest.raises(OrderError, match="TRAIL_EXCEEDS_PRICE"):
        step(wide, TriggerState(), "120")
