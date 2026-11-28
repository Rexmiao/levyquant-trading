"""Runnable lifecycle exercises actual engines while external I/O is forbidden."""
import json
from pathlib import Path
import socket
from urllib import request

import pytest

from trading_system import demo


def test_offline_demo_real_framework_lifecycle_never_uses_network_or_credentials(tmp_path, monkeypatch):
    from trading_system import rest_transport
    cwd = Path.cwd()
    uncreated = tmp_path / "must-not-be-used"
    monkeypatch.setenv("TRADING_RUNTIME_DIR", str(uncreated))
    monkeypatch.setenv("TRADING_REST_PAPER_CONFIG", str(uncreated / "private.json"))
    temporary_directories = []
    original_temporary_directory = demo.TemporaryDirectory
    def recorded_temporary_directory(*args, **kwargs):
        item = original_temporary_directory(*args, **kwargs)
        temporary_directories.append(Path(item.name))
        return item
    monkeypatch.setattr(demo, "TemporaryDirectory", recorded_temporary_directory)
    def forbidden(*args, **kwargs):
        pytest.fail("Offline lifecycle attempted network, credentials or production factory")
    with monkeypatch.context() as guard:
        # Dependency imports may perform a local IPv6 capability probe; block
        # connections and outbound traffic while permitting socket allocation.
        for operation in ("connect", "connect_ex", "send", "sendall", "sendto"):
            guard.setattr(socket.socket, operation, forbidden)
        guard.setattr(socket, "create_connection", forbidden)
        guard.setattr(request, "urlopen", forbidden)
        guard.setattr(request.OpenerDirector, "open", forbidden)
        guard.setattr(rest_transport, "_private_bytes", forbidden)
        guard.setattr(rest_transport, "build_rest_paper_adapter", forbidden)
        guard.setattr(rest_transport.RestHttpClient, "__call__", forbidden)
        result = demo.run_demo()
    assert result["scenario"] == "OFFLINE_FAKE_BROKER" and result["status"] == "PASS_OFFLINE"
    assert result["real_broker_requests"] == 0 and result["broker_acceptance"] == "UNVERIFIED"
    assert result["counts"] == {"signals": 3, "order_routes": 2, "cancel_routes": 1,
        "fake_order_posts": 2, "fake_cancel_posts": 1, "journal_executions": 1,
        "oms_orders_after_restart": 2, "oms_trades_after_restart": 1,
        "stale_quote_rejections": 1, "restart_new_posts": 0}
    assert all(result["checks"].values())
    assert Path.cwd() == cwd and not uncreated.exists()
    assert temporary_directories and all(not item.exists() for item in temporary_directories)
    public = json.dumps(result)
    assert "account_id" not in public and "client_id" not in public and "999000" not in public
    assert str(tmp_path) not in public and rest_transport.SERVER_PAPER_ONLY_SCOPE_VERIFIED is False


def test_demo_refuses_synced_temp_root_before_creating_any_runtime(monkeypatch):
    monkeypatch.setattr(demo, "gettempdir", lambda: r"D:\Dropbox\forbidden-demo")
    def forbidden(*args, **kwargs):
        pytest.fail("Synced temp root must be rejected before creating a runtime")
    monkeypatch.setattr(demo, "TemporaryDirectory", forbidden)
    with pytest.raises(ValueError, match="temporary_runtime_must_be_non_synced"):
        demo.run_demo()
