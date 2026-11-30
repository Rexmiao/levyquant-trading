"""US paper execution through the official moomoo CLI: limit buy, limit sell, cancel.

This is the write side of the zero-live route: a sign-in with market-data
permissions only, no trading permission and no account. With it the paper
account could be read and simulated orders placed and cancelled (observed on
the real service on 2026-11-27/28 with the official CLI v0.6.0).

Status: ``cli.py`` constructs this adapter only through
``build_cli_paper_adapter``, which stays closed until ``paper-accept`` has
passed on this computer for the selected paper account. Accepted on the real
service so far: one limit buy placed, read back and cancelled. Fills, sells and
behaviour during a session are tested against a fake process runner only.

Safety properties:
- The grant is checked before an intent is saved and again before every
  command. A token that carries any trade permission or account scope is
  refused, so the credential in use can never read or trade a live account.
- Besides the read commands, exactly three write shapes can be built for
  stocks, and the same three for option contracts on the US_OPTION market: a
  simulated limit buy, a simulated limit sell, and a simulated cancel, each on
  the one bound paper account with every variable pattern-checked. The option
  shapes follow the design; no option order has been sent to the real service,
  and the adapter refuses option orders unless this account's option
  acceptance record exists. Only ``paper-accept-option`` writes it. The CLI's
  default order type is MARKET, so ``--type limit --price`` is always explicit.
  No argument can begin with a hyphen.
- One process per call, no shell, no retry. Once a write process has been
  started, a timeout, a non-zero exit or an unreadable answer is an unknown
  outcome: the order state machine records SUBMISSION_UNKNOWN and blocks until
  reconciliation. A failure before any process was started is recorded as
  NOT_SENT instead, because nothing can have reached the broker.
- An order is this system's only if its remark is one of this system's own
  client ids, or its order id is already bound. Everything else in the account
  (orders placed by hand, other tools, earlier probes) is counted and left
  alone, and positions this system did not open are never sold.

Order lifetime: the broker returns no usable duration for these orders, so the
adapter refuses to submit unless the caller states that this system's own
close-of-day cancel job is active (``expiry_managed_by_system=True``).

Known limitation: shares are fungible inside the account. "Owned" is the sum of
this system's own fills. If the user sells by hand the shares this system
bought while also holding the same symbol by hand, a later sell by this system
would close the user's shares. Avoid trading the same symbol by hand.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re

from zoneinfo import ZoneInfo

from .cli_paper_read import CliReadError, OfficialCliReader, _allowed
from .options import INDEX_ROOTS, OptionContract
from .orders import option_tick_size
from .paper_oauth_read import OAuthReadError
from .rest_paper import _CONSTANTS, _ORDER_STATUS, _price
from .veighna_bridge import _SYMBOL, _TERMINAL, BridgeError, FutuPaperAdapter, _at, _decimal, _integer, _symbol


_ACCOUNT = re.compile(r"[0-9]{1,40}\Z")
_ORDER_ID = re.compile(r"[0-9]{1,40}\Z")
# First character alphanumeric: a remark must never look like a command-line flag.
_CLIENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}\Z")
_CODE = re.compile(r"US\.[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_QUANTITY = re.compile(r"[1-9][0-9]{0,4}\Z")
_PRICE = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,4})?\Z")
_STAMP = re.compile(r"[0-9]{1,20}\Z")
# Options. A contract code, 1 to 999 contracts, a premium with at most two decimals.
_OPTION_CODE = re.compile(r"US\.[A-Z]{1,6}[0-9]{6}[CP][1-9][0-9]{0,9}\Z")
_OPTION_LIKE = re.compile(r"(?:US\.)?[A-Z]{1,6}[0-9]{6}[CP][0-9]+\Z")
_CONTRACTS = re.compile(r"[1-9][0-9]{0,2}\Z")
_OPTION_PRICE = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,2})?\Z")
_MARKETS = ("US", "US_OPTION")
_NEW_YORK = ZoneInfo("America/New_York")
# Cash kept aside per contract on a buy, on top of the premium. The paper
# account's real option fees have not been measured; this is a placeholder on
# the careful side, not a fee schedule.
OPTION_FEE_RESERVE_PER_CONTRACT = Decimal("1")
_EMPTY = (None, "", "N/A")
# An acknowledged cancel is retried only after the order was still working in
# this many later queries, and at most this many times in total.
CANCEL_REARM_AFTER_QUERIES = 2
MAX_CANCEL_ATTEMPTS = 5
# Release gate for the command-line factory: a record that `paper-accept` passed
# on THIS computer for THIS paper account. `paper-accept` writes it; nothing else
# does, and there is no flag or setting that opens the gate. The record lives in
# the user's local folder, outside the repository. It does not hold the account
# id in clear, only a hash of it; a short numeric id can be recovered from such
# a hash by trying every number, so treat the file as private and never share
# it. Whoever clones this code starts with the gate closed and has to run the
# supervised acceptance on their own paper account.
#
# This is an interlock against accidental use, not a security boundary: the
# record is a local file its owner controls.
#
# What an acceptance covers: a limit buy, reading it back, and cancelling it.
# NOT covered: fills and the average fill price, sell orders, an order that
# outlives its day, and behaviour during a trading session.
ACCEPTANCE_FILE = "paper-acceptance.json"
# A second record, for option orders, written only by the supervised option
# acceptance (``paper-accept-option``, run by the account holder).
OPTION_ACCEPTANCE_FILE = "paper-acceptance-option.json"
_SYNCED_FOLDERS = ("dropbox", "onedrive", "google drive", "icloud", "box sync")


def acceptance_dir():
    """The per-user local folder for the acceptance record, or None if there is none."""
    try:
        if os.name == "nt":
            base = os.environ.get("LOCALAPPDATA")
        else:
            base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    except (RuntimeError, OSError):
        return None
    if not base or not Path(base).is_absolute():
        return None
    # A cloud-synced folder would carry the record to other computers.
    if any(name in part.casefold() for part in Path(base).parts for name in _SYNCED_FOLDERS):
        return None
    return Path(base) / "TradingSystem"


def _account_fingerprint(account_id):
    return hashlib.sha256(("paper-acceptance:" + str(account_id)).encode("utf-8")).hexdigest()


def option_acceptance_recorded(account_id):
    """Both records must exist for this very account: the stock one and the option one."""
    return (isinstance(account_id, str) and acceptance_recorded(account_id)
            and acceptance_recorded(account_id, file=OPTION_ACCEPTANCE_FILE, kind="OPTION"))


def acceptance_recorded(account_id=None, *, file=ACCEPTANCE_FILE, kind=None):
    """Did paper-accept pass on this computer? With an account id: for that very account?"""
    folder = acceptance_dir()
    if folder is None:
        return False
    try:
        saved = json.loads((Path(folder) / file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if (not isinstance(saved, dict) or saved.get("schema") != 1 or saved.get("status") != "ACCEPTED"
            or saved.get("backend") != "CLI_sim_trade" or not isinstance(saved.get("account_fingerprint"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", saved["account_fingerprint"])
            or saved.get("kind") != kind):          # a copy of the stock record is not an option record
        return False
    return account_id is None or saved["account_fingerprint"] == _account_fingerprint(account_id)


def _record_acceptance(account_id, *, at, symbol, checks, file=ACCEPTANCE_FILE, kind=None,
                       covers="one limit buy placed, read back and cancelled; not fills, sells or a live session"):
    folder = acceptance_dir()
    if folder is None:
        raise OSError("no local folder for the acceptance record")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    body = {"schema": 1, "status": "ACCEPTED", "backend": "CLI_sim_trade", "account_fingerprint": _account_fingerprint(account_id),
            "accepted_at": at.isoformat(), "symbol": symbol, "checks_passed": checks, "covers": covers}
    if kind is not None:
        body["kind"] = kind
    temporary = folder / (file + ".tmp")
    temporary.write_text(json.dumps(body, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, folder / file)


# The supervised acceptance order is a 1.00 USD limit buy. It is only placed in
# symbols that trade hundreds of dollars a share, where it can never be marketable.
ACCEPTANCE_SYMBOLS = ("SPY", "QQQ")


def _shape(value):
    """What kind of value a field held, never the value itself."""
    if value is None:
        return "null"
    if isinstance(value, str):
        return "empty_text" if value == "" else "digits_text" if value.isdigit() else "decimal_text" if _PRICE.fullmatch(value) else "text"
    return type(value).__name__
# Failures of these kinds happen before any process is started.
_NOT_STARTED = frozenset({"CLI_COMMAND_REFUSED", "GRANT_NOT_VERIFIED", "CLI_UNAVAILABLE", "INVALID_CLOCK"})


class NotSentError(BridgeError):
    """The command provably never started: nothing can have reached the broker."""

    # Read by the runtime without importing this module.
    not_sent = True


def _option_contract(text):
    """The contract a symbol names (with or without the market prefix), or None. Index options are not contracts here."""
    if not isinstance(text, str):
        return None
    try:
        contract = OptionContract.parse_symbol(text[3:] if text.startswith("US.") else text)
    except ValueError:
        return None
    return None if contract.underlying in INDEX_ROOTS else contract


def wire_price(price):
    """The exact price text put on the command line, from a number or text."""
    text = _price(str(_decimal(price, "limit price", minimum=Decimal("0.0001"))))
    text = format(Decimal(text).normalize(), "f")
    if not _PRICE.fullmatch(text):
        raise BridgeError("The limit price cannot be written exactly on the command line.")
    return text


class _ExecReader(OfficialCliReader):
    """The read-only reader plus exact write shapes on one bound account: limit buy, limit sell and cancel, for stocks and for options."""

    def __init__(self, executable, account_id, **kwargs):
        super().__init__(executable, **kwargs)
        self._account = account_id

    def _permitted(self, args):
        if _allowed(args):
            # Reads stay as they are, but only for the bound account.
            return "--account" not in args or args[args.index("--account") + 1] == self._account
        tail = ("--account", self._account, "--market", "US")
        if len(args) == 8 and args[:3] == ("sim", "order", "cancel") and args[4:] == tail:
            return _ORDER_ID.fullmatch(args[3]) is not None
        if (len(args) == 17 and args[:2] == ("sim", "order") and args[2] in ("buy", "sell") and args[5:9] == tail
                and args[9:11] == ("--type", "limit") and args[11] == "--price"
                and args[13:15] == ("--session", "RTH") and args[15] == "--text"):
            # Something shaped like an option contract is never sent as a stock.
            return (_CODE.fullmatch(args[3]) is not None and _OPTION_LIKE.fullmatch(args[3]) is None
                    and _QUANTITY.fullmatch(args[4]) is not None
                    and _PRICE.fullmatch(args[12]) is not None and _CLIENT_ID.fullmatch(args[16]) is not None)
        tail = ("--account", self._account, "--market", "US_OPTION")
        if len(args) == 8 and args[:3] == ("sim", "order", "cancel") and args[4:] == tail:
            return _ORDER_ID.fullmatch(args[3]) is not None
        if (len(args) == 17 and args[:2] == ("sim", "order") and args[2] in ("buy", "sell") and args[5:9] == tail
                and args[9:11] == ("--type", "limit") and args[11] == "--price"
                and args[13:15] == ("--session", "RTH") and args[15] == "--text"):
            return (_OPTION_CODE.fullmatch(args[3]) is not None and _option_contract(args[3]) is not None
                    and _CONTRACTS.fullmatch(args[4]) is not None
                    and _OPTION_PRICE.fullmatch(args[12]) is not None and _CLIENT_ID.fullmatch(args[16]) is not None)
        return False


class OfficialCliContext:
    """The five broker calls the shared order state machine needs, over the CLI."""

    def __init__(self, executable, account_id, *, runner=None, clock=None, timeout=30):
        if not isinstance(account_id, str) or not _ACCOUNT.fullmatch(account_id):
            raise BridgeError("The CLI paper account must be the explicit decimal string from the simulated account list.")
        self.account_id = account_id
        try:
            self._reader = _ExecReader(executable, account_id, runner=runner, clock=clock, timeout=timeout)
        except CliReadError:
            raise BridgeError("The official CLI path is not an explicit, existing executable outside synced folders.") from None
        self.foreign_orders = 0
        self.ignored_positions = 0
        self._known_remarks, self._known_order_ids = frozenset(), frozenset()
        # Field kinds of this system's own order rows in the last list, for acceptance records.
        self.own_order_shapes = []
        # Filled by the position read: option rows that could be read, and the
        # symbols of option-looking rows that could not (a short, a fraction, a duplicate).
        self.option_positions, self.unreadable_option_symbols = [], frozenset()
        # Rows that are neither a stock ticker nor a contract that can be named.
        self.unidentified_position_rows = 0

    def bind_known(self, remarks, order_ids):
        """Tell the context which remarks and order ids belong to this system."""
        self._known_remarks, self._known_order_ids = frozenset(remarks), frozenset(order_ids)

    def check_grant(self):
        """Run only the local status check. Raises NotSentError when the token is not acceptable."""
        try:
            self._reader.verify_grant()
        except (CliReadError, OAuthReadError) as error:
            raise NotSentError(f"The token is not acceptable for paper trading ({error.code}); nothing was sent.") from None

    def _run(self, *args):
        """Grant check, then one command. Any failure is reported without CLI output."""
        self.check_grant()
        try:
            return self._reader._json(*args)
        except (CliReadError, OAuthReadError) as error:
            if error.code in _NOT_STARTED:
                raise NotSentError(f"The CLI command was not started ({error.code}); nothing was sent.") from None
            raise BridgeError(f"Official CLI paper call was not confirmed ({error.code}); no retry was attempted.") from None

    def _identity(self, kwargs):
        if kwargs.get("trd_env") != "SIMULATE" or kwargs.get("acc_id") != self.account_id:
            raise BridgeError("Every CLI paper call requires the selected simulated account explicitly.")

    def account_row(self):
        """The bound account's row from the simulated account list, for adapter construction."""
        data = self._run("sim", "account", "list")
        rows = data.get("accounts")
        if not isinstance(rows, list):
            raise BridgeError("The simulated account list is unreadable.")
        matches = [row for row in rows if isinstance(row, dict) and row.get("account_id") == self.account_id]
        if len(matches) != 1:
            raise BridgeError("The selected paper account was not returned uniquely.")
        return deepcopy(matches[0])

    def accinfo_query(self, **kwargs):
        self._identity(kwargs)
        if kwargs.get("currency") != "USD":
            raise BridgeError("The US paper facade requires USD funds.")
        data = self._run("sim", "account", "funds", "--account", self.account_id)
        balance, hold, assets = data.get("balance"), data.get("hold"), data.get("total_asset")
        available = None
        if balance not in _EMPTY and hold not in _EMPTY:
            # A margin account may show a negative cash balance; available cash is then zero.
            available = str(max(Decimal(0), _decimal(balance, "cash balance", minimum=Decimal("-1e15"))
                                - _decimal(hold, "cash hold")))
        assets = str(_decimal(assets, "USD equity")) if assets not in _EMPTY else None
        # The long buying power as the service states it. Used only when the user's margin switch is on.
        power = data.get("max_power_long")
        try:
            power = str(_decimal(power, "buying power")) if power not in _EMPTY else None
        except BridgeError:
            power = None
        return 0, [{"us_cash": available, "total_assets": assets, "buying_power": power,
                    "cash_source": "max(0,balance-hold); buying power is not cash"}]

    def position_list_query(self, **kwargs):
        self._identity(kwargs)
        data = self._run("sim", "position", "--account", self.account_id, "--market", "US")
        rows, ignored = [], 0
        options, unreadable, unidentified = {}, set(), 0
        for row in self._list(data, "positions"):
            raw = row.get("symbol")
            if isinstance(raw, str) and _OPTION_LIKE.fullmatch(raw):
                # The same list carries option rows. They never enter the stock
                # view. A row that names a contract but cannot be read exactly
                # (a short, a fraction, a duplicate) blocks that contract. A row
                # that looks like an option but names no contract in the form
                # this system writes blocks every option order.
                ignored += 1
                name = raw[3:] if raw.startswith("US.") else raw
                contract = _option_contract(raw)
                if contract is None or contract.symbol != name:
                    unidentified += 1
                    continue
                try:
                    quantity = _integer(row.get("qty"), "option position quantity", minimum=0)
                    available = row.get("qty_avbl")
                    sellable = _integer(available, "sellable contracts", minimum=0) if available not in _EMPTY else None
                    if (name in options or name in unreadable or row.get("pstn_type") not in (None, 0)
                            or (sellable is not None and sellable > quantity)):
                        raise BridgeError("not a plain long option position")
                except BridgeError:
                    options.pop(name, None)
                    unreadable.add(name)
                    continue
                options[name] = {"code": "US." + name, "qty": quantity, "can_sell_qty": sellable}
                continue
            # Options, shorts and fractional rows are not something this system
            # trades. They are left out rather than adopted; a symbol left out
            # has no sellable quantity here, so selling it is refused upstream.
            try:
                symbol = str(row.get("symbol", ""))
                symbol = _symbol(symbol[3:] if symbol.startswith("US.") else symbol)
                quantity = _integer(row.get("qty"), "paper position quantity", minimum=0)
                available = row.get("qty_avbl")
                sellable = _integer(available, "sellable shares", minimum=0) if available not in _EMPTY else None
                if row.get("pstn_type") not in (None, 0) or (sellable is not None and sellable > quantity):
                    raise BridgeError("not a plain long stock position")
            except BridgeError:
                ignored += 1
                name = raw[3:] if isinstance(raw, str) and raw.startswith("US.") else raw
                if not isinstance(name, str) or not _SYMBOL.fullmatch(name):
                    unidentified += 1               # not a stock ticker either: it could be any contract
                continue
            rows.append({"code": "US." + symbol, "qty": quantity, "can_sell_qty": sellable})
        if len({row["code"] for row in rows}) != len(rows):
            raise BridgeError("Ambiguous duplicate paper positions require reconciliation.")
        self.ignored_positions = ignored
        self.option_positions, self.unreadable_option_symbols = list(options.values()), frozenset(unreadable)
        self.unidentified_position_rows = unidentified
        return 0, rows

    @staticmethod
    def _list(data, key):
        if data == {}:
            # Seen on the real service on 2026-11-30: with no order today, `sim order list`
            # answers an empty object, without the key. That is an empty list. An answer
            # that carries anything else but lacks the key is still refused.
            return []
        rows = data.get(key)
        if not isinstance(rows, list) or len(rows) > 1000 or any(not isinstance(row, dict) for row in rows):
            raise BridgeError("The CLI paper response has an invalid or excessive row list.")
        return rows

    def order_row(self, row):
        """Strict normalisation of a row that belongs to this system."""
        order_id = row.get("order_id")
        if not isinstance(order_id, str) or not _ORDER_ID.fullmatch(order_id):
            raise BridgeError("A paper order has no usable order identity.")
        symbol = str(row.get("symbol", ""))
        contract = _option_contract(symbol) if _OPTION_LIKE.fullmatch(symbol) else None
        if contract is None and _OPTION_LIKE.fullmatch(symbol):
            raise BridgeError("A paper order of this system names an option contract that cannot be read.")
        symbol = contract.symbol if contract else _symbol(symbol[3:] if symbol.startswith("US.") else symbol)
        status, side, kind, stamp = row.get("status"), row.get("side"), row.get("order_type"), row.get("update_time")
        if (type(status) is not int or status not in _ORDER_STATUS or type(side) is not int or side not in (1, 2)
                or type(kind) is not int or kind not in (1, 3) or not isinstance(stamp, str) or not _STAMP.fullmatch(stamp)):
            raise BridgeError("A paper order of this system has an unsupported side, type, status or time.")
        filled = _integer(row.get("cum_qty"), "cumulative quantity", minimum=0)
        average = row.get("avg_fill_price")
        if average in _EMPTY:
            # An unfilled order may carry no average. A filled one must.
            if filled:
                raise BridgeError("A filled paper order has no average fill price.")
            average = "0"
        duration, session = row.get("time_in_force"), row.get("order_trade_time_type")
        text = row.get("text")
        return {"order_id": order_id, "acc_id": self.account_id, "trd_env": "SIMULATE",
                "code": "US." + symbol, "trd_side": "BUY" if side == 1 else "SELL",
                "instrument": "OPTION" if contract else "EQUITY",
                "order_type": "LIMIT" if kind == 1 else "MARKET",
                "qty": _integer(row.get("qty"), "order quantity"),
                "price": str(_decimal(row.get("price"), "order price")),
                "dealt_qty": filled, "dealt_avg_price": str(_decimal(average, "cumulative average")),
                "order_status": _ORDER_STATUS[status], "updated_time": stamp.zfill(20),
                "remark": text if isinstance(text, str) else "",
                "time_in_force": {0: "DAY", 1: "GTC"}.get(duration) if type(duration) is int else None,
                "time_in_force_raw": deepcopy(duration), "session_raw": deepcopy(session)}

    def order_list_query(self, **kwargs):
        self._identity(kwargs)
        data = self._run("sim", "order", "list", "--account", self.account_id, "--market", "US")
        rows, foreign = [], 0
        # Filled as each own row is seen, before it is parsed strictly, so a row
        # that cannot be parsed still leaves a record of what it looked like.
        self.own_order_shapes = shapes = []
        for row in self._list(data, "orders"):
            # Only a remark this system issued, or an order id it already bound,
            # makes a row its own. Everything else was placed by hand or by
            # another tool: it is counted and not even parsed.
            text, order_id = row.get("text"), row.get("order_id")
            if (not isinstance(text, str) or text not in self._known_remarks) and (
                    not isinstance(order_id, str) or order_id not in self._known_order_ids):
                foreign += 1
                continue
            shapes.append({**{key: _shape(value) for key, value in sorted(row.items()) if isinstance(key, str) and len(key) <= 40},
                           "symbol_has_market_prefix": isinstance(row.get("symbol"), str) and row["symbol"].startswith("US.")})
            rows.append(self.order_row(row))
        if len({row["order_id"] for row in rows}) != len(rows):
            raise BridgeError("Ambiguous duplicate paper order identities were returned.")
        self.foreign_orders = foreign
        return 0, rows

    def place_order(self, **kwargs):
        self._identity(kwargs)
        if (kwargs.get("order_type") != "LIMIT" or kwargs.get("time_in_force") != "DAY"
                or kwargs.get("session") != "RTH" or kwargs.get("adjust_limit") != 0
                or kwargs.get("fill_outside_rth") is not False):
            raise NotSentError("Only RTH limit orders with no automatic price adjustment are supported.")
        side, code, remark = kwargs.get("trd_side"), kwargs.get("code"), kwargs.get("remark")
        market = kwargs.get("market", "US")
        if side not in ("BUY", "SELL") or not isinstance(code, str) or not isinstance(remark, str) or market not in _MARKETS:
            raise NotSentError("The paper order is incomplete.")
        try:
            quantity, price = str(_integer(kwargs.get("qty"), "order quantity")), wire_price(kwargs.get("price"))
        except BridgeError:
            raise NotSentError("The paper order quantity or price cannot be sent exactly.") from None
        # The market follows from the code and is never chosen independently of it.
        if (market == "US_OPTION") != (_OPTION_LIKE.fullmatch(code) is not None):
            raise NotSentError("The market of a paper order must match its instrument.")
        data = self._run("sim", "order", side.lower(), code, quantity, "--account", self.account_id,
                         "--market", market, "--type", "limit", "--price", price, "--session", "RTH", "--text", remark)
        order_id = data.get("order_id")
        if not isinstance(order_id, str) or not _ORDER_ID.fullmatch(order_id):
            raise BridgeError("The CLI answer had no unique order identity; do not resubmit.")
        # An ID acknowledges creation; it is not proof of acceptance or a fill.
        return 0, [{"order_id": order_id, "code": code, "order_status": "WAITING_SUBMIT",
                    "dealt_qty": 0, "dealt_avg_price": 0}]

    def modify_order(self, **kwargs):
        self._identity(kwargs)
        if kwargs.get("modify_order_op") != "CANCEL" or kwargs.get("qty") != 0 or kwargs.get("price") != 0:
            raise NotSentError("This paper facade supports cancellation only, never generic modification.")
        order_id, market = kwargs.get("order_id"), kwargs.get("market", "US")
        if not isinstance(order_id, str) or not _ORDER_ID.fullmatch(order_id) or market not in _MARKETS:
            raise NotSentError("A cancel needs the broker order identity.")
        data = self._run("sim", "order", "cancel", order_id, "--account", self.account_id, "--market", market)
        if data.get("order_id") != order_id:
            raise BridgeError("The cancel acknowledgement has a different order identity.")
        return 0, [{"order_id": order_id, "trd_env": "SIMULATE"}]


class _RecordingContext:
    """Passes calls through and remembers whether the last write was provably not sent."""

    def __init__(self, inner):
        self._inner, self.last_write_not_sent = inner, False

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def _write(self, method, kwargs):
        self.last_write_not_sent = False
        try:
            return method(**kwargs)
        except NotSentError:
            self.last_write_not_sent = True
            raise

    def place_order(self, **kwargs):
        return self._write(self._inner.place_order, kwargs)

    def modify_order(self, **kwargs):
        return self._write(self._inner.modify_order, kwargs)


class CliPaperAdapter(FutuPaperAdapter):
    """Shared durable order state machine over the official CLI. Whole shares and whole option contracts, long only."""

    backend = "CLI_sim_trade"

    def __init__(self, context=None, *, account_metadata=None, state=None, max_order_notional=1000,
                 max_quote_age_seconds=5, persist_state=None, expiry_managed_by_system=False):
        super().__init__(context=None, max_order_notional=max_order_notional,
                         max_quote_age_seconds=max_quote_age_seconds, persist_state=persist_state)
        if type(expiry_managed_by_system) is not bool:
            raise BridgeError("State explicitly whether this system's close-of-day cancel job is active.")
        self.expiry_managed_by_system = expiry_managed_by_system
        self._last_missing, self._last_not_found = set(), set()
        # Option orders stay refused unless the factory found this account's option acceptance record.
        self.option_enabled = False
        # The most one option buy may cost in premium. From the user's option limits; until set, the stock budget.
        self.max_option_premium = None
        self._option_positions, self._unreadable_options = [], frozenset()
        self._unidentified_positions, self._chain_contracts = 0, frozenset()
        self.reason = "An official CLI context bound to the selected US paper account is required."
        if context is None or account_metadata is None:
            return
        if not isinstance(context, OfficialCliContext):
            raise BridgeError("Inject the official CLI paper context.")
        row = dict(account_metadata)
        if (row.get("account_id") != context.account_id or type(row.get("market_id")) is not int or row["market_id"] != 100
                or type(row.get("account_type")) is not int or row["account_type"] != 1
                or ("broker_id" in row and (type(row["broker_id"]) is not int or row["broker_id"] != 0))
                or ("trd_env" in row and row["trd_env"] != "SIMULATE")):
            raise BridgeError("Select the exact personal US margin-paper account from the simulated account list; no default account is allowed.")
        self.account_id, self.sdk = context.account_id, _CONSTANTS
        self._cli, self.context = context, _RecordingContext(context)
        self.status, self.reason = "READY", "CLI paper account selected; explicit reconciliation is required before submission."
        if state is not None:
            self.restore_state(state)

    def owned_quantity(self, symbol):
        """Shares of ``symbol`` this system itself bought and has not sold, from its own executions."""
        return sum(row["quantity"] * (1 if row["side"] == "BUY" else -1)
                   for row in self.executions if row["symbol"] == symbol)

    def submit_limit(self, *, client_id, symbol, side, quantity, price, quote_at=None, as_of=None):
        with self._lock:
            self._ready()
            symbol = _symbol(symbol)
            if client_id not in self.intents:
                # Everything that can be known to fail is checked before the
                # intent is saved, so it cannot become an unresolvable unknown.
                # These refusals are NotSentError: nothing was saved or sent.
                try:
                    if self.expiry_managed_by_system is not True:
                        raise BridgeError("The broker gives no order duration; this system's close-of-day cancel must be active before a new paper order.")
                    if not isinstance(client_id, str) or not _CLIENT_ID.fullmatch(client_id):
                        raise BridgeError("A client_id must start with a letter or digit and be at most 48 characters.")
                    if _OPTION_LIKE.fullmatch(symbol):
                        raise BridgeError("An option contract cannot be ordered as a stock.")
                    if not _QUANTITY.fullmatch(str(_integer(quantity, "paper quantity"))):
                        raise BridgeError("The paper quantity is outside what one order may carry.")
                    if Decimal(wire_price(price)) != _decimal(price, "limit price"):
                        raise BridgeError("The limit price cannot be sent exactly.")
                    if side == "SELL" and _integer(quantity, "paper quantity") > self.owned_quantity(symbol):
                        # Never sell shares this system did not buy, whatever the account holds.
                        raise BridgeError("A paper sell may only close shares bought by this system; manual positions are never sold.")
                    self._cli.check_grant()
                except NotSentError:
                    raise
                except BridgeError as error:
                    raise NotSentError(str(error)) from None
            try:
                return super().submit_limit(client_id=client_id, symbol=symbol, side=side, quantity=quantity,
                                            price=price, quote_at=quote_at, as_of=as_of)
            except BridgeError as error:
                intent = self.intents.get(client_id)
                if intent is None:
                    # Refused by a shared check before the intent was saved.
                    raise NotSentError(str(error)) from None
                if intent["status"] == "NOT_SENT":
                    raise NotSentError("The paper order was not sent; nothing reached the broker.") from None
                raise

    def register_option_contracts(self, contracts):
        """Contracts read from the service's own option chain in this process. Only these may be bought to open."""
        names = set()
        for contract in contracts:
            if not isinstance(contract, OptionContract) or contract.underlying in INDEX_ROOTS:
                raise BridgeError("Only contracts read from an option chain can be registered.")
            names.add(contract.symbol)
        self._chain_contracts = frozenset(self._chain_contracts | names)

    @staticmethod
    def _option_payload(*, symbol, side, effect, quantity, price):
        """What the order is, from its arguments alone. Returns (payload, contract, price text)."""
        if side not in ("BUY", "SELL") or effect not in ("OPEN", "CLOSE"):
            raise BridgeError("An option order states BUY or SELL and OPEN or CLOSE.")
        contract = _option_contract(symbol)
        if contract is None or not _OPTION_CODE.fullmatch(contract.code):
            raise BridgeError("The option contract cannot be read, or is an index option.")
        # Exactly what was written, never a looser reading of it: 2_0 is not twenty contracts.
        if type(quantity) is not int or not _CONTRACTS.fullmatch(str(quantity)):
            raise BridgeError("The number of contracts must be a whole number from 1 to 999.")
        if isinstance(price, str):
            if not _OPTION_PRICE.fullmatch(price):
                raise BridgeError("The option limit price cannot be sent exactly.")
        elif type(price) not in (int, Decimal):
            raise BridgeError("The option limit price must be text or an exact decimal, never a float.")
        text = wire_price(price)
        limit = Decimal(text)
        if not _OPTION_PRICE.fullmatch(text) or limit != Decimal(price):
            raise BridgeError("The option limit price cannot be sent exactly.")
        payload = {"symbol": contract.symbol, "side": side, "quantity": quantity, "price": str(limit),
                   "instrument": "OPTION", "effect": effect}
        return payload, contract, text

    def _check_option_order(self, *, client_id, payload, contract, bid, ask, quote_at, as_of, penny):
        """Every check a NEW option order must pass before anything is saved."""
        side, quantity, limit = payload["side"], payload["quantity"], Decimal(payload["price"])
        if self.option_enabled is not True:
            raise BridgeError("Option orders have not been accepted on this computer for this paper account.")
        if (side, payload["effect"]) not in (("BUY", "OPEN"), ("SELL", "CLOSE")):
            raise BridgeError("Selling options to open, and buying to close a short, are not available yet.")
        if self.expiry_managed_by_system is not True:
            raise BridgeError("The broker gives no order duration; this system's close-of-day cancel must be active before a new paper order.")
        if self.requires_reconciliation or self.status == "SUBMISSION_UNKNOWN":
            raise BridgeError("Reconcile the paper account before a new submission.")
        if self.persist_state is None:
            raise BridgeError("Configure a durable persist_state sink before a paper submission.")
        if not isinstance(client_id, str) or not _CLIENT_ID.fullmatch(client_id):
            raise BridgeError("A client_id must start with a letter or digit and be at most 48 characters.")
        if type(penny) is not bool or limit % option_tick_size(limit, penny) != 0:
            raise BridgeError("The option limit price is not on the price grid.")
        if quote_at is None or as_of is None:
            raise BridgeError("A fresh timestamped quote is required for a paper order.")
        now = _at(as_of)
        if not 0 <= (now - _at(quote_at)).total_seconds() < self.max_quote_age_seconds:
            raise BridgeError("Paper quote is stale or future-dated; no submission occurred.")
        # A sell to close may face no bid at all; an opening buy needs both sides.
        bid = _decimal(bid, "option bid", minimum=Decimal("0.01") if side == "BUY" else Decimal("0"))
        ask = _decimal(ask, "option ask", minimum=Decimal("0.01"))
        if ask < bid:
            raise BridgeError("The option quote is crossed; no submission occurred.")
        if contract.is_expired(now.astimezone(_NEW_YORK).date()):
            raise BridgeError("The option contract has expired.")
        if any(order["status"] not in _TERMINAL for order in self.orders.values()):
            raise BridgeError("Reconcile/finish the existing paper order before another submission.")
        # What this system holds of the contract must be all the account holds of
        # it. Otherwise an order here would open, close or net against something
        # placed by hand. A row that cannot be tied to a contract at all could be
        # any contract, so it stops every option order.
        if self._unidentified_positions:
            raise BridgeError("The account holds something this system cannot identify; no option order is sent until it is gone.")
        if contract.symbol in self._unreadable_options:
            raise BridgeError("The account holds this contract in a form this system cannot read; nothing is traded in it.")
        owned = self.owned_quantity(contract.symbol)
        rows = [row for row in self._option_positions if row.get("code") == contract.code]
        if len(rows) > 1 or (rows[0]["qty"] if rows else 0) != owned or owned < 0:
            raise BridgeError("The account's position in this contract differs from what this system itself opened; nothing is traded in it.")
        premium = limit * contract.multiplier * quantity
        if side == "BUY":
            # A contract to open must have come from the service's own chain in this
            # run: a code that merely parses may not exist, or may be an index option
            # the built-in list does not know.
            if contract.symbol not in self._chain_contracts:
                raise BridgeError("The contract was not read from the option chain in this run; nothing is opened in it.")
            if limit > ask:
                raise BridgeError("An option buy limit above the ask is refused.")
            budget = self.max_order_notional if self.max_option_premium is None else _decimal(self.max_option_premium, "option premium budget")
            if premium > budget:
                raise BridgeError("The option premium exceeds the explicit per-order budget.")
            if len(self._funds) != 1 or self._funds[0].get("us_cash") in _EMPTY:
                raise BridgeError("USD cash is unavailable; do not substitute buying power or withdrawal cash.")
            if premium + OPTION_FEE_RESERVE_PER_CONTRACT * quantity > _decimal(self._funds[0]["us_cash"], "USD cash"):
                raise BridgeError("The option premium and fee reserve exceed queried USD cash.")
        else:
            if owned <= 0 or quantity > owned:
                raise BridgeError("An option sell may only close contracts this system itself bought.")
            if rows[0].get("can_sell_qty") is None or quantity > rows[0]["can_sell_qty"]:
                raise BridgeError("The sellable contracts are unknown or fewer than the order.")
        self._cli.check_grant()

    def submit_option_limit(self, *, client_id, symbol, side, effect, quantity, price, bid=None, ask=None,
                            quote_at=None, as_of=None, penny=False):
        """One option limit order: buy to open, or sell to close contracts this system bought.

        ``quantity`` is contracts, ``price`` the premium per share. For a client_id
        that is new, a refusal is NotSentError: nothing was saved or sent. For a
        client_id that already has an intent, the saved receipt is returned when
        the order is the same; anything else is a plain BridgeError, because that
        order may be at the broker.
        """
        with self._lock:
            self._ready()
            existing = isinstance(client_id, str) and client_id in self.intents
            try:
                payload, contract, text = self._option_payload(symbol=symbol, side=side, effect=effect, quantity=quantity, price=price)
                if existing:
                    if self.intents[client_id]["payload"] != payload:
                        raise BridgeError("A client_id cannot represent changed order economics.")
                    return deepcopy(self.intents[client_id])
                self._check_option_order(client_id=client_id, payload=payload, contract=contract, bid=bid, ask=ask,
                                         quote_at=quote_at, as_of=as_of, penny=penny)
            except NotSentError:
                raise
            except (BridgeError, ValueError, ArithmeticError) as error:
                if existing:
                    raise BridgeError(str(error)) from None
                raise NotSentError(str(error)) from None
            try:
                return self._commit_and_send(client_id, payload, {"price": text, "qty": payload["quantity"],
                                                                  "code": contract.code, "market": "US_OPTION"})
            except BridgeError:
                if self.intents[client_id]["status"] == "NOT_SENT":
                    raise NotSentError("The paper order was not sent; nothing reached the broker.") from None
                raise

    def _execution_tags(self, order):
        # Quantity is contracts and price is premium per share. Whoever books an
        # option execution must multiply by the contract multiplier.
        payload = self.intents[order["client_id"]]["payload"]
        if payload.get("instrument") != "OPTION":
            return {}
        return {"instrument": "OPTION", "multiplier": OptionContract.parse_symbol(payload["symbol"]).multiplier,
                "effect": payload["effect"]}

    def _market(self, order_id):
        payload = self.intents[self.orders[order_id]["client_id"]]["payload"]
        return {"market": "US_OPTION"} if payload.get("instrument") == "OPTION" else {}

    def _unknown(self, client_id):
        """One durable write: NOT_SENT if the command never started, else unknown."""
        if self.context.last_write_not_sent and self.intents[client_id].get("order_id") is None:
            # Nothing can be at the broker, so there is nothing to look for there.
            # Recording it as unknown would block for ever.
            self.intents[client_id]["status"] = "NOT_SENT"
            self.requires_reconciliation = True
            self._persist(required=True)
            return
        super()._unknown(client_id)

    def restore_state(self, state):
        super().restore_state(state)
        # A cancel that was being sent when the process died has an unknown outcome.
        changed = False
        for cancel in self.cancel_intents.values():
            if cancel.get("status") == "SUBMITTING":
                cancel["status"], changed = "SUBMISSION_UNKNOWN", True
        if changed:
            self._persist()

    def _cancel(self, order_id):
        """As the shared cancel, except that a cancel may be attempted again.

        A cancel record is never deleted, so the journal can require that it does
        not disappear. Each attempt has a number. RETRY_ALLOWED means the last
        attempt is known not to have taken effect: it never started, or a later
        query still showed the order working.
        """
        self._ready()
        order_id = str(order_id)
        if order_id not in self.orders:
            raise BridgeError("Only a matched order in the selected paper account can be cancelled.")
        if self.orders[order_id]["status"] in _TERMINAL:
            return {"status": self.orders[order_id]["status"]}
        previous = self.cancel_intents.get(order_id)
        if previous is not None and previous["status"] != "RETRY_ALLOWED":
            return {"status": "CANCEL_PENDING", "order_id": order_id}
        if self.persist_state is None:
            raise BridgeError("Configure a durable persist_state sink before a paper cancellation.")
        attempt = (previous.get("attempt", 1) + 1) if previous else 1
        if attempt > MAX_CANCEL_ATTEMPTS:
            raise BridgeError("This order was not cancelled after repeated attempts; check it in the app.")
        self.cancel_intents[order_id] = {"status": "SUBMITTING", "attempt": attempt}
        self._persist(required=True)
        try:
            response = self.context.modify_order(modify_order_op=self.sdk.ModifyOrderOp.CANCEL,
                order_id=order_id, qty=0, price=0, adjust_limit=0, **self._market(order_id), **self._kwargs())
            self._rows(response, "cancel")
        except Exception:
            not_sent = self.context.last_write_not_sent
            self.cancel_intents[order_id]["status"] = "RETRY_ALLOWED" if not_sent else "SUBMISSION_UNKNOWN"
            self.requires_reconciliation = True
            self._persist(required=True)
            if not_sent:
                raise BridgeError("The paper cancel was not sent; it may be attempted again.") from None
            raise BridgeError("Paper cancel outcome is unknown; query rather than cancel again.") from None
        self.cancel_intents[order_id]["status"] = "ACKNOWLEDGED"
        self._persist(required=True)
        self.requires_reconciliation = True
        # A successful cancel command is an acknowledgement, not a final state.
        return {"status": "CANCEL_PENDING", "order_id": order_id}

    def _resolve_unknown_intents(self, rows):
        # A matching remark on a market order cannot prove the original limit.
        # Block the whole remark rather than filter rows into a false unique match.
        blocked = {row.get("remark") for row in rows if row.get("order_type") != "LIMIT"
                   and row.get("remark") in self.intents and self.intents[row["remark"]].get("order_id") is None}
        resolutions = super()._resolve_unknown_intents([row for row in rows if row.get("remark") not in blocked])
        for row in resolutions:
            if row["client_id"] in blocked:
                row["status"] = "order_type_mismatch_manual_reconciliation_required"
        return resolutions

    def process_order_snapshot(self, row, *, trusted_query=False):
        with self._lock:
            previous = self.orders.get(str(row.get("order_id", "")))
            if previous is not None and previous.get("resolved_by_operator"):
                # The operator said this order had ended, and the broker lists it
                # again. Nothing is applied automatically: a person must look.
                if not previous.get("reappeared_after_operator_resolution"):
                    previous["reappeared_after_operator_resolution"] = True
                    self._persist(required=True)
                self.requires_reconciliation = True
                return {"status": "ignored_operator_resolved_order_reappeared"}
            if previous is not None:
                payload = self.intents[previous["client_id"]]["payload"]
                if "instrument" in row and row["instrument"] != payload.get("instrument", "EQUITY"):
                    self.requires_reconciliation = True
                    raise BridgeError("The paper order's instrument conflicts with the original intent.")
                if (("trd_side" in row and row["trd_side"] != payload["side"])
                        or ("qty" in row and row["qty"] != payload["quantity"])
                        or ("order_type" in row and row["order_type"] != "LIMIT")
                        or ("price" in row and _decimal(row["price"]) != _decimal(payload["price"]))):
                    self.requires_reconciliation = True
                    raise BridgeError("The paper order's economics conflict with the original limit intent.")
            result = super().process_order_snapshot(row, trusted_query=trusted_query)
            if result.get("status") == "updated" and "time_in_force_raw" in row:
                order = self.orders[str(row["order_id"])]
                # Kept for audit. Missing is expected and is never read as DAY.
                # Anything other than DAY, or a session other than regular hours,
                # on an order of this system is a violation.
                order["time_in_force_raw"], order["session_raw"] = row["time_in_force_raw"], row.get("session_raw")
                if row["time_in_force_raw"] not in (None, 0) or row.get("session_raw") not in (None, 1):
                    order["duration_or_session_violation"] = True
                self._persist(required=True)
            return result

    def _take_option_view(self):
        self._option_positions = deepcopy(self._cli.option_positions)
        self._unreadable_options = frozenset(self._cli.unreadable_option_symbols)
        self._unidentified_positions = self._cli.unidentified_position_rows

    def _violations(self):
        """A violation matters while the order can still trade."""
        return [order_id for order_id, order in self.orders.items()
                if order.get("duration_or_session_violation") and order["status"] not in _TERMINAL]

    def reconcile(self):
        with self._lock:
            self.requires_reconciliation = True
            self._ready()
            self._cli.bind_known(self.intents, self.orders)
            result = super().reconcile()
            # The shared method has just declared the account reconciled. This
            # one is not finished: if anything below fails, the adapter must
            # stay untrusted, and it must not keep an older picture of the options.
            self.requires_reconciliation = True
            self._take_option_view()
            returned = {str(row.get("order_id")) for row in result.get("orders", [])}
            # The list holds today's orders only. An order of this system that was
            # still working and is no longer listed cannot be resolved from here.
            missing = sorted(order_id for order_id, order in self.orders.items()
                             if order["status"] not in _TERMINAL and order_id not in returned)
            self._last_missing = set(missing)
            # A cancel acknowledgement is not final, and a cancel takes time. Only
            # after the order has been seen still working in several later queries
            # may the cancel be attempted again.
            rearmed, waiting = [], False
            for order_id, cancel in self.cancel_intents.items():
                if (cancel["status"] not in ("ACKNOWLEDGED", "SUBMISSION_UNKNOWN") or order_id not in self.orders
                        or self.orders[order_id]["status"] in _TERMINAL or order_id not in returned):
                    continue
                cancel["seen_working"] = cancel.get("seen_working", 0) + 1
                waiting = True
                if cancel["seen_working"] >= CANCEL_REARM_AFTER_QUERIES:
                    cancel["status"], cancel["seen_working"] = "RETRY_ALLOWED", 0
                    rearmed.append(order_id)
            # Read cash and positions again after the order snapshots, so they
            # are not older than a fill that was just discovered.
            funds = self._rows(self.context.accinfo_query(currency="USD", refresh_cache=True, **self._kwargs()), "funds")
            positions = self._rows(self.context.position_list_query(refresh_cache=True, **self._kwargs()), "positions")
            self._funds, self._positions = deepcopy(funds), deepcopy(positions)
            self._take_option_view()
            violations = self._violations()
            unresolved = any(intent["status"] == "SUBMISSION_UNKNOWN" for intent in self.intents.values())
            reappeared = [order_id for order_id, order in self.orders.items()
                          if order.get("reappeared_after_operator_resolution")]
            self._last_not_found = {row["client_id"] for row in result.get("unknown_resolution", [])
                                    if row.get("status") == "not_found_still_unknown"}
            self.requires_reconciliation = bool(
                unresolved or missing or violations or reappeared
                or any(order.get("correction_pending") for order in self.orders.values()))
            result["operator_resolved_orders_reappeared"] = len(reappeared)
            if missing:
                result["status"] = "own_order_missing_from_list"
            result.update(funds=funds, positions=positions,
                          foreign_orders_ignored=self._cli.foreign_orders,
                          positions_ignored=self._cli.ignored_positions,
                          option_positions_read=len(self._option_positions),
                          option_positions_unreadable=len(self._unreadable_options),
                          positions_unidentified=self._unidentified_positions,
                          expiry_managed_by_system=self.expiry_managed_by_system,
                          own_orders_missing_from_list=len(missing), cancels_rearmed=len(rearmed),
                          duration_or_session_violations=len(violations))
            if rearmed or waiting or missing or violations:
                self._persist(required=True)
            return result

    def resolve_missing_order(self, order_id):
        """Operator statement, after checking in the app: this order ended with no further fill.

        Only for an order of this system that the latest query no longer lists,
        which happens when it outlived its trading day. The fills already recorded
        stay. It cannot record a fill that this system never saw: if the app shows
        the order filled further, do not use this.
        """
        with self._lock:
            self._ready()
            order_id = str(order_id)
            order = self.orders.get(order_id)
            if order is None or order["status"] in _TERMINAL or order_id not in self._last_missing:
                raise BridgeError("Only an order of this system that the latest reconciliation could not find may be resolved by hand.")
            order["status"] = "CANCELLED_PART" if order["cum_qty"] else "CANCELLED_ALL"
            order["resolved_by_operator"] = True
            self.intents[order["client_id"]]["status"] = order["status"]
            self._last_missing.discard(order_id)
            self.requires_reconciliation = True          # a fresh reconciliation must confirm the clean state
            self._persist(required=True)
            return {"status": order["status"], "resolved_by_operator": True, "recorded_fill_quantity": order["cum_qty"]}

    def resolve_unknown_submission(self, client_id):
        """Operator statement, after checking in the app: this order was never created.

        Only for a submission whose outcome is unknown and which the latest query
        could not find by its remark. If the app shows that the order does exist,
        do not use this.
        """
        with self._lock:
            self._ready()
            intent = self.intents.get(client_id)
            if (intent is None or intent["status"] != "SUBMISSION_UNKNOWN" or intent.get("order_id")
                    or client_id not in self._last_not_found):
                raise BridgeError("Only an unknown submission that the latest reconciliation could not find may be resolved by hand.")
            intent["status"], intent["resolved_by_operator"] = "NOT_SENT", True
            self._last_not_found.discard(client_id)
            if not any(item["status"] == "SUBMISSION_UNKNOWN" for item in self.intents.values()):
                self.status = "READY"
            self.requires_reconciliation = True
            self._persist(required=True)
            return {"status": "NOT_SENT", "resolved_by_operator": True, "recorded_fill_quantity": 0}


def _connect(executable, *, runner=None, clock=None, **adapter_options):
    """Read-only discovery of the one US personal paper account, then a bound adapter."""
    reader = OfficialCliReader(executable, runner=runner, clock=clock)
    reader.verify_grant()
    account_id, _ = reader.discover()
    context = OfficialCliContext(executable, account_id, runner=runner, clock=clock)
    return CliPaperAdapter(context, account_metadata=context.account_row(), **adapter_options)


def build_cli_paper_adapter(executable, *, runner=None, clock=None, state=None, max_order_notional=1000):
    """Command-line factory. Closed until paper-accept has passed on this computer for this paper account."""
    unavailable = CliPaperAdapter()
    if not acceptance_recorded():
        # No record at all: nothing is read from the broker either.
        unavailable.reason = ("The official CLI execution path has not been accepted on this computer yet. "
                              "Run paper-accept yourself first; no flag or setting opens this gate.")
        return unavailable
    if not executable:
        unavailable.reason = "Pass --paper-cli or set TRADING_PAPER_CLI to the official moomoo CLI path."
        return unavailable
    try:
        adapter = _connect(executable, runner=runner, clock=clock, state=state, max_order_notional=max_order_notional)
        if not acceptance_recorded(adapter.account_id):
            unavailable.reason = ("The recorded acceptance belongs to a different paper account. "
                                  "Run paper-accept yourself for the account now selected.")
            return unavailable
        adapter.option_enabled = option_acceptance_recorded(adapter.account_id)
        return adapter
    except (CliReadError, OAuthReadError) as error:
        unavailable.reason = f"The official CLI paper account could not be selected ({error.code})."
    except BridgeError:
        unavailable.reason = "The official CLI paper account could not be selected."
    return unavailable


def supervised_acceptance(executable, *, symbol="SPY", runner=None, clock=None, sleeper=None, polls=6):
    """One supervised check of this adapter against the real paper account.

    It places ONE order: buy 1 share at a 1.00 USD limit, regular session. At that
    price it cannot fill. It reads the order back, cancels it and waits for the
    final state. The result holds counts, field kinds and yes/no checks only: no
    account id, order id, amount or CLI output. It is meant to be run by the user,
    never automatically. When every check passes and the test order is confirmed
    cancelled, it writes the local record that opens the command-line factory for this account.
    """
    import time
    from datetime import datetime, timezone

    clock = clock or (lambda: datetime.now(timezone.utc))
    sleeper = sleeper or time.sleep
    saved, checks = [], {}
    record = {"status": "FAILED", "orders_placed": 0, "order_may_exist": False, "cancel_attempted": False,
              "not_validated": ["fills and average fill price", "sell orders", "position rows", "an order that outlives its day"]}
    adapter = order_id = client_id = None
    cancelled = False

    def by_hand(text):
        record["warning"] = text + " Open the paper account in the app and cancel any 1-share buy at 1.00 USD by hand."

    try:
        # Only symbols that trade far above 1 USD, so a 1.00 limit buy can never be marketable.
        if symbol not in ACCEPTANCE_SYMBOLS:
            raise NotSentError("The acceptance order is only placed in SPY or QQQ.")
        # The record must be writable before any order is placed: an acceptance
        # that cannot be recorded would only leave a pointless order behind.
        folder = acceptance_dir()
        try:
            if folder is None:
                raise OSError
            Path(folder).mkdir(parents=True, exist_ok=True)
            probe = Path(folder) / (ACCEPTANCE_FILE + ".probe")
            probe.write_text("", encoding="utf-8")
            probe.unlink()
        except OSError:
            raise NotSentError("No writable local folder for the acceptance record; nothing was sent.") from None
        record["symbol"] = symbol
        # The order is cancelled by this function itself, so its lifetime is managed here.
        adapter = _connect(executable, runner=runner, clock=clock, persist_state=saved.append,
                           expiry_managed_by_system=True, max_order_notional=1000)
        first = adapter.reconcile()
        record.update(foreign_orders_ignored=first["foreign_orders_ignored"], positions_ignored=first["positions_ignored"],
                      cash_available=first["funds"][0]["us_cash"] is not None)
        now = clock()
        client_id = "A" + now.strftime("%Y%m%d%H%M%S") + format(len(first["orders"]) % 1000, "03d")
        try:
            receipt = adapter.submit_limit(client_id=client_id, symbol=symbol, side="BUY", quantity=1, price="1",
                                           quote_at=now, as_of=now)
        except NotSentError:
            raise
        except BaseException:
            # The order command ran and its result is not known: an order may exist.
            record["order_may_exist"] = True
            raise
        record.update(orders_placed=1, order_may_exist=True)
        order_id = receipt["order_id"]
        checks["order_id_returned_as_digits"] = isinstance(order_id, str) and order_id.isdigit()
        listed = adapter.reconcile()
        mine = [row for row in listed["orders"] if row["order_id"] == order_id]
        checks["own_order_listed_once"] = len(mine) == 1
        if mine:
            row = mine[0]
            checks.update(remark_echoed_exactly=row["remark"] == client_id, side_is_buy=row["trd_side"] == "BUY",
                          type_is_limit=row["order_type"] == "LIMIT", quantity_is_one=row["qty"] == 1,
                          price_is_one=Decimal(row["price"]) == 1, nothing_filled=row["dealt_qty"] == 0,
                          working_status=row["order_status"] in ("WAITING_SUBMIT", "SUBMITTED"),
                          duration_missing_or_day=row["time_in_force_raw"] in (None, 0),
                          session_missing_or_regular=row["session_raw"] in (None, 1))
            record.update(observed_status=row["order_status"],
                          time_in_force_raw=row["time_in_force_raw"] if type(row["time_in_force_raw"]) is int
                          else _shape(row["time_in_force_raw"]),
                          session_raw=row["session_raw"] if type(row["session_raw"]) is int else _shape(row["session_raw"]))
        record["cancel_attempted"] = True
        cancel = adapter.cancel(order_id)
        cancelled = True
        checks["cancel_acknowledged"] = cancel.get("status") == "CANCEL_PENDING"
        final = None
        for _ in range(polls):
            sleeper(2)
            adapter.reconcile()
            final = adapter.orders[order_id]["status"]
            if final in _TERMINAL:
                break
        checks.update(final_state_cancelled=final == "CANCELLED_ALL", no_execution_recorded=adapter.executions == [],
                      no_duration_or_session_violation=not adapter.orders[order_id].get("duration_or_session_violation"))
        record.update(final_status=final, status="ACCEPTED" if all(checks.values()) else "CHECKS_FAILED")
        if final in _TERMINAL:
            record["order_may_exist"] = False
        else:
            by_hand("The test order is not confirmed cancelled and may still be open.")
        if adapter.executions or final in ("FILLED_ALL", "FILLED_PART", "CANCELLED_PART"):
            by_hand("The test order filled, fully or partly, which was not expected; a share may now be held.")
    except BaseException as error:           # includes Ctrl+C: the record and the warning must still come out
        record["error"] = getattr(error, "code", None) or type(error).__name__
        record["interrupted"] = isinstance(error, KeyboardInterrupt)
    finally:
        if adapter is not None and record["order_may_exist"] and not cancelled:
            # One attempt to clean up, whatever went wrong above.
            try:
                if order_id is None:
                    adapter.reconcile()          # may bind an order whose answer was lost, by its remark
                    order_id = adapter.intents.get(client_id, {}).get("order_id")
                if order_id is not None:
                    record["cancel_attempted"] = True
                    adapter.cancel(order_id)
                    sleeper(2)
                    adapter.reconcile()
                    if adapter.orders[order_id]["status"] in ("CANCELLED_ALL",):
                        record["order_may_exist"] = False
                        record["cleanup"] = "The test order was cancelled after the failure."
            except BaseException:
                pass
        if record["order_may_exist"] and "warning" not in record:
            by_hand("A test order may have been created and is not confirmed cancelled.")
        if adapter is not None:
            record["own_order_field_kinds"] = deepcopy(adapter._cli.own_order_shapes)
            record["cli_commands"] = adapter._cli._reader.commands
        else:
            record["cli_commands"] = 0
        record["checks"] = checks
        record["acceptance_recorded"] = False
        if record["status"] == "ACCEPTED" and adapter is not None and not record["order_may_exist"]:
            try:
                _record_acceptance(adapter.account_id, at=clock(), symbol=symbol, checks=len(checks))
                record["acceptance_recorded"] = True
            except Exception:
                record["acceptance_record_error"] = "The acceptance passed but its local record could not be written; the gate stays closed."
    return record
