"""Local store and commands for the read-only external market readings.

Everything is kept under ``<runtime>/external/`` on this computer:
- ``watchlist.json``: what a snapshot reads. Written with a starting list on
  first use and then the user's to edit.
- ``snapshots/<UTC date>.jsonl``: one line per reading, appended. A reading that
  failed is recorded as a failure with its code; it is never filled in.
- ``history/<source>/<id>_<interval>.csv`` with a ``.json`` manifest: candles.

Nothing here is a trading rule and nothing here can place an order. These files
are raw data from other services and are not published.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import time

from .external_markets import (BINANCE, BINANCE_REFERENCE, BINANCE_STOCK_TOKENS, HYPERLIQUID, INTERVALS, KALSHI, KRAKEN, KRAKEN_PERPS, OKX,
                               OKX_SWAPS, POLYMARKET, SOURCES, ExternalDataError, ExternalMarkets)

_WITH_HISTORY = (BINANCE, HYPERLIQUID, OKX, KRAKEN)

DEFAULT_WATCHLIST = {HYPERLIQUID: ["xyz:XYZ100", "xyz:SP500", "xyz:NVDA", "io:NVDA"],
                     OKX: ["NVDA-USDT-SWAP", "QQQ-USDT-SWAP", "SPY-USDT-SWAP"],
                     KRAKEN: ["PF_NVDAXUSD", "PF_QQQXUSD", "PF_SPYXUSD"],
                     BINANCE: ["NVDABUSDT", "SPYBUSDT", "QQQBUSDT", "BTCUSDT"], POLYMARKET: [], KALSHI: []}
# The list of the first version; a copy the user never changed is replaced by the new starting list.
_FIRST_WATCHLIST = {HYPERLIQUID: ["xyz:XYZ100", "xyz:SP500", "xyz:NVDA"],
                    BINANCE: ["NVDABUSDT", "SPYBUSDT", "QQQBUSDT", "BTCUSDT"], POLYMARKET: [], KALSHI: []}
MAX_WATCHLIST = 60
MIN_SECONDS_BETWEEN_SNAPSHOTS = 30
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\Z")
_STEP = {"5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
_COLUMNS = ("start", "open", "high", "low", "close", "volume", "trades")


def _folder(runtime_dir):
    return Path(runtime_dir) / "external"


def _plain(value):
    """A reading as JSON-ready data: datetimes become ISO text."""
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)


def load_watchlist(runtime_dir):
    """The user's list of what to read. Created with a starting list when missing; refused when malformed."""
    path = _folder(runtime_dir) / "watchlist.json"
    if not path.exists():
        _atomic(path, json.dumps(DEFAULT_WATCHLIST, indent=2).encode("utf-8"))
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ExternalDataError("INVALID_WATCHLIST") from None
    if value == _FIRST_WATCHLIST:
        _atomic(path, json.dumps(DEFAULT_WATCHLIST, indent=2).encode("utf-8"))
        value = json.loads(json.dumps(DEFAULT_WATCHLIST))
    if not isinstance(value, dict) or not set(value) <= set(SOURCES):
        raise ExternalDataError("INVALID_WATCHLIST")
    items = []
    for source in SOURCES:
        names = value.get(source, [])
        if not isinstance(names, list) or any(not isinstance(name, str) for name in names) or len(set(names)) != len(names):
            raise ExternalDataError("INVALID_WATCHLIST")
        items += [(source, name) for name in names]
    if len(items) > MAX_WATCHLIST:
        raise ExternalDataError("WATCHLIST_TOO_LONG")
    return items


def change_watchlist(runtime_dir, *, add=(), remove=()):
    """Add or remove what a snapshot reads. ``add`` and ``remove`` are (source, id) pairs; a perpetual or token code names its own venue.

    Every code is checked against what the reader can request before anything is
    written. Whether a Hyperliquid, Polymarket or Kalshi code exists right now
    is only known at the next snapshot, which reports it as failed if not.
    """
    from .external_markets import check_id, source_of
    load_watchlist(runtime_dir)                               # creates the file when missing; refuses to build on a broken one
    path = _folder(runtime_dir) / "watchlist.json"
    value = json.loads(path.read_text(encoding="utf-8"))

    def resolve(pair):
        source, name = pair
        source = source or source_of(name)
        if source is None:
            raise ExternalDataError("SOURCE_NEEDED_FOR_THIS_ID")
        return source, check_id(source, name)

    for source, name in map(resolve, add):
        names = value.setdefault(source, [])
        if name not in names:
            names.append(name)
    for source, name in map(resolve, remove):
        if name not in value.get(source, []):
            raise ExternalDataError("NOT_IN_THE_WATCHLIST")
        value[source].remove(name)
    if sum(len(names) for names in value.values()) > MAX_WATCHLIST:
        raise ExternalDataError("WATCHLIST_TOO_LONG")
    _atomic(path, json.dumps(value, indent=2).encode("utf-8"))
    return [{"source": source, "id": name} for source, name in load_watchlist(runtime_dir)]


def _alerts(runtime_dir, readings, markets, send):
    """The alert check must never cost a snapshot: whatever goes wrong in it is reported, not raised."""
    from . import external_alerts
    try:
        return external_alerts.check(runtime_dir, readings, markets=markets, send=send)
    except ExternalDataError as error:
        return {"status": "ALERT_CHECK_FAILED", "code": error.code, "alerts": []}
    except Exception as error:
        return {"status": "ALERT_CHECK_FAILED", "code": type(error).__name__, "alerts": []}


def _telegram():
    """A sender to the user's phone, or None when notices are not set up or their settings cannot be read."""
    from . import notify
    try:
        settings = notify.load_settings()
    except notify.NotifyError:
        return None
    return None if settings is None else (lambda text: notify.send(settings, text, urgent=True))


def snapshot(runtime_dir, *, markets=None, send=None):
    """Read every item of the watchlist once and append the readings to today's file."""
    markets = markets or ExternalMarkets()
    items = load_watchlist(runtime_dir)
    started = markets.clock().astimezone(timezone.utc)
    lines, failed, venues = [], [], {}
    for source, name in items:
        try:
            if source == HYPERLIQUID and ":" in name:
                # One request answers for every contract of a venue.
                venue = name.split(":")[0]
                if venue not in venues:
                    venues[venue] = {row["id"]: row for row in markets.hyperliquid_markets(venue)}
                reading = venues[venue].get(name)
                if reading is None:
                    raise ExternalDataError("EXTERNAL_MARKET_NOT_FOUND")
            else:
                reading = markets.reading(source, name)
            lines.append(_plain(reading))
        except ExternalDataError as error:
            if source == HYPERLIQUID and ":" in name:
                venues.setdefault(name.split(":")[0], {})          # do not ask the same venue again in this pass
            failed.append({"source": source, "id": name, "code": error.code})
            lines.append({"source": source, "id": name, "observed_at": _plain(started), "failed": error.code})
    path = _folder(runtime_dir) / "snapshots" / (started.strftime("%Y-%m-%d") + ".jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        for line in lines:
            handle.write(json.dumps(line, sort_keys=True, allow_nan=False) + "\n")
    good = [line for line in lines if "failed" not in line]
    alerts = _alerts(runtime_dir, good, markets, send)
    if alerts.get("composites"):
        # One line per group: the picture the venues give together, with who was used and who was left out.
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            for line in alerts["composites"]:
                handle.write(json.dumps(line, sort_keys=True, allow_nan=False) + "\n")
    return {"status": "EXTERNAL_SNAPSHOT_SAVED" if good or not items else "EXTERNAL_SNAPSHOT_FAILED", "observed_at": _plain(started),
            "alerts": alerts,
            "read": len(good), "failed": failed, "requests": markets.requests, "saved_to": str(path),
            "readings": [{key: line.get(key) for key in ("source", "id", "price", "bid", "ask", "funding_rate", "open_interest",
                                                         "volume_24h_usd", "question") if line.get(key) is not None} for line in good],
            "orders_submitted": False, "account_queries": False,
            "note": "Readings of other markets, not prices of the stocks themselves. Not a trading rule."}


def collect(runtime_dir, *, every, rounds=None, markets=None, sleeper=None, send=None, listen=None, each_round=None):
    """Take a snapshot every ``every`` seconds until interrupted (or for ``rounds`` rounds)."""
    if type(every) is not int or not MIN_SECONDS_BETWEEN_SNAPSHOTS <= every <= 86400:
        raise ExternalDataError("INVALID_COLLECT_INTERVAL")
    markets, done, last = markets or ExternalMarkets(), 0, None
    # Between two snapshots the collector either sleeps, or listens for the owner's commands on Telegram for that long.
    sleeper = sleeper or listen or time.sleep
    try:
        while rounds is None or done < rounds:
            last = snapshot(runtime_dir, markets=markets, send=send)
            done += 1
            print(json.dumps({"round": done, "observed_at": last["observed_at"], "read": last["read"], "failed": len(last["failed"]),
                              "alerts": len(last["alerts"]["alerts"]), "alert_check": last["alerts"]["status"]}), flush=True)
            if each_round is not None:
                try:
                    each_round()                             # side jobs of the collector; a failure there never stops the readings
                except Exception as error:
                    print(json.dumps({"round": done, "side_job_failed": type(error).__name__}), flush=True)
            if rounds is None or done < rounds:
                sleeper(every)
    except KeyboardInterrupt:
        pass
    return {"status": "EXTERNAL_COLLECT_STOPPED", "rounds": done, "last": last, "orders_submitted": False}


def _csv(candles):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(_COLUMNS)
    for row in candles:
        writer.writerow([row["start"].isoformat().replace("+00:00", "Z"), repr(row["open"]), repr(row["high"]), repr(row["low"]),
                         repr(row["close"]), repr(row["volume"]), "" if row["trades"] is None else row["trades"]])
    return buffer.getvalue().encode("utf-8")


def load_history(runtime_dir, source, identifier, interval):
    """Saved candles, oldest first. Raises when nothing was saved or the file is not as written."""
    name = identifier.replace(":", "_")
    if source not in _WITH_HISTORY or not _SAFE_NAME.fullmatch(name) or interval not in INTERVALS:
        raise ExternalDataError("INVALID_EXTERNAL_ID")
    path = _folder(runtime_dir) / "history" / source / f"{name}_{interval}.csv"
    try:
        rows = list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8"), newline="")))
    except FileNotFoundError:
        raise ExternalDataError("NO_SAVED_HISTORY") from None
    except (OSError, UnicodeDecodeError):
        raise ExternalDataError("INVALID_HISTORY_FILE") from None
    try:
        candles = [{"start": datetime.fromisoformat(row["start"].replace("Z", "+00:00")), **{key: float(row[key]) for key in _COLUMNS[1:6]},
                    "trades": int(row["trades"]) if row["trades"] else None} for row in rows]
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ExternalDataError("INVALID_HISTORY_FILE") from None
    if any(later["start"] <= earlier["start"] for earlier, later in zip(candles, candles[1:])):
        raise ExternalDataError("INVALID_HISTORY_FILE")
    return candles


def download_history(runtime_dir, *, source, identifier, interval="1h", days=400, markets=None, max_requests=160):
    """Download candles of one instrument and save them. Pages are joined by time; a disagreement fails the download."""
    markets = markets or ExternalMarkets()
    summary = {"status": "FAILED", "source": source, "id": identifier, "interval": interval, "orders_submitted": False,
               "account_queries": False}
    try:
        name = identifier.replace(":", "_") if isinstance(identifier, str) else ""
        if (source not in _WITH_HISTORY or not _SAFE_NAME.fullmatch(name) or interval not in INTERVALS
                or type(days) is not int or not 1 <= days <= 3000):
            raise ExternalDataError("INVALID_EXTERNAL_ID")
        now = markets.clock().astimezone(timezone.utc)
        cursor, step, found, used = now - timedelta(days=days), timedelta(seconds=_STEP[interval]), {}, 0
        if source == OKX:
            # This service pages backwards: a hundred finished candles older than a moment, then older still.
            oldest, start, complete = now, cursor, False
            while used < max_requests:
                used += 1
                page = markets.okx_candles(identifier, interval, before=oldest, limit=100)
                fresh = [row for row in page if row["start"] >= start and row["start"] not in found]
                for row in fresh:
                    found[row["start"]] = row
                if not page or page[0]["start"] <= start or not fresh:
                    complete = True                          # reached the start asked for, or the first candle there is
                    break
                oldest = page[0]["start"]
            cursor = now if complete else cursor
        while source != OKX and cursor < now and used < max_requests:
            used += 1
            if source == BINANCE:
                page = markets.binance_candles(identifier, interval, start=cursor, limit=1000)
            elif source == KRAKEN:
                page, _ = markets.kraken_candles(identifier, interval, cursor, min(now, cursor + step * 2000))
            else:
                page = markets.hyperliquid_candles(identifier, interval, cursor, min(now, cursor + step * 4000))
            for row in page:
                old = found.get(row["start"])
                # The newest candle is still forming, so only a finished candle must agree with what was read before.
                if old is not None and old != row and row["start"] + step <= now:
                    raise ExternalDataError("PAGES_DISAGREE_ABOUT_A_CANDLE")
                found[row["start"]] = row
            if page and page[-1]["start"] + step > cursor:
                cursor = page[-1]["start"] + step
            elif source in (HYPERLIQUID, KRAKEN):
                cursor += step * (4000 if source == HYPERLIQUID else 2000)       # an empty window: the contract did not exist yet
            else:
                break                                        # Binance answers from the first candle on, so empty means none
        # A candle that has not finished is not history yet.
        candles = [found[key] for key in sorted(found) if key + step <= now]
        if not candles:
            raise ExternalDataError("NO_HISTORY_RETURNED")
        data = _csv(candles)
        path = _folder(runtime_dir) / "history" / source / f"{name}_{interval}.csv"
        _atomic(path, data)
        manifest = {"source": source, "id": identifier, "interval": interval, "rows": len(candles), "fetched_at": _plain(now),
                    "first": _plain(candles[0]["start"]), "last": _plain(candles[-1]["start"]), "sha256": hashlib.sha256(data).hexdigest(),
                    "complete": cursor >= now, "times": "UTC, start of each candle",
                    "volume_unit": {BINANCE: "tokens", HYPERLIQUID: "contracts (one share or index unit each)", OKX: "shares",
                                    KRAKEN: "contracts as the service reports them; unit not confirmed"}[source],
                    "what_this_is": "candles of another market that tracks a US stock or index; not prices of the stock itself"}
        _atomic(path.with_suffix(".json"), json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))
        gaps = sum(1 for earlier, later in zip(candles, candles[1:]) if later["start"] - earlier["start"] > step)
        summary.update(status="EXTERNAL_HISTORY_SAVED", rows=len(candles), first=manifest["first"], last=manifest["last"],
                       gaps=gaps, complete=manifest["complete"], requests=used, saved_to=str(path), sha256=manifest["sha256"],
                       latest_close=candles[-1]["close"])
    except ExternalDataError as error:
        summary["code"] = error.code
    return summary


def quote(*, source, identifier, markets=None):
    """One reading, printed. Nothing is saved."""
    markets = markets or ExternalMarkets()
    try:
        return {"status": "EXTERNAL_READING", **_plain(markets.reading(source, identifier)), "orders_submitted": False,
                "account_queries": False}
    except ExternalDataError as error:
        return {"status": "FAILED", "source": source, "id": identifier, "code": error.code, "orders_submitted": False}


def find(*, source, query, markets=None, limit=25):
    """Look for instruments by a word in their name or question, the most traded first. Reads only."""
    markets = markets or ExternalMarkets()
    try:
        if not isinstance(query, str) or not re.fullmatch(r"[A-Za-z0-9 %.$-]{1,40}", query):
            raise ExternalDataError("INVALID_EXTERNAL_QUERY")
        word = query.casefold()
        if source == HYPERLIQUID:
            rows = [row for venue in markets.hyperliquid_venues() for row in _quietly(markets.hyperliquid_markets, venue)
                    if word in row["id"].casefold()]
        elif source == POLYMARKET:
            rows = [row for offset in (0, 100, 200) for row in markets.polymarket_most_traded(limit=100, offset=offset)
                    if word in row["question"].casefold()]
        elif source == KALSHI:
            rows = markets.kalshi_series(query.upper().replace(" ", ""))
            # Listed in the order of their tickers: the markets of one event belong side by side.
            return {"status": "EXTERNAL_FOUND", "source": source, "query": query, "found": len(rows), "requests": markets.requests,
                    "results": [{key: value for key, value in _plain(row).items()
                                 if key in ("id", "question", "price", "bid", "ask", "volume_24h_contracts", "open_interest", "closes_at")
                                 and value is not None} for row in rows[:400]], "orders_submitted": False}
        elif source in (BINANCE, OKX, KRAKEN):
            names = {BINANCE: BINANCE_STOCK_TOKENS + BINANCE_REFERENCE, OKX: OKX_SWAPS, KRAKEN: KRAKEN_PERPS}[source]
            rows = [{"source": source, "id": name} for name in names if word in name.casefold()]
        else:
            raise ExternalDataError("INVALID_EXTERNAL_SOURCE")
        rows.sort(key=lambda row: -(row.get("volume_24h_usd") or row.get("volume_24h_contracts") or 0))
        return {"status": "EXTERNAL_FOUND", "source": source, "query": query, "found": len(rows), "requests": markets.requests,
                "results": [{key: value for key, value in _plain(row).items()
                             if key in ("id", "question", "price", "bid", "ask", "volume_24h_usd", "volume_24h_contracts",
                                        "open_interest", "funding_rate", "closes_at") and value is not None} for row in rows[:limit]],
                "orders_submitted": False}
    except ExternalDataError as error:
        return {"status": "FAILED", "source": source, "query": query, "code": error.code, "orders_submitted": False}


def _quietly(function, *args):
    try:
        return function(*args)
    except ExternalDataError:
        return []


def latest_readings(runtime_dir, *, now, files=2):
    """The newest saved reading of each instrument, from the last ``files`` daily files. Reads files only, never the network.

    Each reading says how old it is. An instrument whose newest line is a
    failure is shown as failed: an older good value is not put in its place.
    """
    folder = _folder(runtime_dir) / "snapshots"
    try:
        paths = sorted(path for path in folder.glob("*.jsonl") if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\.jsonl", path.name))[-files:]
    except OSError:
        return []
    newest = {}
    for path in paths:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()[-5000:]
        except (OSError, UnicodeDecodeError):
            continue
        for line in lines:
            try:
                row = json.loads(line)
                key, seen = (row["source"], row["id"]), datetime.fromisoformat(row["observed_at"].replace("Z", "+00:00"))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue                                     # a damaged line is skipped, not repaired
            if isinstance(row["source"], str) and isinstance(row["id"], str) and (key not in newest or seen >= newest[key][0]):
                newest[key] = (seen, row)
    result = []
    for (source, name), (seen, row) in sorted(newest.items()):
        item = {"source": source, "id": name, "observed_at": row["observed_at"], "age_seconds": max(0, int((now - seen).total_seconds()))}
        if "failed" in row:
            item["failed"] = row["failed"]
        else:
            for key in ("price", "bid", "ask", "funding_rate", "open_interest", "volume_24h_usd", "question", "move_percent",
                        "spread_points", "since_close"):
                if isinstance(row.get(key), (int, float, str)) and not isinstance(row.get(key), bool):
                    item[key] = row[key]
            if row.get("source") == "composite":
                item.update(venues_used=len(row.get("venues_used") or []), venues_excluded=len(row.get("venues_excluded") or []),
                            inconsistent=row.get("inconsistent") is True, alerts_apply_now=row.get("alerts_apply_now") is True)
            if isinstance(row.get("venue_time"), str):
                try:
                    item["last_trade_age_seconds"] = max(0, int((seen - datetime.fromisoformat(row["venue_time"].replace("Z", "+00:00"))).total_seconds())) \
                        if row.get("venue_time_is") == "last trade" else None
                except ValueError:
                    pass
        result.append(item)
    return result
