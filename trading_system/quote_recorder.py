"""Records quotes of the watched symbols every few seconds into a local file. Read-only market data, for study later.

One ``quote`` command of the official moomoo CLI per round, for all symbols at
once, with the same quote-only token check as every other market-data read
here. Nothing here reads an account and nothing here can send an order. It runs
as its own process, beside the watch loop and never inside it, so that a slow
or failing read can never delay a stop.

What is kept: ``<runtime>/quotes/<UTC date>.csv``, one line per symbol each
time something in its quote changed. A round in which nothing changed writes
nothing, so the file shows when the provider's numbers actually moved. These are
raw quotes from the provider: they stay on this computer and are not published.

What this is not: tick data. A read every five seconds sees the latest price at
that moment, not every trade in between, and the command itself takes part of
a second. How far the provider's quote lags the market has not been measured.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
import math
import os
import time

from .cli_paper_read import CliReadError
from .overnight import MAX_SYMBOLS, _Reader, _SYMBOL
from .paper_oauth_read import OAuthReadError
from .runtime import resolve_runtime_dir

MIN_EVERY, MAX_EVERY = 2, 3600
GRANT_SECONDS = 600                 # the token is checked again this often
BACKOFF_SECONDS = 30                # after a failed read
SYMBOLS_SECONDS = 60                # the list of what is watched is read again this often
COLUMNS = ("observed_at", "symbol", "last_price", "data_time", "volume", "turnover", "pre_price", "pre_volume",
           "after_price", "after_volume", "overnight_price", "overnight_volume")


def _folder(runtime_dir):
    return resolve_runtime_dir(runtime_dir) / "quotes"


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return ""
    return repr(value) if isinstance(value, float) else str(value)


def _row(observed, item):
    """One line of the file from one quote row of the provider, or None when it is not a US quote row."""
    code = item.get("code") if isinstance(item, dict) else None
    if not isinstance(code, str) or not code.startswith("US.") or not _SYMBOL.fullmatch(code[3:]):
        return None
    stamp = item.get("data_time")
    event = ""
    if type(stamp) is int and 946684800000 <= stamp <= 4102444800000:
        event = datetime.fromtimestamp(stamp / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    part = lambda name, field: _number(item[name].get(field)) if isinstance(item.get(name), dict) else ""
    return [observed.isoformat(timespec="milliseconds").replace("+00:00", "Z"), code[3:], _number(item.get("last_price")), event,
            _number(item.get("volume")), _number(item.get("turnover")), part("pre_market", "price"), part("pre_market", "volume"),
            part("after_market", "price"), part("after_market", "volume"), part("overnight", "price"), part("overnight", "volume")]


def record(runtime_dir, executable, *, symbols, every=5, rounds=None, runner=None, clock=None, sleeper=None, report=None):
    """Read and append until interrupted (or for ``rounds`` rounds). ``symbols`` returns what to read; it is asked again each minute."""
    if type(every) is not int or not MIN_EVERY <= every <= MAX_EVERY:
        raise ValueError("INVALID_RECORD_INTERVAL")
    clock = clock or (lambda: datetime.now(timezone.utc))
    sleeper = sleeper or time.sleep
    folder = _folder(runtime_dir)
    folder.mkdir(parents=True, exist_ok=True)
    reader = _Reader(executable, runner=runner, clock=clock)
    last, names, done, written, failed = {}, [], 0, 0, 0
    checked = listed = None
    try:
        while rounds is None or done < rounds:
            now = clock()
            wait = every
            try:
                if listed is None or (now - listed).total_seconds() >= SYMBOLS_SECONDS:
                    names = [name for name in dict.fromkeys(symbols()) if isinstance(name, str) and _SYMBOL.fullmatch(name)][:MAX_SYMBOLS]
                    listed = now
                if names:
                    if checked is None or (now - checked).total_seconds() >= GRANT_SECONDS:
                        if reader.verify_grant()["quote_permission"] is not True:
                            raise CliReadError("QUOTE_NOT_PERMITTED")
                        checked = now
                    answer = reader._json("quote", *["US." + name for name in names], expect=list)
                    observed = clock()
                    lines = []
                    for item in answer:
                        row = _row(observed, item)
                        if row is None or row[1] not in names or last.get(row[1]) == row[2:]:
                            continue                        # nothing in this symbol's quote changed since its last line
                        last[row[1]] = row[2:]
                        lines.append(row)
                    if lines:
                        path = folder / (observed.strftime("%Y-%m-%d") + ".csv")
                        text = io.StringIO()
                        writer = csv.writer(text, lineterminator="\n")
                        if not path.exists():
                            writer.writerow(COLUMNS)
                        writer.writerows(lines)
                        with open(path, "a", encoding="utf-8", newline="") as handle:
                            handle.write(text.getvalue())
                        written += len(lines)
            except (CliReadError, OAuthReadError) as error:
                failed += 1
                checked = None                              # check the token again before the next read
                wait = max(every, BACKOFF_SECONDS)
                if report is not None:
                    report({"quote_read_failed": error.code, "next_try_in_seconds": wait})
            done += 1
            if rounds is None or done < rounds:
                sleeper(wait)
    except KeyboardInterrupt:
        pass
    return {"status": "QUOTE_RECORDING_STOPPED", "rounds": done, "lines_written": written, "failed_reads": failed,
            "folder": str(folder), "orders_submitted": False}


def describe(runtime_dir, *, now=None):
    """What has been recorded today: lines per symbol and the time of the newest line. Reads the local file only."""
    now = now or datetime.now(timezone.utc)
    path = _folder(runtime_dir) / (now.strftime("%Y-%m-%d") + ".csv")
    counts, newest = {}, None
    if path.is_file():
        with open(path, encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                counts[row["symbol"]] = counts.get(row["symbol"], 0) + 1
                newest = row["observed_at"]
    age = None
    if newest:
        try:
            age = int((now - datetime.fromisoformat(newest.replace("Z", "+00:00"))).total_seconds())
        except ValueError:
            age = None
    return {"status": "QUOTE_RECORD", "file": str(path), "lines_today": counts, "newest_line_at": newest, "newest_line_age_seconds": age,
            "orders_submitted": False}


def running(runtime_dir):
    """Whether a recorder holds this folder's lock right now."""
    from . import single
    path = _folder(runtime_dir) / "recorder.lock"
    if not path.exists():
        return False
    try:
        single.hold(path).close()
    except single.AlreadyRunning:
        return True
    except OSError:
        return False
    return False


def main(runtime_dir, executable, *, every, extra_symbols=(), status_only=False):
    """The command: record until Ctrl+C, or with ``status_only`` say what was recorded today."""
    if status_only:
        return {**describe(runtime_dir), "running": running(runtime_dir)}
    from . import phone_view, single
    folder = _folder(runtime_dir)
    folder.mkdir(parents=True, exist_ok=True)
    try:
        lock = single.hold(folder / "recorder.lock")
    except single.AlreadyRunning:
        return {"status": "FAILED", "reason": "A quote recorder is already running for this folder.", "orders_submitted": False}
    try:
        from .overnight import ALWAYS

        def watched():
            # The two index funds, what was named on the command line, and what the system itself watches:
            # active price alerts, shares held, the strategy's symbols.
            try:
                own = phone_view.overnight_symbols(runtime_dir)
            except Exception:
                own = []
            return [*ALWAYS, *extra_symbols, *own]
        print(json.dumps({"status": "QUOTE_RECORDING", "every_seconds": every, "folder": str(folder), "stop": "Ctrl+C"}), flush=True)
        return record(runtime_dir, executable, symbols=watched, every=every, report=lambda note: print(json.dumps(note), flush=True))
    finally:
        lock.close()
