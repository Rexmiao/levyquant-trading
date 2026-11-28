"""Offline-only: evidence checklist, double gate and read-only order parsing."""
import json
from urllib.parse import urlsplit

import pytest

from trading_system import auth_contract, cli, rest_transport
from trading_system.paper_oauth_read import OAuthReadError

from test_paper_oauth_read import ACCOUNT, ACCOUNTS_PATH, AT, SECRET, FakeAPI, Response, token, transport


ORDER = {"order_id": "7001", "side": 1, "market": 2, "symbol": "NVDA", "order_type": 1, "status": 3,
         "qty": "1", "cum_qty": "0", "price": "123.45", "avg_fill_price": "0", "time_in_force": 0,
         "order_trade_time_type": 1, "text": "ts-client-1"}


class OrdersAPI(FakeAPI):
    def __init__(self, orders=()):
        super().__init__()
        self.orders = list(orders)

    def __call__(self, request, timeout):
        if urlsplit(request.full_url).path.endswith("/orders"):
            self.calls.append(request)
            return Response({"ret_code": 0, "data": {"orders": self.orders}}, url=request.full_url)
        return super().__call__(request, timeout)


def open_both_keys(monkeypatch):
    monkeypatch.setattr(rest_transport, "SERVER_PAPER_ONLY_SCOPE_VERIFIED", True)
    monkeypatch.setattr(auth_contract, "EVIDENCE",
                        tuple({**item, "status": auth_contract.VERIFIED} for item in auth_contract.EVIDENCE))


def test_production_checklist_is_closed_and_status_is_static():
    report = auth_contract.auth_status()
    assert report["status"] == "NOT_CONFIGURED" and report["broker_requests"] == 0
    assert report["factory_gate_open"] is False and report["evidence_complete"] is False
    assert set(report["missing_evidence"]) == {item["id"] for item in auth_contract.EVIDENCE}
    assert {"ZERO_LIVE_AUTHORIZATION_PATH", "SERVER_PAPER_ONLY_BOUNDARY", "REST_DAY_DEFAULT"} <= set(report["missing_evidence"])
    assert report["operator_overrides_accepted"] is False and report["live_account_selected"] is False
    # The report is a copy; mutating it cannot open the gate.
    for item in report["evidence"]:
        item["status"] = auth_contract.VERIFIED
    assert auth_contract.gate_open() is False


def test_environment_cannot_open_either_key(monkeypatch):
    for name in ("SERVER_PAPER_ONLY_SCOPE_VERIFIED", "TRADING_AUTH_VERIFIED", "TRADING_REST_PAPER_CONFIG"):
        monkeypatch.setenv(name, "true")
    assert auth_contract.gate_open() is False
    assert auth_contract.auth_status()["status"] == "NOT_CONFIGURED"


@pytest.mark.parametrize("key", ["factory", "evidence", "partial"])
def test_one_key_alone_never_calls_token_provider_or_network(monkeypatch, key):
    if key == "factory":
        monkeypatch.setattr(rest_transport, "SERVER_PAPER_ONLY_SCOPE_VERIFIED", True)
    elif key == "evidence":
        monkeypatch.setattr(auth_contract, "EVIDENCE",
                            tuple({**item, "status": auth_contract.VERIFIED} for item in auth_contract.EVIDENCE))
    else:
        open_both_keys(monkeypatch)
        rows = list(auth_contract.EVIDENCE)
        rows[-1] = {**rows[-1], "status": auth_contract.MISSING}
        monkeypatch.setattr(auth_contract, "EVIDENCE", tuple(rows))
    api, called = OrdersAPI(), []
    result = auth_contract.read_only_paper_discovery(lambda: called.append(1), opener=api, clock=lambda: AT)
    assert result["status"] == "NOT_CONFIGURED" and result["token_provider_called"] is False
    assert not called and not api.calls


def test_future_contract_fixture_reads_only_gets_and_exposes_no_identity(monkeypatch):
    open_both_keys(monkeypatch)
    api = OrdersAPI([ORDER, {**ORDER, "order_id": "7002", "time_in_force": None, "order_trade_time_type": None, "status": 2}])
    result = auth_contract.read_only_paper_discovery(lambda: token(), opener=api, clock=lambda: AT)
    assert result["status"] == "PAPER_READ_ONLY_RECONCILED" and result["persisted"] is False
    assert result["orders"]["time_in_force_counts"] == {"DAY": 1, "MISSING": 1}
    assert result["orders"]["missing_time_in_force_treated_as_day"] is False
    assert result["orders"]["observation_proves_rest_day_default"] is False
    assert result["selection"]["server_paper_only_binding_verified"] is False
    encoded = json.dumps(result)
    assert ACCOUNT not in encoded and SECRET not in encoded and "92345.12" not in encoded and "7001" not in encoded
    assert all(request.method == "GET" and request.data is None for request in api.calls)
    assert [urlsplit(request.full_url).path for request in api.calls] == [ACCOUNTS_PATH,
        f"/api/v1.0/sim-trade/{ACCOUNT}/cash-info", f"/api/v1.0/sim-trade/{ACCOUNT}/positions",
        f"/api/v1.0/sim-trade/{ACCOUNT}/orders"]
    assert api.calls[-1].full_url.endswith("orders?market=100")


def test_fixture_failure_returns_static_code_without_secret(monkeypatch):
    open_both_keys(monkeypatch)
    api = OrdersAPI()
    api.accounts = []
    result = auth_contract.read_only_paper_discovery(lambda: token(), opener=api, clock=lambda: AT)
    assert result == {"status": "FAILED", "code": "NO_US_PAPER_ACCOUNT", "actual_order_submissions": 0}


def test_today_orders_private_rows_and_public_counts():
    read, api = transport(OrdersAPI([ORDER, {**ORDER, "order_id": "7003", "time_in_force": 1, "status": 7, "cum_qty": "1"}]))
    result = read.read_today_orders(read.discover())
    assert [row["time_in_force"] for row in result.private_data["orders"]] == ["DAY", "GTC"]
    assert result.private_data["orders"][0]["session"] == "RTH_ONLY"
    assert result.public_summary["status_counts"] == {"PARTIALLY_FILLED": 1, "PARTIALLY_FILLED_CANCELLED": 1}
    assert result.public_summary["actual_order_submissions"] == 0 and "7001" not in json.dumps(result.public_summary)


@pytest.mark.parametrize("change,code", [
    ({"time_in_force": 2}, "UNSUPPORTED_ORDER_SCHEMA"), ({"time_in_force": "DAY"}, "UNSUPPORTED_ORDER_SCHEMA"),
    ({"time_in_force": True}, "UNSUPPORTED_ORDER_SCHEMA"), ({"status": 9}, "UNSUPPORTED_ORDER_SCHEMA"),
    ({"side": 0}, "UNSUPPORTED_ORDER_SCHEMA"), ({"order_trade_time_type": 5}, "UNSUPPORTED_ORDER_SCHEMA"),
    ({"symbol": "nvda"}, "UNSUPPORTED_ORDER_SCHEMA"), ({"order_id": 7001}, "INVALID_OR_DUPLICATE_ORDER_ID"),
    ({"cum_qty": "2"}, "INVALID_ORDER_QUANTITY"), ({"qty": None}, "INVALID_ORDER_QUANTITY"),
    ({"acc_id": "99999"}, "PAPER_IDENTITY_REJECTED")])
def test_malformed_or_foreign_order_rows_fail_closed(change, code):
    read, _ = transport(OrdersAPI([{**ORDER, **change}]))
    with pytest.raises(OAuthReadError, match=code):
        read.read_today_orders(read.discover())


def test_duplicate_order_ids_and_stale_selection_are_rejected():
    read, api = transport(OrdersAPI([ORDER, ORDER]))
    selection = read.discover()
    with pytest.raises(OAuthReadError, match="INVALID_OR_DUPLICATE_ORDER_ID"):
        read.read_today_orders(selection)
    other, _ = transport(OrdersAPI())
    with pytest.raises(OAuthReadError, match="PAPER_SELECTION_REQUIRED"):
        other.read_today_orders(selection)


@pytest.mark.parametrize("method,suffix,params", [("POST", "orders", {"market": 100}), ("GET", "orders", None),
    ("GET", "orders", {"market": 100, "status": 2}), ("GET", "orders/7001", {"market": 100}),
    ("DELETE", "orders", {"market": 100}), ("GET", "orders", {"market": True})])
def test_only_exact_order_list_get_is_routable_after_selection(method, suffix, params):
    read, api = transport(OrdersAPI())
    read.discover()
    before = len(api.calls)
    with pytest.raises(OAuthReadError, match="ROUTE_REFUSED"):
        read.request(method, f"https://webapi.moomoo.com/api/v1.0/sim-trade/{ACCOUNT}/{suffix}", params=params)
    assert len(api.calls) == before


def test_auth_status_cli_needs_no_runtime_credentials_or_network(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("auth-status activated a runtime, credential or network path")
    monkeypatch.setattr(cli, "TradingRuntime", forbidden)
    monkeypatch.setattr(rest_transport, "build_rest_paper_adapter", forbidden)
    monkeypatch.setattr(rest_transport, "_private_bytes", forbidden)
    assert cli.main(["auth-status"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "NOT_CONFIGURED" and report["credentials_read"] is False
    assert {row["id"]: row["status"] for row in report["components"]}["LOGIN_AND_DISCOVER_CLI"] == "NOT_IMPLEMENTED"
