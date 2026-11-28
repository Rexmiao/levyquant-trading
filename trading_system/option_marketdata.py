"""Option chains and option quotes from the official moomoo CLI. Read-only market data.

Three commands and nothing else: ``option chain`` for the contracts of one
underlying, ``snapshot`` for the bid and ask of one contract, and ``quote`` for
the last price of the underlying. No account is read and no order command can
be built here. The sign-in is checked first, exactly as for stock quotes: it
must allow quotes and carry no trading permission and no account.

Shapes read from the real service on 2026-11-28 while the market was closed:
- ``option chain US.SPY`` returns {"option_chain": [...]}; each row has
  ``code``, ``stock_owner``, ``strike_price``, ``strike_time``, ``option_type``,
  ``lot_size``, ``option_standard_type``, ``index_option_type``, ``stock_type``.
- ``snapshot <code>`` returns {"snapshot_list": [row]} with ``bid_price``,
  ``ask_price``, ``last_price``, ``update_time`` in Unix milliseconds,
  ``option_valid``, ``option_type``, ``option_strike_price``,
  ``option_contract_multiplier`` and ``lot_size``.

Not known yet, and decisive for trading: whether ``update_time`` moves when the
bid or ask changes without a trade. If it only moves on trades, most contracts
will look stale under the five-second rule and stay blocked. Nothing here
weakens that rule; a quote that is not usable is returned as not usable, with
the reason, and never as a price to act on.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import math
import re
from zoneinfo import ZoneInfo

from .cli_paper_read import CliReadError, OfficialCliReader
from .marketdata import MarketDataError, _utc, market_state
from .options import INDEX_ROOTS, OptionContract
from .orders import OrderError
from .paper_oauth_read import OAuthReadError

MAX_CHAIN_DAYS = 31
MAX_CHAIN_ROWS = 20_000
MAX_QUOTE_AGE_SECONDS = 5
CLOCK_SKEW_SECONDS = 1
_NY = ZoneInfo("America/New_York")
_UNDERLYING = re.compile(r"[A-Z]{1,6}\Z")
_UNDERLYING_CODE = re.compile(r"US\.[A-Z]{1,6}\Z")
_OPTION_CODE = re.compile(r"US\.[A-Z]{1,6}[0-9]{6}[CP][1-9][0-9]{0,9}\Z")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_NOT_CONFIGURED = frozenset({"CLI_PATH_NOT_EXPLICIT", "CLI_PATH_REFUSED", "CLI_NOT_FOUND", "CLI_UNAVAILABLE",
    "TRADE_PERMISSION_PRESENT", "TRADE_OR_ACCOUNT_SCOPE_PRESENT", "UNEXPECTED_SCOPE", "CLI_STATUS_INVALID"})


class OptionDataError(Exception):
    """Static code only."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


class _OptionReader(OfficialCliReader):
    """The sign-in check plus three market-data commands. No account or order command can be built."""

    def _permitted(self, args):
        if args == ("auth", "status"):
            return True
        if len(args) == 7 and args[:2] == ("option", "chain") and (args[3], args[5]) == ("--start", "--end"):
            return bool(_UNDERLYING_CODE.fullmatch(args[2]) and _DATE.fullmatch(args[4]) and _DATE.fullmatch(args[6]))
        if len(args) == 2 and args[0] == "snapshot":
            return _OPTION_CODE.fullmatch(args[1]) is not None      # one contract per call until batches are measured
        if len(args) == 2 and args[0] == "quote":
            return _UNDERLYING_CODE.fullmatch(args[1]) is not None
        return False


def _price(value, *, zero):
    """A price from the service as an exact decimal. Booleans, text and non-finite numbers are refused."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not math.isfinite(value)):
        raise OptionDataError("INVALID_OPTION_QUOTE_FIELDS")
    if abs(value) > 1_000_000:                     # also keeps an absurdly long integer away from Decimal
        raise OptionDataError("INVALID_OPTION_QUOTE_FIELDS")
    price = Decimal(repr(value)) if isinstance(value, float) else Decimal(value)
    if price < 0 or (price == 0 and not zero) or price > 1_000_000:
        raise OptionDataError("INVALID_OPTION_QUOTE_FIELDS")
    return price


def _event(value):
    if type(value) is not int or not 946684800000 <= value <= 4102444800000:
        raise OptionDataError("INVALID_OPTION_QUOTE_FIELDS")
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc)


class OfficialCliOptionSource:
    source_name = "moomoo_official_cli_options"

    def __init__(self, executable, *, runner=None, clock=None, timeout=30):
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._executable, self._runner, self._timeout = executable, runner, timeout
        self._reader, self._grant, self._verified = None, {}, False

    def _fail(self, error):
        if error.code in _NOT_CONFIGURED:
            raise OptionDataError("QUOTE_NOT_CONFIGURED") from None
        if error.code == "CLI_COMMAND_FAILED" and self._grant.get("local_token_expired"):
            raise OptionDataError("QUOTE_TOKEN_EXPIRED") from None
        raise OptionDataError("QUOTE_REQUEST_TIMEOUT" if error.code == "CLI_TIMEOUT_NO_RETRY"
                              else "QUOTE_PROVIDER_REJECTED" if error.code == "CLI_COMMAND_FAILED"
                              else "INVALID_OPTION_DATA_RESPONSE") from None

    def check_token(self):
        """The sign-in must allow quotes and nothing that touches an account."""
        self._verified = False                     # a check that fails must not be forgotten by a later read
        try:
            if self._reader is None:
                self._reader = _OptionReader(self._executable, runner=self._runner, clock=self.clock, timeout=self._timeout)
            self._grant = self._reader.verify_grant()
        except (CliReadError, OAuthReadError) as error:
            self._fail(error)
        if self._grant["quote_permission"] is not True:
            raise OptionDataError("QUOTE_NOT_CONFIGURED")
        self._verified = True
        return {"scopes": self._grant["scopes"], "trade_permission": False,
                "local_token_expired": self._grant["local_token_expired"]}

    def _call(self, *args, expect=dict):
        if not self._verified:
            self.check_token()
        try:
            return self._reader._json(*args, expect=expect)
        except (CliReadError, OAuthReadError) as error:
            self._fail(error)

    # ---- the chain ---------------------------------------------------------------------------------

    def read_chain(self, underlying, start, end):
        """Every standard contract of one underlying expiring from ``start`` to ``end`` (both included).

        A row that contradicts itself, names another underlying, falls outside
        the requested dates, appears twice or is an index option fails the
        whole read: a chain that cannot be trusted in one place is not used in
        another. Non-standard contracts (adjusted after a split, for example)
        are counted and left out.
        """
        if not isinstance(underlying, str) or not _UNDERLYING.fullmatch(underlying):
            raise OptionDataError("INVALID_UNDERLYING")
        if underlying in INDEX_ROOTS:
            raise OptionDataError("INDEX_OPTIONS_NOT_SUPPORTED")
        if type(start) is not date or type(end) is not date or not timedelta(0) <= end - start <= timedelta(days=MAX_CHAIN_DAYS):
            raise OptionDataError("INVALID_CHAIN_WINDOW")
        payload = self._call("option", "chain", "US." + underlying, "--start", start.isoformat(), "--end", end.isoformat())
        rows = payload.get("option_chain")
        if not isinstance(rows, list) or len(rows) > MAX_CHAIN_ROWS:
            raise OptionDataError("INVALID_OPTION_DATA_RESPONSE")
        contracts, skipped, set_aside = {}, 0, set()
        for row in rows:
            try:
                contract = OptionContract.from_chain_row(row)
            except OrderError as error:
                if error.code == "NON_STANDARD_CONTRACT":
                    # Left out and counted, but it must still be a row of this chain, seen once.
                    code = row.get("code")
                    if row.get("stock_owner") != "US." + underlying or not isinstance(code, str) or code in set_aside:
                        raise OptionDataError("CHAIN_ROW_INVALID") from None
                    set_aside.add(code)
                    skipped += 1
                    continue
                raise OptionDataError("INDEX_OPTIONS_NOT_SUPPORTED" if error.code == "INDEX_OPTIONS_NOT_SUPPORTED"
                                      else "CHAIN_ROW_INVALID") from None
            if contract.underlying != underlying:
                raise OptionDataError("CHAIN_UNDERLYING_MISMATCH")
            if not start <= contract.expiry <= end:
                raise OptionDataError("CHAIN_EXPIRY_OUTSIDE_REQUEST")
            if contract.code in contracts:
                raise OptionDataError("CHAIN_DUPLICATE_CONTRACT")
            contracts[contract.code] = contract
        ordered = tuple(sorted(contracts.values(), key=lambda item: (item.expiry, item.strike, item.right)))
        digest = hashlib.sha256(json.dumps(sorted(contracts), separators=(",", ":")).encode("ascii")).hexdigest()
        return {"underlying": underlying, "start": start, "end": end, "contracts": ordered, "rows": len(rows),
                "skipped_non_standard": skipped, "contracts_sha256": digest}

    # ---- one contract's bid and ask ----------------------------------------------------------------

    def read_quote(self, contract):
        """Bid and ask of one contract, with the service's own time, and whether they may be acted on.

        ``usable`` is true only inside the regular session, with a quote
        younger than five seconds when the answer arrived, a bid above zero and
        an ask not below the bid. Otherwise ``reason`` says why not. The prices
        are returned either way, for display; a caller that trades must look at
        ``usable``.
        """
        if not isinstance(contract, OptionContract):
            raise OptionDataError("INVALID_CONTRACT")
        payload = self._call("snapshot", contract.code)
        try:
            observed = _utc(self.clock())
            state = market_state(observed)
        except MarketDataError as error:           # the calendar or the clock, not the quote
            raise OptionDataError(error.code) from None
        rows = payload.get("snapshot_list")
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise OptionDataError("INVALID_OPTION_DATA_RESPONSE")
        row = rows[0]
        # The answer must be about this very contract, in every field that identifies it.
        if row.get("code") != contract.code or row.get("option_valid") is not True or row.get("option_type") != contract.right:
            raise OptionDataError("QUOTE_CONTRACT_MISMATCH")
        if _price(row.get("option_strike_price"), zero=False) != contract.strike:
            raise OptionDataError("QUOTE_CONTRACT_MISMATCH")
        if row.get("option_contract_multiplier") != contract.multiplier or row.get("lot_size") != contract.multiplier:
            raise OptionDataError("QUOTE_CONTRACT_MISMATCH")
        if isinstance(row.get("option_contract_multiplier"), bool) or isinstance(row.get("lot_size"), bool):
            raise OptionDataError("QUOTE_CONTRACT_MISMATCH")
        bid, ask = _price(row.get("bid_price"), zero=True), _price(row.get("ask_price"), zero=True)
        last = _price(row["last_price"], zero=True) if row.get("last_price") is not None else None
        event = _event(row.get("update_time"))
        age = (observed - event).total_seconds()
        in_session = bool(state["market_is_open"]) and _utc(state["session_open"]) <= event < _utc(state["session_close"])
        reason = None
        if not state["market_is_open"]:
            reason = "MARKET_CLOSED"
        elif not in_session:
            reason = "QUOTE_FROM_OUTSIDE_THE_SESSION"
        elif age >= MAX_QUOTE_AGE_SECONDS:
            reason = "STALE_QUOTE"
        elif age < -CLOCK_SKEW_SECONDS:
            reason = "QUOTE_FROM_THE_FUTURE"
        elif bid <= 0:
            reason = "NO_BID"
        elif ask < bid:
            reason = "ASK_BELOW_BID"
        return {"contract": contract, "bid": bid, "ask": ask, "last": last, "event_time": event, "observed_at": observed,
                "age_seconds": age, "in_session": in_session, "usable": reason is None, "reason": reason,
                "open_interest": row.get("option_open_interest") if type(row.get("option_open_interest")) is int else None,
                "source": self.source_name, "execution_guarantee": False}

    def read_underlying_price(self, underlying):
        """Last price of the underlying and its time, for choosing a strike. Not a price to trade on."""
        if not isinstance(underlying, str) or not _UNDERLYING.fullmatch(underlying):
            raise OptionDataError("INVALID_UNDERLYING")
        rows = self._call("quote", "US." + underlying, expect=list)
        if len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get("code") != "US." + underlying:
            raise OptionDataError("INVALID_OPTION_DATA_RESPONSE")
        return {"price": _price(rows[0].get("last_price"), zero=False), "event_time": _event(rows[0].get("data_time"))}


def nearest_the_money(contracts, price, *, right="CALL"):
    """The contract of the earliest expiry whose strike is closest to ``price`` (the lower strike on a tie)."""
    candidates = [item for item in contracts if item.right == right]
    if not candidates:
        raise OptionDataError("NO_CONTRACT_IN_CHAIN")
    first_expiry = min(item.expiry for item in candidates)
    return min((item for item in candidates if item.expiry == first_expiry), key=lambda item: (abs(item.strike - price), item.strike))


def option_check(executable, *, underlying, days_from=7, days_to=21, runner=None, clock=None):
    """Read-only look at real option data for one underlying. No ledger entry, no account, no order.

    Reads the chain for expiries ``days_from`` to ``days_to`` days ahead, takes
    the call nearest the money in the earliest of them, and reads its bid and
    ask. The summary holds counts, the contract, prices and timings only.
    """
    source = OfficialCliOptionSource(executable, runner=runner, clock=clock)
    summary = {"status": "FAILED", "source": source.source_name, "underlying": underlying, "orders_submitted": False,
               "account_queries": False, "files_written": False}
    try:
        if type(days_from) is not int or type(days_to) is not int or not 0 <= days_from <= days_to <= 400:
            raise OptionDataError("INVALID_CHAIN_WINDOW")
        summary["token"] = source.check_token()
        today = _utc(source.clock()).astimezone(_NY).date()
        started = _utc(source.clock())
        chain = source.read_chain(underlying, today + timedelta(days=days_from), today + timedelta(days=days_to))
        chain_seconds = (_utc(source.clock()) - started).total_seconds()
        contracts = chain["contracts"]
        expiries = sorted({item.expiry for item in contracts})
        summary["chain"] = {"window": [chain["start"].isoformat(), chain["end"].isoformat()], "rows": chain["rows"],
                            "standard_contracts": len(contracts), "skipped_non_standard": chain["skipped_non_standard"],
                            "calls": sum(item.right == "CALL" for item in contracts), "puts": sum(item.right == "PUT" for item in contracts),
                            "expiries": [item.isoformat() for item in expiries[:20]], "contracts_sha256": chain["contracts_sha256"],
                            "seconds": round(chain_seconds, 3)}
        if not contracts:
            summary.update(status="CHAIN_READ_NO_CONTRACTS")
            return summary
        price = source.read_underlying_price(underlying)
        contract = nearest_the_money(contracts, price["price"])
        started = _utc(source.clock())
        quote = source.read_quote(contract)
        mid = (quote["bid"] + quote["ask"]) / 2
        summary["underlying_last"] = {"price": format(price["price"], "f"), "event_time": price["event_time"].isoformat()}
        summary["contract"] = {"code": contract.code, "text": contract.describe(), "days_to_expiry": contract.days_to_expiry(today)}
        summary["quote"] = {"bid": format(quote["bid"], "f"), "ask": format(quote["ask"], "f"),
                            "last": None if quote["last"] is None else format(quote["last"], "f"),
                            "spread_fraction": None if mid <= 0 else round(float((quote["ask"] - quote["bid"]) / mid), 4),
                            "event_time": quote["event_time"].isoformat(), "age_seconds": round(quote["age_seconds"], 3),
                            "in_session": quote["in_session"], "usable_for_an_order": quote["usable"], "why_not": quote["reason"],
                            "open_interest": quote["open_interest"],
                            "seconds": round((_utc(source.clock()) - started).total_seconds(), 3)}
        summary["status"] = "OPTION_DATA_READ"
    except (OptionDataError, MarketDataError) as error:
        summary.update(status="FAILED", code=error.code)
    return summary
