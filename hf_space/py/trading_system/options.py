"""US equity option contracts: what a contract is, and the broker's code for it.

Pure logic. No broker call, no clock, no price.

The code format was read from the real service on 2026-11-28 with the official
CLI (``moomoo option chain US.SPY``):

    US.SPY261130C475000  =  US.<underlying><YYMMDD><C|P><strike x 1000>

with the strike part not zero padded, and each row carrying ``lot_size`` 100.
One contract is therefore 100 shares, and a premium quoted at 2.50 costs
250 USD per contract. Every amount in this system that involves an option must
go through ``OptionContract.multiplier``; nothing may assume one unit is one
share.

Not known yet, and therefore not decided here: the price increments the paper
account enforces for option premiums, and whether index options can be
simulated at all. Only single-stock and ETF options are accepted.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
import re

from .orders import OrderError

RIGHTS = ("CALL", "PUT")
# Index and cash-settled roots. They settle in cash, can be European style and are not
# simulated by the paper account according to the vendor's notes. Refused whatever the limits say.
# The list cannot be complete, so it is a second line only: a contract used for an order must also
# come from a chain row that the service itself marks as not an index option (``from_chain_row``).
INDEX_ROOTS = frozenset({"SPX", "SPXW", "XSP", "VIX", "VIXW", "NDX", "NDXP", "XND", "NQX", "RUT", "RUTW", "MRUT", "DJX", "OEX",
                         "XEO", "MXEA", "MXEF", "SPESG", "CBTX", "MBTX", "BKX", "SOX", "XAU", "HGX", "OSX", "UTY"})
_STRIKE_TEXT = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,3})?\Z")
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
STANDARD_MULTIPLIER = 100
MAX_STRIKE = Decimal("1000000")
_UNDERLYING = re.compile(r"[A-Z]{1,6}\Z")
_CODE = re.compile(r"US\.([A-Z]{1,6})([0-9]{2})([0-9]{2})([0-9]{2})([CP])([1-9][0-9]{0,9})\Z")
_THOUSANDTH = Decimal("0.001")


def _fail(code):
    raise OrderError(code) from None


def _strike(value):
    """A strike as an exact decimal on the 0.001 grid the contract code can express."""
    if isinstance(value, bool) or isinstance(value, float):
        # A float strike such as 0.1 is not exact; the caller must pass text, an int or a Decimal.
        _fail("INVALID_STRIKE")
    if isinstance(value, str):
        # Plain ASCII digits only: Decimal() itself would take "4_75", " 475 ", "1e2" and full-width digits.
        if not _STRIKE_TEXT.fullmatch(value):
            _fail("INVALID_STRIKE")
        strike = Decimal(value)
    elif type(value) is int:
        strike = Decimal(value)
    elif isinstance(value, Decimal):
        strike = value
    else:
        _fail("INVALID_STRIKE")
    if not strike.is_finite() or not 0 < strike <= MAX_STRIKE:
        _fail("INVALID_STRIKE")
    numerator, denominator = strike.as_integer_ratio()
    if numerator * 1000 % denominator:          # exact, and independent of the decimal context in force
        _fail("INVALID_STRIKE")
    return strike


@dataclass(frozen=True)
class OptionContract:
    underlying: str
    expiry: date
    right: str
    strike: Decimal
    multiplier: int = STANDARD_MULTIPLIER

    def __post_init__(self):
        if not isinstance(self.underlying, str) or not _UNDERLYING.fullmatch(self.underlying):
            _fail("INVALID_UNDERLYING")
        if type(self.expiry) is not date or not 2000 <= self.expiry.year <= 2099:
            _fail("INVALID_EXPIRY")
        if self.right not in RIGHTS:
            _fail("INVALID_OPTION_RIGHT")
        object.__setattr__(self, "strike", _strike(self.strike))
        if type(self.multiplier) is not int or self.multiplier != STANDARD_MULTIPLIER:
            # Adjusted contracts (after a split or a special dividend) deliver something other
            # than 100 shares. They are refused until their handling is designed and measured.
            _fail("NON_STANDARD_CONTRACT")

    # ---- the broker's code -------------------------------------------------------------------------

    @property
    def code(self):
        """The broker's code, for example ``US.SPY261130C475000``."""
        numerator, denominator = self.strike.as_integer_ratio()
        thousandths = numerator * 1000 // denominator        # integers: no rounding by a decimal context
        return f"US.{self.underlying}{self.expiry:%y%m%d}{self.right[0]}{thousandths}"

    @property
    def symbol(self):
        """The contract as this system stores it: the code without the market prefix."""
        return self.code.removeprefix("US.")

    @classmethod
    def parse_symbol(cls, symbol):
        """Inverse of ``symbol``. The text must be exactly what ``symbol`` would produce."""
        if not isinstance(symbol, str) or symbol.startswith("US."):
            _fail("INVALID_OPTION_CODE")
        contract = cls.parse("US." + symbol)
        if contract.symbol != symbol:
            _fail("INVALID_OPTION_CODE")
        return contract

    @classmethod
    def parse(cls, code):
        match = _CODE.fullmatch(code) if isinstance(code, str) else None
        if match is None:
            _fail("INVALID_OPTION_CODE")
        underlying, year, month, day, right, thousandths = match.groups()
        try:
            expiry = date(2000 + int(year), int(month), int(day))
        except ValueError:
            _fail("INVALID_OPTION_CODE")
        return cls(underlying, expiry, "CALL" if right == "C" else "PUT", Decimal((0, tuple(int(digit) for digit in thousandths), -3)))       # built from digits: exact in any decimal context

    @classmethod
    def from_chain_row(cls, row):
        """One row of ``moomoo option chain``, cross-checked against its own code.

        The code and the descriptive fields must agree. A row that disagrees
        with itself is refused: trading the wrong contract is worse than
        trading none.
        """
        if not isinstance(row, dict):
            _fail("INVALID_CHAIN_ROW")
        # A row the service itself marks as non-standard is set aside before its code is read:
        # an adjusted contract may carry a code that does not fit the standard pattern at all.
        kind = row.get("option_standard_type")
        if isinstance(kind, str) and kind != "STANDARD":
            _fail("NON_STANDARD_CONTRACT")
        lot = row.get("lot_size")
        if type(lot) is not int or lot <= 0:
            _fail("INVALID_CHAIN_ROW")              # a missing or malformed lot size is bad data, not an adjusted contract
        contract = cls.parse(row.get("code"))
        try:
            owner, expiry = row["stock_owner"], row["strike_time"]
            if not isinstance(owner, str) or not owner.startswith("US.") or not isinstance(expiry, str) or not _ISO_DATE.fullmatch(expiry):
                raise ValueError
            stated = cls(owner.removeprefix("US."), date.fromisoformat(expiry),
                         str(row["option_type"]), _strike(row["strike_price"] if not isinstance(row["strike_price"], float)
                                                           else repr(row["strike_price"])))
        except OrderError:
            raise                                  # a specific reason, such as a non-standard lot size
        except (KeyError, ValueError, TypeError):
            _fail("INVALID_CHAIN_ROW")
        if stated != contract:
            _fail("CHAIN_ROW_DISAGREES_WITH_ITS_CODE")
        # Nothing is assumed about a field that is missing: an adjusted contract can keep a lot size of 100.
        if "option_standard_type" not in row or "index_option_type" not in row or "stock_type" not in row:
            _fail("INVALID_CHAIN_ROW")
        if row["option_standard_type"] != "STANDARD" or lot != STANDARD_MULTIPLIER:
            _fail("NON_STANDARD_CONTRACT")
        if row["index_option_type"] != "N/A" or row["stock_type"] != "DRVT" or contract.underlying in INDEX_ROOTS:
            _fail("INDEX_OPTIONS_NOT_SUPPORTED")
        return contract

    # ---- facts about the contract ------------------------------------------------------------------

    def days_to_expiry(self, today):
        """Calendar days until the expiry date; 0 on the day itself, negative afterwards."""
        if type(today) is not date:
            _fail("INVALID_DATE")
        return (self.expiry - today).days

    def is_expired(self, today):
        return self.days_to_expiry(today) < 0

    def premium_value(self, premium, contracts):
        """What ``contracts`` contracts are worth at a per-share premium, in USD."""
        if type(contracts) is not int or contracts <= 0:
            _fail("INVALID_CONTRACT_COUNT")
        if not isinstance(premium, Decimal) or not premium.is_finite() or premium < 0:
            _fail("INVALID_PREMIUM")
        return premium * self.multiplier * contracts

    def intrinsic_value(self, underlying_price):
        """Per-share value if exercised now; never negative."""
        if not isinstance(underlying_price, Decimal) or not underlying_price.is_finite() or underlying_price <= 0:
            _fail("INVALID_REFERENCE_PRICE")
        difference = underlying_price - self.strike if self.right == "CALL" else self.strike - underlying_price
        return max(difference, Decimal(0))

    def describe(self):
        """Fixed text for confirmations, for example ``SPY 2026-11-30 475 CALL (100 shares per contract)``."""
        strike = format(self.strike.normalize(), "f")
        return f"{self.underlying} {self.expiry.isoformat()} {strike} {self.right} ({self.multiplier} shares per contract)"
