"""Runnable offline lifecycle with the real VeighNa OMS and a fake REST broker.

This module never constructs a network transport or reads broker credentials.
Generated bars and fake server responses are demonstration fixtures, not broker
acceptance evidence. Its disposable SQLite journal lives outside synced folders.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from urllib.parse import urlsplit


_ACCOUNT = "999000"
_META = {"account_id": _ACCOUNT, "market_id": 100, "broker_id": 0, "account_type": 1}


def _release_temporary_logs(root):
    """Release only VeighNa log files owned by this disposable runtime."""
    loggers = [logging.getLogger(), *(value for value in logging.Logger.manager.loggerDict.values()
                                     if isinstance(value, logging.Logger))]
    for logger in loggers:
        for handler in list(logger.handlers):
            filename = getattr(handler, "baseFilename", None)
            if filename and Path(filename).resolve().is_relative_to(root):
                logger.removeHandler(handler)
                handler.close()


@contextmanager
def _temporary_runtime(temporary_root):
    with TemporaryDirectory(prefix="trading-system-offline-demo-", dir=temporary_root) as directory:
        root = Path(directory)
        try:
            yield root
        finally:
            # VeighNa's module logger can outlive MainEngine.close on Windows.
            _release_temporary_logs(root)


def _require(condition, name):
    if not condition:
        raise ValueError("OFFLINE_DEMO_CHECK_FAILED: " + name)
    return True


class _Clock:
    def __init__(self):
        self.value = datetime(2024, 3, 11, 14, 5, 10, tzinfo=timezone.utc)

    def __call__(self):
        return self.value


class _Source:
    def read_completed(self, symbols, as_of, runtime_dir):
        import pandas as pd
        from .marketdata import market_state
        state = market_state(as_of)
        rows = []
        for number, stamp in enumerate(pd.date_range(state["session_open"], state["expected_bar_end"],
                                                     freq="5min", inclusive="left")):
            for symbol in symbols:
                price = 100 + number
                rows.append([stamp, symbol, price, price + 1, price - 1, price + .5, 1000])
        return pd.DataFrame(rows, columns=["timestamp", "symbol", "open", "high", "low", "close", "volume"]), {
            "source": "OFFLINE_GENERATED_FIXTURE", "synthetic_test_fixture": True,
            "real_market_data": False,
        }


class _Quotes:
    age_seconds = 0

    def __call__(self, symbols, now):
        return {symbol: {"price": 100, "timestamp": now - timedelta(seconds=self.age_seconds)}
                for symbol in symbols}


class _FakeRest:
    """In-memory fixture behind the adapter's normal simulated-route guard."""
    def __init__(self, clock):
        self.clock = clock
        self.orders = {}
        self.calls = []
        self.filled_quantity = 0
        self.before_post = None

    def __call__(self, method, url, *, params, json, timeout):
        parts = urlsplit(url)
        prefix = f"/api/v1.0/sim-trade/{_ACCOUNT}/"
        _require(parts.scheme == "https" and parts.netloc == "webapi.moomoo.com"
                 and parts.path.startswith(prefix), "fake_transport_destination")
        resource = parts.path[len(prefix):]
        self.calls.append((method, resource))
        if method == "GET" and resource == "cash-info":
            data = {"balance": str(10000 - 100 * self.filled_quantity), "hold": "0",
                    "total_asset": "10000"}
        elif method == "GET" and resource == "positions":
            data = {"positions": [{"symbol": "AAA", "market": "US_STOCK", "pstn_type": "LONG",
                                    "qty": "1", "qty_avbl": "1"}] if self.filled_quantity else []}
        elif method == "GET" and resource == "orders":
            data = {"orders": list(self.orders.values())}
        elif method == "POST" and resource == "orders":
            _require(json["qty"] == "1" and json["order_type"] == 1 and json["order_side"] == 1
                     and json["order_trade_time_type"] == 1 and json["market"] == 100,
                     "one_share_rth_limit")
            if self.before_post:
                self.before_post("order", json["text"])
            order_id = str(len(self.orders) + 1)
            self.orders[order_id] = {
                "order_id": order_id, "side": 1, "market": 2, "symbol": "AAA", "order_type": 1,
                "status": 2, "qty": "1", "cum_qty": "0", "price": json["price"],
                "avg_fill_price": "0", "time_in_force": 0, "order_trade_time_type": 1,
                "text": json["text"], "update_time": self._stamp(),
            }
            data = {"order_id": order_id}
        elif method == "POST" and resource.endswith("/cancel"):
            order_id = resource.split("/")[1]
            _require(order_id in self.orders, "owned_cancel_fixture")
            if self.before_post:
                self.before_post("cancel", order_id)
            # The acknowledgement intentionally does not change order finality.
            data = {"order_id": order_id}
        else:
            raise ValueError("OFFLINE_DEMO_UNEXPECTED_FAKE_RESOURCE")
        return {"ret_code": 0, "data": deepcopy(data)}

    def _stamp(self):
        return str(int(self.clock().timestamp() * 1_000_000))

    def cancel_terminal(self, order_id):
        self.orders[order_id].update(status=5, update_time=self._stamp())

    def fill(self, order_id):
        self.filled_quantity = 1
        self.orders[order_id].update(status=4, cum_qty="1", avg_fill_price="100", update_time=self._stamp())

    def post_count(self):
        return sum(method == "POST" for method, resource in self.calls)


def run_demo():
    """Exercise submit/cancel/fill/dedup/restart with no broker connection.

    The fake adapter's DAY evidence applies only to these in-memory fixtures.
    It does not change the production factory's closed authorization/DAY gates.
    """
    from .marketdata import market_state, next_capture_at
    from .paper_gateway import PaperGatewaySession
    from .rest_paper import RestPaperAdapter
    from .runtime import RuntimeConfig, TradingRuntime

    temporary_root = Path(gettempdir()).resolve()
    _require(not any("dropbox" in part.casefold() for part in temporary_root.parts),
             "temporary_runtime_must_be_non_synced")
    clock, source, quotes = _Clock(), _Source(), _Quotes()
    broker = _FakeRest(clock)
    checks = {}
    durable_posts = {"order": 0, "cancel": 0}

    def new_adapter(state=None):
        return RestPaperAdapter(broker, account_id=_ACCOUNT, account_metadata=_META,
                                auth_confirmed=True, day_default_verified=True, state=state)

    with _temporary_runtime(temporary_root) as root:
        config = RuntimeConfig(runtime_dir=root / "runtime", symbols=("AAA",), benchmark="SPY",
                               automation_mode="AUTO_EXECUTE", execution_environment="BROKER_PAPER",
                               account_scope="offline_demo_only", paper_account_id=_ACCOUNT)

        def runtime_instance():
            return TradingRuntime(config, market_source=source, quote_provider=quotes,
                                  clock=clock, market_state=market_state, next_capture_at=next_capture_at)

        with runtime_instance() as runtime:
            adapter = new_adapter()
            runtime.bind_paper_adapter(adapter, quotes)

            def observe_durability(kind, identity):
                if kind == "order":
                    row = runtime.db.execute("SELECT status FROM intents WHERE id=?", (identity,)).fetchone()
                    saved = json.loads(runtime.db.execute("SELECT payload FROM broker_states").fetchone()[0])
                    _require(row and row["status"] == "SUBMITTING"
                             and saved["intents"][identity]["status"] == "SUBMITTING", "durable_order_before_rpc")
                else:
                    saved = json.loads(runtime.db.execute("SELECT payload FROM broker_states").fetchone()[0])
                    _require(saved["cancel_intents"][identity]["status"] == "SUBMITTING", "durable_cancel_before_rpc")
                durable_posts[kind] += 1

            broker.before_post = observe_durability
            with PaperGatewaySession(root / "gateway-first", adapter, clock=clock) as gateway:
                runtime.order_dispatcher = gateway
                first = runtime.capture_once()
                checks["signal_routes_through_mainengine"] = _require(
                    first.get("proposal_status") == "DISPATCHED" and gateway.route_count == 1, "first_dispatch")
                posts = broker.post_count()
                checks["same_bar_is_idempotent"] = _require(
                    runtime.capture_once()["status"] == "ALREADY_CAPTURED" and broker.post_count() == posts,
                    "same_bar_no_post")
                client_id = runtime.db.execute("SELECT id FROM intents").fetchone()[0]
                pending = runtime.cancel(client_id)
                checks["cancel_ack_is_pending"] = _require(
                    pending["status"] == "CANCEL_PENDING" and pending["final"] is False
                    and not adapter.executions and broker.orders["1"]["status"] == 2, "cancel_ack")
                clock.value += timedelta(seconds=1)
                broker.cancel_terminal("1")
                checks["cancel_terminal_reconciled"] = _require(
                    runtime.reconcile()["status"] == "RECONCILED"
                    and adapter.orders["1"]["status"] == "CANCELLED_ALL", "cancel_terminal")

                clock.value = clock.value.replace(minute=10, second=10)
                checks["next_signal_routes_second_order"] = _require(
                    runtime.capture_once().get("proposal_status") == "DISPATCHED"
                    and gateway.route_count == 2, "second_dispatch")
                clock.value += timedelta(seconds=1)
                broker.fill("2")
                checks["cumulative_fill_reconciled"] = _require(
                    runtime.reconcile()["status"] == "RECONCILED"
                    and runtime.status()["counts"]["executions"] == 1
                    and len(gateway.main.get_all_trades()) == 1, "fill_reconciliation")
                checks["duplicate_cumulative_fill_is_idempotent"] = _require(
                    runtime.reconcile()["status"] == "RECONCILED"
                    and len(adapter.executions) == len(gateway.main.get_all_trades()) == 1,
                    "duplicate_fill")
                clock.value = clock.value.replace(minute=15, second=10)
                quotes.age_seconds = 6
                posts = broker.post_count()
                checks["stale_quote_rejected_before_order"] = _require(
                    runtime.capture_once().get("proposal_status") == "RISK_BLOCKED"
                    and broker.post_count() == posts, "stale_quote_risk")
                routes, cancel_routes = gateway.route_count, gateway.cancel_route_count
                trade_id = gateway.main.get_all_trades()[0].vt_tradeid
                before_close_posts = broker.post_count()
            checks["close_does_not_cancel_or_submit"] = _require(
                broker.post_count() == before_close_posts, "close_side_effects")

        broker.before_post = None
        quotes.age_seconds = 0
        before_restart_posts = broker.post_count()
        with runtime_instance() as restored:
            durable_state = json.loads(restored.db.execute("SELECT payload FROM broker_states").fetchone()[0])
            adapter = new_adapter(durable_state)
            restored.bind_paper_adapter(adapter, quotes)
            with PaperGatewaySession(root / "gateway-restart", adapter, clock=clock) as gateway:
                restored.order_dispatcher = gateway
                checks["restart_reconstructs_journal_and_oms"] = _require(
                    len(gateway.main.get_all_orders()) == 2 and len(gateway.main.get_all_trades()) == 1
                    and gateway.main.get_all_trades()[0].vt_tradeid == trade_id, "restart_projection")
                checks["restart_reconciliation_does_not_resubmit"] = _require(
                    restored.reconcile()["status"] == "RECONCILED"
                    and restored.capture_once()["status"] == "ALREADY_CAPTURED"
                    and broker.post_count() == before_restart_posts and gateway.route_count == 0,
                    "restart_no_resubmit")
                counts = restored.status()["counts"]
                oms_orders = len(gateway.main.get_all_orders())
                oms_trades = len(gateway.main.get_all_trades())
                checks["restarted_execution_count_unchanged"] = _require(
                    counts["executions"] == oms_trades == 1, "restart_fill_dedup")

        checks["submit_and_cancel_durable_before_rpc"] = _require(
            durable_posts == {"order": 2, "cancel": 1}, "durable_post_counts")
        checks["restart_and_close_have_no_extra_posts"] = _require(
            broker.post_count() == before_restart_posts == 3, "final_post_count")

    return {
        "schema_version": 1, "scenario": "OFFLINE_FAKE_BROKER", "status": "PASS_OFFLINE",
        "real_broker_requests": 0, "broker_acceptance": "UNVERIFIED",
        "market_data": "GENERATED_FIXTURES", "framework": "VeighNa MainEngine + OmsEngine + BaseGateway",
        "order_path": "veighna_main_engine_paper_gateway",
        "counts": {"signals": counts["signals"], "order_routes": routes, "cancel_routes": cancel_routes,
                   "fake_order_posts": durable_posts["order"], "fake_cancel_posts": durable_posts["cancel"],
                   "journal_executions": counts["executions"], "oms_orders_after_restart": oms_orders,
                   "oms_trades_after_restart": oms_trades, "stale_quote_rejections": 1,
                   "restart_new_posts": broker.post_count() - before_restart_posts},
        "checks": checks, "temporary_runtime_removed": True,
    }


def main():
    print(json.dumps(run_demo(), ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
