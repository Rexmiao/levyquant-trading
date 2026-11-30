"""Read-only US paper reconciliation through the official moomoo CLI.

Verified against the real service on 2026-11-27: a token that carries quote
scopes only, with no trading permission and no account, can list simulated
accounts and read the US paper account's cash, positions and today's orders.

This module never logs in, never reads or stores a token, and never writes an
order. It runs five fixed read commands and nothing else. Before any simulated
read it requires the CLI's own status to show no trading permission, so the
credential in use cannot read or trade a live account. A token with any trade
or account scope is refused rather than trusted to stay on paper routes.

It is a separate read path. It does not open the execution factory gate in
``rest_transport`` or the DAY-default gate, and nothing here can submit.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess

from .paper_oauth_read import (OAuthReadError, _account_id, _number, _rows, order_public_summary,
                               parse_order_rows)


MAX_OUTPUT_BYTES = 2 * 1024 * 1024
_ACCOUNT = re.compile(r"[0-9]{1,40}\Z")
_SYMBOL = re.compile(r"(?:US\.)?[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_OPTION = re.compile(r"(?:US\.)?[A-Z][A-Z0-9.]{0,63}\Z")
_SYNCED = ("dropbox", "onedrive", "google drive", "icloud", "box sync")
_FORBIDDEN_SCOPE = re.compile(r"(?:trade|accid):", re.IGNORECASE)


class CliReadError(ValueError):
    """Static code only: never CLI output, a path, an account ID or an amount."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _fail(code):
    raise CliReadError(code) from None


def validate_executable(path):
    """An explicit absolute moomoo.exe outside any synced folder."""
    if not isinstance(path, (str, Path)) or not str(path) or not Path(path).is_absolute():
        _fail("CLI_PATH_NOT_EXPLICIT")
    resolved = Path(path).resolve()
    if (resolved.name.casefold() not in {"moomoo.exe", "moomoo"}
            or any(name in part.casefold() for part in resolved.parts for name in _SYNCED)):
        _fail("CLI_PATH_REFUSED")
    if not resolved.is_file():
        _fail("CLI_NOT_FOUND")
    return resolved


def _allowed(args):
    """Exactly five read commands. No login, no order write, no live command."""
    if args in (("auth", "status"), ("sim", "account", "list")):
        return True
    if len(args) == 5 and args[:4] == ("sim", "account", "funds", "--account"):
        return _ACCOUNT.fullmatch(args[4]) is not None
    if len(args) in (6, 7) and args[-2:] == ("--market", "US") and args[-4] == "--account":
        return args[:-4] in (("sim", "position"), ("sim", "order", "list")) and _ACCOUNT.fullmatch(args[-3]) is not None
    return False


def _listed(data, key):
    """Rows of a position or order list. With nothing to list the real service answers an empty object without the key (seen 2026-11-30)."""
    return [] if data == {} else _rows(data, key)


class CliNotStarted(Exception):
    """The process could not be created at all, so the command did nothing."""


def _default_runner(argv, timeout):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   shell=False, creationflags=flags)
    except OSError:
        # Only a failure to create the process proves that nothing ran.
        raise CliNotStarted() from None
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
            process.communicate(timeout=5)
        except Exception:
            pass
        raise
    return process.returncode, output


def _scope_strings(node, depth=0):
    if depth > 8:
        _fail("CLI_STATUS_INVALID")
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _scope_strings(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            yield from _scope_strings(value, depth + 1)


class OfficialCliReader:
    def __init__(self, executable, *, runner=None, clock=None, timeout=30):
        self._exe = str(validate_executable(executable))
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 60:
            _fail("INVALID_TIMEOUT")
        self._timeout = timeout
        self._run = runner if runner is not None else _default_runner
        if not callable(self._run):
            _fail("INVALID_RUNNER")
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._grant = None
        self.commands = 0

    def _permitted(self, args):
        """Read-only here. The execution context overrides this with its own exact shapes."""
        return _allowed(args)

    def _json(self, *args, expect=dict):
        if not all(isinstance(arg, str) for arg in args) or not self._permitted(tuple(args)):
            _fail("CLI_COMMAND_REFUSED")
        if args != ("auth", "status") and self._grant is None:
            _fail("GRANT_NOT_VERIFIED")
        self.commands += 1
        try:
            code, output = self._run([self._exe, *args, "--format", "json"], self._timeout)
        except subprocess.TimeoutExpired:
            _fail("CLI_TIMEOUT_NO_RETRY")
        except CliNotStarted:
            _fail("CLI_UNAVAILABLE")
        except OSError:
            # The process existed; whatever it did is not known.
            _fail("CLI_COMMAND_FAILED")
        if type(code) is not int or not isinstance(output, bytes) or len(output) > MAX_OUTPUT_BYTES:
            _fail("CLI_OUTPUT_INVALID")
        if code != 0:
            _fail("CLI_COMMAND_FAILED")
        try:
            value = json.loads(output.decode("utf-8-sig"))
        except (ValueError, UnicodeError, RecursionError):
            _fail("CLI_OUTPUT_INVALID")
        if not isinstance(value, expect):
            _fail("CLI_OUTPUT_INVALID")
        return value

    def verify_grant(self):
        """Require a local token with no trading permission and no account scope."""
        status = self._json("auth", "status")
        permissions = status.get("permissions")
        if not isinstance(permissions, dict) or type(permissions.get("trade")) is not bool:
            _fail("CLI_STATUS_INVALID")
        if permissions["trade"] is not False:
            _fail("TRADE_PERMISSION_PRESENT")
        if any(_FORBIDDEN_SCOPE.search(text) for text in _scope_strings(status)):
            _fail("TRADE_OR_ACCOUNT_SCOPE_PRESENT")
        scopes = status.get("quote_permissions")
        if (not isinstance(scopes, list) or any(not isinstance(scope, str) for scope in scopes)
                or not set(scopes) <= {"quote:read", "quote:write"}):
            _fail("UNEXPECTED_SCOPE")
        token = status.get("token")
        expiry = token.get("expires_at") if isinstance(token, dict) else None
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None:
            _fail("INVALID_CLOCK")
        self._grant = {"trade_permission": False, "account_scope_present": False, "scopes": sorted(scopes),
                       "quote_permission": permissions.get("quote") is True,
                       "local_token_expired": type(expiry) is int and expiry <= now.timestamp(),
                       "source": "official CLI local status; not a server introspection"}
        return dict(self._grant)

    def discover(self):
        rows = _rows(self._json("sim", "account", "list"), "accounts")
        matches = [row for row in rows if type(row.get("market_id")) is int and row["market_id"] == 100
                   and type(row.get("account_type")) is int and row["account_type"] == 1]
        if not matches:
            _fail("NO_US_PAPER_ACCOUNT")
        if len(matches) != 1:
            _fail("AMBIGUOUS_US_PAPER_ACCOUNT")
        row = matches[0]
        if "broker_id" in row and (type(row["broker_id"]) is not int or row["broker_id"] != 0):
            _fail("PAPER_IDENTITY_REJECTED")
        if "trd_env" in row and row["trd_env"] != "SIMULATE":
            _fail("PAPER_IDENTITY_REJECTED")
        return _account_id(row.get("account_id")), {"paper_accounts_returned": len(rows),
            "matching_us_personal_accounts": 1, "market_id": 100, "account_type": 1,
            "broker_id_reported": "broker_id" in row}

    def read(self, account_id):
        raw_cash = self._json("sim", "account", "funds", "--account", account_id)
        cash = {key: _number(raw_cash.get(key), nonnegative=key in {"hold", "max_power_long"})
                for key in ("balance", "hold", "total_asset", "max_power_long")}
        cash["available_cash"] = (str(max(Decimal(0), Decimal(cash["balance"]) - Decimal(cash["hold"])))
                                  if cash["balance"] is not None and cash["hold"] is not None else None)
        positions = [self._position(row) for row in
                     _listed(self._json("sim", "position", "--account", account_id, "--market", "US"), "positions")]
        orders = parse_order_rows(
            _listed(self._json("sim", "order", "list", "--account", account_id, "--market", "US"), "orders"), account_id)
        return {"funds": cash, "positions": positions, "orders": orders}

    @staticmethod
    def _position(row):
        market, direction, symbol = row.get("market"), row.get("pstn_type"), row.get("symbol")
        # Observed CLI rows carry the account market 100 and no pstn_type; the
        # REST docs describe instrument market 2/3 with pstn_type 0/1.
        if type(market) is not int or market not in {100, 2, 3}:
            _fail("UNSUPPORTED_POSITION_SCHEMA")
        if direction is not None and (type(direction) is not int or direction not in {0, 1}):
            _fail("UNSUPPORTED_POSITION_SCHEMA")
        if not isinstance(symbol, str) or (_SYMBOL.fullmatch(symbol) is None and _OPTION.fullmatch(symbol) is None):
            _fail("UNSUPPORTED_POSITION_SCHEMA")
        quantity, available = _number(row.get("qty")), _number(row.get("qty_avbl"))
        if quantity is None or Decimal(quantity) != Decimal(quantity).to_integral_value():
            _fail("INVALID_POSITION_QUANTITY")
        if available is not None and (Decimal(available) != Decimal(available).to_integral_value()
                                      or abs(Decimal(available)) > abs(Decimal(quantity))):
            _fail("INVALID_POSITION_QUANTITY")
        short = direction == 1 or Decimal(quantity) < 0
        if direction == 0 and Decimal(quantity) < 0:
            _fail("INVALID_POSITION_QUANTITY")
        return {"symbol": symbol, "direction": "SHORT" if short else "LONG", "quantity": quantity,
                "available_quantity": available, "direction_source": "pstn_type" if direction is not None else "quantity_sign",
                "ownership": "pre-existing or manual; not adopted by this system",
                "quantity_policy": "provider value preserved; not an order-ready sellable quantity"}


def read_only_cli_discovery(executable, *, runner=None, clock=None, timeout=30):
    """Public summary only. Account ID, amounts, symbols and order IDs stay inside."""
    if not executable:
        return {"status": "NOT_CONFIGURED", "code": "CLI_PATH_NOT_EXPLICIT", "broker_requests": 0,
                "reason": "Pass --paper-cli or set TRADING_PAPER_CLI to the official moomoo CLI path."}
    reader = None
    try:
        reader = OfficialCliReader(executable, runner=runner, clock=clock, timeout=timeout)
        grant = reader.verify_grant()
        account_id, selection = reader.discover()
        data = reader.read(account_id)
    except (CliReadError, OAuthReadError) as error:
        return {"status": "FAILED", "code": error.code, "cli_commands": reader.commands if reader else 0,
                "actual_order_submissions": 0}
    cash, positions = data["funds"], data["positions"]
    from . import rest_transport
    return {
        "status": "PAPER_READ_ONLY_RECONCILED",
        "backend": "official_cli_read_only",
        "grant": grant,
        "selection": selection,
        "cash_fields_available": {key: value is not None for key, value in cash.items()},
        "position_rows": len(positions),
        "short_position_rows": sum(row["direction"] == "SHORT" for row in positions),
        "positions_adopted_by_system": 0,
        "orders": order_public_summary(data["orders"]),
        "cli_commands": reader.commands,
        "actual_order_submissions": 0,
        "persisted": False,
        "execution_gates": {"rest_factory_gate_open": rest_transport.SERVER_PAPER_ONLY_SCOPE_VERIFIED is True,
                            "day_default_verified": False, "opened_by_this_read": False},
        "identifiers_and_amounts_in_output": False,
    }


def configured_executable(argument=None):
    return argument or os.environ.get("TRADING_PAPER_CLI")
