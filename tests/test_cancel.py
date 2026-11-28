"""Owned cancellation through real VeighNa, using only a fake SDK boundary."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
import runpy

import pytest

from trading_system.cli import parser
from trading_system.paper_gateway import PaperGatewaySession


@contextmanager
def working_order(tmp_path):
    helpers = runpy.run_path(str(Path(__file__).with_name("test_execution_runtime.py")))
    sdk = runpy.run_path(str(Path(__file__).with_name("test_veighna_bridge.py")))
    adapter, context = sdk["configured"]()
    context.funds, context.positions = [{"us_cash": 10000, "total_assets": 10000}], []
    clock = helpers["Clock"]()
    with helpers["build"](tmp_path, adapter=adapter, clock=clock, symbols=("AAA",),
            mode="AUTO_EXECUTE", environment="BROKER_PAPER", quote_provider=helpers["quotes"]) as runtime:
        with PaperGatewaySession(tmp_path / "veighna", adapter, clock=clock) as session:
            runtime.order_dispatcher = session
            assert runtime.capture_once()["proposal_status"] == "DISPATCHED"
            client_id = runtime.db.execute("SELECT id FROM intents").fetchone()[0]
            context.order_rows = [{"order_id": "O1", "code": "US.AAA", "remark": client_id,
                "qty": 1, "price": 100, "trd_side": "BUY", "dealt_qty": 0, "dealt_avg_price": 0,
                "order_status": "SUBMITTED", "updated_time": "2024-03-11 10:05:12"}]
            yield runtime, adapter, context, session, clock, client_id


def test_cancel_works_when_paused_and_outside_rth_without_quote_or_new_order(tmp_path):
    with working_order(tmp_path) as (runtime, adapter, context, session, clock, client_id):
        runtime.pause()
        clock.value += timedelta(hours=12)
        runtime.quote_provider = lambda *_: pytest.fail("Cancelling must not request a quote")
        result = runtime.cancel(client_id)
        assert result["status"] == "CANCEL_PENDING" and result["cancel_status"] == "ACKNOWLEDGED"
        assert not result["cancelled"] and not result["final"] and not result["flattened"]
        assert session.cancel_route_count == 1
        assert sum(name == "place_order" for name, _ in context.calls) == 1
        assert sum(name == "modify_order" for name, _ in context.calls) == 1
        assert runtime.status()["counts"]["executions"] == 0
        state = json.loads(runtime.db.execute("SELECT payload FROM broker_states").fetchone()[0])
        assert state["cancel_intents"]["O1"]["status"] == "ACKNOWLEDGED"
        assert state["orders"]["O1"]["status"] == "SUBMITTED"
        assert runtime.cancel(client_id)["status"] == "CANCEL_PENDING"
        assert sum(name == "modify_order" for name, _ in context.calls) == 1


def test_fill_discovered_before_cancel_is_durable_and_never_cancelled_or_dropped(tmp_path):
    with working_order(tmp_path) as (runtime, adapter, context, session, clock, client_id):
        context.order_rows[0].update(dealt_qty=1, dealt_avg_price=100, order_status="FILLED_ALL")
        context.positions = [{"code": "US.AAA", "qty": 1, "can_sell_qty": 1}]
        result = runtime.cancel(client_id)
        assert result["status"] == "CANCEL_TERMINAL" and result["broker_order_status"] == "FILLED_ALL"
        assert result["cumulative_quantity"] == 1 and result["final"] and not result["cancelled"]
        assert not any(name == "modify_order" for name, _ in context.calls)
        assert runtime.status()["counts"]["executions"] == len(session.main.get_all_trades()) == 1
        assert runtime.cancel(client_id)["status"] == "CANCEL_TERMINAL"
        assert runtime.status()["counts"]["executions"] == len(session.main.get_all_trades()) == 1


def test_cancel_timeout_is_never_repeated_and_requires_broker_terminal_evidence(tmp_path):
    with working_order(tmp_path) as (runtime, adapter, context, session, clock, client_id):
        original = context.modify_order
        def timeout(**kwargs):
            original(**kwargs)
            raise TimeoutError("private broker response must not be echoed")
        context.modify_order = timeout
        result = runtime.cancel(client_id)
        assert result["status"] == "CANCEL_RECONCILIATION_REQUIRED" and not result["final"]
        assert "private broker" not in json.dumps(result)
        assert adapter.export_state()["cancel_intents"]["O1"]["status"] == "SUBMISSION_UNKNOWN"
        assert runtime.cancel(client_id)["status"] == "CANCEL_PENDING"
        assert sum(name == "modify_order" for name, _ in context.calls) == 1
        context.order_rows[0].update(order_status="CANCELLED_ALL", updated_time="2024-03-11 10:05:13")
        result = runtime.cancel(client_id)
        assert result["status"] == "CANCEL_TERMINAL" and result["cancelled"] and result["final"]
        assert sum(name == "modify_order" for name, _ in context.calls) == 1


@pytest.mark.parametrize("problem", ["manual", "account", "namespace", "economics", "unknown", "dispatcher"])
def test_ambiguous_unowned_or_wrong_account_cancel_never_calls_broker(tmp_path, problem):
    with working_order(tmp_path) as (runtime, adapter, context, session, clock, client_id):
        if problem == "manual":
            client_id = "not_a_system_intent"
        elif problem == "account":
            runtime.config = replace(runtime.config, paper_account_id=102)
        elif problem == "dispatcher":
            runtime.order_dispatcher = None
        elif problem in {"namespace", "economics"}:
            payload = json.loads(runtime.db.execute("SELECT payload FROM intents WHERE id=?", (client_id,)).fetchone()[0])
            payload["broker_namespace" if problem == "namespace" else "price"] = "other_account" if problem == "namespace" else 999
            runtime.db.execute("UPDATE intents SET payload=? WHERE id=?", (json.dumps(payload), client_id))
        elif problem == "unknown":
            state = adapter.export_state()
            state["intents"][client_id].update(order_id=None, status="SUBMISSION_UNKNOWN")
            state["orders"] = {}
            runtime.db.execute("UPDATE broker_states SET payload=?", (json.dumps(state),))
        before = deepcopy(context.calls)
        assert runtime.cancel(client_id)["status"] in {"CANCEL_REJECTED", "NOT_CONFIGURED"}
        assert context.calls == before


def test_cancel_cli_requires_a_specific_owned_client_id():
    args = parser().parse_args(["--environment", "BROKER_PAPER", "cancel", "owned_client_id"])
    assert args.command == "cancel" and args.client_id == "owned_client_id"
    with pytest.raises(SystemExit):
        parser().parse_args(["cancel"])
