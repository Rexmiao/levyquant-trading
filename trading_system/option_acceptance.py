"""Supervised acceptance of the option order path on the real paper account.

Run by the account holder, never automatically. It places ONE order: buy one
call contract at a 0.05 USD limit, regular session, in a contract whose bid is
at least 1.00 USD, so the order cannot fill. It reads the order back, cancels
it and waits for the final state. Worst case if it filled anyway: 5 USD of
paper money and one long call to close by hand.

Only when every check passes and the order is confirmed cancelled does it write
the local record that lets the command-line factory enable option orders for
this paper account. It needs the stock acceptance record first. A run that
placed an order and did not pass removes the record of an earlier pass.

What a pass covers: an option limit buy is accepted on the US_OPTION market,
listed once with its remark, one contract, and can be cancelled there. Not
covered: fills and their units, sells, position rows, shorts, expiry.

The result holds counts, field kinds, the contract and yes/no checks: no
account id, order id or CLI output.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import time

from . import cli_paper_exec as execution
from .cli_paper_exec import ACCEPTANCE_SYMBOLS, OPTION_ACCEPTANCE_FILE, NotSentError, _NEW_YORK, _TERMINAL, _shape
from .option_marketdata import OfficialCliOptionSource, nearest_the_money

# The expiries looked at, in days from today; the order's limit; the lowest bid at which that limit cannot fill.
DAYS_FROM, DAYS_TO = 7, 30
ACCEPTANCE_LIMIT = "0.05"
MINIMUM_BID = Decimal("1.00")


def supervised_option_acceptance(executable, *, underlying="SPY", runner=None, clock=None, sleeper=None, polls=6):
    clock = clock or (lambda: datetime.now(timezone.utc))
    sleeper = sleeper or time.sleep
    saved, checks = [], {}
    record = {"status": "FAILED", "orders_placed": 0, "order_may_exist": False, "cancel_attempted": False,
              "not_validated": ["fills and the units of the fill fields", "sell orders", "option position rows", "short options",
                                "expiry and exercise", "the price grid"]}
    adapter = order_id = client_id = None
    cancelled = False

    def by_hand(text):
        record["warning"] = text + " Open the paper account in the app and cancel any 1-contract option buy at 0.05 USD by hand."

    try:
        if underlying not in ACCEPTANCE_SYMBOLS:
            raise NotSentError("The acceptance order is only placed in options on SPY or QQQ.")
        # The record must be writable before any order is placed.
        folder = execution.acceptance_dir()
        try:
            if folder is None:
                raise OSError
            Path(folder).mkdir(parents=True, exist_ok=True)
            probe = Path(folder) / (OPTION_ACCEPTANCE_FILE + ".probe")
            probe.write_text("", encoding="utf-8")
            probe.unlink()
        except OSError:
            raise NotSentError("No writable local folder for the acceptance record; nothing was sent.") from None
        record["underlying"] = underlying
        # The order is cancelled by this function itself, so its lifetime is managed here.
        adapter = execution._connect(executable, runner=runner, clock=clock, persist_state=saved.append,
                                     expiry_managed_by_system=True, max_order_notional=1000)
        if not execution.acceptance_recorded(adapter.account_id):
            raise NotSentError("Run paper-accept for this paper account first; the option acceptance builds on it.")
        first = adapter.reconcile()
        record.update(foreign_orders_ignored=first["foreign_orders_ignored"], positions_ignored=first["positions_ignored"],
                      option_positions_read=first["option_positions_read"],
                      option_positions_unreadable=first["option_positions_unreadable"],
                      cash_available=first["funds"][0]["us_cash"] is not None)
        # Market data: a call near the money, one to four weeks out, with a real two-sided quote.
        source = OfficialCliOptionSource(executable, runner=runner, clock=clock)
        today = clock().astimezone(_NEW_YORK).date()
        chain = source.read_chain(underlying, today + timedelta(days=DAYS_FROM), today + timedelta(days=DAYS_TO))
        contract = nearest_the_money(chain["contracts"], source.read_underlying_price(underlying)["price"])
        quote = source.read_quote(contract)
        record["contract"] = {"code": contract.code, "text": contract.describe(), "days_to_expiry": contract.days_to_expiry(today)}
        record["quote"] = {"bid": format(quote["bid"], "f"), "ask": format(quote["ask"], "f"), "age_seconds": round(quote["age_seconds"], 3),
                           "usable": quote["usable"], "reason": quote["reason"]}
        if not quote["usable"]:
            raise NotSentError(f"The option quote cannot be acted on ({quote['reason']}); nothing was sent. "
                               "Run this during the regular session.")
        if quote["bid"] < MINIMUM_BID:
            raise NotSentError("The contract's bid is below 1.00 USD, so a 0.05 buy is not safely unfillable; nothing was sent.")
        # This one supervised order is what the option record is earned with.
        adapter.option_enabled = True
        adapter.register_option_contracts(chain["contracts"])
        now = clock()
        client_id = "P" + now.strftime("%Y%m%d%H%M%S") + format(now.microsecond // 1000, "03d")
        # The reader accepts a quote stamped up to a second ahead of this
        # computer's clock; the adapter accepts none. Such a quote is as new as
        # a quote can be, so it is passed on as of now.
        quote_at = min(quote["event_time"], now)
        # From here until the call has returned an order may exist, whatever interrupts it.
        record["order_may_exist"] = True
        try:
            receipt = adapter.submit_option_limit(client_id=client_id, symbol=contract.symbol, side="BUY", effect="OPEN", quantity=1,
                                                  price=ACCEPTANCE_LIMIT, bid=quote["bid"], ask=quote["ask"],
                                                  quote_at=quote_at, as_of=now)
        except NotSentError:
            record["order_may_exist"] = False
            raise
        record["orders_placed"] = 1
        order_id = receipt["order_id"]
        checks["order_id_returned_as_digits"] = isinstance(order_id, str) and order_id.isdigit()
        listed = adapter.reconcile()
        mine = [row for row in listed["orders"] if row["order_id"] == order_id]
        checks["own_order_listed_once"] = len(mine) == 1
        if mine:
            row = mine[0]
            checks.update(remark_echoed_exactly=row["remark"] == client_id, side_is_buy=row["trd_side"] == "BUY",
                          type_is_limit=row["order_type"] == "LIMIT", quantity_is_one_contract=row["qty"] == 1,
                          price_is_the_limit=Decimal(row["price"]) == Decimal(ACCEPTANCE_LIMIT), nothing_filled=row["dealt_qty"] == 0,
                          listed_as_this_contract=row["code"] == contract.code and row["instrument"] == "OPTION",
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
        final = last = None
        for _ in range(polls):
            sleeper(2)
            last = adapter.reconcile()
            final = adapter.orders[order_id]["status"]
            if final in _TERMINAL:
                break
        checks.update(final_state_cancelled=final == "CANCELLED_ALL", no_execution_recorded=adapter.executions == [],
                      no_duration_or_session_violation=not adapter.orders[order_id].get("duration_or_session_violation"),
                      contract_not_held_afterwards=last is not None and contract.symbol not in adapter._unreadable_options
                      and all(row["code"] != contract.code for row in adapter._option_positions))
        record.update(final_status=final, status="ACCEPTED" if all(checks.values()) else "CHECKS_FAILED")
        if final in _TERMINAL:
            record["order_may_exist"] = False
        else:
            by_hand("The test order is not confirmed cancelled and may still be open.")
        if adapter.executions or final in ("FILLED_ALL", "FILLED_PART", "CANCELLED_PART"):
            by_hand("The test order filled, fully or partly, which was not expected; an option contract may now be held.")
    except BaseException as error:           # includes Ctrl+C: the record and the warning must still come out
        record["error"] = getattr(error, "code", None) or type(error).__name__
        if isinstance(error, NotSentError):
            record["reason"] = str(error)
        record["interrupted"] = isinstance(error, KeyboardInterrupt)
    finally:
        if adapter is not None and record["order_may_exist"] and not cancelled:
            # One attempt to clean up, whatever went wrong above.
            try:
                if order_id is None:
                    adapter.reconcile()          # may bind an order whose answer was lost, by its remark
                    order_id = adapter.intents.get(client_id, {}).get("order_id")
                if order_id is not None:
                    record["orders_placed"] = 1          # it was created, though its answer never arrived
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
                execution._record_acceptance(
                    adapter.account_id, at=clock(), symbol=underlying, checks=len(checks), file=OPTION_ACCEPTANCE_FILE,
                    kind="OPTION", covers="one option limit buy placed, read back and cancelled; not fills, sells, shorts or expiry")
                record["acceptance_recorded"] = True
            except Exception:
                record["status"] = "RECORD_NOT_WRITTEN"
                record["acceptance_record_error"] = "The acceptance passed but its local record could not be written; the gate stays closed."
        elif record["orders_placed"] or record["order_may_exist"]:
            # An order went out and the run did not pass. An earlier pass no
            # longer describes how this account behaves: its record is removed.
            try:
                (Path(execution.acceptance_dir()) / OPTION_ACCEPTANCE_FILE).unlink()
                record["earlier_record_removed"] = True
            except (OSError, TypeError):
                record["earlier_record_removed"] = False
    return record
