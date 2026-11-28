"""Offline readiness report using installed distribution metadata only.

No SDK imports, configuration values, credential discovery, filesystem probes,
active journals, broker requests or remote project creation. Package metadata
is evidence of installation, never evidence of successful broker execution.
"""
from __future__ import annotations

from importlib import metadata
import os
import re
import sys


REQUIRED_DISTRIBUTIONS = {
    "numpy": "2.2.6",
    "pandas": "2.2.3",
    "exchange-calendars": "4.11.2",
    "cryptography": "50.0.2",
    "vnpy": "4.5.0",
    "moomoo-api": "10.12.7208",
}


def _distribution(name, expected):
    try:
        installed = metadata.version(name)
    except metadata.PackageNotFoundError:
        return {"required": expected, "installed": None, "status": "MISSING"}
    except Exception:
        # Exception messages can contain machine paths; report a fixed code.
        return {"required": expected, "installed": None, "status": "METADATA_UNAVAILABLE"}
    if not isinstance(installed, str) or not re.fullmatch(r"[A-Za-z0-9.!+_-]{1,64}", installed):
        return {"required": expected, "installed": None, "status": "METADATA_UNAVAILABLE"}
    return {"required": expected, "installed": installed,
            "status": "INSTALLED" if installed == expected else "VERSION_MISMATCH"}


def doctor():
    """Return safe local facts and explicitly unverified acceptance phases.

    Presence means only that an independent-project environment variable exists.
    Its value is never read or validated. ALPHA_* settings are never consulted.
    """
    dependencies = {name: _distribution(name, expected)
                    for name, expected in REQUIRED_DISTRIBUTIONS.items()}
    python_supported = sys.version_info[:2] == (3, 12)
    environment_ready = python_supported and all(
        item["status"] == "INSTALLED" for item in dependencies.values())
    return {
        "schema_version": 1,
        "check_kind": "OFFLINE_METADATA_ONLY",
        "status": "NOT_READY",
        "python": {
            "version": ".".join(str(part) for part in sys.version_info[:3]),
            "required": ">=3.12,<3.13",
            "status": "SUPPORTED" if python_supported else "UNSUPPORTED",
        },
        "dependencies": dependencies,
        "local_environment": {
            "status": "READY" if environment_ready else "NOT_READY",
            "sdk_imported": False,
            "package_metadata_is_broker_evidence": False,
        },
        "configuration": {
            "runtime_directory_env_present": "TRADING_RUNTIME_DIR" in os.environ,
            "paper_config_env_present": "TRADING_REST_PAPER_CONFIG" in os.environ,
            "market_cli_env_present": "TRADING_MOOMOO_CLI" in os.environ,
            "values_read": False,
            "paths_validated": False,
            "reference_project_settings": "IGNORED",
        },
        "authentication": {
            "status": "NOT_CONFIGURED",
            # Deliberately conservative. A future reviewed authorization release
            # must update both the factory gate and the acceptance evidence here.
            "server_paper_only_scope_verified": False,
            "reason": "Official zero-live-account authorization remains unverified; "
                      "operator confirmation and a local route guard cannot lift the factory gate.",
            "credentials_read": False,
            "broker_requests": 0,
        },
        "phases": {
            "offline_tests": "NOT_RUN_BY_DOCTOR",
            "signal_risk_order_cancel_reconciliation": "OFFLINE_TESTS_REQUIRED",
            "broker_paper_authentication": "UNVERIFIED",
            "broker_paper_read_only_reconciliation": "UNVERIFIED",
            "broker_paper_order_cancel_fill": "UNVERIFIED",
            "live_trading": "UNAVAILABLE",
        },
        "runtime": {"journal_opened": False, "directories_created": False,
                    "saved_policy_read": False},
        "remotes": {
            "github_repository": "PLANNED_NOT_CREATED",
            "hugging_face_space": "PLANNED_NOT_CREATED",
            "remote_status_checked": False,
        },
        "next_actions": [
            {"action": "Install the pinned independent project environment and run offline tests.",
             "documentation": "README.md"},
            {"action": "Verify the official zero-live authorization contract before credential access.",
             "documentation": "docs/AUTH_RESEARCH.md"},
            {"action": "After authentication, accept read-only US paper reconciliation, then fresh quotes, "
                       "DAY/RTH, order, cancel, cumulative fills and restart reconciliation separately.",
             "documentation": "SPEC.md"},
        ],
    }
