"""Offline-only: execution over the official CLI, against a fake process runner."""
from datetime import datetime, timedelta, timezone
import json
import subprocess

import pytest

from trading_system.cli_paper_exec import CliPaperAdapter, OfficialCliContext
from trading_system.cli_paper_read import CliReadError
from trading_system.veighna_bridge import BridgeError


AT = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)
ACCOUNT = "9990001"
META = {"account_id": ACCOUNT, "account_title": "US Margin Account [Paper Trading]", "account_type": 1, "market_id": 100}
STATUS = {"permissions": {"quote": True, "trade": False}, "quote_permissions": ["quote:read", "quote:write"],
          "token": {"expires_at": int(AT.timestamp()) + 3600}}
MANUAL_ORDER = {"order_id": "5001", "side": 1, "market": 2, "symbol": "TSLA", "order_type": 1, "status": 2,
                "qty": "9", "cum_qty": "0", "price": "50", "avg_fill_price": "0", "time_in_force": 1,
                "order_trade_time_type": 2, "update_time": "1795000000000000"}


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "moomoo.exe"
    path.write_bytes(b"offline placeholder, never executed")
    return path


class FakeBroker:
    """A tiny in-memory paper account behind the CLI command line."""

    def __init__(self):
        self.calls, self.events = [], []
        self.status = json.loads(json.dumps(STATUS))
        self.funds = {"balance": "100000", "hold": "0", "total_asset": "100000", "max_power_long": "200000"}
        self.positions = [{"symbol": "TSLA", "market": 100, "qty": "3", "qty_avbl": "3"}]   # held by hand
        self.orders = [dict(MANUAL_ORDER)]
        self.next_id, self.clock = 7001, 1795000000000001
        self.fail_write = None          # "timeout", "exit", "garbage", "lost" (created, answer lost)
        self.status_queue = []          # statuses returned by the next `auth status` calls, in order
        self.async_cancel = False       # acknowledge a cancel now, apply it only on complete_cancels()
        self.pending_cancels = []
        self.omit_empty = False         # as the real service does: an empty list is answered as {} without its key

    def __call__(self, argv, timeout):
        assert argv[-2:] == ["--format", "json"] and 0 < timeout <= 60
        args = tuple(argv[1:-2])
        self.calls.append(args)
        self.events.append("cli:" + " ".join(args[:3]))
        if args == ("auth", "status"):
            return self._ok(self.status_queue.pop(0) if self.status_queue else self.status)
        if args == ("sim", "account", "list"):
            return self._ok({"accounts": [META, {**META, "account_id": "5550001", "market_id": 1}]})
        if args[:3] == ("sim", "account", "funds"):
            return self._ok(self.funds)
        if args[:2] == ("sim", "position"):
            return self._ok({} if self.omit_empty and not self.positions else {"positions": self.positions})
        if args[:3] == ("sim", "order", "list"):
            return self._ok({} if self.omit_empty and not self.orders else {"orders": self.orders})
        if args[:2] == ("sim", "order") and args[2] in ("buy", "sell"):
            return self._place(args)
        if args[:3] == ("sim", "order", "cancel"):
            return self._cancel(args)
        raise AssertionError("unexpected offline CLI command")

    @staticmethod
    def _ok(value):
        return 0, json.dumps(value).encode()

    def _write_failure(self):
        if self.fail_write == "timeout":
            raise subprocess.TimeoutExpired("moomoo", 30)
        if self.fail_write == "exit":
            return 1, b'{"error":"PRIVATE"}'
        if self.fail_write == "garbage":
            return 0, b"not json"
        return None

    def _place(self, args):
        failed = self._write_failure()
        if failed is not None:
            return failed
        flags = dict(zip(args[5::2], args[6::2]))
        assert flags["--account"] == ACCOUNT and flags["--market"] == "US" and flags["--type"] == "limit"
        order_id = str(self.next_id)
        self.next_id += 1
        self.clock += 1
        self.orders.append({"order_id": order_id, "side": 1 if args[2] == "buy" else 2, "market": 2,
            "symbol": args[3][3:], "order_type": 1, "status": 2, "qty": args[4], "cum_qty": "0",
            "price": flags["--price"], "avg_fill_price": "0", "time_in_force": None, "order_trade_time_type": 1,
            "update_time": str(self.clock), "text": flags["--text"]})
        if self.fail_write == "lost":
            raise subprocess.TimeoutExpired("moomoo", 30)
        return self._ok({"order_id": order_id})

    def _cancel(self, args):
        failed = self._write_failure()
        if failed is not None:
            return failed
        self.pending_cancels.append(args[3])
        if not self.async_cancel:
            self.complete_cancels()
        return self._ok({"order_id": args[3]})

    def complete_cancels(self):
        for order in self.orders:
            if order["order_id"] in self.pending_cancels and order["status"] in (1, 2, 3):
                self.clock += 1
                order.update(status=5 if order["cum_qty"] == "0" else 7, update_time=str(self.clock))
        self.pending_cancels = []

    def fill(self, order_id, quantity, average):
        for order in self.orders:
            if order["order_id"] == order_id:
                self.clock += 1
                order.update(cum_qty=str(quantity), avg_fill_price=str(average), update_time=str(self.clock),
                             status=4 if str(quantity) == order["qty"] else 3)

    def writes(self):
        return [args for args in self.calls if args[:2] == ("sim", "order") and args[2] in ("buy", "sell", "cancel")]


def build(exe, broker=None, **kwargs):
    broker = broker or FakeBroker()
    saved = []
    def persist(state):
        saved.append(state)
        broker.events.append("persist:" + ",".join(sorted(intent["status"] for intent in state["intents"].values())))
    context = OfficialCliContext(exe, ACCOUNT, runner=broker, clock=lambda: AT)
    options = dict(account_metadata=META, persist_state=persist, expiry_managed_by_system=True, max_order_notional=1000)
    adapter = CliPaperAdapter(context, **{**options, **kwargs})
    return adapter, broker, saved


def submit(adapter, client_id="I" + "a" * 40, **changes):
    values = dict(client_id=client_id, symbol="NVDA", side="BUY", quantity=3, price=100, quote_at=AT, as_of=AT)
    return adapter.submit_limit(**{**values, **changes})


def test_limit_buy_sends_one_exact_command_after_the_intent_is_saved(exe):
    adapter, broker, saved = build(exe)
    assert adapter.backend == "CLI_sim_trade" and adapter.status == "READY"
    adapter.reconcile()
    before = len(broker.events)
    intent = submit(adapter)
    assert intent["status"] in {"SUBMITTED", "WAITING_SUBMIT", "ACKNOWLEDGED"} and intent["order_id"] == "7001"
    assert broker.writes() == [("sim", "order", "buy", "US.NVDA", "3", "--account", ACCOUNT, "--market", "US",
                                "--type", "limit", "--price", "100", "--session", "RTH", "--text", "I" + "a" * 40)]
    after = broker.events[before:]
    assert after.index("persist:SUBMITTING") < after.index("cli:sim order buy")
    assert after[after.index("cli:sim order buy") - 1] == "cli:auth status"        # grant re-checked before the write
    assert submit(adapter)["order_id"] == "7001" and len(broker.writes()) == 1      # idempotent receipt, no second order


def test_fills_are_derived_from_cumulative_quantity_and_only_owned_shares_can_be_sold(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    submit(adapter)
    broker.fill("7001", 2, "99.5")
    first = adapter.reconcile()
    assert [(row["quantity"], row["price"]) for row in first["new_executions"]] == [(2, "99.5")]
    broker.fill("7001", 3, "99.6")
    adapter.reconcile()
    adapter.reconcile()
    assert adapter.owned_quantity("NVDA") == 3 and len(adapter.executions) == 2
    broker.positions.append({"symbol": "NVDA", "market": 100, "qty": "3", "qty_avbl": "3"})
    adapter.reconcile()
    with pytest.raises(BridgeError, match="only close shares bought by this system"):
        submit(adapter, client_id="I" + "b" * 40, side="SELL", quantity=4)
    sold = submit(adapter, client_id="I" + "c" * 40, side="SELL", quantity=3, price=101)
    assert sold["order_id"] == "7002" and broker.writes()[-1][2] == "sell"


def test_an_account_with_no_order_and_no_position_answers_empty_objects_and_still_trades(exe):
    broker = FakeBroker()
    broker.orders, broker.positions, broker.omit_empty = [], [], True
    adapter, broker, saved = build(exe, broker)
    first = adapter.reconcile()
    assert first["orders"] == [] and first["foreign_orders_ignored"] == 0 and first["positions_ignored"] == 0
    receipt = submit(adapter)
    assert receipt["order_id"] == "7001" and len(adapter.reconcile()["orders"]) == 1
    # Anything else without the key is still refused, not read as "nothing there".
    broker.orders, broker.omit_empty = [], False
    original = broker._ok
    broker._ok = lambda value: original({"error": "x"} if value == {"orders": []} else value)
    with pytest.raises(BridgeError):
        adapter.reconcile()


def test_manual_orders_and_positions_are_counted_but_never_adopted_or_sold(exe):
    adapter, broker, _ = build(exe)
    result = adapter.reconcile()
    assert result["foreign_orders_ignored"] == 1 and result["orders"] == []
    assert adapter.orders == {} and adapter.owned_quantity("TSLA") == 0
    with pytest.raises(BridgeError, match="manual positions are never sold"):
        submit(adapter, symbol="TSLA", side="SELL", quantity=1, price=50)
    assert broker.writes() == []
    submit(adapter)                                   # the manual working order does not block this system
    assert len(broker.writes()) == 1


def test_option_short_and_fractional_position_rows_are_left_out(exe):
    adapter, broker, _ = build(exe)
    broker.positions += [{"symbol": "AAPL261120C275000", "market": 100, "qty": "1", "qty_avbl": "1"},
                         {"symbol": "AMD", "market": 100, "qty": "-5", "qty_avbl": "-5"},
                         {"symbol": "MU", "market": 100, "qty": "1.5", "qty_avbl": "1.5"},
                         {"symbol": "SPY", "market": 2, "pstn_type": 1, "qty": "2", "qty_avbl": "2"}]
    result = adapter.reconcile()
    assert [row["code"] for row in result["positions"]] == ["US.TSLA"] and result["positions_ignored"] == 4


@pytest.mark.parametrize("status,code", [
    ({**STATUS, "permissions": {"quote": True, "trade": True}}, "TRADE_PERMISSION_PRESENT"),
    ({**STATUS, "token": {"scope": "quote:read accid:*"}}, "TRADE_OR_ACCOUNT_SCOPE_PRESENT")])
def test_a_token_with_trade_or_account_scope_is_refused_before_any_account_command(exe, status, code):
    adapter, broker, _ = build(exe)
    broker.status = status
    with pytest.raises(BridgeError):
        adapter.reconcile()
    assert broker.calls == [("auth", "status")]


TRADE_GRANT = {**STATUS, "permissions": {"quote": True, "trade": True}}


def test_a_bad_grant_at_submit_time_is_refused_before_anything_is_saved(exe):
    adapter, broker, saved = build(exe)
    adapter.reconcile()
    count = len(saved)
    broker.status = TRADE_GRANT
    with pytest.raises(BridgeError, match="nothing was sent"):
        submit(adapter)
    assert broker.writes() == [] and adapter.status == "READY" and adapter.intents == {} and len(saved) == count


def test_a_command_that_never_started_is_recorded_as_not_sent_and_does_not_block(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    broker.status_queue = [STATUS, TRADE_GRANT]      # passes the check before saving, fails just before the command
    with pytest.raises(BridgeError, match="was not sent"):
        submit(adapter)
    assert broker.writes() == [] and adapter.status == "READY"
    assert adapter.intents["I" + "a" * 40]["status"] == "NOT_SENT"
    adapter.reconcile()
    assert adapter.requires_reconciliation is False
    assert submit(adapter, client_id="I" + "b" * 40)["order_id"] == "7001"       # a new order is possible
    assert submit(adapter)["status"] == "NOT_SENT" and len(broker.writes()) == 1  # the old id is never resent


@pytest.mark.parametrize("changes", [{"client_id": "--type"}, {"client_id": "-x"}, {"quantity": 100000},
                                     {"price": 10000000}, {"price": "120.505"}])
def test_values_that_could_not_be_sent_exactly_are_refused_before_anything_is_saved(exe, changes):
    adapter, broker, saved = build(exe, max_order_notional=10 ** 9)
    broker.funds["balance"] = "99999999999"
    adapter.reconcile()
    count = len(saved)
    with pytest.raises(BridgeError):
        submit(adapter, **changes)
    assert broker.writes() == [] and adapter.intents == {} and len(saved) == count and adapter.status == "READY"


@pytest.mark.parametrize("price,text", [("120.50", "120.5"), (120.5, "120.5"), (100, "100"), ("0.1234", "0.1234")])
def test_the_price_on_the_command_line_equals_the_saved_price(exe, price, text):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    submit(adapter, price=price, quantity=1)
    assert broker.writes()[0][12] == text
    assert adapter.intents["I" + "a" * 40]["payload"]["price"] in {str(price), text, str(float(price))}


@pytest.mark.parametrize("failure", ["timeout", "exit", "garbage"])
def test_a_failed_write_is_unknown_never_retried_and_blocks_new_orders(exe, failure):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    broker.fail_write = failure
    with pytest.raises(BridgeError) as caught:
        submit(adapter)
    assert "PRIVATE" not in str(caught.value) and len(broker.writes()) == 1
    assert adapter.status == "SUBMISSION_UNKNOWN" and adapter.intents["I" + "a" * 40]["status"] == "SUBMISSION_UNKNOWN"
    broker.fail_write = None
    with pytest.raises(BridgeError, match="[Rr]econcile"):
        submit(adapter, client_id="I" + "b" * 40)
    assert len(broker.writes()) == 1
    assert adapter.reconcile()["status"] == "submission_unknown"      # nothing at the broker carries the remark


def test_an_order_created_but_unanswered_is_found_again_by_its_remark(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    broker.fail_write = "lost"
    with pytest.raises(BridgeError):
        submit(adapter)
    broker.fail_write = None
    result = adapter.reconcile()
    assert result["unknown_resolution"][0]["status"] == "bound_exact_unique_remark_and_economics"
    assert adapter.intents["I" + "a" * 40]["order_id"] == "7001" and adapter.status == "READY"
    assert len(broker.writes()) == 1


def test_restart_turns_a_saved_submitting_intent_into_unknown_without_resending(exe):
    adapter, broker, saved = build(exe)
    adapter.reconcile()
    broker.fail_write = "lost"
    with pytest.raises(BridgeError):
        submit(adapter)
    submitting = next(state for state in saved if any(i["status"] == "SUBMITTING" for i in state["intents"].values()))
    broker.fail_write = None
    restarted, _, _ = build(exe, broker, state=submitting)
    assert restarted.status == "SUBMISSION_UNKNOWN" and len(broker.writes()) == 1
    restarted.reconcile()
    assert restarted.intents["I" + "a" * 40]["order_id"] == "7001" and len(broker.writes()) == 1


def test_cancel_is_an_acknowledgement_until_a_query_shows_the_final_state(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    submit(adapter)
    broker.fill("7001", 1, "99")
    adapter.reconcile()
    adapter.reconcile()
    assert adapter.cancel("7001") == {"status": "CANCEL_PENDING", "order_id": "7001"}
    assert broker.writes()[-1] == ("sim", "order", "cancel", "7001", "--account", ACCOUNT, "--market", "US")
    assert adapter.cancel("7001")["status"] == "CANCEL_PENDING" and len(broker.writes()) == 2   # not sent twice
    adapter.reconcile()
    assert adapter.orders["7001"]["status"] == "CANCELLED_PART" and adapter.owned_quantity("NVDA") == 1
    with pytest.raises(BridgeError, match="matched order"):
        adapter.cancel("5001")                         # the manual order cannot be cancelled by this system


def test_a_cancel_that_never_started_can_be_attempted_again(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    submit(adapter)
    broker.status_queue = [TRADE_GRANT]
    with pytest.raises(BridgeError, match="may be attempted again"):
        adapter.cancel("7001")
    assert adapter.cancel_intents["7001"] == {"status": "RETRY_ALLOWED", "attempt": 1}
    assert [w[2] for w in broker.writes()] == ["buy"]
    assert adapter.cancel("7001")["status"] == "CANCEL_PENDING"
    assert [w[2] for w in broker.writes()] == ["buy", "cancel"]
    assert adapter.cancel_intents["7001"] == {"status": "ACKNOWLEDGED", "attempt": 2}   # the record never disappears


def test_a_cancel_with_unknown_outcome_is_rearmed_when_the_order_is_still_working(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    submit(adapter)
    broker.fail_write = "timeout"
    with pytest.raises(BridgeError, match="unknown"):
        adapter.cancel("7001")
    broker.fail_write = None
    assert adapter.cancel("7001")["status"] == "CANCEL_PENDING" and len(broker.writes()) == 2   # not blindly resent
    first = adapter.reconcile()                       # one query is not enough: a cancel takes time
    assert first["cancels_rearmed"] == 0 and adapter.cancel("7001")["status"] == "CANCEL_PENDING"
    assert len(broker.writes()) == 2
    result = adapter.reconcile()                      # still working in a second query
    assert result["cancels_rearmed"] == 1 and adapter.cancel_intents["7001"]["status"] == "RETRY_ALLOWED"
    adapter.cancel("7001")
    assert len(broker.writes()) == 3
    adapter.reconcile()
    assert adapter.orders["7001"]["status"] == "CANCELLED_ALL"


def test_cancel_attempts_are_capped_and_an_interrupted_cancel_becomes_unknown_on_restart(exe):
    adapter, broker, saved = build(exe)
    adapter.reconcile()
    submit(adapter)
    broker.async_cancel = True
    for _ in range(5):
        assert adapter.cancel("7001")["status"] == "CANCEL_PENDING"
        adapter.reconcile()
        adapter.reconcile()
    assert adapter.cancel_intents["7001"]["attempt"] == 5
    with pytest.raises(BridgeError, match="repeated attempts"):
        adapter.cancel("7001")
    assert [write[2] for write in broker.writes()].count("cancel") == 5
    interrupted = next(state for state in saved if state["cancel_intents"].get("7001", {}).get("status") == "SUBMITTING")
    restarted, _, _ = build(exe, broker, state=interrupted)
    assert restarted.cancel_intents["7001"]["status"] == "SUBMISSION_UNKNOWN"


def test_an_own_working_order_that_leaves_the_list_blocks_until_resolved(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    submit(adapter)
    adapter.reconcile()
    broker.orders = [dict(MANUAL_ORDER)]              # next day: the list no longer shows yesterday's order
    result = adapter.reconcile()
    assert result["status"] == "own_order_missing_from_list" and result["own_orders_missing_from_list"] == 1
    assert adapter.requires_reconciliation is True
    with pytest.raises(BridgeError, match="[Rr]econcile"):
        submit(adapter, client_id="I" + "b" * 40)
    assert len(broker.writes()) == 1


def test_foreign_orders_with_a_remark_are_not_parsed_adopted_or_able_to_break_reconciliation(exe):
    adapter, broker, _ = build(exe)
    broker.orders += [{**MANUAL_ORDER, "order_id": "5002", "text": "ts-probe-20261128", "status": 5},
                      {"order_id": "5003", "text": "hedge", "side": 3, "symbol": "AAPL261120C275000",
                       "order_type": 9, "status": 99, "qty": "x", "price": None}]
    result = adapter.reconcile()
    assert result["foreign_orders_ignored"] == 3 and result["orders"] == [] and adapter.orders == {}
    submit(adapter)
    assert adapter.reconcile()["foreign_orders_ignored"] == 3


def test_an_unfilled_own_order_may_have_no_average_but_a_filled_one_must(exe):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    submit(adapter)
    broker.orders[-1]["avg_fill_price"] = None
    assert adapter.reconcile()["status"] == "queried"
    broker.fill("7001", 1, "99")
    broker.orders[-1]["avg_fill_price"] = ""
    with pytest.raises(BridgeError, match="no average fill price"):
        adapter.reconcile()
    assert adapter.requires_reconciliation is True      # a failed reconcile never leaves the adapter trusted


def test_submit_is_refused_until_the_systems_own_expiry_job_is_declared_active(exe):
    adapter, broker, _ = build(exe, expiry_managed_by_system=False)
    adapter.reconcile()
    with pytest.raises(BridgeError, match="close-of-day cancel"):
        submit(adapter)
    assert broker.writes() == []
    with pytest.raises(BridgeError):
        build(exe, expiry_managed_by_system="yes")


@pytest.mark.parametrize("field,value", [("time_in_force", 1), ("time_in_force", 5), ("order_trade_time_type", 2)])
def test_missing_duration_is_recorded_and_a_wrong_duration_or_session_blocks_only_while_working(exe, field, value):
    adapter, broker, _ = build(exe)
    adapter.reconcile()
    submit(adapter)
    adapter.reconcile()
    assert adapter.orders["7001"]["time_in_force_raw"] is None and adapter.requires_reconciliation is False
    broker.orders[-1][field] = value
    broker.clock += 1
    broker.orders[-1]["update_time"] = str(broker.clock)
    result = adapter.reconcile()
    assert result["duration_or_session_violations"] == 1 and adapter.requires_reconciliation is True
    adapter.cancel("7001")
    adapter.reconcile()                                # once the order is final it no longer blocks
    assert adapter.orders["7001"]["status"] == "CANCELLED_ALL" and adapter.requires_reconciliation is False
    assert adapter.orders["7001"]["duration_or_session_violation"] is True      # still on record


@pytest.mark.parametrize("args", [
    ("sim", "order", "buy", "US.NVDA", "3", "--account", ACCOUNT, "--market", "US", "--type", "market",
     "--price", "100", "--session", "RTH", "--text", "abc"),
    ("sim", "order", "buy", "US.NVDA", "3", "--account", ACCOUNT, "--market", "US", "--type", "limit",
     "--price", "100", "--session", "EXTENDED", "--text", "abc"),
    ("sim", "order", "buy", "US.NVDA", "3", "--account", "5550001", "--market", "US", "--type", "limit",
     "--price", "100", "--session", "RTH", "--text", "abc"),
    ("sim", "order", "buy", "US.NVDA", "3", "--account", ACCOUNT, "--market", "HK", "--type", "limit",
     "--price", "100", "--session", "RTH", "--text", "abc"),
    ("sim", "order", "buy", "US.NVDA", "0", "--account", ACCOUNT, "--market", "US", "--type", "limit",
     "--price", "100", "--session", "RTH", "--text", "abc"),
    ("sim", "order", "buy", "NVDA", "3", "--account", ACCOUNT, "--market", "US", "--type", "limit",
     "--price", "100", "--session", "RTH", "--text", "abc"),
    ("sim", "order", "buy", "US.NVDA", "3", "--account", ACCOUNT, "--market", "US", "--type", "limit",
     "--price", "100", "--session", "RTH", "--text", "--type"),
    ("sim", "order", "buy", "US.NVDA", "3", "--account", ACCOUNT, "--market", "US", "--type", "limit",
     "--price", "-100", "--session", "RTH", "--text", "abc"),
    ("sim", "order", "buy", "US.NVDA", "3", "--account", ACCOUNT, "--market", "US"),
    ("sim", "order", "modify", "7001", "--account", ACCOUNT, "--market", "US"),
    ("sim", "order", "cancel", "7001", "--account", "5550001", "--market", "US"),
    ("sim", "account", "funds", "--account", "5550001"),
    ("order", "buy", "US.NVDA", "3"), ("auth", "login"), ("account", "list")])
def test_no_market_order_other_account_extended_session_or_live_command_can_be_built(exe, args):
    adapter, broker, _ = build(exe)
    reader = adapter.context._reader
    reader.verify_grant()
    with pytest.raises(CliReadError, match="CLI_COMMAND_REFUSED"):
        reader._json(*args)
    assert broker.calls == [("auth", "status")]


def test_construction_requires_the_exact_bound_us_paper_account(exe):
    broker = FakeBroker()
    context = OfficialCliContext(exe, ACCOUNT, runner=broker, clock=lambda: AT)
    assert context.account_row()["market_id"] == 100
    for metadata in ({**META, "account_id": "5550001"}, {**META, "market_id": 1}, {**META, "account_type": 2},
                     {**META, "broker_id": 3}, {**META, "trd_env": "REAL"}):
        with pytest.raises(BridgeError, match="exact personal US margin-paper"):
            CliPaperAdapter(context, account_metadata=metadata, persist_state=lambda state: None)
    assert CliPaperAdapter().status == "NOT_CONFIGURED"
    with pytest.raises(BridgeError):
        OfficialCliContext(exe, 9990001, runner=broker)
    with pytest.raises(BridgeError):
        OfficialCliContext("moomoo.exe", ACCOUNT, runner=broker)
