"""Offline duration-contract and concurrent-cancel checks; no broker traffic."""
from copy import deepcopy
from pathlib import Path
import runpy
import threading

import pytest

from trading_system.rest_paper import RestPaperAdapter
from trading_system.veighna_bridge import BridgeError


def fixtures():
    return runpy.run_path(str(Path(__file__).with_name("test_rest_paper.py")))


def configured(*, verified=False, state=None):
    helpers = fixtures()
    fake, states = helpers["FakeRest"](), []
    adapter = RestPaperAdapter(fake, account_id=helpers["ACCOUNT"], account_metadata=helpers["META"],
        auth_confirmed=True, day_default_verified=verified, state=state,
        persist_state=lambda value: states.append(deepcopy(value)))
    return adapter, fake, states, helpers


def test_unverified_day_default_blocks_before_new_intent_persistence_or_post():
    adapter, fake, states, helpers = configured()
    adapter.reconcile()
    before, calls = len(states), len(fake.calls)
    with pytest.raises(BridgeError, match="DAY default is unverified"):
        helpers["submit"](adapter)
    assert len(states) == before and len(fake.calls) == calls and not adapter.intents


@pytest.mark.parametrize("raw,normalized", [(0, "DAY"), (1, "GTC"), (None, None), (True, None), ("0", None), (9, None)])
def test_order_duration_normalization_preserves_official_raw_value(raw, normalized):
    adapter, _, _, helpers = configured()
    mapped = adapter.context.order_row(helpers["order"](time_in_force=raw))
    assert mapped["time_in_force"] == normalized
    assert mapped["time_in_force_raw"] == raw
    assert type(mapped["time_in_force_raw"]) is type(raw)


@pytest.mark.parametrize("raw,normalized", [(1, "GTC"), (None, None)])
def test_duration_mismatch_preserves_fills_blocks_orders_and_survives_restore(raw, normalized):
    adapter, fake, states, helpers = configured(verified=True)
    adapter.reconcile()
    helpers["submit"](adapter)
    fake.orders = [helpers["order"](status=4, cum_qty="1", avg_fill_price="99.9", time_in_force=raw)]
    fake.positions = [{"symbol": "NVDA", "market": "US_STOCK", "pstn_type": "LONG", "qty": "1", "qty_avbl": "1"}]
    result = adapter.reconcile()
    assert adapter.requires_reconciliation and result["time_in_force_reconciliation_required"]
    assert len(adapter.executions) == 1 and adapter.orders["0099"]["cum_qty"] == 1
    assert states[-1]["orders"]["0099"]["time_in_force"] == normalized
    assert states[-1]["executions"][0]["source"] == "derived_from_order_cumulative"
    posts = sum(call[0] == "POST" for call in fake.calls)
    with pytest.raises(BridgeError, match="Reconcile"):
        helpers["submit"](adapter, client_id="sell_2", side="SELL")
    assert sum(call[0] == "POST" for call in fake.calls) == posts
    restored, second, _, _ = configured(verified=True, state=adapter.export_state())
    second.orders, second.positions = deepcopy(fake.orders), deepcopy(fake.positions)
    restored.reconcile()
    assert restored.requires_reconciliation and len(restored.executions) == 1


def test_identity_only_ack_is_pending_until_order_query_reports_day():
    adapter, fake, _, helpers = configured(verified=True)
    adapter.reconcile()
    receipt = helpers["submit"](adapter)
    assert adapter.requires_reconciliation
    assert adapter.orders["0099"]["time_in_force"] is None
    # An idempotent receipt read does not resend while duration is pending.
    assert helpers["submit"](adapter) == receipt
    assert sum(call[0] == "POST" for call in fake.calls) == 1
    fake.orders = [helpers["order"](time_in_force=0)]
    result = adapter.reconcile()
    assert not adapter.requires_reconciliation and not result["time_in_force_reconciliation_required"]
    assert adapter.orders["0099"]["time_in_force"] == "DAY"


def test_gtc_violation_stays_blocked_even_if_later_snapshot_reports_day():
    adapter, fake, _, helpers = configured(verified=True)
    adapter.reconcile()
    helpers["submit"](adapter)
    fake.orders = [helpers["order"](time_in_force=1)]
    adapter.reconcile()
    fake.orders = [helpers["order"](time_in_force=0, update_time="1710165601000000")]
    adapter.reconcile()
    assert adapter.orders["0099"]["time_in_force"] == "DAY"
    assert adapter.orders["0099"]["time_in_force_violation"] and adapter.requires_reconciliation


def test_concurrent_cancel_has_one_durable_intent_and_one_rpc():
    helpers = runpy.run_path(str(Path(__file__).with_name("test_veighna_bridge.py")))
    states = []
    adapter, context = helpers["configured"](persist_state=lambda value: states.append(deepcopy(value)))
    adapter.reconcile()
    helpers["submit"](adapter)
    entered, release = threading.Event(), threading.Event()
    original = context.modify_order
    def blocked(**kwargs):
        assert states[-1]["cancel_intents"]["O1"]["status"] == "SUBMITTING"
        entered.set()
        assert release.wait(5)
        return original(**kwargs)
    context.modify_order = blocked
    results, failures = [], []
    def cancel():
        try:
            results.append(adapter.cancel("O1"))
        except Exception as error:
            failures.append(error)
    first, second = threading.Thread(target=cancel), threading.Thread(target=cancel)
    first.start()
    try:
        assert entered.wait(5)
        second.start()
    finally:
        release.set()
        first.join(5)
        if second.ident is not None:
            second.join(5)
    assert not first.is_alive() and not second.is_alive() and not failures
    assert len(results) == 2 and all(result["status"] == "CANCEL_PENDING" for result in results)
    assert sum(name == "modify_order" for name, _ in context.calls) == 1
    assert states[-1]["cancel_intents"]["O1"]["status"] == "ACKNOWLEDGED"
