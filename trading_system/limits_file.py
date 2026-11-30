"""The user's limits file: read it, and change the numbers a person changes, without editing JSON by hand.

The file is the one given with ``--policy``. Only five numbers and the margin
switch can be changed here; everything else in the file is kept as it is. A change is checked with
the same rules the program applies when it loads the file, and written only if
the whole file is still valid, so a refused change leaves the file untouched.

A change is a change to the file. A watch loop that is already running keeps
the limits it started with until it is restarted: that is said wherever a
change is made.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .orders import OrderError
from .policy import StrategyPolicy

EDITABLE = ("max_quantity_per_order", "max_notional_per_order", "max_working_orders", "order_quantity", "max_daily_loss", "use_margin",
            "stop_gap_percent")
# What the owner may change from the phone and what a running watch loop takes up without a restart: two numbers that
# only say when to stop, never how much may be bought.
SOFT = ("max_daily_loss", "stop_gap_percent")
_FLAGS = ("use_margin",)
_ON, _OFF = ("on", "true", "yes", "1"), ("off", "false", "no", "0", "")
_WHOLE = ("max_quantity_per_order", "max_working_orders", "order_quantity")
MAX_BYTES = 64 * 1024
RESTART_NOTE = "Saved to the limits file. A watch loop that is already running keeps its old limits until you restart it."


class LimitsError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def default_path():
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "TradingSystem" / "limits.json" if base else None


def _raw(path):
    try:
        data = Path(path).read_bytes()
    except OSError:
        raise LimitsError("LIMITS_FILE_UNREADABLE") from None
    if len(data) > MAX_BYTES:
        raise LimitsError("LIMITS_FILE_TOO_LARGE")
    try:
        value = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        raise LimitsError("LIMITS_FILE_NOT_JSON") from None
    if not isinstance(value, dict):
        raise LimitsError("LIMITS_FILE_NOT_JSON")
    return value


def load(path):
    """The limits in the file, checked."""
    try:
        return StrategyPolicy.from_dict(_raw(path))
    except OrderError as error:
        raise LimitsError(error.code) from None


def change(path, updates):
    """Change some of the five numbers. Returns the limits now in the file."""
    if not isinstance(updates, dict) or not updates or not set(updates) <= set(EDITABLE):
        raise LimitsError("UNKNOWN_LIMIT")
    current = _raw(path)
    load(path)                                     # a file that is already invalid is repaired by hand, not patched blind
    for name, value in updates.items():
        if name in SOFT and value in (None, ""):
            current.pop(name, None)                # no daily loss stop, or the gap rule off
        elif name in _FLAGS:
            if type(value) is not bool:
                raise LimitsError("LIMIT_MUST_BE_ON_OR_OFF")
            if value:
                current[name] = True
            else:
                current.pop(name, None)            # off is the absence of the switch
        elif name in _WHOLE:
            if type(value) is not int:
                raise LimitsError("LIMIT_MUST_BE_A_WHOLE_NUMBER")
            current[name] = value
        else:
            if not isinstance(value, str):
                raise LimitsError("LIMIT_MUST_BE_AN_AMOUNT")
            current[name] = value.strip()
    try:
        policy = StrategyPolicy.from_dict(current)
    except OrderError as error:
        raise LimitsError(error.code) from None
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(current, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    return policy.to_dict()


def parse_assignments(items):
    """``["max_quantity_per_order=2", "max_daily_loss="]`` from the command line into updates."""
    updates = {}
    for item in items:
        name, mark, value = item.partition("=")
        if not mark or name not in EDITABLE:
            raise LimitsError("UNKNOWN_LIMIT")
        if name in _WHOLE:
            if not value.isdigit():
                raise LimitsError("LIMIT_MUST_BE_A_WHOLE_NUMBER")
            updates[name] = int(value)
        elif name in _FLAGS:
            if value.strip().lower() not in _ON + _OFF:
                raise LimitsError("LIMIT_MUST_BE_ON_OR_OFF")
            updates[name] = value.strip().lower() in _ON
        else:
            updates[name] = value
    return updates
