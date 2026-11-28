"""Doctor reports metadata without activating credentials, storage or brokers."""
import builtins
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from urllib import request

import pytest

from trading_system import diagnostics


@pytest.fixture
def installed_environment(monkeypatch):
    monkeypatch.setattr(diagnostics.metadata, "version",
                        lambda name: diagnostics.REQUIRED_DISTRIBUTIONS[name])
    monkeypatch.setattr(diagnostics.sys, "version_info", (3, 12, 7))


def test_doctor_distinguishes_local_installation_from_real_acceptance(installed_environment):
    report = diagnostics.doctor()
    assert report["local_environment"]["status"] == "READY"
    assert report["status"] == "NOT_READY"
    assert report["authentication"]["status"] == "NOT_CONFIGURED"
    assert report["phases"]["offline_tests"] == "NOT_RUN_BY_DOCTOR"
    assert report["phases"]["broker_paper_order_cancel_fill"] == "UNVERIFIED"
    assert report["phases"]["live_trading"] == "UNAVAILABLE"
    assert all(value["documentation"] for value in report["next_actions"])
    assert report["remotes"]["remote_status_checked"] is False
    assert report["remotes"]["github_repository"] == "PLANNED_NOT_CREATED"


def test_missing_required_package_cannot_pass_local_readiness(installed_environment, monkeypatch):
    def installed(name):
        if name == "vnpy":
            raise diagnostics.metadata.PackageNotFoundError(name)
        return diagnostics.REQUIRED_DISTRIBUTIONS[name]
    monkeypatch.setattr(diagnostics.metadata, "version", installed)
    report = diagnostics.doctor()
    assert report["dependencies"]["vnpy"]["status"] == "MISSING"
    assert report["local_environment"]["status"] == "NOT_READY"


def test_dependency_drift_and_unsupported_python_cannot_pass(installed_environment, monkeypatch):
    monkeypatch.setattr(diagnostics.metadata, "version", lambda name: "999.0")
    monkeypatch.setattr(diagnostics.sys, "version_info", (3, 13, 1))
    report = diagnostics.doctor()
    assert report["python"]["status"] == "UNSUPPORTED"
    assert report["local_environment"]["status"] == "NOT_READY"
    assert all(row["status"] == "VERSION_MISMATCH" for row in report["dependencies"].values())


def test_metadata_failure_does_not_leak_private_exception(installed_environment, monkeypatch):
    def unavailable(name):
        raise OSError("PRIVATE_ACCOUNT_PATH_OR_SECRET")
    monkeypatch.setattr(diagnostics.metadata, "version", unavailable)
    report = diagnostics.doctor()
    assert report["local_environment"]["status"] == "NOT_READY"
    assert "PRIVATE" not in json.dumps(report)
    assert all(row["status"] == "METADATA_UNAVAILABLE" for row in report["dependencies"].values())


def test_only_independent_env_presence_is_consulted_without_values(installed_environment, monkeypatch):
    expected = {"TRADING_RUNTIME_DIR", "TRADING_REST_PAPER_CONFIG", "TRADING_MOOMOO_CLI"}
    seen = []
    class PresenceOnlyEnvironment:
        def __contains__(self, name):
            seen.append(name)
            assert name in expected
            return True
        def get(self, *args, **kwargs):
            pytest.fail("Environment contents must not be read")
        def __getitem__(self, name):
            pytest.fail("Environment contents must not be read")
    with monkeypatch.context() as context:
        context.setattr(diagnostics.os, "environ", PresenceOnlyEnvironment())
        report = diagnostics.doctor()
    assert set(seen) == expected
    assert report["configuration"]["paper_config_env_present"] is True
    assert report["configuration"]["values_read"] is False


def test_reference_project_environment_is_ignored(installed_environment, monkeypatch):
    monkeypatch.setattr(diagnostics.os, "environ", {
        "ALPHA_RUNTIME_DIR": "PRIVATE_ALPHA_RUNTIME",
        "ALPHA_REST_PAPER_CONFIG": "PRIVATE_ALPHA_CONFIG",
        "ALPHA_MOOMOO_CLI": "PRIVATE_ALPHA_CLI",
    })
    report = diagnostics.doctor()
    assert report["configuration"]["runtime_directory_env_present"] is False
    assert report["configuration"]["paper_config_env_present"] is False
    assert report["configuration"]["market_cli_env_present"] is False
    assert "PRIVATE_ALPHA" not in json.dumps(report)


def test_doctor_opens_no_credentials_files_storage_processes_or_network(
        installed_environment, monkeypatch):
    # Metadata is injected; all remaining I/O would be an unexpected activation.
    def forbidden(*args, **kwargs):
        pytest.fail("Offline doctor activated I/O")
    imports = []
    original_import = builtins.__import__
    def guarded_import(name, *args, **kwargs):
        imports.append(name)
        if name.split(".")[0] in {"vnpy", "moomoo", "futu"}:
            pytest.fail("Doctor imported a broker/framework SDK")
        return original_import(name, *args, **kwargs)
    with monkeypatch.context() as context:
        for attr in ("open", "read_bytes", "read_text", "mkdir", "exists", "is_file", "is_dir"):
            context.setattr(Path, attr, forbidden)
        context.setattr(builtins, "open", forbidden)
        context.setattr(socket, "socket", forbidden)
        context.setattr(socket, "create_connection", forbidden)
        context.setattr(sqlite3, "connect", forbidden)
        context.setattr(request, "urlopen", forbidden)
        context.setattr(subprocess, "run", forbidden)
        context.setattr(subprocess, "Popen", forbidden)
        context.setattr(builtins, "__import__", guarded_import)
        report = diagnostics.doctor()
    assert report["runtime"] == {"journal_opened": False, "directories_created": False,
                                 "saved_policy_read": False}
    assert report["authentication"]["broker_requests"] == 0
    assert report["local_environment"]["sdk_imported"] is False


def test_doctor_auth_claim_matches_closed_release_gate():
    from trading_system.rest_transport import SERVER_PAPER_ONLY_SCOPE_VERIFIED
    assert SERVER_PAPER_ONLY_SCOPE_VERIFIED is False
    assert diagnostics.doctor()["authentication"]["server_paper_only_scope_verified"] is False
