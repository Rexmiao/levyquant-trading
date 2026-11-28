"""Offline-only: per-strategy limits and the daily cancel report."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from trading_system.orders import OrderError, OrderSpec
from trading_system.policy import StrategyPolicy, daily_cancel_report
from trading_system.triggers import TriggerState, evaluate


CLOSE = datetime(2026, 11, 30, 21, 0, tzinfo=timezone.utc)
BASE = dict(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000",
            max_working_orders=2, flatten_before_close=True, stop_child="PROTECTED_LIMIT", stop_protection_bps=50)


def policy(**changes):
    return StrategyPolicy(**{**BASE, **changes})


def order(**changes):
    values = dict(client_id="t1", symbol="NVDA", side="BUY", quantity=5, order_type="LIMIT",
                  limit_price="120", max_notional="1000")
    return OrderSpec(**{**values, **changes})


def test_limits_have_no_defaults_and_must_come_from_the_user():
    for missing in ("max_quantity_per_order", "max_notional_per_order", "max_working_orders", "flatten_before_close"):
        values = {key: value for key, value in BASE.items() if key != missing}
        with pytest.raises(TypeError):
            StrategyPolicy(**values)
        with pytest.raises(OrderError, match="INVALID_POLICY_FIELDS"):
            StrategyPolicy.from_dict(values)


def test_a_fired_stop_defaults_to_a_protected_limit_half_a_percent_through():
    minimal = StrategyPolicy(strategy_id="s", max_quantity_per_order=1, max_notional_per_order="1000",
                             max_working_orders=1, flatten_before_close=False)
    assert (minimal.stop_child, minimal.stop_protection_bps) == ("PROTECTED_LIMIT", 50)
    assert minimal.stop_child_order(fired_child(), Decimal("110")).limit_price == "109.45"
    market = policy(stop_child="MARKET", stop_protection_bps=None)
    assert market.stop_child_order(fired_child(), Decimal("110")).order_type == "MARKET"


@pytest.mark.parametrize("changes,code", [({"strategy_id": "bad id"}, "INVALID_STRATEGY_ID"),
    ({"max_quantity_per_order": 0}, "INVALID_POLICY_QUANTITY"), ({"max_quantity_per_order": 2.0}, "INVALID_POLICY_QUANTITY"),
    ({"max_notional_per_order": 2000}, "INVALID_POLICY_NOTIONAL"), ({"max_notional_per_order": "0"}, "INVALID_POLICY_NOTIONAL"),
    ({"max_working_orders": 0}, "INVALID_POLICY_WORKING_ORDERS"), ({"flatten_before_close": 1}, "INVALID_POLICY_FLAG"),
    ({"allow_extended_hours": "yes"}, "INVALID_POLICY_FLAG"), ({"stop_child": "LIMIT"}, "INVALID_STOP_CHILD_MODE"),
    ({"stop_protection_bps": None}, "INVALID_STOP_PROTECTION"), ({"stop_protection_bps": 0}, "INVALID_STOP_PROTECTION"),
    ({"stop_child": "MARKET"}, "INVALID_STOP_PROTECTION"), ({"allow_short": True}, "SHORT_SELLING_NOT_IMPLEMENTED"),
    ({"close_lead_minutes": 0}, "INVALID_CLOSE_LEAD"), ({"close_lead_minutes": 61}, "INVALID_CLOSE_LEAD")])
def test_invalid_policies_cannot_be_built(changes, code):
    with pytest.raises(OrderError, match=code):
        policy(**changes)


def test_roundtrip_unknown_fields_and_identity():
    first = policy()
    assert StrategyPolicy.from_dict(first.to_dict()) == first
    with pytest.raises(OrderError, match="INVALID_POLICY_FIELDS"):
        StrategyPolicy.from_dict({**first.to_dict(), "max_leverage": 2})
    assert first.policy_id() != policy(max_quantity_per_order=6).policy_id()
    assert first.policy_id() != policy(flatten_before_close=False).policy_id()
    assert first.policy_id() == policy().policy_id()


def test_orders_beyond_the_strategy_limits_are_refused():
    limits = policy()
    assert limits.check_order(order(), working_buy_orders=1) is not None
    cases = [(order(quantity=6, max_notional="1000"), 0, "QUANTITY_EXCEEDS_POLICY"),
             (order(max_notional="2001"), 0, "NOTIONAL_CAP_EXCEEDS_POLICY"),
             (order(session="EXTENDED"), 0, "EXTENDED_HOURS_NOT_ALLOWED"), (order(), 2, "TOO_MANY_WORKING_ORDERS")]
    for spec, working, code in cases:
        with pytest.raises(OrderError, match=code):
            limits.check_order(spec, working_buy_orders=working)
    assert policy(allow_extended_hours=True).check_order(order(session="EXTENDED"), working_buy_orders=0)
    with pytest.raises(OrderError, match="INVALID_WORKING_ORDER_COUNT"):
        limits.check_order(order(), working_buy_orders=True)


def test_closing_sells_are_never_blocked_by_entry_limits():
    limits = policy(max_working_orders=1, max_quantity_per_order=5)
    flatten = order(side="SELL", quantity=6, order_type="MARKET", limit_price=None, max_notional="9000")
    assert limits.check_order(flatten, working_buy_orders=1, near_close=True) is flatten
    exit_child = fired_child()
    assert limits.check_order(exit_child, working_buy_orders=1) is exit_child
    with pytest.raises(OrderError, match="EXTENDED_HOURS_NOT_ALLOWED"):
        limits.check_order(order(side="SELL", session="EXTENDED"), working_buy_orders=0)


def test_no_new_entry_once_close_actions_have_started_and_buy_children_reuse_their_slot():
    limits = policy(max_working_orders=1)
    with pytest.raises(OrderError, match="NEW_ENTRY_REFUSED_NEAR_CLOSE"):
        limits.check_order(order(), working_buy_orders=0, near_close=True)
    hold = policy(flatten_before_close=False, cancel_unfilled_before_close=False)
    assert hold.check_order(order(), working_buy_orders=0, near_close=True)
    buy_child = fired_child("BUY", "130", "131")
    assert limits.check_order(buy_child, working_buy_orders=1) is buy_child
    with pytest.raises(OrderError, match="TOO_MANY_WORKING_ORDERS"):
        limits.check_order(order(), working_buy_orders=1)


def test_flatten_requires_cancel():
    with pytest.raises(OrderError, match="FLATTEN_REQUIRES_CANCEL"):
        policy(flatten_before_close=True, cancel_unfilled_before_close=False)


def fired_child(side="SELL", stop="110", price="109"):
    spec = OrderSpec(client_id="stop-1", symbol="NVDA", side=side, quantity=2, order_type="STOP",
                     stop_price=stop, max_notional="1000")
    return evaluate(spec, TriggerState(), quote_price=Decimal(price), quote_at=CLOSE - timedelta(hours=2),
                    now=CLOSE - timedelta(hours=2), session_active=True).child


def test_protected_sell_child_above_the_cap_is_still_sent_and_buy_over_cap_is_refused():
    # Sell stop on a position now worth more than the cap: the exit must go out.
    spec = OrderSpec(client_id="stop-9", symbol="NVDA", side="SELL", quantity=2, order_type="STOP",
                     stop_price="600", max_notional="1000")
    child = evaluate(spec, TriggerState(), quote_price=Decimal("599"), quote_at=CLOSE - timedelta(hours=2),
                     now=CLOSE - timedelta(hours=2), session_active=True).child
    assert policy().stop_child_order(child, Decimal("600")).limit_price == "597.00"
    # Buy stop just under the cap: the protection band pushes it over, so the entry is skipped.
    buy = OrderSpec(client_id="stop-8", symbol="NVDA", side="BUY", quantity=2, order_type="STOP",
                    stop_price="499", max_notional="1000")
    buy_child = evaluate(buy, TriggerState(), quote_price=Decimal("499"), quote_at=CLOSE - timedelta(hours=2),
                         now=CLOSE - timedelta(hours=2), session_active=True).child
    with pytest.raises(OrderError, match="NOTIONAL_EXCEEDS_CAP"):
        policy().stop_child_order(buy_child, Decimal("499"))


def test_stop_child_follows_the_strategy_choice():
    child = fired_child()
    assert policy(stop_child="MARKET", stop_protection_bps=None).stop_child_order(child, Decimal("110")) is child
    protected = policy().stop_child_order(child, Decimal("110"))
    assert (protected.order_type, protected.limit_price, protected.side) == ("LIMIT", "109.45", "SELL")
    assert protected.client_id == child.client_id and protected.parent_id == "stop-1"
    buy = policy().stop_child_order(fired_child("BUY", "130", "131"), Decimal("130"))
    assert (buy.order_type, buy.limit_price) == ("LIMIT", "130.65")
    assert policy(stop_protection_bps=33).stop_child_order(child, Decimal("110")).limit_price == "109.63"
    already_limit = OrderSpec(client_id="c2", symbol="NVDA", side="SELL", quantity=1, order_type="LIMIT",
                              limit_price="100", max_notional="1000", origin="TRIGGER", parent_id="p2")
    assert policy().stop_child_order(already_limit, Decimal("110")) is already_limit
    with pytest.raises(OrderError, match="NOT_A_TRIGGER_CHILD"):
        policy().stop_child_order(order(), Decimal("110"))
    with pytest.raises(OrderError, match="INVALID_REFERENCE_PRICE"):
        policy().stop_child_order(child, 110.0)


def test_close_actions_only_inside_the_lead_window_and_follow_the_strategy():
    both = policy()
    assert both.close_actions(now=CLOSE - timedelta(minutes=6), session_close=CLOSE) == ()
    assert both.close_actions(now=CLOSE - timedelta(minutes=5), session_close=CLOSE) == ("CANCEL_UNFILLED", "FLATTEN")
    assert both.close_actions(now=CLOSE, session_close=CLOSE) == ()
    hold = policy(flatten_before_close=False)
    assert hold.close_actions(now=CLOSE - timedelta(minutes=1), session_close=CLOSE) == ("CANCEL_UNFILLED",)
    keep = policy(flatten_before_close=False, cancel_unfilled_before_close=False)
    assert keep.close_actions(now=CLOSE - timedelta(minutes=1), session_close=CLOSE) == ()
    half_day = CLOSE - timedelta(hours=3)
    assert both.close_actions(now=half_day - timedelta(minutes=2), session_close=half_day) == ("CANCEL_UNFILLED", "FLATTEN")
    with pytest.raises(OrderError, match="INVALID_TIME"):
        both.close_actions(now=CLOSE.replace(tzinfo=None), session_close=CLOSE)


def test_daily_report_is_produced_every_day_and_lists_only_what_was_passed():
    quiet = daily_cancel_report(date(2026, 11, 30), [])
    assert quiet["cancelled_orders"] == 0 and "没有需要撤掉" in quiet["text"] and quiet["date"] == "2026-11-30"
    rows = [{"strategy_id": "sr_breakout", "symbol": "NVDA", "side": "SELL", "quantity": 3, "filled_quantity": 1},
            {"strategy_id": "rth_momentum6", "symbol": "AMD", "side": "BUY", "quantity": 2, "filled_quantity": 0,
             "order_id": "PRIVATE-7001"}]
    report = daily_cancel_report(date(2026, 11, 30), rows, policies=[policy(), policy(strategy_id="hold", flatten_before_close=False)])
    assert report["cancelled_orders"] == 2 and [row["strategy_id"] for row in report["rows"]] == ["rth_momentum6", "sr_breakout"]
    assert "买入 AMD 2 股，已成交 0 股" in report["text"] and "卖出 NVDA 3 股，已成交 1 股" in report["text"]
    assert "收盘前平仓的策略：rth_momentum6" in report["text"] and "hold" not in report["text"].split("平仓的策略")[1].split("\n")[0]
    assert "PRIVATE-7001" not in str(report) and "手工下的订单" in report["text"]


@pytest.mark.parametrize("row", [{}, {"strategy_id": "s", "symbol": "NVDA", "side": "HOLD", "quantity": 1, "filled_quantity": 0},
    {"strategy_id": "s", "symbol": "NVDA", "side": "BUY", "quantity": 1, "filled_quantity": 2},
    {"strategy_id": "s", "symbol": "NVDA", "side": "BUY", "quantity": "1", "filled_quantity": 0}, "text",
    {"strategy_id": "s", "symbol": "NVDA", "side": "BUY", "quantity": 2, "filled_quantity": 2},
    {"strategy_id": "s\n伪造的一行", "symbol": "NVDA", "side": "BUY", "quantity": 2, "filled_quantity": 0},
    {"strategy_id": "s", "symbol": "NVDA\nX", "side": "BUY", "quantity": 2, "filled_quantity": 0}])
def test_malformed_report_rows_fail_closed(row):
    with pytest.raises(OrderError, match="INVALID_REPORT_ROW"):
        daily_cancel_report(date(2026, 11, 30), [row])
    with pytest.raises(OrderError, match="INVALID_REPORT_DATE"):
        daily_cancel_report(CLOSE, [])
