"""Offline-only: runtime -> real VeighNa gateway -> CLI adapter -> fake CLI process."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import runpy

import pytest

from trading_system.cli_paper_exec import CliPaperAdapter, OfficialCliContext
from trading_system.paper_gateway import PaperGatewaySession
from trading_system.runtime import RuntimeConfig, TradingRuntime
from trading_system.veighna_bridge import BridgeError

HELPERS = runpy.run_path(str(Path(__file__).with_name("test_execution_runtime.py")))
FAKE = runpy.run_path(str(Path(__file__).with_name("test_cli_paper_exec.py")))
ACCOUNT, META, STATUS = FAKE["ACCOUNT"], FAKE["META"], FAKE["STATUS"]
TRADE_GRANT = {**STATUS, "permissions": {"quote": True, "trade": True}}


@contextmanager
def system(tmp_path, *, mode="CONFIRM_BEFORE_SEND", manage=True, clock=None, max_shares=1, policy=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    exe = tmp_path / "moomoo.exe"
    exe.write_bytes(b"offline placeholder, never executed")
    clock = clock or HELPERS["Clock"]()
    broker = FAKE["FakeBroker"]()
    context = OfficialCliContext(exe, ACCOUNT, runner=broker, clock=clock)
    if policy is not None:
        max_shares = policy.max_quantity_per_order
    adapter = CliPaperAdapter(context, account_metadata=META,
                              max_order_notional=float(policy.max_notional_per_order) if policy else 1000)
    config = RuntimeConfig(runtime_dir=tmp_path / "local-runtime", symbols=("NVDA",), automation_mode=mode,
                           execution_environment="BROKER_PAPER", paper_account_id=ACCOUNT, manage_order_expiry=manage,
                           policy=policy)
    with TradingRuntime(config, market_source=HELPERS["Source"](), clock=clock, market_state=HELPERS["market_state"],
                        next_capture_at=lambda now: now + timedelta(minutes=5), paper_adapter=adapter,
                        quote_provider=HELPERS["quotes"]) as runtime:
        runtime.heartbeat()                     # stands in for a running watch loop
        runtime.bind_paper_adapter(adapter)
        with PaperGatewaySession(tmp_path / "veighna", adapter, clock=clock, max_shares=max_shares) as session:
            runtime.order_dispatcher = session
            yield runtime, adapter, broker, session, clock


def confirm_one(runtime):
    runtime.heartbeat()
    proposal_id = runtime.capture_once()["proposal_id"]
    return proposal_id, runtime.confirm(proposal_id)["proposal_status"]


def intent_status(runtime):
    return [row["status"] for row in runtime.db.execute("SELECT status FROM intents")]


def at_close_window(clock):
    clock.value = clock.value.replace(hour=19, minute=56, second=10)      # the helper session closes at 20:00


def test_confirmed_proposal_reaches_the_fake_cli_as_one_exact_limit_order(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        assert adapter.expiry_managed_by_system is True           # set by the runtime, not by the test
        proposal_id, status = confirm_one(runtime)
        assert status == "DISPATCHED" and session.route_count == 1
        client_id = runtime.db.execute("SELECT id FROM intents").fetchone()[0]
        assert broker.writes() == [("sim", "order", "buy", "US.NVDA", "1", "--account", ACCOUNT, "--market", "US",
                                    "--type", "limit", "--price", "100", "--session", "RTH", "--text", client_id)]
        assert runtime.confirm(proposal_id)["proposal_status"] == "DISPATCHED" and len(broker.writes()) == 1
        # The hand-placed working order in the fake account neither blocked this nor was touched.
        assert set(adapter.orders) == {"7001"}
        broker.fill("7001", 1, "99.5")
        assert runtime.reconcile()["status"] in {"RECONCILED", "RECONCILIATION_PENDING"}
        runtime.reconcile()
        assert runtime.status()["counts"]["executions"] == 1 and len(session.main.get_all_trades()) == 1


def test_without_the_close_job_no_order_is_sent_and_nothing_is_left_unknown(tmp_path):
    with system(tmp_path, manage=False) as (runtime, adapter, broker, session, clock):
        assert adapter.expiry_managed_by_system is False
        _, status = confirm_one(runtime)
        assert status == "NOT_SENT" and broker.writes() == [] and intent_status(runtime) == ["NOT_SENT"]
        assert runtime.status()["unresolved_intents"] == 0
        assert runtime.close_of_day()["status"] == "EXPIRY_NOT_MANAGED"


def test_a_command_that_never_started_is_not_sent_in_the_journal_and_the_next_signal_can_trade(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        proposal_id = runtime.capture_once()["proposal_id"]
        runtime.reconcile()
        # Pass every grant check up to the one immediately before the order command.
        original = broker.__call__
        seen = {"buy_next": False}
        def flaky(argv, timeout):
            args = tuple(argv[1:-2])
            if args == ("auth", "status") and seen["buy_next"]:
                seen["buy_next"] = False
                return 0, json.dumps(TRADE_GRANT).encode()
            return original(argv, timeout)
        adapter._cli._reader._run = flaky
        real_persist = runtime.persist_adapter_state
        def persist(state, **kwargs):
            real_persist(state, **kwargs)
            if any(intent["status"] == "SUBMITTING" for intent in state["intents"].values()):
                seen["buy_next"] = True
        runtime.persist_adapter_state = persist
        assert runtime.confirm(proposal_id)["proposal_status"] == "NOT_SENT"
        assert broker.writes() == [] and intent_status(runtime) == ["NOT_SENT"]
        adapter._cli._reader._run = original
        clock.value += timedelta(minutes=5)
        _, status = confirm_one(runtime)
        assert status == "DISPATCHED" and len(broker.writes()) == 1


def test_close_of_day_cancels_own_orders_writes_one_report_and_leaves_manual_orders_alone(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        confirm_one(runtime)
        assert runtime.close_of_day()["status"] == "NOT_IN_CLOSE_WINDOW" and len(broker.writes()) == 1
        at_close_window(clock)
        result = runtime.close_of_day()
        assert result["status"] == "CLOSE_OF_DAY_DONE" and result["cancelled_orders"] == 1
        assert [write[2] for write in broker.writes()] == ["buy", "cancel"] and broker.writes()[1][3] == "7001"
        assert "撤掉了 1 张未成交订单" in result["report"] and "买入 NVDA 1 股，已成交 0 股" in result["report"]
        assert next(order for order in broker.orders if order["order_id"] == "5001")["status"] == 2   # manual order untouched
        report_file = runtime.runtime_dir / "reports" / "close-2024-03-11.txt"
        assert report_file.read_text(encoding="utf-8").startswith("2024-03-11 收盘前系统撤掉了 1 张")
        again = runtime.close_of_day()
        assert again["status"] == "CLOSE_OF_DAY_DONE" and len(broker.writes()) == 2
        reports = runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='DAILY_CANCEL_REPORT'").fetchone()[0]
        assert reports == 1 and ACCOUNT not in result["report"] and "7001" not in result["report"]


def test_a_day_with_nothing_to_cancel_still_gets_its_report(tmp_path):
    clock = HELPERS["Clock"]()
    at_close_window(clock)
    with system(tmp_path, clock=clock) as (runtime, adapter, broker, session, _):
        result = runtime.close_of_day()
        assert result["status"] == "CLOSE_OF_DAY_DONE" and result["cancelled_orders"] == 0
        assert "没有需要撤掉的未成交订单" in result["report"] and broker.writes() == []
        assert (runtime.runtime_dir / "reports" / "close-2024-03-11.txt").exists()


def test_no_new_order_is_sent_once_the_close_window_has_started(tmp_path):
    clock = HELPERS["Clock"]()
    at_close_window(clock)
    with system(tmp_path, clock=clock, mode="AUTO_EXECUTE") as (runtime, adapter, broker, session, _):
        result = runtime.capture_once()
        assert result["proposal_status"] == "RISK_BLOCKED" and broker.writes() == []
        assert runtime.status()["counts"]["intents"] == 0


def test_a_cancel_that_never_started_is_retried_by_the_next_close_run_and_reported_until_confirmed(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        confirm_one(runtime)
        at_close_window(clock)
        state = {"block": True}
        # Make the grant check fail exactly when the cancel command is about to run.
        real_modify = adapter._cli.modify_order
        def modify(**kwargs):
            if state["block"]:
                broker.status_queue = [TRADE_GRANT]
            return real_modify(**kwargs)
        adapter._cli.modify_order = modify
        first = runtime.close_of_day()
        assert first["status"] == "CLOSE_OF_DAY_PENDING" and first["unconfirmed_cancels"] == 1
        assert "撤单尚未完成" in first["report"] and "尚未确认结束" in first["report"]
        assert "没有需要撤掉" not in first["report"] and [write[2] for write in broker.writes()] == ["buy"]
        state["block"] = False
        second = runtime.close_of_day()
        assert second["status"] == "CLOSE_OF_DAY_DONE" and [write[2] for write in broker.writes()] == ["buy", "cancel"]
        stored = json.loads(runtime.db.execute("SELECT payload FROM broker_states").fetchone()[0])
        assert stored["cancel_intents"]["7001"]["attempt"] == 2
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='DAILY_CANCEL_REPORT'").fetchone()[0] == 2


def test_a_cancel_confirmed_only_after_the_close_still_corrects_the_days_report(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        confirm_one(runtime)
        at_close_window(clock)
        broker.async_cancel = True
        pending = runtime.close_of_day()
        assert pending["status"] == "CLOSE_OF_DAY_PENDING" and "撤单尚未完成" in pending["report"]
        clock.value = clock.value.replace(hour=20, minute=0, second=30)       # the session has closed
        broker.complete_cancels()
        done = runtime.close_of_day()
        assert done["status"] == "CLOSE_OF_DAY_DONE" and done["date"] == "2024-03-11"
        assert "撤掉了 1 张未成交订单" in done["report"] and "尚未" not in done["report"]
        text = (runtime.runtime_dir / "reports" / "close-2024-03-11.txt").read_text(encoding="utf-8")
        assert text.startswith("2024-03-11 收盘前系统撤掉了 1 张")
        assert runtime.close_of_day()["status"] == "NOT_IN_CLOSE_WINDOW"       # the day is final: nothing more to do
        assert [write[2] for write in broker.writes()] == ["buy", "cancel"]
        assert runtime.status()["order_expiry"]["last_report"] == {"date": "2024-03-11", "final": True,
            "cancelled_orders": 1, "unconfirmed_cancels": 0, "unknown_outcomes": 0, "stale_orders": 0}


def test_an_order_with_unknown_outcome_is_never_reported_as_a_clean_day(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        runtime.heartbeat()
        proposal_id = runtime.capture_once()["proposal_id"]
        broker.fail_write = "timeout"                 # the order command ran, its outcome is not known
        assert runtime.confirm(proposal_id)["proposal_status"] == "SUBMISSION_UNKNOWN"
        broker.fail_write = None
        at_close_window(clock)
        result = runtime.close_of_day()
        assert result["status"] == "CLOSE_OF_DAY_PENDING" and result["unknown_outcomes"] == 1
        assert "下单结果不明" in result["report"] and "没有需要撤掉" not in result["report"]
        assert [write[2] for write in broker.writes()] == ["buy"]


def test_an_unknown_order_found_at_the_broker_is_bound_and_cancelled_by_the_close_job(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        runtime.heartbeat()
        proposal_id = runtime.capture_once()["proposal_id"]
        broker.fail_write = "lost"                    # created at the broker, the answer never arrived
        assert runtime.confirm(proposal_id)["proposal_status"] == "SUBMISSION_UNKNOWN"
        broker.fail_write = None
        at_close_window(clock)
        result = runtime.close_of_day()
        assert result["status"] == "CLOSE_OF_DAY_DONE" and result["cancelled_orders"] == 1
        assert [write[2] for write in broker.writes()] == ["buy", "cancel"]


def test_orders_are_refused_when_no_watch_loop_is_beating(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        proposal_id = runtime.capture_once()["proposal_id"]
        clock.value += timedelta(seconds=100)         # still inside the confirmation window
        runtime.db.execute("DELETE FROM leases WHERE name='watch'")
        assert runtime.status()["order_expiry"]["watch_loop_alive"] is False
        assert runtime.confirm(proposal_id)["proposal_status"] == "NOT_SENT" and broker.writes() == []


def test_watch_survives_another_command_holding_the_lease(tmp_path):
    with system(tmp_path, mode="AUTO_EXECUTE") as (runtime, adapter, broker, session, clock):
        expires = (clock() + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        runtime.db.execute("INSERT INTO leases VALUES('coordinator','another-process',?)", (expires,))
        outcomes = runtime.watch(max_cycles=1)
        assert outcomes[0]["status"] == "WATCH_STEP_SKIPPED"
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='WATCH_STEP_SKIPPED'").fetchone()[0] >= 1


@pytest.mark.parametrize("old,new,accepted", [
    ({"status": "ACKNOWLEDGED", "attempt": 1}, {"status": "RETRY_ALLOWED", "attempt": 1}, True),
    ({"status": "RETRY_ALLOWED", "attempt": 1}, {"status": "SUBMITTING", "attempt": 2}, True),
    ({"status": "SUBMITTING"}, {"status": "ACKNOWLEDGED"}, True),                       # legacy records, no attempt
    ({"status": "ACKNOWLEDGED", "attempt": 1}, {"status": "SUBMITTING", "attempt": 2}, False),   # not allowed to retry yet
    ({"status": "ACKNOWLEDGED", "attempt": 2}, {"status": "ACKNOWLEDGED", "attempt": 1}, False),
    ({"status": "SUBMISSION_UNKNOWN", "attempt": 1}, {"status": "ACKNOWLEDGED", "attempt": 1}, False),
    ({"status": "ACKNOWLEDGED", "attempt": 1}, None, False),                             # may not disappear
    ({"status": "ACKNOWLEDGED", "attempt": 1}, {"status": "DONE", "attempt": 1}, False),
    ({"status": "RETRY_ALLOWED", "attempt": 1}, {"status": "SUBMITTING", "attempt": "2"}, False)])
def test_cancel_records_never_disappear_or_move_backwards_in_the_journal(tmp_path, old, new, accepted):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        confirm_one(runtime)
        state = adapter.export_state()
        state["cancel_intents"] = {"7001": old}
        runtime.persist_adapter_state(state)
        state = json.loads(json.dumps(state))
        state["cancel_intents"] = {"7001": new} if new is not None else {}
        if accepted:
            runtime.persist_adapter_state(state)
        else:
            with pytest.raises(BridgeError, match="cancel intent cannot regress or disappear"):
                runtime.persist_adapter_state(state)


def test_a_confirmation_from_another_process_is_queued_and_used_once_by_the_watch_loop(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        runtime.heartbeat()
        proposal_id = runtime.capture_once()["proposal_id"]
        assert runtime.request_confirmation(proposal_id)["status"] == "CONFIRMATION_QUEUED"
        assert runtime.request_confirmation(proposal_id)["status"] == "CONFIRMATION_QUEUED"       # asking twice queues once
        assert broker.writes() == []
        runtime._process_confirmation_requests()
        assert runtime._proposal(proposal_id)["status"] == "DISPATCHED" and len(broker.writes()) == 1
        assert runtime.db.execute("SELECT COUNT(*) FROM confirm_requests").fetchone()[0] == 0
        runtime._process_confirmation_requests()
        assert len(broker.writes()) == 1
        assert runtime.request_confirmation(proposal_id)["status"] == "CONFIRMATION_REJECTED"    # no longer awaiting


def test_a_queued_confirmation_still_expires_and_needs_a_running_loop(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        runtime.heartbeat()
        proposal_id = runtime.capture_once()["proposal_id"]
        assert runtime.request_confirmation(proposal_id)["status"] == "CONFIRMATION_QUEUED"
        clock.value += timedelta(seconds=115)          # 125 seconds after the bar: too late
        runtime.heartbeat()
        runtime._process_confirmation_requests()
        assert runtime._proposal(proposal_id)["status"] == "EXPIRED" and broker.writes() == []
    with system(tmp_path / "second") as (runtime, adapter, broker, session, clock):
        proposal_id = runtime.capture_once()["proposal_id"]
        runtime.db.execute("DELETE FROM leases WHERE name='watch'")
        assert runtime.request_confirmation(proposal_id)["status"] == "CONFIRMATION_REJECTED"


def test_an_order_that_outlived_its_day_blocks_until_the_operator_resolves_it(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        confirm_one(runtime)
        client_id = runtime.db.execute("SELECT id FROM intents").fetchone()[0]
        assert runtime.resolve_missing(client_id)["status"] == "RESOLUTION_REJECTED"       # placed today: not allowed
        clock.value += timedelta(days=1)
        assert runtime.resolve_missing(client_id)["status"] == "RESOLUTION_REJECTED"       # next day but still listed
        broker.orders = [order for order in broker.orders if order["order_id"] != "7001"]   # gone from the list
        assert runtime.reconcile()["status"] == "RECONCILIATION_PENDING"
        _, blocked = confirm_one(runtime)
        assert blocked == "RISK_BLOCKED" and len(broker.writes()) == 1
        assert runtime.resolve_missing("I" + "f" * 40)["status"] == "RESOLUTION_REJECTED"  # not an order of this system
        resolved = runtime.resolve_missing(client_id)
        assert resolved["status"] == "MISSING_ORDER_RESOLVED" and resolved["final_status"] == "CANCELLED_ALL"
        assert resolved["still_blocked"] is False and resolved["recorded_fill_quantity"] == 0
        assert len(broker.writes()) == 1                                                    # nothing was sent to the broker
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='OPERATOR_RESOLVED_MISSING_ORDER'").fetchone()[0] == 1
        # Every attempt that reached the adapter is on record, including the refused one while the order was still listed.
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='OPERATOR_RESOLUTION_REQUESTED'").fetchone()[0] == 2
        clock.value += timedelta(minutes=5)
        _, status = confirm_one(runtime)
        assert status == "DISPATCHED" and len(broker.writes()) == 2
        # The order the operator wrote off shows up again: nothing is applied, and new orders stop.
        broker.orders.append({"order_id": "7001", "side": 1, "market": 2, "symbol": "NVDA", "order_type": 1, "status": 4,
            "qty": "1", "cum_qty": "1", "price": "100", "avg_fill_price": "100", "time_in_force": None,
            "order_trade_time_type": 1, "update_time": "1795000000000099", "text": client_id})
        assert runtime.reconcile()["status"] == "RECONCILIATION_PENDING"
        assert runtime.status()["counts"]["executions"] == 0
        assert adapter.orders["7001"]["reappeared_after_operator_resolution"] is True


def test_an_unknown_submission_from_an_earlier_day_can_be_declared_never_created(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        runtime.heartbeat()
        proposal_id = runtime.capture_once()["proposal_id"]
        broker.fail_write = "timeout"                 # the command ran; nothing was created, but that is not known
        assert runtime.confirm(proposal_id)["proposal_status"] == "SUBMISSION_UNKNOWN"
        broker.fail_write = None
        client_id = runtime.db.execute("SELECT id FROM intents").fetchone()[0]
        assert runtime.resolve_missing(client_id)["status"] == "RESOLUTION_REJECTED"       # same day: keep looking
        clock.value += timedelta(days=1)
        _, blocked = confirm_one(runtime)
        assert blocked == "BLOCKED_UNKNOWN"
        resolved = runtime.resolve_missing(client_id)
        assert resolved["status"] == "MISSING_ORDER_RESOLVED" and resolved["final_status"] == "NOT_SENT"
        assert resolved["kind"] == "unknown submission declared never created" and resolved["still_blocked"] is False
        assert runtime.status()["unresolved_intents"] == 0 and len(broker.writes()) == 1
        clock.value += timedelta(minutes=5)
        _, status = confirm_one(runtime)
        assert status == "DISPATCHED"


def test_a_confirmation_is_kept_while_the_lease_is_busy_and_used_afterwards(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        runtime.heartbeat()
        proposal_id = runtime.capture_once()["proposal_id"]
        runtime.request_confirmation(proposal_id)
        expires = (clock() + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        runtime.db.execute("INSERT INTO leases VALUES('coordinator','another-process',?)", (expires,))
        runtime._process_confirmation_requests()
        assert broker.writes() == [] and runtime.db.execute("SELECT COUNT(*) FROM confirm_requests").fetchone()[0] == 1
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='CONFIRMATION_DEFERRED'").fetchone()[0] == 1
        runtime.db.execute("DELETE FROM leases WHERE name='coordinator'")
        runtime._process_confirmation_requests()
        assert len(broker.writes()) == 1 and runtime.db.execute("SELECT COUNT(*) FROM confirm_requests").fetchone()[0] == 0


def test_a_heartbeat_for_another_account_or_from_a_loop_without_the_close_job_does_not_enable_orders(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        proposal_id = runtime.capture_once()["proposal_id"]
        runtime.db.execute("UPDATE leases SET owner='another-account' WHERE name='watch'")
        assert runtime.status()["order_expiry"]["watch_loop_alive"] is True       # some loop is beating
        assert runtime.confirm(proposal_id)["proposal_status"] == "NOT_SENT" and broker.writes() == []
    with system(tmp_path / "unmanaged", manage=False) as (runtime, adapter, broker, session, clock):
        assert runtime.heartbeat() is False
        assert runtime.db.execute("SELECT COUNT(*) FROM leases WHERE name='watch'").fetchone()[0] == 0


def test_watch_loop_runs_the_close_job(tmp_path):
    with system(tmp_path, mode="AUTO_EXECUTE") as (runtime, adapter, broker, session, clock):
        assert runtime.capture_once()["proposal_status"] == "DISPATCHED"
        at_close_window(clock)
        runtime.watch(max_cycles=1)
        assert runtime._watch_alive() is False            # a loop that has ended no longer vouches for the close job
        assert [write[2] for write in broker.writes()] == ["buy", "cancel"]
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='DAILY_CANCEL_REPORT'").fetchone()[0] == 1


def test_gateway_share_limit_is_explicit_and_defaults_to_one(tmp_path):
    with system(tmp_path, max_shares=5) as (runtime, adapter, broker, session, clock):
        runtime.reconcile()
        now = clock()
        receipt = session.submit_limit(client_id="I" + "d" * 40, symbol="NVDA", side="BUY", quantity=3, price=100,
                                       quote_at=now, as_of=now)
        assert receipt["order_id"] == "7001" and broker.writes()[0][4] == "3"
        with pytest.raises(BridgeError, match="share limit"):
            session.submit_limit(client_id="I" + "e" * 40, symbol="NVDA", side="BUY", quantity=6, price=100,
                                 quote_at=now, as_of=now)
        assert len(broker.writes()) == 1
    with pytest.raises(BridgeError, match="max_shares"):
        PaperGatewaySession(tmp_path / "other", adapter, max_shares=0)
