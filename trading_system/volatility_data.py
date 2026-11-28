"""Daily implied and historical volatility of an underlying, from the official moomoo CLI. Read-only.

One command only: ``option-underlying-his-volatility <US.SYM> --count N
[--end-time YYYY-MM-DD]``. No account is read and no order command can be
built. The sign-in is checked first, as for every other read.

Shape read from the real service on 2026-11-28: {"volatilities": [{"time":
"2026-11-27", "iv": 23.189, "hv": 31.618, "underlying_price": "728.32",
"timestamp": ...}, ...]}, newest first, at most 260 rows per call. A call with
``--end-time`` set to the oldest date returned gives the year before it, and
includes that date again.

What is NOT known about these numbers, and matters for research:
- which options and which maturity the vendor's ``iv`` is built from;
- how its ``hv`` is computed (``volatility_research.calibrate_trailing_window``
  measures this instead of assuming it);
- whether ``underlying_price`` is adjusted for dividends or splits.
The saved file therefore records the series as the vendor gave it, and every
derived figure is computed here from the prices, by rules written in
``volatility_research``.

The history is saved under the runtime folder, never inside the repository:
it is vendor market data and stays on the user's machine.
"""
from __future__ import annotations

import csv
from datetime import date, datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import re

from .cli_paper_read import CliReadError, OfficialCliReader
from .options import INDEX_ROOTS
from .paper_oauth_read import OAuthReadError
from .volatility_research import VolatilityError, calibrate_trailing_window, check_series, compare_forecast, premium_summary

PAGE = 260                    # the service refuses a larger count
MAX_PAGES = 12                # about twelve years
_UNDERLYING = re.compile(r"[A-Z]{1,6}\Z")
_CODE = re.compile(r"US\.[A-Z]{1,6}\Z")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_PRICE = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,12})?\Z")
_NOT_CONFIGURED = frozenset({"CLI_PATH_NOT_EXPLICIT", "CLI_PATH_REFUSED", "CLI_NOT_FOUND", "CLI_UNAVAILABLE", "GRANT_NOT_VERIFIED",
    "TRADE_PERMISSION_PRESENT", "TRADE_OR_ACCOUNT_SCOPE_PRESENT", "UNEXPECTED_SCOPE", "CLI_STATUS_INVALID"})
COLUMNS = ("date", "iv", "hv", "price")


class _VolatilityReader(OfficialCliReader):
    """The sign-in check plus one market-data command."""

    def _permitted(self, args):
        if args == ("auth", "status"):
            return True
        if len(args) in (4, 6) and args[0] == "option-underlying-his-volatility" and args[2:4] == ("--count", str(PAGE)):
            return bool(_CODE.fullmatch(args[1]) and (len(args) == 4 or (args[4] == "--end-time" and _DATE.fullmatch(args[5]))))
        return False


def _percent(value):
    """A volatility in percent. Zero is allowed (the vendor reports it for some days); negative or absurd values are not."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or (isinstance(value, float) and not math.isfinite(value)):
        raise VolatilityError("INVALID_VOLATILITY_ROW")
    if not 0 <= value <= 2000:
        raise VolatilityError("INVALID_VOLATILITY_ROW")
    return float(value)


def _row(item):
    if not isinstance(item, dict) or not isinstance(item.get("time"), str) or not _DATE.fullmatch(item["time"]):
        raise VolatilityError("INVALID_VOLATILITY_ROW")
    try:
        day = date.fromisoformat(item["time"])
    except ValueError:
        raise VolatilityError("INVALID_VOLATILITY_ROW") from None
    price = item.get("underlying_price")
    if not isinstance(price, str) or not _PRICE.fullmatch(price) or float(price) <= 0:
        raise VolatilityError("INVALID_VOLATILITY_ROW")
    return {"date": day, "iv": _percent(item.get("iv")), "hv": _percent(item.get("hv")), "price": float(price)}


class OfficialCliVolatilitySource:
    source_name = "moomoo_official_cli_volatility"

    def __init__(self, executable, *, runner=None, clock=None, timeout=30):
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._executable, self._runner, self._timeout = executable, runner, timeout
        self._reader, self._verified = None, False

    def _fail(self, error):
        raise VolatilityError("QUOTE_NOT_CONFIGURED" if error.code in _NOT_CONFIGURED
                              else "QUOTE_REQUEST_TIMEOUT" if error.code == "CLI_TIMEOUT_NO_RETRY"
                              else "QUOTE_PROVIDER_REJECTED" if error.code == "CLI_COMMAND_FAILED"
                              else "INVALID_VOLATILITY_RESPONSE") from None

    def check_token(self):
        self._verified = False
        try:
            if self._reader is None:
                self._reader = _VolatilityReader(self._executable, runner=self._runner, clock=self.clock, timeout=self._timeout)
            grant = self._reader.verify_grant()
        except (CliReadError, OAuthReadError) as error:
            self._fail(error)
        if grant["quote_permission"] is not True:
            raise VolatilityError("QUOTE_NOT_CONFIGURED")
        self._verified = True

    def _page(self, underlying, end):
        if not self._verified:
            self.check_token()
        args = ["option-underlying-his-volatility", "US." + underlying, "--count", str(PAGE)]
        if end is not None:
            args += ["--end-time", end.isoformat()]
        try:
            payload = self._reader._json(*args)
        except (CliReadError, OAuthReadError) as error:
            self._fail(error)
        items = payload.get("volatilities")
        if not isinstance(items, list) or len(items) > PAGE:
            raise VolatilityError("INVALID_VOLATILITY_RESPONSE")
        return [_row(item) for item in items]

    def read_history(self, underlying, *, years=3):
        """The daily series, oldest first, going back about ``years`` years or as far as the service has it.

        Pages are stitched by date. Two pages that disagree about the same
        date fail the read: a series that changes between two calls a second
        apart cannot be trusted as history.
        """
        if not isinstance(underlying, str) or not _UNDERLYING.fullmatch(underlying):
            raise VolatilityError("INVALID_UNDERLYING")
        if underlying in INDEX_ROOTS:
            raise VolatilityError("INDEX_OPTIONS_NOT_SUPPORTED")
        if type(years) is not int or not 1 <= years <= MAX_PAGES:
            raise VolatilityError("INVALID_HISTORY_LENGTH")
        by_date, end, pages = {}, None, 0
        for _ in range(years):
            rows = self._page(underlying, end)
            pages += 1
            new = 0
            for row in rows:
                seen = by_date.get(row["date"])
                if seen is None:
                    by_date[row["date"]] = row
                    new += 1
                elif seen != row:
                    raise VolatilityError("PAGES_DISAGREE_ABOUT_A_DATE")
            if not new:
                break                                  # nothing older is available
            end = min(by_date)
        series = [by_date[day] for day in sorted(by_date)]
        check_series(series)
        return {"underlying": underlying, "rows": series, "pages": pages}


def to_csv(rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow([row["date"].isoformat(), repr(row["iv"]), repr(row["hv"]), repr(row["price"])])
    return buffer.getvalue().encode("utf-8")


def from_csv(data):
    """Read a file written by ``to_csv``. Anything else is refused."""
    try:
        table = list(csv.reader(io.StringIO(data.decode("utf-8"))))
    except UnicodeDecodeError:
        raise VolatilityError("INVALID_VOLATILITY_FILE") from None
    if not table or tuple(table[0]) != COLUMNS:
        raise VolatilityError("INVALID_VOLATILITY_FILE")
    rows = []
    for line in table[1:]:
        try:
            if len(line) != len(COLUMNS):
                raise ValueError
            rows.append({"date": date.fromisoformat(line[0]), "iv": float(line[1]), "hv": float(line[2]), "price": float(line[3])})
        except ValueError:
            raise VolatilityError("INVALID_VOLATILITY_FILE") from None
    return check_series(rows)


def _folder(runtime_dir):
    return Path(runtime_dir).expanduser().resolve() / "volatility"


def save_history(history, runtime_dir, *, fetched_at):
    """Write the series and a small manifest under the runtime folder. Replaces the previous file for that underlying."""
    folder = _folder(runtime_dir)
    folder.mkdir(parents=True, exist_ok=True)
    data = to_csv(history["rows"])
    path = folder / (history["underlying"] + ".csv")
    path.write_bytes(data)
    manifest = {"underlying": history["underlying"], "source": OfficialCliVolatilitySource.source_name, "fetched_at": fetched_at.isoformat(),
                "rows": len(history["rows"]), "first_date": history["rows"][0]["date"].isoformat(),
                "last_date": history["rows"][-1]["date"].isoformat(), "sha256": hashlib.sha256(data).hexdigest(),
                "columns": {"iv": "vendor implied volatility, percent; construction not documented",
                            "hv": "vendor historical volatility, percent; construction not documented",
                            "price": "vendor underlying price; adjustment not documented"}}
    (folder / (history["underlying"] + ".json")).write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return path, manifest


def load_history(runtime_dir, underlying):
    if not isinstance(underlying, str) or not _UNDERLYING.fullmatch(underlying):
        raise VolatilityError("INVALID_UNDERLYING")
    path = _folder(runtime_dir) / (underlying + ".csv")
    if not path.is_file():
        raise VolatilityError("NO_SAVED_HISTORY")
    return from_csv(path.read_bytes())


def _rounded(value, places=3):
    if isinstance(value, float):
        return round(value, places)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _rounded(item, places) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_rounded(item, places) for item in value]
    return value


def vol_history(executable, *, underlying, years, runtime_dir, window=21, runner=None, clock=None):
    """Fetch, check, save and describe the volatility history of one underlying. No account, no order."""
    source = OfficialCliVolatilitySource(executable, runner=runner, clock=clock)
    summary = {"status": "FAILED", "source": source.source_name, "underlying": underlying, "orders_submitted": False, "account_queries": False}
    try:
        source.check_token()
        history = source.read_history(underlying, years=years)
        path, manifest = save_history(history, runtime_dir, fetched_at=source.clock())
        rows = history["rows"]
        summary.update(status="VOLATILITY_HISTORY_SAVED", pages=history["pages"], rows=len(rows), first_date=manifest["first_date"],
                       last_date=manifest["last_date"], saved_to=str(path), sha256=manifest["sha256"],
                       days_with_zero_iv=sum(row["iv"] == 0 for row in rows),
                       latest={"date": rows[-1]["date"].isoformat(), "iv": rows[-1]["iv"], "hv": rows[-1]["hv"]},
                       vendor_hv_matches_trailing_window=_rounded(calibrate_trailing_window(rows)[:3]),
                       implied_minus_realized=_rounded(premium_summary(rows, window)),
                       note="Descriptive statistics of the past, from overlapping windows. Not a trading rule; costs are not included.")
    except VolatilityError as error:
        summary.update(status="FAILED", code=error.code)
    return summary


def vol_compare(*, underlying, runtime_dir, forecast_csv, window=21):
    """Compare a forecast file (columns ``date,forecast`` in percent) with implied volatility on the saved history."""
    summary = {"status": "FAILED", "underlying": underlying, "orders_submitted": False, "account_queries": False}
    try:
        rows = load_history(runtime_dir, underlying)
        raw = Path(forecast_csv).read_bytes()
        if len(raw) > 4 * 1024 * 1024:
            raise VolatilityError("FORECAST_FILE_TOO_LARGE")
        table = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
        if not table or [cell.strip().lower() for cell in table[0][:2]] != ["date", "forecast"]:
            raise VolatilityError("INVALID_FORECAST_FILE")
        forecasts = {}
        for line in table[1:]:
            if not line or not "".join(line).strip():
                continue
            try:
                day, value = date.fromisoformat(line[0].strip()), float(line[1])
            except (ValueError, IndexError):
                raise VolatilityError("INVALID_FORECAST_FILE") from None
            if day in forecasts:
                raise VolatilityError("DUPLICATE_FORECAST_DATE")
            forecasts[day] = value
        summary.update(status="FORECAST_COMPARED", forecast_rows=len(forecasts), comparison=_rounded(compare_forecast(rows, forecasts, window)))
    except VolatilityError as error:
        summary.update(status="FAILED", code=error.code)
    except (OSError, UnicodeDecodeError):
        summary.update(status="FAILED", code="FORECAST_FILE_UNREADABLE")
    return summary
