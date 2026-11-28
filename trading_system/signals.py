"""Versioned rule decisions crossing the research/execution boundary.

These messages contain no broker identity or credentials. A valid message is a
strategy observation, not authorization to trade: the executor must still check
policy, account, calendar, quotes, positions and cash. Warmup emits no targets.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import re


SCHEMA_VERSION = 1
TIMEFRAME = "5m"
SCORE_UNIT = "within_session_historical_return_not_forecast"
# How long after bar_end a signal may still be confirmed by a person. Raised
# from 60 to 120 on 2026-11-28 at the user's request. It is also the latest
# expiry a signal may carry. The under-5-second quote check at send time is
# unchanged.
DISPATCH_WINDOW_SECONDS = 120
# Automatic dispatch has no person to wait for and keeps the original window,
# so a late capture or a restart never auto-sends an older signal than before.
AUTO_DISPATCH_WINDOW_SECONDS = 60
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_.:-]{0,159}\Z")
_SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_FIELDS = frozenset({"schema_version", "strategy_id", "strategy_version", "decision_id", "symbol",
    "timeframe", "currency", "bar_end", "available_at", "decision_at", "expires_at", "data_sha256",
    "model_sha256", "model_state", "score", "score_unit", "target_quantity", "target_unit"})


class SignalError(ValueError):
    """A signal fails the wire contract or its execution time window."""


def _utc(value):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
        if (not isinstance(stamp, datetime) or stamp.tzinfo is None
                or stamp.utcoffset() != timedelta(0)):
            raise ValueError()
        return stamp.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        raise SignalError("Signal timestamps must be timezone-aware UTC values.") from None


def _stamp(value):
    return value.isoformat().replace("+00:00", "Z")


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise SignalError(f"{label} must be a finite number.")
    return float(value)


@dataclass(frozen=True, slots=True)
class Signal:
    """One immutable USD equity target with a stable economic decision ID.

    The ID includes strategy/version, symbol, completed bar and the immutable
    data/model/decision content. Observation time does not change the identity
    on a retry. An expired observation may be recorded, but cannot be executed.
    """

    strategy_id: str
    strategy_version: str
    symbol: str
    bar_end: datetime
    available_at: datetime
    decision_at: datetime
    expires_at: datetime
    data_sha256: str
    score: float
    target_quantity: int
    model_sha256: str | None = None

    def __post_init__(self):
        for label in ("strategy_id", "strategy_version"):
            value = getattr(self, label)
            if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
                raise SignalError(f"{label} must be a bounded identifier.")
        if not isinstance(self.symbol, str) or not _SYMBOL.fullmatch(self.symbol):
            raise SignalError("A plain uppercase US equity symbol is required.")
        for label in ("bar_end", "available_at", "decision_at", "expires_at"):
            object.__setattr__(self, label, _utc(getattr(self, label)))
        if (self.bar_end.minute % 5 or self.bar_end.second or self.bar_end.microsecond):
            raise SignalError("bar_end must lie on a completed five-minute boundary.")
        if not self.bar_end <= self.available_at <= self.decision_at:
            raise SignalError("Require bar_end <= available_at <= decision_at; future information is forbidden.")
        if not self.bar_end < self.expires_at <= self.bar_end + timedelta(seconds=DISPATCH_WINDOW_SECONDS):
            raise SignalError("Signal expiry must be within the dispatch window after bar_end.")
        if self.available_at >= self.expires_at:
            raise SignalError("Signal availability must precede expiry.")
        if not isinstance(self.data_sha256, str) or not _SHA256.fullmatch(self.data_sha256):
            raise SignalError("data_sha256 must be a lowercase SHA256 digest.")
        if self.model_sha256 is not None and (not isinstance(self.model_sha256, str)
                or not _SHA256.fullmatch(self.model_sha256)):
            raise SignalError("model_sha256 must be null or a lowercase SHA256 digest.")
        object.__setattr__(self, "score", _number(self.score, "score"))
        if type(self.target_quantity) is not int or self.target_quantity not in (0, 1):
            raise SignalError("This pilot supports only explicit 0/1-share long targets.")

    @property
    def decision_id(self):
        stable = {"schema_version": SCHEMA_VERSION, "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version, "symbol": self.symbol, "timeframe": TIMEFRAME,
            "currency": "USD", "bar_end": _stamp(self.bar_end), "available_at": _stamp(self.available_at),
            "expires_at": _stamp(self.expires_at), "data_sha256": self.data_sha256,
            "model_sha256": self.model_sha256, "score": self.score, "score_unit": SCORE_UNIT,
            "target_quantity": self.target_quantity, "target_unit": "shares"}
        encoded = json.dumps(stable, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def validate_for_execution(self, as_of):
        """Temporal gate only; callers must apply the independent risk gates."""
        now = _utc(as_of)
        if not self.decision_at <= now < self.expires_at:
            raise SignalError("Signal is future-dated or expired; it must not be dispatched.")
        return self

    def to_dict(self):
        return {"schema_version": SCHEMA_VERSION, "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version, "decision_id": self.decision_id,
            "symbol": self.symbol, "timeframe": TIMEFRAME, "currency": "USD",
            "bar_end": _stamp(self.bar_end), "available_at": _stamp(self.available_at),
            "decision_at": _stamp(self.decision_at), "expires_at": _stamp(self.expires_at),
            "data_sha256": self.data_sha256, "model_sha256": self.model_sha256,
            "model_state": "NOT_CONFIGURED" if self.model_sha256 is None else "FINGERPRINTED",
            "score": self.score, "score_unit": SCORE_UNIT,
            "target_quantity": self.target_quantity, "target_unit": "shares"}

    @classmethod
    def from_dict(cls, payload):
        if not isinstance(payload, dict) or set(payload) != _FIELDS:
            raise SignalError("Signal fields must match schema version 1 exactly.")
        if (type(payload["schema_version"]) is not int or payload["schema_version"] != SCHEMA_VERSION
                or payload["timeframe"] != TIMEFRAME or payload["currency"] != "USD"
                or payload["target_unit"] != "shares" or payload["score_unit"] != SCORE_UNIT):
            raise SignalError("Unsupported signal version, market, timeframe or units.")
        signal = cls(**{name: payload[name] for name in cls.__dataclass_fields__})
        if payload["decision_id"] != signal.decision_id or payload["model_state"] != signal.to_dict()["model_state"]:
            raise SignalError("Signal identity or model state does not match its immutable content.")
        return signal


def build_signal_contracts(*, scores, target_weights, data_sha256, strategy_version,
        bar_end, decision_at, strategy_id="rth_momentum6", available_at=None, model_sha256=None):
    """Convert the runtime's portfolio observation to sorted per-symbol messages.

    A positive configured target weight maps to one share for this pilot. This
    is a target, not an order quantity, and does not bypass cash/weight limits.
    Warmup has no target and therefore emits no executable decision messages.
    """
    if not isinstance(scores, dict) or not scores:
        raise SignalError("A nonempty score mapping is required.")
    if target_weights is None:
        if not all(value is None for value in scores.values()):
            raise SignalError("A missing target is valid only for an all-warmup observation.")
        return []
    if not isinstance(target_weights, dict) or set(scores) != set(target_weights):
        raise SignalError("Scores and target weights must cover exactly the same symbols.")
    end = _utc(bar_end)
    available = end if available_at is None else _utc(available_at)
    messages = []
    for symbol in sorted(scores):
        weight = _number(target_weights[symbol], "target_weight")
        if not 0 <= weight <= 1:
            raise SignalError("Target weights must remain unlevered and nonnegative.")
        signal = Signal(strategy_id=strategy_id, strategy_version=strategy_version, symbol=symbol,
            bar_end=end, available_at=available, decision_at=decision_at,
            expires_at=end + timedelta(seconds=DISPATCH_WINDOW_SECONDS), data_sha256=data_sha256,
            model_sha256=model_sha256, score=scores[symbol], target_quantity=1 if weight > 0 else 0)
        messages.append(signal.to_dict())
    return messages
