"""First local persistent capture/decision coordinator, with LIVE unavailable.

Public research apps never import this module. The active SQLite file must be in
an explicit non-Dropbox directory. No constructor opens a broker connection.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from .veighna_bridge import BridgeError, _at, _json, _symbol
from .signals import AUTO_DISPATCH_WINDOW_SECONDS, DISPATCH_WINDOW_SECONDS, Signal, build_signal_contracts


STRATEGY_VERSION = "rth_momentum6_v1"
_CODE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
MODES = {"ALERT_ONLY", "CONFIRM_BEFORE_SEND", "AUTO_EXECUTE"}
ENVIRONMENTS = {"NONE", "SHADOW", "BROKER_PAPER"}
UNKNOWN = {"SUBMITTING", "SUBMISSION_UNKNOWN", "PERSISTENCE_FAILED"}
# NOT_SENT: the broker command provably never started, so nothing is in flight.
TERMINAL = {"FILLED_ALL", "CANCELLED_ALL", "CANCELLED_PART", "FAILED", "DISABLED", "DELETED", "REJECTED",
            "CANCELLED_BEFORE_RPC", "NOT_SENT"}
STRATEGY_ID = "rth_momentum6"
# A watch loop wakes at least every 30 seconds; a heartbeat older than this means it is not running.
WATCH_HEARTBEAT_SECONDS = 120
# A provider corrects the volume of a finished bar a little, minutes or hours later (seen 2026-11-30: 0.011% and one share).
# Up to this share of the volume first observed, the first value is kept and the capture goes on. Prices are never tolerated.
VOLUME_REVISION_TOLERANCE = 0.005
# After the close the job keeps confirming cancels and correcting the day's report for this long.
CLOSE_FOLLOW_UP_HOURS = 6


class RuntimeError(BridgeError):
    pass


def _dump(value):
    return json.dumps(_json(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stamp(value):
    return _at(value).isoformat().replace("+00:00", "Z")


def _broker_key(backend, account_id):
    if not backend or account_id is None or isinstance(account_id, bool):
        raise RuntimeError("An explicit backend and exact physical paper account ID are required.")
    return _dump([str(backend), type(account_id).__name__, account_id])


def resolve_runtime_dir(raw_path=None):
    raw_path = raw_path or os.environ.get("TRADING_RUNTIME_DIR")
    if not raw_path or not Path(raw_path).is_absolute():
        raise RuntimeError("Set an explicit absolute non-synced TRADING_RUNTIME_DIR or --runtime-dir.")
    directory = Path(raw_path).resolve()
    if any(name in part.casefold() for part in directory.parts
           for name in ("dropbox", "onedrive", "google drive", "icloud", "box sync", "alpha-lab", "alpha-paper-runtime")):
        raise RuntimeError("Use an explicit independent runtime outside Dropbox, OneDrive and other cloud-sync directories.")
    return directory


@dataclass(frozen=True)
class RuntimeConfig:
    runtime_dir: str | Path | None = None
    symbols: tuple[str, ...] = ("NVDA",)
    benchmark: str = "SPY"
    # None retains the saved policy. A new database starts ALERT_ONLY + NONE.
    automation_mode: str | None = None
    execution_environment: str | None = None
    account_scope: str | None = None
    # Legacy SDK integers and REST opaque strings are different namespaces.
    paper_account_id: int | str | None = None
    max_weight: float = .2
    cash_floor: float = .2
    max_order_notional: float = 1000
    lease_seconds: int = 900
    # User decision 2026-11-28: this system manages order lifetime itself. When
    # true, its own unfilled orders are cancelled shortly before the close, no
    # new order is sent inside that window, and a report is written every
    # trading day. It only works while the watch loop is running.
    manage_order_expiry: bool = False
    close_lead_minutes: int = 5
    # The user's limits for this strategy (policy.StrategyPolicy). Without one the
    # runtime keeps the original pilot limits: one share, 1000 USD per order.
    policy: object | None = None


class TradingRuntime:
    def __init__(self, config: RuntimeConfig, *, market_source=None, quote_provider=None,
                 paper_adapter=None, clock=None, market_state=None, next_capture_at=None, order_dispatcher=None):
        self.config = config
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.owner = uuid.uuid4().hex
        self._last_monitor_at = None
        self._last_close_at = None
        self.runtime_dir = resolve_runtime_dir(config.runtime_dir)
        self.symbols = tuple(sorted({_symbol(symbol) for symbol in config.symbols}))
        self.benchmark = _symbol(config.benchmark)
        if not self.symbols or len(self.symbols) > 12 or self.benchmark in self.symbols:
            raise RuntimeError("Configure 1 to 12 stocks and a separate benchmark.")
        if (config.account_scope is not None and (not config.account_scope or len(config.account_scope) > 80
                or any(character in config.account_scope for character in "\\/\r\n"))):
            raise RuntimeError("Use a bounded logical account_scope, not a filesystem path.")
        for value, name, low, high in ((config.max_weight, "max_weight", .01, 1),
                (config.cash_floor, "cash_floor", 0, .95),
                (config.max_order_notional, "max_order_notional", 1, 1000)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
                raise RuntimeError(f"Invalid {name}.")
        if not isinstance(config.lease_seconds, int) or not 30 <= config.lease_seconds <= 3600:
            raise RuntimeError("lease_seconds must be 30..3600.")
        if type(config.manage_order_expiry) is not bool:
            raise RuntimeError("manage_order_expiry must be an explicit boolean.")
        # One pass can take a while (several CLI calls), so the window is never shorter than 3 minutes.
        if type(config.close_lead_minutes) is not int or not 3 <= config.close_lead_minutes <= 60:
            raise RuntimeError("close_lead_minutes must be 3..60.")
        self._validate_policy(config.automation_mode, config.execution_environment)
        self.order_quantity, self.max_order_notional = 1, float(config.max_order_notional)
        if config.policy is not None:
            from .policy import StrategyPolicy
            if type(config.policy) is not StrategyPolicy or config.policy.strategy_id != STRATEGY_ID:
                raise RuntimeError(f"The strategy policy must be a validated policy for {STRATEGY_ID}.")
            if config.policy.flatten_before_close:
                # Honest refusal instead of silently holding overnight.
                raise RuntimeError("Flattening before the close is not implemented yet; set flatten_before_close to false.")
            self.order_quantity = config.policy.order_quantity
            self.max_order_notional = float(config.policy.max_notional_per_order)
        if market_state is None or next_capture_at is None:
            from . import marketdata
            market_state = market_state or marketdata.market_state
            next_capture_at = next_capture_at or marketdata.next_capture_at
        self.market_state, self.next_capture_at = market_state, next_capture_at
        self.market_source, self.quote_provider, self.paper_adapter = market_source, quote_provider, paper_adapter
        # Option chains and quotes for option tickets; set by the command line when the limits file has an options part.
        self.option_source = None
        self._last_risk_at = None
        self._notified = {}
        if order_dispatcher is not None and not callable(order_dispatcher):
            raise RuntimeError("order_dispatcher must be a callable paper gateway entrypoint.")
        self.order_dispatcher = order_dispatcher
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        database = self.runtime_dir / "journal.sqlite3"
        if database.is_symlink() or database.resolve().parent != self.runtime_dir:
            raise RuntimeError("The active database must be a regular file in the selected local runtime.")
        self._db_lock = threading.RLock()
        self.db = sqlite3.connect(database, timeout=5, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        try:
            self._schema()
            self._configure_policy()
            health = self.db.execute("SELECT kind FROM audit WHERE kind IN ('OMS_SYNC_FAILED','OMS_SYNC_RECOVERED') ORDER BY id DESC LIMIT 1").fetchone()
            self._oms_sync_failed = bool(health and health["kind"] == "OMS_SYNC_FAILED")
        except Exception:
            self.db.close()
            raise
        self._derive_identity()
        from .desk import OrderDesk
        self.desk = OrderDesk(self)

    def _derive_identity(self):
        """Bars from different sources never share a namespace: the source is part of the pool key."""
        source = getattr(self.market_source, "source_name", "moomoo_desktop")
        self.pool_key = hashlib.sha256(_dump({"symbols": self.symbols, "benchmark": self.benchmark,
                                              "source": source}).encode()).hexdigest()
        fingerprint = {"pool_key": self.pool_key, "max_weight": self.config.max_weight, "cash_floor": self.config.cash_floor}
        if self.config.policy is not None:
            # A change of the user's limits is a new strategy version.
            fingerprint["policy_id"] = self.config.policy.policy_id()
        self.strategy_version = STRATEGY_VERSION+"_"+hashlib.sha256(_dump(fingerprint).encode()).hexdigest()[:16]

    def set_market_source(self, source):
        """Choose the bar source before capturing; its name becomes part of every snapshot's identity."""
        self.market_source = source
        self._derive_identity()

    @staticmethod
    def _validate_policy(mode, environment):
        if mode is not None and mode not in MODES:
            raise RuntimeError("Unknown automation_mode.")
        if environment is not None and environment not in ENVIRONMENTS:
            raise RuntimeError("LIVE is unavailable; use NONE, SHADOW or BROKER_PAPER.")

    def _schema(self):
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY CHECK(id=1),mode TEXT NOT NULL,
          environment TEXT NOT NULL,account TEXT NOT NULL,epoch INTEGER NOT NULL,paused INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,at TEXT NOT NULL,kind TEXT NOT NULL,payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS leases(name TEXT PRIMARY KEY,owner TEXT NOT NULL,expires TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS snapshots(id TEXT PRIMARY KEY,pool_key TEXT NOT NULL,bar_end TEXT NOT NULL,
          captured_at TEXT NOT NULL,sha256 TEXT NOT NULL,csv BLOB NOT NULL,provenance TEXT NOT NULL,
          UNIQUE(pool_key,bar_end));
        CREATE TABLE IF NOT EXISTS bars(pool_key TEXT NOT NULL,symbol TEXT NOT NULL,bar_start TEXT NOT NULL,
          payload TEXT NOT NULL,PRIMARY KEY(pool_key,symbol,bar_start));
        CREATE TABLE IF NOT EXISTS signals(id TEXT PRIMARY KEY,snapshot_id TEXT NOT NULL REFERENCES snapshots(id),
          strategy_version TEXT NOT NULL,bar_end TEXT NOT NULL,environment TEXT NOT NULL,account TEXT NOT NULL,
          status TEXT NOT NULL,payload TEXT NOT NULL,UNIQUE(strategy_version,bar_end,environment,account));
        CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,signal_id TEXT NOT NULL UNIQUE REFERENCES signals(id),
          created_at TEXT NOT NULL,mode TEXT NOT NULL,environment TEXT NOT NULL,account TEXT NOT NULL,
          epoch INTEGER NOT NULL,status TEXT NOT NULL,payload TEXT NOT NULL,reason TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS intents(id TEXT PRIMARY KEY,proposal_id TEXT REFERENCES proposals(id),
          created_at TEXT NOT NULL,owner TEXT NOT NULL,status TEXT NOT NULL,payload TEXT NOT NULL,
          receipt TEXT,UNIQUE(proposal_id,id));
        CREATE TABLE IF NOT EXISTS broker_states(account TEXT PRIMARY KEY,updated_at TEXT NOT NULL,payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS executions(id TEXT PRIMARY KEY,account TEXT NOT NULL,payload TEXT NOT NULL,recorded_at TEXT);
        CREATE TABLE IF NOT EXISTS confirm_requests(proposal_id TEXT PRIMARY KEY,requested_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS notify_state(id INTEGER PRIMARY KEY CHECK(id=1),last_audit_id INTEGER NOT NULL);
        CREATE TRIGGER IF NOT EXISTS immutable_snapshot_update BEFORE UPDATE ON snapshots BEGIN
          SELECT RAISE(ABORT,'immutable snapshot'); END;
        CREATE TRIGGER IF NOT EXISTS immutable_snapshot_delete BEFORE DELETE ON snapshots BEGIN
          SELECT RAISE(ABORT,'immutable snapshot'); END;
        CREATE TRIGGER IF NOT EXISTS immutable_bar_update BEFORE UPDATE ON bars BEGIN
          SELECT RAISE(ABORT,'immutable bar'); END;
        CREATE TRIGGER IF NOT EXISTS immutable_bar_delete BEFORE DELETE ON bars BEGIN
          SELECT RAISE(ABORT,'immutable bar'); END;
        CREATE TRIGGER IF NOT EXISTS immutable_signal_update BEFORE UPDATE ON signals BEGIN
          SELECT RAISE(ABORT,'immutable signal'); END;
        """)
        # When this system first recorded each fill. A journal from before this column keeps its rows, without a time.
        if not any(row["name"] == "recorded_at" for row in self.db.execute("PRAGMA table_info(executions)")):
            self.db.execute("ALTER TABLE executions ADD COLUMN recorded_at TEXT")
        # An order ticket has no proposal. A journal created before tickets existed
        # required one; rebuild that table once, keeping every row.
        if any(row["name"] == "proposal_id" and row["notnull"] for row in self.db.execute("PRAGMA table_info(intents)")):
            self.db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE intents_migrated(id TEXT PRIMARY KEY,proposal_id TEXT REFERENCES proposals(id),
              created_at TEXT NOT NULL,owner TEXT NOT NULL,status TEXT NOT NULL,payload TEXT NOT NULL,
              receipt TEXT,UNIQUE(proposal_id,id));
            INSERT INTO intents_migrated SELECT id,proposal_id,created_at,owner,status,payload,receipt FROM intents;
            DROP TABLE intents;
            ALTER TABLE intents_migrated RENAME TO intents;
            COMMIT;
            """)

    @contextmanager
    def _transaction(self):
        with self._db_lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            else:
                self.db.execute("COMMIT")

    def _audit(self, kind, payload):
        with self._db_lock:
            self.db.execute("INSERT INTO audit(at,kind,payload) VALUES(?,?,?)", (_stamp(self.clock()), kind, _dump(payload)))

    def _configure_policy(self):
        with self._transaction():
            old = self.db.execute("SELECT * FROM policy WHERE id=1").fetchone()
            mode = self.config.automation_mode or (old["mode"] if old else "ALERT_ONLY")
            environment = self.config.execution_environment or (old["environment"] if old else "NONE")
            account = self.config.account_scope or (old["account"] if old else "local_research")
            working = self._working_intents()
            if working and old and (environment, account) != (old["environment"], old["account"]):
                raise RuntimeError("Finish/reconcile in-flight paper orders before changing environment/account scope; mode may change.")
            if working and self.config.paper_account_id is not None:
                for intent in working:
                    namespace = json.loads(intent["payload"]).get("broker_namespace")
                    if namespace and json.loads(namespace)[2] != self.config.paper_account_id:
                        raise RuntimeError("Cannot change the physical paper account while orders remain in flight.")
            if old is None:
                self.db.execute("INSERT INTO policy VALUES(1,?,?,?,?,0)", (mode, environment, account, 1))
                self._audit("POLICY_CREATED", {"mode": mode, "environment": environment, "account": account, "epoch": 1})
            elif (mode, environment, account) != (old["mode"], old["environment"], old["account"]):
                self.db.execute("UPDATE policy SET mode=?,environment=?,account=?,epoch=epoch+1 WHERE id=1", (mode, environment, account))
                self._audit("POLICY_CHANGED_NO_OLD_DISPATCH", {"mode": mode, "environment": environment, "account": account})

    def policy(self):
        return dict(self.db.execute("SELECT * FROM policy WHERE id=1").fetchone())

    def _working_intents(self):
        # An intent without a proposal comes from an order ticket, which only exists for the paper broker.
        return [dict(row) for row in self.db.execute(
                    "SELECT intents.* FROM intents LEFT JOIN proposals ON proposals.id=intents.proposal_id "
                    "WHERE proposals.environment='BROKER_PAPER' OR intents.proposal_id IS NULL")
                if row["status"] not in TERMINAL]

    def _adapter_namespace(self, adapter=None):
        adapter = self.paper_adapter if adapter is None else adapter
        if adapter is None:
            raise RuntimeError("No configured paper backend.")
        return _broker_key(getattr(adapter, "backend", None) or adapter.export_state().get("backend"), adapter.account_id)

    def bind_paper_adapter(self, adapter, quote_provider=None):
        namespace = self._adapter_namespace(adapter)
        if self.config.paper_account_id != adapter.account_id:
            raise RuntimeError("Configured account ID and adapter account ID must match exactly, including namespace/type.")
        if any(row["account"] != namespace for row in self.db.execute("SELECT account FROM broker_states")):
            raise RuntimeError("This runtime is bound to one physical backend/account; use a separate runtime directory, never migrate a ledger.")
        for intent in self._working_intents():
            old = json.loads(intent["payload"]).get("broker_namespace")
            if old and old != namespace:
                raise RuntimeError("Cannot switch backend/account with in-flight paper orders.")
        self.paper_adapter = adapter
        if quote_provider is not None:
            self.quote_provider = quote_provider
        adapter.persist_state = lambda state: self.persist_adapter_state(state, broker_namespace=namespace)
        if hasattr(adapter, "expiry_managed_by_system"):
            # The adapter refuses new orders unless the close job is really running:
            # the setting alone is not enough, a live watch loop must be beating.
            adapter.expiry_managed_by_system = self.config.manage_order_expiry and self._watch_alive(namespace)
        return namespace

    def heartbeat(self):
        """Written by the watch loop, and only by one that really runs the close job.

        A fresh heartbeat for this very broker account is what lets the adapter
        accept new orders. A loop without a ready adapter, or one that does not
        manage order lifetime, writes none.
        """
        adapter = self.paper_adapter
        if (not self.config.manage_order_expiry or adapter is None
                or getattr(adapter, "status", "NOT_CONFIGURED") not in {"READY", "SUBMISSION_UNKNOWN"}
                or self.policy()["environment"] != "BROKER_PAPER"):
            return False
        now = _at(self.clock())
        with self._db_lock:
            self.db.execute("INSERT INTO leases VALUES('watch',?,?) ON CONFLICT(name) DO UPDATE SET owner=excluded.owner,expires=excluded.expires",
                            (self._adapter_namespace(adapter), _stamp(now + timedelta(seconds=WATCH_HEARTBEAT_SECONDS))))
        return True

    def _stop_heartbeat(self):
        with self._db_lock:
            self.db.execute("DELETE FROM leases WHERE name='watch'")

    def _watch_alive(self, namespace=None):
        """Is a watch loop running the close job right now, optionally for this broker account?"""
        row = self.db.execute("SELECT owner,expires FROM leases WHERE name='watch'").fetchone()
        return bool(row and row["expires"] > _stamp(self.clock()) and (namespace is None or row["owner"] == namespace))

    def _in_close_window(self, now, market):
        """True from close_lead_minutes before the session close until the close."""
        return (market.get("status") == "READY" and market.get("session_close") is not None
                and market["session_close"] - timedelta(minutes=self.config.close_lead_minutes) <= now < market["session_close"])

    @contextmanager
    def _lease(self):
        now = _at(self.clock())
        with self._transaction():
            old = self.db.execute("SELECT * FROM leases WHERE name='coordinator'").fetchone()
            if old and old["owner"] != self.owner and old["expires"] > _stamp(now):
                raise RuntimeError("Another coordinator owns the unexpired runtime lease.")
            self.db.execute("INSERT INTO leases VALUES('coordinator',?,?) ON CONFLICT(name) DO UPDATE SET owner=excluded.owner,expires=excluded.expires",
                            (self.owner, _stamp(now+timedelta(seconds=self.config.lease_seconds))))
            abandoned = self.db.execute("SELECT id FROM intents WHERE status='SUBMITTING' AND owner<>?", (self.owner,)).fetchall()
            for row in abandoned:
                self.db.execute("UPDATE intents SET status='SUBMISSION_UNKNOWN' WHERE id=?", (row["id"],))
                self._audit("RECOVERY_SUBMISSION_UNKNOWN", {"intent_id": row["id"]})
        try:
            yield
        finally:
            self.db.execute("DELETE FROM leases WHERE name='coordinator' AND owner=?", (self.owner,))

    def _assert_lease(self):
        lease = self.db.execute("SELECT * FROM leases WHERE name='coordinator'").fetchone()
        if not lease or lease["owner"] != self.owner or lease["expires"] <= _stamp(self.clock()):
            raise RuntimeError("Runtime ownership expired; no publication or submission is permitted.")

    def capture_once(self):
        with self._lease():
            policy, as_of = self.policy(), _at(self.clock())
            if policy["paused"]:
                return self._outcome("PAUSED", {"new_orders_stopped": True, "cancelled": False, "flattened": False})
            state = self.market_state(as_of)
            if state["status"] != "READY":
                return self._outcome(state["status"], {"market": state, "broker_rpc": False})
            bar_end = _stamp(state["expected_bar_end"])
            if self.db.execute("SELECT 1 FROM snapshots WHERE pool_key=? AND bar_end=?", (self.pool_key, bar_end)).fetchone():
                return self._outcome("ALREADY_CAPTURED", {"bar_end": bar_end, "source_rpc": False})
            if self.market_source is None:
                from .marketdata import MoomooDesktopSource
                self.market_source = MoomooDesktopSource()
            try:
                frame, provenance = self.market_source.read_completed(
                    [*self.symbols, self.benchmark], as_of, self.runtime_dir)
                frame, kept_first = self._keep_first_observed_volume(frame)
                frame, canonical = self._validated_snapshot(frame, state, as_of)
            except Exception as error:
                return self._outcome("CAPTURE_FAILED", {"error_type": type(error).__name__,
                    "error_code": getattr(error, "code", "SOURCE_OR_DATA_CONTRACT"),
                    "signals_created": False, "orders_submitted": False, "positions_liquidated": False})
            sha = hashlib.sha256(canonical).hexdigest()
            snapshot_id = hashlib.sha256((self.pool_key+bar_end+sha).encode()).hexdigest()
            try:
                with self._transaction():
                    self._assert_lease()
                    for note in kept_first:
                        # Said once per corrected value, not once per capture.
                        if not self.db.execute("SELECT 1 FROM audit WHERE kind='BAR_VOLUME_REVISION_KEPT_FIRST' AND payload=?", (_dump(note),)).fetchone():
                            self._audit("BAR_VOLUME_REVISION_KEPT_FIRST", note)
                    # A correction to an earlier observed bar is evidence, not
                    # permission to rewrite a previously published signal.
                    for row in frame.itertuples(index=False):
                        payload = _dump({key: getattr(row, key) for key in ("open", "high", "low", "close", "volume")})
                        previous = self.db.execute("SELECT payload FROM bars WHERE pool_key=? AND symbol=? AND bar_start=?",
                            (self.pool_key, row.symbol, _stamp(row.timestamp))).fetchone()
                        if previous and previous["payload"] != payload:
                            raise RuntimeError("DATA_REVISION_BLOCKED")
                        self.db.execute("INSERT OR IGNORE INTO bars VALUES(?,?,?,?)", (self.pool_key, row.symbol, _stamp(row.timestamp), payload))
                    self.db.execute("INSERT INTO snapshots VALUES(?,?,?,?,?,?,?)", (snapshot_id, self.pool_key, bar_end,
                        _stamp(as_of), sha, canonical, _dump(provenance)))
                    proposal_id = self._publish(frame, snapshot_id, bar_end, as_of, policy)
                    self._audit("CAPTURE_COMMITTED", {"snapshot_id": snapshot_id, "bar_end": bar_end, "sha256": sha})
            except RuntimeError as error:
                if str(error) == "DATA_REVISION_BLOCKED":
                    return self._outcome("DATA_REVISION_BLOCKED", {"bar_end": bar_end, "signals_created": False, "orders_submitted": False})
                raise
            if policy["mode"] == "AUTO_EXECUTE":
                self._dispatch(proposal_id, confirmed=False)
            proposal = self._proposal(proposal_id)
            return self._outcome("CAPTURED", {"snapshot_id": snapshot_id, "bar_end": bar_end,
                "proposal_id": proposal_id, "proposal_status": proposal["status"], "reason": proposal["reason"]})

    def _keep_first_observed_volume(self, frame):
        """Where the provider later corrected only the volume of a stored bar, and only slightly, keep the volume first observed.

        The ledger never rewrites a bar a signal was built on. A changed price, or
        a volume changed by more than the tolerance, is left in the frame as it
        came, and the capture is then refused as a data revision. A small volume
        correction used to do the same and stopped every later capture of the day.
        """
        stored = {(row["symbol"], row["bar_start"]): json.loads(row["payload"])
                  for row in self.db.execute("SELECT symbol,bar_start,payload FROM bars WHERE pool_key=?", (self.pool_key,))}
        kept = []
        if not stored:
            return frame, kept
        frame = frame.copy()
        for index in frame.index:
            first = stored.get((frame.at[index, "symbol"], _stamp(frame.at[index, "timestamp"])))
            if first is None or any(float(frame.at[index, key]) != float(first[key]) for key in ("open", "high", "low", "close")):
                continue
            new, old = float(frame.at[index, "volume"]), float(first["volume"])
            if new != old and old > 0 and abs(new - old) <= old * VOLUME_REVISION_TOLERANCE:
                frame.at[index, "volume"] = first["volume"]
                kept.append({"symbol": frame.at[index, "symbol"], "bar_start": _stamp(frame.at[index, "timestamp"]),
                             "first_observed_volume": first["volume"], "revised_volume": new, "used": "first_observed"})
        return frame, kept

    def _validated_snapshot(self, frame, state, as_of):
        import pandas as pd
        from trading_system.replay import _validate
        frame = _validate(frame, self.benchmark, as_of=as_of)
        expected = pd.date_range(state["session_open"], state["expected_bar_end"], freq="5min", inclusive="left")
        required = set(self.symbols)|{self.benchmark}
        if set(frame.symbol) != required or any(set(group.timestamp) != set(expected) for _, group in frame.groupby("symbol")):
            raise RuntimeError("Expected a complete common within-session five-minute grid; no filling or stale snapshot.")
        canonical = frame.to_csv(index=False, date_format="%Y-%m-%dT%H:%M:%SZ", lineterminator="\n").encode()
        return frame, canonical

    def _publish(self, frame, snapshot_id, bar_end, as_of, policy):
        closes = frame.pivot(index="timestamp", columns="symbol", values="close").sort_index()
        scores = {symbol: float(closes[symbol].iloc[-1]/closes[symbol].iloc[-7]-1) if len(closes) >= 7 else None for symbol in self.symbols}
        valid = all(value is not None for value in scores.values())
        selected = [symbol for symbol, score in scores.items() if score is not None and score > 0]
        weight = min((1-self.config.cash_floor)/len(selected), self.config.max_weight) if selected else 0
        targets = {symbol: weight if symbol in selected else 0 for symbol in self.symbols} if valid else None
        business = _dump([self.strategy_version, bar_end, policy["environment"], policy["account"]])
        signal_id = hashlib.sha256(business.encode()).hexdigest()
        signal = {"scores": scores, "score_unit": "within_session_historical_return_not_forecast",
            "lookback_bars": 6, "target_weights": targets,
            "data_sha256": self.db.execute("SELECT sha256 FROM snapshots WHERE id=?", (snapshot_id,)).fetchone()[0],
            "bar_end": bar_end, "created_at": _stamp(as_of), "pool_key": self.pool_key}
        signal["contracts"] = build_signal_contracts(scores=scores, target_weights=targets,
            data_sha256=signal["data_sha256"], strategy_version=self.strategy_version,
            bar_end=bar_end, decision_at=as_of)
        self.db.execute("INSERT INTO signals VALUES(?,?,?,?,?,?,?,?)", (signal_id, snapshot_id, self.strategy_version,
            bar_end, policy["environment"], policy["account"], "READY" if valid else "WARMUP", _dump(signal)))
        proposal_id = "P"+signal_id[:30]
        if not valid:
            status, reason = "WARMUP", "Seven completed within-session bars are required; no target is inferred."
        elif policy["mode"] == "ALERT_ONLY":
            status, reason = "ALERT", "Only an alert was requested; no order intent exists."
        elif policy["mode"] == "CONFIRM_BEFORE_SEND":
            status, reason = "AWAITING_CONFIRMATION", "This policy epoch requires explicit confirmation."
        else:
            status, reason = "READY", "Automatic dispatch still requires a configured paper backend, fresh quote and risk checks."
        self.db.execute("INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?,?)", (proposal_id, signal_id, _stamp(as_of),
            policy["mode"], policy["environment"], policy["account"], policy["epoch"], status, _dump(signal), reason))
        if status == "AWAITING_CONFIRMATION":
            self._audit("PROPOSAL_STATUS", {"proposal_id": proposal_id, "status": status, "reason": reason})
        return proposal_id

    def _proposal(self, proposal_id):
        row = self.db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if row is None:
            raise RuntimeError("Unknown proposal_id.")
        return dict(row)

    def _set_proposal(self, proposal_id, status, reason):
        self.db.execute("UPDATE proposals SET status=?,reason=? WHERE id=?", (status, reason, proposal_id))
        self._audit("PROPOSAL_STATUS", {"proposal_id": proposal_id, "status": status, "reason": reason})

    def _outcome(self, status, payload):
        self._audit(status, payload)
        return _json({"status": status, **payload, "policy": self.policy(),
                      "oms_projection_healthy": not self._oms_sync_failed, "at": _at(self.clock())})

    def _dispatch(self, proposal_id, *, confirmed):
        self._assert_lease()
        row, policy, now = self._proposal(proposal_id), self.policy(), _at(self.clock())
        if row["status"] not in {"READY", "AWAITING_CONFIRMATION", "NOT_CONFIGURED"}:
            return
        if self._oms_sync_failed:
            self._set_proposal(proposal_id, "BLOCKED_OMS_SYNC", "OMS projection failed; new orders require a successful reconciliation/projection.")
            return
        if (row["epoch"] != policy["epoch"] or row["mode"] != policy["mode"]
                or row["environment"] != policy["environment"] or row["account"] != policy["account"]):
            self._set_proposal(proposal_id, "SUPERSEDED_POLICY", "Mode/environment/account changed; old alerts are never dispatched.")
            return
        if policy["paused"]:
            self._set_proposal(proposal_id, "PAUSED", "New submissions are paused; existing orders were not cancelled.")
            return
        if row["mode"] == "ALERT_ONLY" or (row["mode"] == "CONFIRM_BEFORE_SEND" and not confirmed):
            return
        if row["environment"] != "BROKER_PAPER":
            self._set_proposal(proposal_id, "NOT_CONFIGURED", "Persistent SHADOW execution is not implemented; NONE never submits. Use separate shadow-replay.")
            return
        if self.db.execute("SELECT 1 FROM intents WHERE status IN ('SUBMITTING','SUBMISSION_UNKNOWN','PERSISTENCE_FAILED') LIMIT 1").fetchone():
            self._set_proposal(proposal_id, "BLOCKED_UNKNOWN", "An unresolved intent blocks all new submissions until trusted reconciliation.")
            return
        adapter = self.paper_adapter
        if (adapter is None or self.quote_provider is None or self.config.paper_account_id is None
                or getattr(adapter, "account_id", None) != self.config.paper_account_id
                or getattr(adapter, "status", "NOT_CONFIGURED") != "READY"):
            self._set_proposal(proposal_id, "NOT_CONFIGURED", "Explicit verified US paper account, adapter and fresh quote provider are required.")
            return
        market = self.market_state(now)
        if market["status"] != "READY" or not (market["session_open"] <= now < market["session_close"]):
            self._set_proposal(proposal_id, "RISK_BLOCKED", "Paper dispatch is RTH only.")
            return
        if self.config.manage_order_expiry and self._in_close_window(now, market):
            self._set_proposal(proposal_id, "RISK_BLOCKED", "No new order is sent once the close-of-day cancel window has started.")
            return
        payload = json.loads(row["payload"])
        # This pilot never executes a delayed signal on confirmation/restart.
        # A person confirming gets the longer window; automatic dispatch keeps the short one.
        window = DISPATCH_WINDOW_SECONDS if row["mode"] == "CONFIRM_BEFORE_SEND" else AUTO_DISPATCH_WINDOW_SECONDS
        if not 0 <= (now-_at(payload["bar_end"])).total_seconds() < window:
            self._set_proposal(proposal_id, "EXPIRED", "Proposal is no longer within its dispatch window.")
            return
        try:
            contracts = {item.symbol: item for item in
                         (Signal.from_dict(value) for value in payload.get("contracts", []))}
            if set(contracts) != set(self.symbols) or len(payload["contracts"]) != len(self.symbols):
                raise RuntimeError("The proposal requires one immutable signal contract per symbol.")
            for symbol, contract in contracts.items():
                contract.validate_for_execution(now)
                if (contract.strategy_version != self.strategy_version
                        or contract.data_sha256 != payload["data_sha256"]
                        or _stamp(contract.bar_end) != payload["bar_end"]
                        or contract.target_quantity != int(payload["target_weights"][symbol] > 0)):
                    raise RuntimeError("Signal contract does not match the durable proposal.")
            namespace = self.bind_paper_adapter(adapter)
            stored = self.db.execute("SELECT payload FROM broker_states WHERE account=?", (namespace,)).fetchone()
            if stored:
                adapter.restore_state(json.loads(stored["payload"]))
            reconciliation = adapter.reconcile()
            if reconciliation.get("status") not in {"queried", "matched"} or getattr(adapter, "requires_reconciliation", True):
                raise RuntimeError("Paper account has unresolved reconciliation state.")
            if any(str(order.get("order_status", "")) not in TERMINAL for order in reconciliation.get("orders", [])):
                raise RuntimeError("A working paper order must finish/reconcile before another target is submitted.")
            positions = {str(position["code"]): position for position in reconciliation.get("positions", [])}
            funds = reconciliation.get("funds", [])
            if len(funds) != 1:
                raise RuntimeError("A unique USD equity/cash observation is required.")
            equity, usd_cash = float(funds[0]["total_assets"]), float(funds[0]["us_cash"])
            if not math.isfinite(equity) or equity <= 0 or not math.isfinite(usd_cash) or usd_cash < 0:
                raise RuntimeError("USD equity/cash is unavailable; buying power is not a substitute.")
            owned = {symbol: 0. for symbol in self.symbols}
            for execution_row in self.db.execute("SELECT payload FROM executions WHERE account=?", (namespace,)):
                execution = json.loads(execution_row["payload"])
                symbol = execution.get("symbol")
                if symbol not in owned:
                    continue
                if execution.get("side") not in {"BUY", "SELL"}:
                    raise RuntimeError("Persisted execution side is unknown; ownership cannot be inferred.")
                owned[symbol] += float(execution["quantity"])*(1 if execution["side"] == "BUY" else -1)
            quotes = self.quote_provider(list(self.symbols), _at(self.clock()))
            now = _at(self.clock())
            if not isinstance(quotes, dict) or set(quotes) != set(self.symbols):
                raise RuntimeError("Quote provider must return every configured stock.")
            if not 0 <= (now-_at(payload["bar_end"])).total_seconds() < window:
                raise RuntimeError("Proposal expired during broker/quote checks.")
            planned = []
            for symbol in self.symbols:
                quote = quotes[symbol]
                price, quote_at = float(quote["price"]), _at(quote["timestamp"])
                if not math.isfinite(price) or price <= 0 or not 0 <= (now-quote_at).total_seconds() < 5:
                    raise RuntimeError("A fresh quote (age <5s) is required; bar-close references cannot submit.")
                position = positions.get(f"US.{symbol}", {})
                held = float(position.get("qty", 0))
                sellable = float(position["can_sell_qty"]) if held else 0
                # The strategy is either out (0 shares) or in (order_quantity shares),
                # and only manages shares it bought itself.
                size = self.order_quantity
                if (held != int(held) or sellable != int(sellable) or held < 0
                        or not 0 <= sellable <= held or owned[symbol] != held):
                    raise RuntimeError("Only known whole-share long positions bought by this system are managed; no account migration.")
                contracts[symbol].validate_for_execution(now)
                target = contracts[symbol].target_quantity*size
                # The order gateway takes at most this many shares in one order. A larger
                # position (the size was lowered since it was bought) is reduced in steps,
                # so the strategy can always get out of what it bought.
                share_limit = int(getattr(self.order_dispatcher, "max_shares", size))
                delta = max(target-int(held), -share_limit)
                if delta > share_limit:
                    raise RuntimeError("Order size exceeds the share limit of the order gateway; nothing is sent.")
                if delta:
                    price = float(quote.get("buy_price" if delta > 0 else "sell_price", quote["price"]))
                    if not math.isfinite(price) or price <= 0:
                        raise RuntimeError("Invalid side-specific limit reference.")
                    if delta > 0 and self.entries_blocked():
                        raise RuntimeError("Daily loss stop: nothing new is opened today.")
                    # The per-order limit bounds what a buy may spend; a sell only closes.
                    if delta > 0 and delta*price > self.max_order_notional or delta < 0 and sellable < -delta:
                        raise RuntimeError("Order size, per-order limit or sellable-share risk check failed.")
                    # A declared conservative fee reserve is a pilot budget,
                    # not a broker fee quote. Reconcile actual cash before the
                    # next intent; never use margin power as cash or equity.
                    fee_reserve = max(1., abs(delta)*price*.01)
                    after_equity = equity-fee_reserve
                    after_cash = usd_cash-price*delta-fee_reserve
                    if (after_equity <= 0 or target*price > self.config.max_weight*after_equity
                            or after_cash < self.config.cash_floor*after_equity):
                        raise RuntimeError("The target violates the USD equity cap or cash floor after fee reserve.")
                    planned.append({"symbol": symbol, "side": "BUY" if delta > 0 else "SELL", "quantity": abs(delta),
                                    "price": price, "quote_at": _stamp(quote_at), "fee_reserve": fee_reserve,
                                    "usd_equity": equity, "usd_cash": usd_cash, "owned_quantity": owned[symbol],
                                    "broker_namespace": namespace})
            planned.sort(key=lambda item: (item["side"] != "SELL", item["symbol"]))
        except Exception as error:
            self._set_proposal(proposal_id, "RISK_BLOCKED", f"Pre-submission checks failed ({type(error).__name__}); no new order.")
            return
        if not planned:
            self._set_proposal(proposal_id, "NO_ACTION", "Queried paper positions already match 0/1-share pilot targets.")
            return
        for number, economics in enumerate(planned):
            intent_id = "I"+hashlib.sha256((proposal_id+economics["symbol"]+economics["side"]).encode()).hexdigest()[:40]
            with self._transaction():
                self._assert_lease()
                current_policy = self.policy()
                if current_policy["paused"] or current_policy["epoch"] != policy["epoch"]:
                    self._set_proposal(proposal_id, "SUPERSEDED_POLICY", "Policy changed during risk checks; no new intent.")
                    return
                if self.db.execute("SELECT 1 FROM intents WHERE id=?", (intent_id,)).fetchone():
                    self._set_proposal(proposal_id, "BLOCKED_EXISTING_INTENT", "An existing intent is never resent from a proposal.")
                    return
                self.db.execute("INSERT INTO intents VALUES(?,?,?,?,?,?,NULL)", (intent_id, proposal_id, _stamp(now),
                    self.owner, "SUBMITTING", _dump(economics)))
                self._audit("INTENT_COMMITTED_BEFORE_RPC", {"intent_id": intent_id, "proposal_id": proposal_id})
            try:
                # Repeat immediately before crossing the actual RPC boundary;
                # slow queries, SQLite commits or policy changes do not grant
                # permission to use an old quote/expired proposal.
                send_at = _at(self.clock())
                send_market, send_policy = self.market_state(send_at), self.policy()
                self._assert_lease()
                if (send_policy["paused"] or send_policy["epoch"] != policy["epoch"]
                        or send_market["status"] != "READY"
                        or not send_market["session_open"] <= send_at < send_market["session_close"]
                        or not 0 <= (send_at-_at(economics["quote_at"])).total_seconds() < 5
                        or not 0 <= (send_at-_at(payload["bar_end"])).total_seconds() < window
                        or (self.config.manage_order_expiry and self._in_close_window(send_at, send_market))):
                    with self._transaction():
                        self.db.execute("UPDATE intents SET status='CANCELLED_BEFORE_RPC' WHERE id=?", (intent_id,))
                        self._set_proposal(proposal_id, "RISK_BLOCKED", "Market/policy/quote/proposal changed before RPC; committed intent was not sent.")
                    return
                submit = self.order_dispatcher or adapter.submit_limit
                receipt = submit(client_id=intent_id, symbol=economics["symbol"], side=economics["side"],
                    quantity=economics["quantity"], price=economics["price"], quote_at=economics["quote_at"], as_of=send_at)
                with self._transaction():
                    # Durable callback state may already contain a later fill;
                    # a delayed submit response must not regress that truth.
                    self.db.execute("UPDATE intents SET status=CASE WHEN status='SUBMITTING' THEN ? ELSE status END,receipt=? WHERE id=?",
                                    (receipt["status"], _dump(receipt), intent_id))
                    self._audit("PAPER_SUBMISSION_RETURNED", {"intent_id": intent_id, "status": receipt["status"]})
            except Exception as error:
                known = getattr(adapter, "intents", {})
                recorded = known.get(intent_id, {}).get("status")
                # Either the adapter recorded NOT_SENT, or it refused before saving anything.
                not_sent = recorded == "NOT_SENT" or (getattr(error, "not_sent", False) is True and intent_id not in known)
                with self._transaction():
                    if not_sent:
                        # The adapter proved the broker command never started.
                        self.db.execute("UPDATE intents SET status='NOT_SENT' WHERE id=?", (intent_id,))
                        self._set_proposal(proposal_id, "NOT_SENT", "The order was not sent; nothing reached the broker. It is never resent.")
                    else:
                        self.db.execute("UPDATE intents SET status='SUBMISSION_UNKNOWN' WHERE id=?", (intent_id,))
                        self._set_proposal(proposal_id, "SUBMISSION_UNKNOWN", f"Submission requires reconciliation ({type(error).__name__}); no retry.")
                return
            # One submit per capture/confirmation. Further targets wait for a
            # genuinely new signal after fills/reconciliation, never rapid loops.
            self._set_proposal(proposal_id, "DISPATCHED", "One-share paper intent submitted; broker fills remain external evidence.")
            if len(planned) > 1:
                self._audit("ADDITIONAL_TARGETS_NOT_DISPATCHED", {"proposal_id": proposal_id, "count": len(planned)-1})
            return

    def persist_adapter_state(self, state, *, broker_namespace=None):
        """Bridge sink: SQLite FULL transaction commits before RPC/event return."""
        if (state.get("execution_environment") != "BROKER_PAPER"
                or state.get("account_id") != self.config.paper_account_id or self.config.paper_account_id is None):
            raise RuntimeError("Adapter state does not belong to the selected paper account.")
        account = _broker_key(state.get("backend"), state["account_id"])
        if broker_namespace is not None and broker_namespace != account:
            raise RuntimeError("An old callback cannot migrate into another physical broker/account namespace.")
        with self._transaction():
            previous = self.db.execute("SELECT payload FROM broker_states WHERE account=?", (account,)).fetchone()
            if previous:
                old = json.loads(previous["payload"])
                if old.get("backend") != state.get("backend") or old.get("account_id") != state.get("account_id"):
                    raise RuntimeError("Never mix backend/account identities in persisted broker state.")
                for order_id, order in old.get("orders", {}).items():
                    new = state.get("orders", {}).get(order_id, {})
                    if new.get("cum_qty", -1) < order.get("cum_qty", 0):
                        raise RuntimeError("Broker-state cumulative quantity cannot regress.")
                    if (order.get("status") in TERMINAL and new.get("status") != order["status"]
                            or order.get("updated_at") and (not new.get("updated_at") or new["updated_at"] < order["updated_at"])):
                        raise RuntimeError("Broker-state terminal status or update timestamp cannot regress.")
                # A cancel record never disappears. Within one attempt it only moves
                # forward; RETRY_ALLOWED ends an attempt, and only a higher attempt
                # number may start again from SUBMITTING.
                progress = {"SUBMITTING": 0, "ACKNOWLEDGED": 1, "SUBMISSION_UNKNOWN": 2, "RETRY_ALLOWED": 3}
                for order_id, cancel in old.get("cancel_intents", {}).items():
                    new = state.get("cancel_intents", {}).get(order_id, {})
                    old_attempt, new_attempt = cancel.get("attempt", 1), new.get("attempt", 1)
                    if (new.get("status") not in progress or type(new_attempt) is not int or new_attempt < old_attempt
                            or (new_attempt == old_attempt
                                and progress[new["status"]] < progress.get(cancel.get("status"), 0))
                            or (new_attempt > old_attempt and cancel.get("status") != "RETRY_ALLOWED")):
                        raise RuntimeError("A durable cancel intent cannot regress or disappear.")
                for client_id, intent in old.get("intents", {}).items():
                    new = state.get("intents", {}).get(client_id, {})
                    if intent.get("status") in TERMINAL and new.get("status") != intent["status"]:
                        raise RuntimeError("A durable terminal intent cannot regress.")
            self.db.execute("INSERT INTO broker_states VALUES(?,?,?) ON CONFLICT(account) DO UPDATE SET updated_at=excluded.updated_at,payload=excluded.payload",
                            (account, _stamp(self.clock()), _dump(state)))
            for client_id, intent in state.get("intents", {}).items():
                current = self.db.execute("SELECT status,payload FROM intents WHERE id=?", (client_id,)).fetchone()
                if current and json.loads(current["payload"]).get("broker_namespace") == account:
                    # A final row in the journal is never reopened by adapter memory.
                    if current["status"] in TERMINAL and intent["status"] != current["status"]:
                        continue
                    self.db.execute("UPDATE intents SET status=?,receipt=? WHERE id=?", (intent["status"], _dump(intent), client_id))
            for execution in state.get("executions", []):
                key = hashlib.sha256(_dump([state["backend"], state["account_id"], execution["order_id"], execution["cumulative_quantity"]]).encode()).hexdigest()
                added = self.db.execute("INSERT OR IGNORE INTO executions(id,account,payload,recorded_at) VALUES(?,?,?,?)",
                                        (key, account, _dump(execution), _stamp(self.clock()))).rowcount
                if added:
                    self._audit("FILL_RECORDED", {key: execution.get(key) for key in ("symbol", "side", "quantity", "price", "instrument")})
            self._audit("BROKER_STATE_DURABLE", {"account": account, "order_count": len(state.get("orders", {}))})
        # SQLite has committed. An OMS observer is a projection of that truth,
        # not a second journal, broker operation or reason to roll SQL back.
        self._sync_oms(state)

    def _sync_oms(self, state, *, recovery=False):
        observer = getattr(self.order_dispatcher, "sync_from_state", None)
        if not callable(observer):
            return not self._oms_sync_failed
        try:
            observer(json.loads(_dump(state)))
        except Exception as error:
            self._oms_sync_failed = True
            self._audit("OMS_SYNC_FAILED", {"state_committed": True, "error_type": type(error).__name__,
                "broker_namespace": _broker_key(state.get("backend"), state.get("account_id")),
                "new_orders_blocked": True})
            return False
        if recovery and self._oms_sync_failed:
            self._oms_sync_failed = False
            self._audit("OMS_SYNC_RECOVERED", {"state_committed": True, "full_state_projected": True})
        return not self._oms_sync_failed

    def reconcile(self, *, only_working=False):
        """Read/recover owned paper orders even while paused or in alert mode.

        It never dispatches a proposal. Unknown intents only become known through
        the adapter's exact unique remark/economics/account query matching.
        """
        with self._lease():
            if self.policy()["environment"] != "BROKER_PAPER" or self.paper_adapter is None:
                return self._outcome("NOT_CONFIGURED", {"operation": "reconcile", "orders_submitted": False})
            adapter = self.paper_adapter
            if getattr(adapter, "account_id", None) != self.config.paper_account_id or getattr(adapter, "status", "NOT_CONFIGURED") not in {"READY", "SUBMISSION_UNKNOWN"}:
                return self._outcome("NOT_CONFIGURED", {"operation": "reconcile", "orders_submitted": False})
            namespace = self.bind_paper_adapter(adapter)
            owned = [intent for intent in self._working_intents() if json.loads(intent["payload"]).get("broker_namespace") == namespace]
            if only_working and not owned:
                return {"status": "NO_WORKING_ORDERS", "orders_submitted": False}
            try:
                stored = self.db.execute("SELECT payload FROM broker_states WHERE account=?", (namespace,)).fetchone()
                state = json.loads(stored["payload"]) if stored else adapter.export_state()
                for intent in owned:
                    if intent["status"] not in UNKNOWN or intent["id"] in state["intents"]:
                        continue
                    economics = json.loads(intent["payload"])
                    payload = {"symbol": economics["symbol"], "side": economics["side"],
                               "quantity": economics["quantity"], "price": str(economics["price"])}
                    if economics.get("instrument") == "OPTION":
                        # Written as the adapter writes it, so the rebuilt intent equals the lost one.
                        payload.update(price=format(Decimal(str(economics["price"])).normalize(), "f"),
                                       instrument="OPTION", effect=economics["effect"])
                    state["intents"][intent["id"]] = {"client_id": intent["id"], "order_id": None,
                                                      "status": "SUBMISSION_UNKNOWN", "payload": payload}
                adapter.restore_state(state)
                report = adapter.reconcile()
                self._sync_oms(adapter.export_state(), recovery=True)
                remaining = any(intent["status"] in UNKNOWN and json.loads(intent["payload"]).get("broker_namespace") == namespace
                                for intent in self._working_intents())
                return self._outcome("RECONCILED" if report.get("status") in {"queried", "matched"}
                    and not remaining and not getattr(adapter, "requires_reconciliation", True) else "RECONCILIATION_PENDING",
                    {"operation": "reconcile", "broker_namespace": namespace, "broker_status": report.get("status"),
                     "unknown_resolution": report.get("unknown_resolution", []), "orders_submitted": False})
            except Exception as error:
                return self._outcome("RECONCILIATION_FAILED", {"error_type": type(error).__name__, "orders_submitted": False})

    def monitor_once(self):
        now = _at(self.clock())
        if self._last_monitor_at is not None and (now-self._last_monitor_at).total_seconds() < 30:
            return {"status": "MONITOR_NOT_DUE", "orders_submitted": False}
        result = self.reconcile(only_working=True)
        if result["status"] not in {"NOT_CONFIGURED", "NO_WORKING_ORDERS"}:
            self._last_monitor_at = now
        return result

    def close_of_day(self):
        """Cancel this system's own unfilled orders shortly before the close and report.

        The broker returns no usable order duration, so lifetime is managed here.
        Inside the last ``close_lead_minutes`` of the session every order of this
        system that can still trade is cancelled through the normal owned-order
        cancel path, and a report for the day is written, also when there was
        nothing to cancel. Orders placed by hand are never touched or listed.

        It acts only when called inside that window: if this process is not
        running at the close, nothing is cancelled and no report is written.
        """
        from .policy import daily_cancel_report

        base = {"operation": "close_of_day", "orders_submitted": False, "flattened": False}
        if not self.config.manage_order_expiry:
            return {"status": "EXPIRY_NOT_MANAGED", **base}
        adapter = self.paper_adapter
        if self.policy()["environment"] != "BROKER_PAPER" or adapter is None:
            return {"status": "NOT_CONFIGURED", **base}
        now = _at(self.clock())
        market = self.market_state(now)
        if self._in_close_window(now, market):
            session_date = market["session_close"].date()
            stamp = session_date.isoformat()
            if not any(json.loads(row["payload"]).get("date") == stamp for row in
                       self.db.execute("SELECT payload FROM audit WHERE kind='CLOSE_WINDOW_ENTERED' ORDER BY id DESC LIMIT 5")):
                with self._transaction():
                    self._audit("CLOSE_WINDOW_ENTERED", {"date": stamp, "close": _stamp(market["session_close"])})
        else:
            # After the close the job keeps going for the latest session until its
            # cancels are confirmed and its report is final: a cancel is asynchronous.
            entered = self.db.execute("SELECT payload FROM audit WHERE kind='CLOSE_WINDOW_ENTERED' ORDER BY id DESC LIMIT 1").fetchone()
            latest = json.loads(entered["payload"]) if entered else None
            if (latest is None or not timedelta(0) <= now - _at(latest["close"]) <= timedelta(hours=CLOSE_FOLLOW_UP_HOURS)
                    or self._last_close_report(latest["date"]).get("final") is True):
                return {"status": "NOT_IN_CLOSE_WINDOW", **base}
            stamp = latest["date"]
            session_date = datetime.fromisoformat(stamp).date()
        namespace = self._adapter_namespace(adapter)
        # Tickets are day orders too: whatever is still unconfirmed, unsent or armed stops here.
        if self._in_close_window(now, market):
            expired_now = self.desk.expire_day()
            if expired_now:
                with self._transaction():
                    self._audit("TICKETS_EXPIRED_AT_CLOSE", {"date": stamp, "count": expired_now})
        expired_tickets = sum(json.loads(row["payload"]).get("count", 0) for row in
                              self.db.execute("SELECT payload FROM audit WHERE kind='TICKETS_EXPIRED_AT_CLOSE'")
                              if json.loads(row["payload"]).get("date") == stamp)

        def own_working():
            return [intent for intent in self._working_intents()
                    if json.loads(intent["payload"]).get("broker_namespace") == namespace]

        # Reconcile first, so that an order with an unknown outcome that can be
        # found at the broker becomes a cancel target instead of being overlooked.
        if own_working():
            self.reconcile()
        outcomes = {}
        already = {json.loads(row["payload"])["client_id"] for row in
                   self.db.execute("SELECT payload FROM audit WHERE kind='CLOSE_CANCEL_REQUESTED'")
                   if json.loads(row["payload"]).get("date") == stamp}
        targets = [intent["id"] for intent in own_working() if intent["status"] not in UNKNOWN]
        for client_id in targets:
            if client_id not in already:
                with self._transaction():
                    self._audit("CLOSE_CANCEL_REQUESTED", {"date": stamp, "client_id": client_id})
                already.add(client_id)
            outcomes[client_id] = self.cancel(client_id)["status"]
        if targets:
            self.reconcile()
        stored = self.db.execute("SELECT payload FROM broker_states WHERE account=?", (namespace,)).fetchone()
        state = json.loads(stored["payload"]) if stored else {"intents": {}, "orders": {}}
        rows = []
        for client_id in sorted(already):
            order = state["orders"].get(state["intents"].get(client_id, {}).get("order_id"))
            if order and order["status"] in {"CANCELLED_ALL", "CANCELLED_PART"} and order["cum_qty"] < order["quantity"]:
                rows.append({"strategy_id": STRATEGY_ID, "symbol": order["symbol"], "side": order["side"],
                             "quantity": order["quantity"], "filled_quantity": order["cum_qty"]})
        # Everything of this system that can still trade, or whose fate is not known.
        remaining = own_working()
        unknown = [intent for intent in remaining if intent["status"] in UNKNOWN]
        stale = [intent for intent in remaining if intent["created_at"][:10] < stamp]
        unconfirmed = len(remaining)
        report = daily_cancel_report(session_date, rows)
        text = report["text"]
        if unconfirmed and not rows:
            # "Nothing to cancel" would be false while something is still unresolved.
            text = text.replace(f"{stamp} 收盘前没有需要撤掉的未成交订单。", f"{stamp} 收盘前的撤单尚未完成。")
        if unconfirmed:
            text += f"\n注意：本系统有 {unconfirmed} 张订单尚未确认结束，可能仍在挂单，请在 App 中核对。"
        if unknown:
            text += f"\n其中 {len(unknown)} 张是下单结果不明的订单，系统无法撤销，需要人工核对。"
        if stale:
            text += f"\n其中 {len(stale)} 张来自更早的交易日，今日订单列表中已查不到，状态无法确认。"
        if expired_tickets:
            text += f"\n另有 {expired_tickets} 张订单票据（未确认、未发出或仍在盯盘的止损）在收盘时失效，明天不再有效。"
        final = unconfirmed == 0
        digest = hashlib.sha256(text.encode()).hexdigest()
        if self._last_close_report(stamp).get("digest") != digest:
            directory = self.runtime_dir / "reports"
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"close-{stamp}.txt").write_text(text + "\n", encoding="utf-8")
            with self._transaction():
                self._audit("DAILY_CANCEL_REPORT", {"date": stamp, "digest": digest, "final": final,
                    "cancelled_orders": report["cancelled_orders"], "unconfirmed_cancels": unconfirmed,
                    "unknown_outcomes": len(unknown), "stale_orders": len(stale), "text": text})
        if final:
            self._write_daily_result(session_date)
        return {"status": "CLOSE_OF_DAY_DONE" if final else "CLOSE_OF_DAY_PENDING", **base, "date": stamp,
                "cancel_requests": outcomes, "cancelled_orders": report["cancelled_orders"],
                "unconfirmed_cancels": unconfirmed, "unknown_outcomes": len(unknown), "stale_orders": len(stale),
                "report": text}

    def position_book(self, *, marks=None, today=None):
        """What this system holds and has made or lost, from its own recorded fills. Journal read only."""
        from zoneinfo import ZoneInfo
        from .positions import build_book
        rows = []
        for row in self.db.execute("SELECT payload,recorded_at FROM executions ORDER BY rowid"):
            rows.append({**json.loads(row["payload"]), "recorded_at": row["recorded_at"]})
        today = today or _at(self.clock()).astimezone(ZoneInfo("America/New_York")).date()
        return build_book(rows, today=today, marks=marks)

    def _marks(self, book):
        """Current prices for the positions of a book, where one can be had. A missing price stays missing."""
        marks, now = {}, _at(self.clock())
        stocks = [item["symbol"] for item in book["positions"] if item["instrument"] == "EQUITY"]
        if stocks and self.quote_provider is not None:
            try:
                for symbol, quote in self.quote_provider(stocks, now).items():
                    if 0 <= (_at(self.clock()) - _at(quote["timestamp"])).total_seconds() < 60:
                        marks[symbol] = str(quote["price"])
            except Exception:
                pass
        source = getattr(self, "option_source", None)
        for item in book["positions"]:
            if item["instrument"] != "OPTION" or source is None:
                continue
            try:
                from .options import OptionContract
                quote = source.read_quote(OptionContract.parse_symbol(item["symbol"]))
                if quote["usable"]:
                    marks[item["symbol"]] = str((quote["bid"] + quote["ask"]) / 2)      # the middle of a usable two-sided quote
            except Exception:
                pass
        return marks

    def _write_daily_result(self, session_date):
        """Once a day, after this system's orders have all ended: what was traded, made and is still held."""
        from .positions import BookError, daily_report
        stamp = session_date.isoformat()
        if any(json.loads(row["payload"]).get("date") == stamp for row in
               self.db.execute("SELECT payload FROM audit WHERE kind='DAILY_RESULT_REPORT' ORDER BY id DESC LIMIT 10")):
            return
        try:
            book = self.position_book(today=session_date)
            book = self.position_book(today=session_date, marks=self._marks(book))
            text = daily_report(book)
        except BookError as error:
            # The fills on record do not add up. Saying so is the report.
            text, book = f"{stamp} 无法生成当日盈亏：成交记录不自洽（{error.code}），需要人工核对。", None
        directory = self.runtime_dir / "reports"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"result-{stamp}.txt").write_text(text + "\n", encoding="utf-8")
        with self._transaction():
            self._audit("DAILY_RESULT_REPORT", {"date": stamp, "text": text, "realized_today": book["today"]["realized_usd"] if book else None,
                                               "realized_total": book["realized_usd"] if book else None,
                                               "positions": len(book["positions"]) if book else None})

    def _ny_date(self):
        from zoneinfo import ZoneInfo
        return _at(self.clock()).astimezone(ZoneInfo("America/New_York")).date()

    def entries_blocked(self):
        """The daily loss stop of today, if one was recorded. Journal read only.

        While it stands nothing new is opened: no stock buy, no option bought to
        open. Sells, closes, cancels and stops go on, and nothing is flattened.
        It ends with the New York day; nothing clears it earlier.
        """
        stamp = self._ny_date().isoformat()
        for row in self.db.execute("SELECT payload FROM audit WHERE kind='DAILY_LOSS_STOP' ORDER BY id DESC LIMIT 5"):
            item = json.loads(row["payload"])
            if item.get("date") == stamp:
                return item
        return None

    def risk_check(self):
        """Compare today's result with the user's daily loss limit; record a stop when it is reached. At most once a minute."""
        policy = self.config.policy
        limit = getattr(policy, "max_daily_loss", None) if policy is not None else None
        if limit is None or self.policy()["environment"] != "BROKER_PAPER":
            return {"status": "NO_DAILY_LOSS_LIMIT"}
        now = _at(self.clock())
        if self._last_risk_at is not None and 0 <= (now - self._last_risk_at).total_seconds() < 60:
            return {"status": "RISK_CHECK_NOT_DUE"}
        self._last_risk_at = now
        if self.entries_blocked():
            return {"status": "DAILY_LOSS_STOP_ACTIVE"}
        from .positions import BookError, day_result
        try:
            book = self.position_book()
            book = self.position_book(marks=self._marks(book))
            result = day_result(book)
        except BookError as error:
            # A book that cannot be built cannot vouch for anything: stop opening, and say why.
            with self._transaction():
                self._audit("DAILY_LOSS_STOP", {"date": self._ny_date().isoformat(), "reason": "BOOK_UNREADABLE", "code": error.code,
                                               "limit": limit, "result": None})
            return {"status": "DAILY_LOSS_STOP_RECORDED", "reason": "BOOK_UNREADABLE"}
        if result > -Decimal(limit):
            return {"status": "WITHIN_DAILY_LOSS_LIMIT", "result": format(result, "f"),
                    "positions_without_a_price": len(book["positions_without_a_price"])}
        with self._transaction():
            self._audit("DAILY_LOSS_STOP", {"date": book["as_of"], "reason": "LIMIT_REACHED", "limit": limit, "result": format(result.quantize(Decimal("0.01")), "f"),
                                           "realized_today": book["today"]["realized_usd"], "unrealized": book["unrealized_usd"],
                                           "positions_without_a_price": book["positions_without_a_price"]})
        return {"status": "DAILY_LOSS_STOP_RECORDED", "reason": "LIMIT_REACHED", "result": format(result, "f")}

    def _last_daily_result(self):
        row = self.db.execute("SELECT payload FROM audit WHERE kind='DAILY_RESULT_REPORT' ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row["payload"]) if row else {}

    def _last_close_report(self, stamp=None):
        """The newest daily report, or the newest one for ``stamp``. Empty when there is none."""
        for row in self.db.execute("SELECT payload FROM audit WHERE kind='DAILY_CANCEL_REPORT' ORDER BY id DESC LIMIT 50"):
            item = json.loads(row["payload"])
            if stamp is None or item.get("date") == stamp:
                return item
        return {}

    def _close_of_day_in_loop(self):
        """The watch loop must survive a failing close job, and say that it failed."""
        if not self.config.manage_order_expiry:
            return
        # The loop may wake every few seconds; the close job talks to the broker
        # and runs at most once in 20 seconds.
        now = _at(self.clock())
        if self._last_close_at is not None and 0 <= (now - self._last_close_at).total_seconds() < 20:
            return
        self._last_close_at = now
        try:
            result = self.close_of_day()
            if result["status"] == "CLOSE_OF_DAY_PENDING":
                self._audit("CLOSE_OF_DAY_PENDING", {"date": result["date"], "unconfirmed": result["unconfirmed_cancels"]})
        except Exception as error:
            self._audit("CLOSE_OF_DAY_FAILED", {"error_type": type(error).__name__})

    def _watch_step(self, operation):
        """One capture or monitor step. Another command holding the lease must not end the loop."""
        try:
            return operation()
        except Exception as error:
            # The loop also carries the close-of-day job and the stops; one failing step must not end it.
            self._audit("WATCH_STEP_SKIPPED", {"error_type": type(error).__name__, "reason": str(error)[:120]})
            return {"status": "WATCH_STEP_SKIPPED", "reason": str(error)[:120]}

    def confirm(self, proposal_id):
        with self._lease():
            proposal = self._proposal(proposal_id)
            if proposal["mode"] != "CONFIRM_BEFORE_SEND":
                return self._outcome("CONFIRMATION_REJECTED", {"proposal_id": proposal_id, "reason": "Only proposals created in confirmation mode can be confirmed."})
            self._audit("CONFIRMATION_REQUESTED", {"proposal_id": proposal_id})
            self._dispatch(proposal_id, confirmed=True)
            return self._outcome("CONFIRMATION_PROCESSED", {"proposal_id": proposal_id, "proposal_status": self._proposal(proposal_id)["status"]})

    def request_confirmation(self, proposal_id):
        """Ask the running watch loop to confirm a proposal.

        The watch loop holds the coordinator lease, so a second process cannot
        dispatch. It leaves the request here and the loop confirms it with every
        usual check, including the confirmation time limit. A request is used at
        most once and is never kept for a later signal.
        """
        proposal = self._proposal(proposal_id)
        if proposal["mode"] != "CONFIRM_BEFORE_SEND" or proposal["status"] not in {"AWAITING_CONFIRMATION", "NOT_CONFIGURED"}:
            return self._outcome("CONFIRMATION_REJECTED", {"proposal_id": proposal_id,
                "reason": f"Only a proposal that is awaiting confirmation can be confirmed; this one is {proposal['status']}."})
        if not self._watch_alive():
            return self._outcome("CONFIRMATION_REJECTED", {"proposal_id": proposal_id,
                "reason": "No watch loop is running to process the request."})
        with self._transaction():
            self.db.execute("INSERT OR IGNORE INTO confirm_requests VALUES(?,?)", (proposal_id, _stamp(self.clock())))
            self._audit("CONFIRMATION_QUEUED", {"proposal_id": proposal_id})
        return {"status": "CONFIRMATION_QUEUED", "proposal_id": proposal_id, "orders_submitted": False}

    def _process_confirmation_requests(self):
        now = _at(self.clock())
        for row in self.db.execute("SELECT proposal_id,requested_at FROM confirm_requests ORDER BY requested_at").fetchall():
            proposal_id = row["proposal_id"]
            if (now - _at(row["requested_at"])).total_seconds() > 2 * DISPATCH_WINDOW_SECONDS:
                with self._transaction():
                    self.db.execute("DELETE FROM confirm_requests WHERE proposal_id=?", (proposal_id,))
                    self._audit("CONFIRMATION_DROPPED", {"proposal_id": proposal_id, "reason": "too old"})
                continue
            try:
                self.confirm(proposal_id)
            except RuntimeError as error:
                # The lease was busy: nothing was decided, so the request stays for the next pass.
                self._audit("CONFIRMATION_DEFERRED", {"proposal_id": proposal_id, "reason": str(error)[:120]})
                continue
            # Removed only after it was acted on. Confirming twice is harmless:
            # a proposal that is no longer awaiting confirmation is never dispatched again.
            with self._transaction():
                self.db.execute("DELETE FROM confirm_requests WHERE proposal_id=?", (proposal_id,))

    def resolve_missing(self, client_id):
        """Operator statement for an own order that outlived its day and is no longer listed.

        After checking in the app, the operator states that the order ended with
        no fill beyond what this system already recorded. Nothing is sent to the
        broker. Without this the order would block every new order for ever.
        """
        with self._lease():
            adapter = self.paper_adapter
            rejected = lambda reason: self._outcome("RESOLUTION_REJECTED", {"client_id": client_id, "reason": reason,
                                                                             "orders_submitted": False})
            if (self.policy()["environment"] != "BROKER_PAPER" or adapter is None
                    or not callable(getattr(adapter, "resolve_missing_order", None))
                    or getattr(adapter, "status", "NOT_CONFIGURED") not in {"READY", "SUBMISSION_UNKNOWN"}):
                return self._outcome("NOT_CONFIGURED", {"operation": "resolve_missing", "orders_submitted": False})
            try:
                namespace = self.bind_paper_adapter(adapter)
                stored = self.db.execute("SELECT payload FROM broker_states WHERE account=?", (namespace,)).fetchone()
                if stored is None:
                    return rejected("No durable broker state exists for this account.")
                local = self.db.execute("SELECT created_at FROM intents WHERE id=?", (client_id,)).fetchone()
                # Only an order from an earlier day can have left today's list for good.
                # One placed today that is briefly not listed must not be written off.
                if local is None or local["created_at"][:10] >= _stamp(self.clock())[:10]:
                    return rejected("Only an order of this system from an earlier day can be resolved by hand.")
                adapter.restore_state(json.loads(stored["payload"]))
                adapter.reconcile()
                intent = adapter.intents.get(client_id)
                if intent is None:
                    return rejected("This is not an order of this system in the selected account.")
                unknown = intent.get("order_id") is None
                kind = "unknown submission declared never created" if unknown else "missing order declared ended"
                with self._transaction():
                    self._audit("OPERATOR_RESOLUTION_REQUESTED", {"client_id": client_id, "kind": kind})
                result = (adapter.resolve_unknown_submission(client_id) if unknown
                          else adapter.resolve_missing_order(intent["order_id"]))
                # The decision is durable from here on, whatever the follow-up query does.
                with self._transaction():
                    self._audit("OPERATOR_RESOLVED_MISSING_ORDER", {"client_id": client_id, "kind": kind,
                        "status": result["status"], "recorded_fill_quantity": result["recorded_fill_quantity"]})
            except Exception as error:
                return rejected(f"The order could not be resolved ({type(error).__name__}).")
            follow_up = None
            try:
                follow_up = adapter.reconcile().get("status")
                self._sync_oms(adapter.export_state(), recovery=True)
            except Exception:
                pass
            return self._outcome("MISSING_ORDER_RESOLVED", {"client_id": client_id, "kind": kind,
                "final_status": result["status"], "recorded_fill_quantity": result["recorded_fill_quantity"],
                "broker_status": follow_up, "follow_up_reconciliation_ok": follow_up is not None,
                "still_blocked": follow_up is None or bool(getattr(adapter, "requires_reconciliation", True)),
                "orders_submitted": False})

    def cancel(self, client_id):
        """Cancel one durable owned paper intent through the same VeighNa gateway.

        Pausing and market hours limit new orders, not explicit cancellation.
        A cancel acknowledgement stays pending until a broker order query proves
        finality. Neither this operation nor recovery resubmits or flattens.
        """
        from .veighna_bridge import _decimal

        with self._lease():
            adapter, dispatcher = self.paper_adapter, self.order_dispatcher
            if (self.policy()["environment"] != "BROKER_PAPER" or adapter is None
                    or dispatcher is None or not hasattr(dispatcher, "main")
                    or not hasattr(dispatcher, "gateway") or getattr(dispatcher, "adapter", None) is not adapter
                    or getattr(adapter, "status", "NOT_CONFIGURED") not in {"READY", "SUBMISSION_UNKNOWN"}):
                return self._outcome("NOT_CONFIGURED", {"operation": "cancel", "orders_submitted": False,
                    "cancelled": False, "flattened": False})
            if not isinstance(client_id, str) or not 1 <= len(client_id) <= 48:
                return self._outcome("CANCEL_REJECTED", {"reason": "A stable owned client_id is required.",
                    "cancelled": False, "orders_submitted": False})
            local = self.db.execute("SELECT intents.*,COALESCE(proposals.environment,'BROKER_PAPER') AS environment "
                "FROM intents LEFT JOIN proposals ON proposals.id=intents.proposal_id WHERE intents.id=?", (client_id,)).fetchone()
            try:
                namespace = self._adapter_namespace(adapter)
                if (local is None or local["environment"] != "BROKER_PAPER"
                        or self.config.paper_account_id != adapter.account_id
                        or type(self.config.paper_account_id) is not type(adapter.account_id)):
                    raise RuntimeError("The intent is not owned by the selected physical paper account.")
                economics = json.loads(local["payload"])
                if economics.get("broker_namespace") != namespace:
                    raise RuntimeError("The intent belongs to another physical paper namespace.")
                saved = self.db.execute("SELECT payload FROM broker_states WHERE account=?", (namespace,)).fetchone()
                if saved is None:
                    raise RuntimeError("A durable matched broker state is required before cancellation.")

                def owned_order(state):
                    if _broker_key(state.get("backend"), state.get("account_id")) != namespace:
                        raise RuntimeError("The broker state belongs to another paper namespace.")
                    intent = state.get("intents", {}).get(client_id)
                    order_id = intent.get("order_id") if isinstance(intent, dict) else None
                    order = state.get("orders", {}).get(order_id)
                    if (not intent or intent.get("client_id") != client_id or not order_id or not order
                            or order.get("client_id") != client_id or order.get("correction_pending")):
                        raise RuntimeError("An unambiguous matched owned order is required; reconcile unknown submissions.")
                    payload = intent.get("payload", {})
                    if (any(payload.get(key) != economics.get(key) for key in ("symbol", "side", "quantity"))
                            or _decimal(payload.get("price")) != _decimal(economics.get("price"))
                            or any(order.get(key) != economics.get(key) for key in ("symbol", "side", "quantity"))):
                        raise RuntimeError("The matched order economics differ from the durable intent.")
                    return order_id, order

                state = json.loads(saved["payload"])
                owned_order(state)  # Reject another/manual/unknown order before any broker query.
                self.bind_paper_adapter(adapter)
                adapter.restore_state(state)
                report = adapter.reconcile()
                if report.get("status") not in {"queried", "matched"}:
                    raise RuntimeError("Paper reconciliation is still ambiguous.")
                state = adapter.export_state()
                order_id, order = owned_order(state)
                self.persist_adapter_state(state, broker_namespace=namespace)
                if order["status"] in TERMINAL:
                    return self._outcome("CANCEL_TERMINAL", {"client_id": client_id,
                        "broker_order_status": order["status"], "cumulative_quantity": order["cum_qty"],
                        "cancelled": order["status"] in {"CANCELLED_ALL", "CANCELLED_PART"},
                        "final": True, "orders_submitted": False, "flattened": False})
                previous = state.get("cancel_intents", {}).get(order_id)
                if previous and previous.get("status") != "RETRY_ALLOWED":
                    return self._outcome("CANCEL_PENDING", {"client_id": client_id,
                        "cancel_status": previous["status"], "final": False, "cancelled": False,
                        "orders_submitted": False, "flattened": False})
                if not self._sync_oms(state, recovery=True):
                    raise RuntimeError("The owned OMS order could not be reconstructed.")
                gateway_name = dispatcher.gateway.gateway_name
                projected = dispatcher.main.get_order(f"{gateway_name}.{client_id}")
                if (projected is None or projected.orderid != client_id
                        or projected.symbol != economics["symbol"] or projected.gateway_name != gateway_name):
                    raise RuntimeError("The OMS order does not identify this durable owned intent.")
                request = projected.create_cancel_request()
                with self._transaction():
                    self._audit("PAPER_CANCEL_REQUESTED", {"client_id": client_id, "broker_namespace": namespace})
            except Exception as error:
                return self._outcome("CANCEL_REJECTED", {"client_id": client_id,
                    "reason": f"Owned-order cancellation checks failed ({type(error).__name__}).",
                    "cancelled": False, "orders_submitted": False, "flattened": False})
            try:
                # The adapter commits its stable cancel intent before this RPC;
                # MainEngine routes to the very same account-bound adapter.
                dispatcher.main.cancel_order(request, gateway_name)
                committed = self.db.execute("SELECT payload FROM broker_states WHERE account=?", (namespace,)).fetchone()
                state = json.loads(committed["payload"])
                order_id, order = owned_order(state)
                cancel_intent = state.get("cancel_intents", {}).get(order_id)
                if not cancel_intent:
                    raise RuntimeError("No durable cancellation acknowledgement was recorded.")
                return self._outcome("CANCEL_PENDING", {"client_id": client_id,
                    "cancel_status": cancel_intent["status"], "final": False, "cancelled": False,
                    "cumulative_quantity": order["cum_qty"], "orders_submitted": False, "flattened": False})
            except Exception as error:
                return self._outcome("CANCEL_RECONCILIATION_REQUIRED", {"client_id": client_id,
                    "reason": f"Cancellation outcome requires a broker query ({type(error).__name__}); no retry.",
                    "final": False, "cancelled": False, "orders_submitted": False, "flattened": False})

    def pause(self, reason="operator pause"):
        with self._transaction():
            self.db.execute("UPDATE policy SET paused=1,epoch=epoch+1 WHERE id=1")
            self._audit("PAUSED_NO_CANCEL_NO_FLATTEN", {"reason": str(reason)[:240]})
        return {"status": "PAUSED", "cancelled": False, "flattened": False, "policy": self.policy()}

    def resume(self):
        with self._transaction():
            self.db.execute("UPDATE policy SET paused=0,epoch=epoch+1 WHERE id=1")
            self._audit("RESUMED_NEW_SIGNALS_ONLY", {})
        return {"status": "RESUMED", "old_proposals_dispatched": False, "policy": self.policy()}

    def status(self):
        counts = {table: self.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in ("snapshots", "signals", "proposals", "intents", "executions", "audit")}
        proposals = [dict(row) for row in self.db.execute("SELECT id,created_at,status,reason,mode,environment,epoch FROM proposals ORDER BY created_at DESC LIMIT 10")]
        unknown = self.db.execute("SELECT COUNT(*) FROM intents WHERE status IN ('SUBMITTING','SUBMISSION_UNKNOWN','PERSISTENCE_FAILED')").fetchone()[0]
        return {"status": "READY", "policy": self.policy(), "counts": counts, "recent_proposals": proposals,
            "strategy_version": self.strategy_version, "code_sha256": _CODE_SHA256,
            "unresolved_intents": unknown, "paper_backend": getattr(self.paper_adapter, "status", "NOT_CONFIGURED"),
            "order_path": getattr(self.order_dispatcher, "order_path", "injected_gateway_dispatcher") if self.order_dispatcher else "direct_adapter_pilot_not_vnpy_gateway",
            "oms_projection_healthy": not self._oms_sync_failed,
            # Whether order lifetime is really being managed right now, and the last daily report.
            "order_expiry": {"managed": self.config.manage_order_expiry, "watch_loop_alive": self._watch_alive(),
                             "last_report": {key: self._last_close_report().get(key) for key in
                                             ("date", "final", "cancelled_orders", "unconfirmed_cancels",
                                              "unknown_outcomes", "stale_orders")}},
            "live_supported": False, "persistent_shadow_supported": False,
            "scope": "first runnable increment; full M1 and actual broker-paper loop are not yet accepted"}

    def watch(self, *, max_cycles=None, sleeper=time.sleep, stop_event=None):
        from . import single
        try:
            # One watch loop per runtime folder. The operating system holds the lock for as long as this process lives,
            # so a loop that was killed leaves nothing behind that would block the next start.
            lock = single.hold(self.runtime_dir / "watch.lock")
        except single.AlreadyRunning:
            # Refused before anything is written: the loop that runs keeps its heartbeat, and no "stopped" notice goes out.
            return {"status": "WATCH_ALREADY_RUNNING", "orders_submitted": False,
                    "reason": "A watch loop is already running for this folder. Use that one, or close its window first."}
        try:
            self._audit("WATCH_STARTED", {})
            try:
                return self._watch_loop(max_cycles=max_cycles, sleeper=sleeper, stop_event=stop_event)
            finally:
                # A loop that has ended must not keep vouching for the close job.
                self._stop_heartbeat()
                self._audit("WATCH_STOPPED", {})
                self._watch_step(self.notify_pending)
        finally:
            lock.close()

    def notify_pending(self, *, post=None):
        """Send notices for journal events not yet told. Journal reads plus messages to the user's own chat; never an order.

        Events are told in order. If a message cannot be sent, that event and the
        ones after it wait for the next pass. The first time notices are set up,
        only events from then on are told: history is not replayed.
        """
        from . import notify
        try:
            settings = notify.load_settings()
        except notify.NotifyError as error:
            return {"status": "NOTIFY_NOT_SENT", "code": error.code}
        if settings is None:
            return {"status": "NOTIFY_NOT_CONFIGURED"}
        row = self.db.execute("SELECT last_audit_id FROM notify_state WHERE id=1").fetchone()
        if row is None:
            newest = self.db.execute("SELECT COALESCE(MAX(id),0) FROM audit").fetchone()[0]
            with self._db_lock:
                self.db.execute("INSERT INTO notify_state VALUES(1,?)", (newest,))
            return {"status": "NOTIFY_STARTED", "from_event": newest}
        cursor, sent, now = row["last_audit_id"], 0, _at(self.clock())
        behind = self.db.execute("SELECT COUNT(*) FROM audit WHERE id>?", (cursor,)).fetchone()[0]
        if behind > 2000:
            # Far behind (the notices were off, or Telegram was unreachable for long): say so once instead of flooding.
            newest = self.db.execute("SELECT MAX(id) FROM audit").fetchone()[0]
            with self._db_lock:
                self.db.execute("UPDATE notify_state SET last_audit_id=? WHERE id=1", (newest,))
            self._audit("NOTIFY_BACKLOG_SKIPPED", {"skipped": behind})
            return {"status": "NOTIFY_BACKLOG_SKIPPED", "skipped": behind}
        for event in self.db.execute("SELECT id,kind,payload FROM audit WHERE id>? ORDER BY id LIMIT 500", (cursor,)).fetchall():
            try:
                message = notify.message_for(event["kind"], json.loads(event["payload"]))
            except ValueError:
                message = None
            if message is not None:
                urgent, text = message
                last = self._notified.get(text)
                # The same words again within half an hour add nothing: a proposal renewed every bar must not ring every bar.
                if last is None or (now - last).total_seconds() >= 1800:
                    if sent >= notify.MAX_PER_PASS:
                        break                                # the rest waits for the next pass
                    try:
                        notify.send(settings, text, urgent=urgent, post=post)
                    except notify.NotifyError as error:
                        return {"status": "NOTIFY_NOT_SENT", "code": error.code, "sent": sent}
                    self._notified[text] = now
                    sent += 1
            cursor = event["id"]
            with self._db_lock:
                self.db.execute("UPDATE notify_state SET last_audit_id=? WHERE id=1", (cursor,))
        return {"status": "NOTIFY_DONE", "sent": sent}

    def reload_soft_limits(self):
        """Take up a changed daily loss limit or gap rule from the limits file, without a restart. Nothing else is re-read.

        ``limits_path`` is set by the command line when a limits file was given.
        These two numbers only say when to stop; the limits that say how much
        may be bought stay as they were when this process started.
        """
        path, policy = getattr(self, "limits_path", None), self.config.policy
        if path is None or policy is None:
            return {"status": "NO_LIMITS_FILE"}
        now, last = _at(self.clock()), getattr(self, "_soft_limits_at", None)
        if last is not None and 0 <= (now - last).total_seconds() < 30:
            return {"status": "SOFT_LIMITS_NOT_DUE"}
        self._soft_limits_at = now
        from dataclasses import replace
        from . import limits_file
        try:
            fresh = limits_file.load(path)
        except limits_file.LimitsError as error:
            return {"status": "LIMITS_FILE_NOT_READ", "code": error.code}      # keep what is in force
        changes = {name: getattr(fresh, name) for name in limits_file.SOFT if getattr(fresh, name) != getattr(policy, name)}
        if not changes:
            return {"status": "SOFT_LIMITS_UNCHANGED"}
        self.config = replace(self.config, policy=replace(policy, **changes))
        with self._transaction():
            self._audit("SOFT_LIMITS_RELOADED", changes)
        return {"status": "SOFT_LIMITS_RELOADED", **changes}

    def _watch_loop(self, *, max_cycles=None, sleeper=time.sleep, stop_event=None):
        if max_cycles is not None and (not isinstance(max_cycles, int) or max_cycles < 1):
            raise RuntimeError("max_cycles must be positive or None.")
        outcomes, cycles = [], 0
        while max_cycles is None or cycles < max_cycles:
            if stop_event is not None and stop_event.is_set():
                break
            # The heartbeat is what lets the adapter accept new orders, and the
            # close job runs before anything slower so it cannot miss its window.
            self.heartbeat()
            self._close_of_day_in_loop()
            self._process_confirmation_requests()
            self._watch_step(self.reload_soft_limits)
            self._watch_step(self.risk_check)
            self._watch_step(self.notify_pending)
            self._watch_step(self.desk.run)
            outcome = self._watch_step(self.capture_once)
            outcomes.append(outcome)
            outcomes = outcomes[-20:]
            cycles += 1
            if self.paper_adapter is not None and self._working_intents():
                self._watch_step(self.monitor_once)
            self._close_of_day_in_loop()
            if max_cycles is not None and cycles >= max_cycles:
                break
            wake = _at(self.next_capture_at(_at(self.clock())))
            while _at(self.clock()) < wake:
                if stop_event is not None and stop_event.is_set():
                    return outcomes
                # A person has 120 seconds to confirm, so in that mode the loop looks for
                # queued confirmations every few seconds instead of every half minute.
                # Open tickets (a confirmed limit order, an armed stop) also need a look every few seconds.
                open_tickets = self.db.execute("SELECT 1 FROM tickets WHERE status IN ('PENDING_SEND','ARMED','TRIGGERED','WAITING_FOR_FILL','SCHEDULED') LIMIT 1").fetchone()
                step = 5 if self.policy()["mode"] == "CONFIRM_BEFORE_SEND" or open_tickets else 30
                sleeper(min(step, max(.1, (wake-_at(self.clock())).total_seconds())))
                self.heartbeat()
                self._close_of_day_in_loop()
                self._process_confirmation_requests()
                self._watch_step(self.reload_soft_limits)
                self._watch_step(self.desk.run)
                self._watch_step(self._price_alerts_step)
                if self.paper_adapter is not None and self._working_intents():
                    self._watch_step(self.monitor_once)
        return outcomes

    def _price_alerts_step(self):
        """Look at the user's price alerts. A reminder path only: it reads quotes and writes notes."""
        from .price_alerts import PriceAlerts
        result = PriceAlerts(self).check()
        if result.get("reached"):
            self.notify_pending()                            # a price that was reached is told at once, not at the next bar
        return result

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
