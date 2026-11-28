"""Five-minute bars and quotes from the official moomoo CLI, with the same token as paper trading.

Read-only market data. Two commands only: ``kline`` for 5-minute bars and
``quote`` for the latest price. The token is checked first and refused if it
carries any trade permission or account scope, exactly as on the paper path, so
one credential policy covers the whole system. Nothing here reads an account.

Shapes observed on the real service on 2026-11-28 (market closed):
- ``kline <US.SYM> --ktype 6 --autype 0`` returns {"kline_list": [...]} with
  ``time_key`` in Unix milliseconds and ``open_price``, ``high_price``,
  ``low_price``, ``close_price``, ``volume``. ``time_key`` is the END of the bar:
  the first bar of a session is stamped open + 5 minutes and the last one the
  close. Bars are converted to bar-start time here.
- ``quote <US.SYM>...`` returns a list of rows with ``code``, ``last_price`` and
  ``data_time`` in Unix milliseconds.

Not yet verified on the real service: behaviour during a trading session. In
particular whether ``data_time`` advances with every trade, which decides
whether a quote can pass the under-five-seconds rule. Until that is observed a
stale quote simply blocks new orders.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
from uuid import uuid4

import pandas as pd

from .cli_paper_read import CliReadError, OfficialCliReader
from .marketdata import (BAR, COLUMNS, MarketDataError, _empty, _iso, _json_safe, _symbols, _utc, _write_new,
                         market_state)
from .paper_oauth_read import OAuthReadError


BARS_REQUESTED = "100"          # a full session has 78 five-minute bars; the CLI allows up to 370
# The provider's clock and this machine's clock are not the same clock. An event
# stamped up to this far after the local observation is treated as "just now".
QUOTE_CLOCK_SKEW_SECONDS = 1
_CODE = re.compile(r"US\.[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
# Failures that mean "this machine or token is not set up", as opposed to bad data.
_NOT_CONFIGURED = frozenset({"CLI_PATH_NOT_EXPLICIT", "CLI_PATH_REFUSED", "CLI_NOT_FOUND", "CLI_UNAVAILABLE",
    "TRADE_PERMISSION_PRESENT", "TRADE_OR_ACCOUNT_SCOPE_PRESENT", "UNEXPECTED_SCOPE", "CLI_STATUS_INVALID"})


class _QuoteReader(OfficialCliReader):
    """The token check plus two market-data commands. No account or order command."""

    def _permitted(self, args):
        if args == ("auth", "status"):
            return True
        if len(args) == 8 and args[0] == "kline" and args[2:] == ("--ktype", "6", "--autype", "0", "--num", BARS_REQUESTED):
            return _CODE.fullmatch(args[1]) is not None
        if 2 <= len(args) <= 14 and args[0] == "quote":
            return all(_CODE.fullmatch(code) is not None for code in args[1:]) and len(set(args[1:])) == len(args) - 1
        return False


def _number(value, *, positive):
    if value is None or isinstance(value, bool):
        raise MarketDataError("INVALID_COMPLETED_OHLCV")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise MarketDataError("INVALID_COMPLETED_OHLCV") from None
    if not math.isfinite(number) or number < 0 or positive and number == 0:
        raise MarketDataError("INVALID_COMPLETED_OHLCV")
    return number


def _bar_end(item):
    stamp = item.get("time_key") if isinstance(item, dict) else None
    if type(stamp) is not int or not 946684800000 <= stamp <= 4102444800000:      # years 2000 to 2100, milliseconds
        raise MarketDataError("INVALID_PROVIDER_BAR_TIME")
    return pd.Timestamp(stamp, unit="ms", tz="UTC")


def _normalize(payload, symbol, state, observed_at):
    """Complete, gap-free prefix of the session up to the expected bar; nothing is filled in."""
    bars = payload.get("kline_list")
    if not isinstance(bars, list) or len(bars) > 400:
        raise MarketDataError("INVALID_QUOTE_RESPONSE")
    opening, closing, expected = _utc(state["session_open"]), _utc(state["session_close"]), _utc(state["expected_bar_end"])
    expected_ends = pd.date_range(opening + BAR, expected, freq="5min")
    allowed, rows, seen = set(expected_ends), [], set()
    ignored = {"other_session": 0, "not_due_or_future": 0}
    oldest = None
    for item in bars:
        end = _bar_end(item)
        oldest = end if oldest is None or end < oldest else oldest
        if item.get("code") not in (None, "US." + symbol):
            raise MarketDataError("QUOTE_SYMBOL_MISMATCH")
        # A bar stamped exactly at the open would mean the provider labels bars
        # by their START. Every bar would then be shifted by one and the newest
        # would be a bar still forming. That convention is refused, not guessed.
        if end == opening:
            raise MarketDataError("UNVERIFIED_PROVIDER_BAR_LABEL")
        if not opening < end <= closing:
            ignored["other_session"] += 1
            continue
        # Checked before the five-minute grid: a bar that is not due yet, whatever
        # its stamp, is the one still forming and is never used.
        if end > _utc(observed_at) or end > _utc(state["as_of"]) or end > expected:
            ignored["not_due_or_future"] += 1
            continue
        if end.minute % 5 or end.second or end.microsecond:
            raise MarketDataError("QUOTE_INTERVAL_MISMATCH")
        if end in seen:
            raise MarketDataError("DUPLICATE_COMPLETED_BAR")
        seen.add(end)
        record = {"timestamp": end - BAR, "symbol": symbol,
                  **{column: _number(item.get(column + "_price"), positive=True) for column in ("open", "high", "low", "close")},
                  "volume": _number(item.get("volume"), positive=False)}
        if (record["high"] < max(record["open"], record["low"], record["close"])
                or record["low"] > min(record["open"], record["high"], record["close"])):
            raise MarketDataError("INVALID_COMPLETED_OHLC")
        rows.append(record)
    missing = sorted(allowed - seen)
    diagnostics = {"symbol": symbol, "expected_bars": len(expected_ends), "observed_complete_bars": len(rows),
                   "missing_bars": len(missing), "missing_end_sample": [_iso(value) for value in missing[:5]],
                   "latest_selected_bar_end": _iso(max(seen)) if seen else None, "ignored": ignored}
    if missing:
        # If the answer does not reach back to the open, the request window was
        # too short for that moment; that is not the same as a gap in the data.
        too_short = oldest is None or oldest > opening + BAR
        error = MarketDataError("HISTORY_WINDOW_TOO_SHORT" if too_short else "STALE_OR_INCOMPLETE_QUOTE_BATCH")
        error.symbol_diagnostic = diagnostics
        raise error
    return sorted(rows, key=lambda row: row["timestamp"]), diagnostics


class OfficialCliMarketSource:
    """Same interface as the desktop source: read_completed and read_quotes."""

    source_name = "moomoo_official_cli"

    def __init__(self, executable, *, runner=None, clock=None, timeout=30):
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._executable, self._runner, self._timeout = executable, runner, timeout
        self._reader, self._grant = None, {}

    def _fail(self, error):
        if error.code in _NOT_CONFIGURED:
            raise MarketDataError("QUOTE_NOT_CONFIGURED") from None
        if error.code == "CLI_COMMAND_FAILED" and self._grant.get("local_token_expired"):
            # The CLI's own record says the login has run out; it needs a new login by the user.
            raise MarketDataError("QUOTE_TOKEN_EXPIRED") from None
        raise MarketDataError("QUOTE_REQUEST_TIMEOUT" if error.code == "CLI_TIMEOUT_NO_RETRY"
                              else "QUOTE_PROVIDER_REJECTED" if error.code == "CLI_COMMAND_FAILED"
                              else "INVALID_QUOTE_RESPONSE") from None

    def check_token(self):
        """Once per batch of reads: the token must allow quotes and nothing that touches an account."""
        try:
            if self._reader is None:
                self._reader = _QuoteReader(self._executable, runner=self._runner, clock=self.clock, timeout=self._timeout)
            self._grant = self._reader.verify_grant()
        except (CliReadError, OAuthReadError) as error:
            self._fail(error)
        if self._grant["quote_permission"] is not True:
            raise MarketDataError("QUOTE_NOT_CONFIGURED")
        return {"scopes": self._grant["scopes"], "trade_permission": False,
                "local_token_expired": self._grant["local_token_expired"]}

    def _call(self, *args, expect=dict):
        """One read command. Failures become safe market-data codes."""
        try:
            return self._reader._json(*args, expect=expect)
        except (CliReadError, OAuthReadError) as error:
            self._fail(error)

    @staticmethod
    def _store(directory, name, payload, provenance):
        # The CLI answer as parsed and re-serialised, not the original bytes.
        contents = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf8")
        provenance["files"].append(_write_new(directory / name, contents))

    def _open(self, runtime_dir, prefix, started):
        directory = Path(runtime_dir).expanduser().resolve() / "snapshots" / (
            prefix + started.strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid4().hex)
        directory.mkdir(parents=True, exist_ok=False)
        return directory

    def read_completed(self, symbols, as_of, runtime_dir):
        symbols = _symbols(symbols)
        stamp, started = _utc(as_of), _utc(self.clock())
        if stamp > started:
            raise MarketDataError("FUTURE_AS_OF_NOT_ALLOWED")
        state = market_state(stamp)
        directory = self._open(runtime_dir, "market-", started)
        provenance = {"status": state["status"], "source": self.source_name, "read_only": True, "symbols": symbols,
            "requested_as_of": _iso(stamp), "observed_at_start": _iso(started), "calendar": _json_safe(state),
            "files": [], "coverage": [], "snapshot_dir": str(directory), "manifest_path": str(directory / "manifest.json"),
            "normalization": {"provider_timestamp_label": "bar_end", "conversion": "subtract_5_minutes",
                "verification_source": "Observed 2026-11-28: first bar of a session is stamped open + 5 minutes, the last one the close",
                "adjustment": "unadjusted (autype 0)", "stored_files": "CLI answer as parsed, not original bytes"},
            "no_fill": True, "account_queries": False, "order_methods": False}
        frame, failure = _empty(), None
        try:
            if state["status"] == "READY":
                provenance["token"] = self.check_token()
                records = []
                for symbol in symbols:
                    payload = self._call("kline", "US." + symbol, "--ktype", "6", "--autype", "0", "--num", BARS_REQUESTED)
                    self._store(directory, symbol + "-kline.json", payload, provenance)
                    rows, diagnostic = _normalize(payload, symbol, state, _utc(self.clock()))
                    records.extend(rows)
                    provenance["coverage"].append(diagnostic)
                frame = pd.DataFrame(records, columns=COLUMNS).sort_values(["timestamp", "symbol"]).reset_index(drop=True)
                csv = frame.to_csv(index=False, date_format="%Y-%m-%dT%H:%M:%SZ", lineterminator="\n").encode("utf8")
                provenance["normalized_csv"] = _write_new(directory / "bars.csv", csv)
                provenance.update(status="READY", as_of=_iso(state["expected_bar_end"]),
                    latest_bar_start=_iso(state["expected_bar_start"]), rows=len(frame),
                    market_is_open=state["market_is_open"], new_entry_allowed=state["new_entry_allowed"])
        except MarketDataError as error:
            failure = error
            provenance.update(status="FAILED", error_code=error.code)
            if hasattr(error, "symbol_diagnostic"):
                provenance["coverage"].append(error.symbol_diagnostic)
        except Exception:
            failure = MarketDataError("QUOTE_CAPTURE_FAILED")
            provenance.update(status="FAILED", error_code=failure.code)
        provenance["observed_at_end"] = _iso(self.clock())
        _write_new(directory / "manifest.json", json.dumps(provenance, ensure_ascii=False, sort_keys=True, indent=2).encode("utf8"))
        if failure is not None:
            raise MarketDataError(failure.code, provenance) from None
        return frame, provenance

    def read_quotes(self, symbols, as_of, runtime_dir):
        """Latest prices, each with the provider's own event time, all younger than five seconds."""
        symbols = _symbols(symbols)
        stamp, started = _utc(as_of), _utc(self.clock())
        if stamp > started:
            raise MarketDataError("FUTURE_AS_OF_NOT_ALLOWED")
        state = market_state(stamp)
        directory = self._open(runtime_dir, "quotes-", started)
        provenance = {"status": "REQUESTED", "source": self.source_name + "_quote", "read_only": True, "symbols": symbols,
            "requested_as_of": _iso(stamp), "observed_at_start": _iso(started), "calendar": _json_safe(state), "files": [],
            "snapshot_dir": str(directory), "manifest_path": str(directory / "manifest.json"),
            "event_time_basis": "data_time in Unix milliseconds from the quote command; whether it advances with "
                                "every trade during a session has not been observed yet",
            "freshness_rule": "younger than 5 seconds when the answer arrived, with 1 second of clock-skew allowance",
            "account_queries": False, "order_methods": False, "execution_guarantee": False}
        failure, quotes = None, None
        try:
            if not state["market_is_open"]:
                raise MarketDataError("MARKET_CLOSED")
            provenance["token"] = self.check_token()
            payload = self._call("quote", *["US." + symbol for symbol in symbols], expect=list)
            self._store(directory, "quote.json", payload, provenance)
            observed = _utc(self.clock())
            if observed < started:
                raise MarketDataError("CLOCK_REGRESSION_DURING_QUOTE")
            if not market_state(observed)["market_is_open"]:
                raise MarketDataError("MARKET_CLOSED_DURING_QUOTE")
            quotes = {}
            for row in payload:
                code = row.get("code") if isinstance(row, dict) else None
                symbol = code[3:] if isinstance(code, str) and code.startswith("US.") else None
                if symbol not in symbols or symbol in quotes:
                    raise MarketDataError("SNAPSHOT_SYMBOL_MISMATCH")
                event_ms, price = row.get("data_time"), row.get("last_price")
                if type(event_ms) is not int or not 946684800000 <= event_ms <= 4102444800000:
                    raise MarketDataError("INVALID_SNAPSHOT_FIELDS_OR_EVENT_TIME")
                event = pd.Timestamp(event_ms, unit="ms", tz="UTC")
                if not _utc(state["session_open"]) <= event < _utc(state["session_close"]):
                    raise MarketDataError("NON_RTH_SNAPSHOT_EVENT")
                # Freshness is judged at the moment the answer arrived, not at the
                # moment the request was made: a trade that printed while the CLI
                # was running is newer than ``as_of`` and is exactly what is wanted.
                # A quote from before the request window is still refused.
                age = (observed - event).total_seconds()
                if not -QUOTE_CLOCK_SKEW_SECONDS <= age < 5 or (stamp - event).total_seconds() >= 5:
                    raise MarketDataError("STALE_OR_FUTURE_SNAPSHOT_QUOTE")
                if isinstance(price, bool) or not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
                    raise MarketDataError("INVALID_SNAPSHOT_PRICE")
                last = float(price)
                quotes[symbol] = {"price": last, "last_price": last, "timestamp": _iso(event),
                    "buy_price": last, "sell_price": last, "bid_price": None, "ask_price": None,
                    "reference_kind": "last_trade_limit_reference", "timestamp_basis": "provider_quote_data_time",
                    "bid_ask_timestamp_independently_verified": False, "execution_guarantee": False,
                    "observed_at": _iso(observed), "source": self.source_name + "_quote"}
            if set(quotes) != set(symbols):
                raise MarketDataError("INCOMPLETE_SNAPSHOT_QUOTE_BATCH")
            provenance.update(status="READY", quotes=quotes,
                              oldest_quote_age_seconds=max((observed - _utc(value["timestamp"])).total_seconds()
                                                           for value in quotes.values()))
        except MarketDataError as error:
            failure = error
            provenance.update(status="NOT_CONFIGURED" if error.code == "QUOTE_NOT_CONFIGURED" else "FAILED", error_code=error.code)
        except Exception:
            failure = MarketDataError("QUOTE_CAPTURE_FAILED")
            provenance.update(status="FAILED", error_code=failure.code)
        provenance["observed_at_end"] = _iso(self.clock())
        manifest = _write_new(directory / "manifest.json",
                              json.dumps(provenance, ensure_ascii=False, sort_keys=True, indent=2).encode("utf8"))
        if failure:
            raise MarketDataError(failure.code, provenance) from None
        for quote in quotes.values():
            quote["provenance"] = {"manifest_path": str(directory / "manifest.json"), "manifest_sha256": manifest["sha256"],
                                   "raw_sha256": provenance["files"][0]["sha256"]}
        return quotes


def market_check(executable, *, symbols, benchmark, as_of, runtime_dir, runner=None, clock=None):
    """Read-only check of real 5-minute bars for one moment. Writes no journal and sends no order.

    ``as_of`` may be a past moment of a recent session, which makes the check
    possible while the market is closed. The summary has counts and times only.
    """
    names = sorted({*symbols, benchmark})
    source = OfficialCliMarketSource(executable, runner=runner, clock=clock)
    summary = {"status": "FAILED", "source": source.source_name, "symbols": names, "orders_submitted": False,
               "account_queries": False}
    try:
        # Before any folder is created: is the CLI there, and is the token acceptable?
        summary["token"] = source.check_token()
        frame, provenance = source.read_completed(names, as_of, runtime_dir)
    except MarketDataError as error:
        summary.update(code=error.code, coverage=error.provenance.get("coverage", []),
                       calendar_status=error.provenance.get("calendar", {}).get("status"))
        return summary
    summary.update(status="BARS_READ" if len(frame) else "NO_COMPLETED_BAR_FOR_THAT_MOMENT",
                   calendar_status=provenance["calendar"]["status"], rows=int(len(frame)), coverage=provenance["coverage"],
                   first_bar_start=_iso(frame["timestamp"].min()) if len(frame) else None,
                   last_bar_start=_iso(frame["timestamp"].max()) if len(frame) else None,
                   bars_needed_for_first_signal=7,
                   enough_for_a_signal=bool(len(frame)) and all(item["observed_complete_bars"] >= 7 for item in provenance["coverage"]))
    return summary
