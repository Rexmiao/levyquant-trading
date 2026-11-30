"""Offline-only: the margin switch of the limits file. Off unless the user switches it on."""
from decimal import Decimal
import json
from pathlib import Path
import runpy

import pytest

from trading_system import limits_file
from trading_system.orders import OrderError
from trading_system.veighna_bridge import FutuPaperAdapter

DESK = runpy.run_path(str(Path(__file__).with_name("test_desk.py")))
system, limits, Quotes, tick = DESK["system"], DESK["limits"], DESK["Quotes"], DESK["tick"]
BIG = dict(max_quantity_per_order=3000, max_notional_per_order="400000")
BUY = {"symbol": "AMD", "side": "BUY", "order_type": "LIMIT", "limit_price": "100.50"}        # the fake account: 100000 cash, 200000 buying power


def send(tmp_path, *, quantity, margin, change=None):
    with system(tmp_path, policy=limits(**BIG, use_margin=margin)) as (runtime, adapter, broker, session, clock):
        adapter.use_buying_power = runtime.config.policy.use_margin          # what the command line does at start
        if change:
            broker.funds.update(change)
        runtime.quote_provider = Quotes(clock)
        ticket = runtime.desk.submit({**BUY, "quantity": quantity, "max_notional": str(quantity * 101)})
        runtime.desk.confirm(ticket["ticket_id"])
        sent = tick(runtime, clock)["limit_orders_sent"]
        row = runtime.desk._row(ticket["ticket_id"])
        return sent, row["status"], row["reason"], len(broker.writes())


def test_the_switch_is_off_by_default_and_then_a_buy_larger_than_cash_is_not_sent(tmp_path):
    assert limits().use_margin is False and "use_margin" not in limits().to_dict()
    assert limits().policy_id() == limits(use_margin=False).policy_id() != limits(use_margin=True).policy_id()
    assert send(tmp_path / "small", quantity=900, margin=False)[:2] == (1, "SENT")
    assert send(tmp_path / "large", quantity=1500, margin=False) == (0, "NOT_SENT", "not enough USD cash; buying power is not used", 0)


def test_switched_on_a_buy_is_checked_against_the_buying_power_the_broker_states(tmp_path):
    assert send(tmp_path / "within", quantity=1500, margin=True)[:2] == (1, "SENT")              # 150750 USD: over cash, within 200000
    assert send(tmp_path / "beyond", quantity=2100, margin=True) == (0, "NOT_SENT", "more than the buying power the broker states for this account", 0)
    # A figure the service does not give is never replaced by cash, even when cash would cover the order.
    assert send(tmp_path / "unknown", quantity=10, margin=True, change={"max_power_long": None})[:2] == (0, "NOT_SENT")
    assert send(tmp_path / "less", quantity=600, margin=True, change={"max_power_long": "50000"})[:2] == (0, "NOT_SENT")


def test_the_other_limits_still_apply_with_the_switch_on(tmp_path):
    with system(tmp_path, policy=limits(use_margin=True)) as (runtime, adapter, broker, session, clock):     # 5 shares, 2000 USD per order
        adapter.use_buying_power = True
        runtime.quote_provider = Quotes(clock)
        assert runtime.desk.submit({**BUY, "quantity": 6, "max_notional": "700"}) == {"status": "REJECTED", "reason": "QUANTITY_EXCEEDS_POLICY"}
        assert runtime.desk.submit({**BUY, "quantity": 5, "max_notional": "2500"}) == {"status": "REJECTED", "reason": "NOTIONAL_CAP_EXCEEDS_POLICY"}


def test_the_budget_is_cash_or_the_stated_buying_power_and_never_a_guess():
    adapter = FutuPaperAdapter()
    funds = [{"us_cash": "100", "buying_power": "250"}]
    assert adapter.use_buying_power is False and adapter.buy_budget(funds) == Decimal("100")
    adapter.use_buying_power = True
    assert adapter.buy_budget(funds) == Decimal("250")
    for unknown in ([], funds * 2, [{"us_cash": "100"}], [{"us_cash": "100", "buying_power": None}], [{"us_cash": "100", "buying_power": "N/A"}],
                    [{"us_cash": "100", "buying_power": "much"}]):
        assert adapter.buy_budget(unknown) is None
    adapter.use_buying_power = "yes"                                    # anything but True is off
    assert adapter.buy_budget(funds) == Decimal("100")


def test_the_switch_is_changed_like_the_numbers_and_only_true_or_false_is_taken(tmp_path):
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(limits().to_dict()), encoding="utf-8")
    assert limits_file.parse_assignments(["use_margin=on"]) == {"use_margin": True}
    assert limits_file.parse_assignments(["use_margin=off", "max_quantity_per_order=5"]) == {"use_margin": False, "max_quantity_per_order": 5}
    with pytest.raises(limits_file.LimitsError):
        limits_file.parse_assignments(["use_margin=maybe"])
    assert limits_file.change(path, {"use_margin": True})["use_margin"] is True and limits_file.load(path).use_margin is True
    assert "use_margin" not in limits_file.change(path, {"use_margin": False}) and "use_margin" not in json.loads(path.read_text(encoding="utf-8"))
    for wrong in ("on", 1, None):
        with pytest.raises(limits_file.LimitsError):
            limits_file.change(path, {"use_margin": wrong})
    with pytest.raises(OrderError):
        limits(use_margin="on")


def test_the_panel_shows_the_switch_and_says_what_it_does():
    static = Path(limits_file.__file__).with_name("ui_static")
    page, script = (static / "index.html").read_text(encoding="utf-8"), (static / "app.js").read_text(encoding="utf-8")
    assert 'name="use_margin"' in page and "a loss can then be larger than your cash" in page
    assert 'limits.use_margin = form.use_margin.value === "on"' in script and "亏损可能超过你的现金" in script
