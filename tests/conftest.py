"""Offline acceptance: an accidental network connection is a test failure."""
import json
import socket

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Offline test attempted a network connection")
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)


@pytest.fixture(autouse=True)
def acceptance_folder(monkeypatch, tmp_path_factory):
    """Tests never touch the real per-user acceptance record.

    Each test gets its own folder, holding a record for the fake paper account
    used throughout the tests, as if paper-accept had passed for it.
    """
    from trading_system import cli_paper_exec
    if not hasattr(cli_paper_exec, "real_acceptance_dir"):
        cli_paper_exec.real_acceptance_dir = cli_paper_exec.acceptance_dir     # kept for the tests of the real function
    folder = tmp_path_factory.mktemp("acceptance")
    monkeypatch.setattr(cli_paper_exec, "acceptance_dir", lambda: folder)
    (folder / cli_paper_exec.ACCEPTANCE_FILE).write_text(json.dumps({
        "schema": 1, "status": "ACCEPTED", "backend": "CLI_sim_trade",
        "account_fingerprint": cli_paper_exec._account_fingerprint("9990001")}), encoding="utf-8")
    return folder
