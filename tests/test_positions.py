"""Offline-only: the position book and the daily result, from this system's own fills."""
from datetime import date, timedelta
from decimal import Decimal
import sqlite3

import pytest

from trading_system.positions import BookError, build_book, daily_report
from trading_system.ui import snapshot
from trading_system.policy import StrategyPolicy
from trading_system.positions import day_result
from tests.test_option_desk import BUY, CALL, SELL, confirmed, limits, own_contracts, state, system, tick

TODAY = date(2024, 3, 11)
CLOSE_UTC = dict(hour=19, minute=56, second=10)                 # the helper session closes at 20:00 UTC


def fill(symbol, side, quantity, price, at="2024-03-11T15:00:00Z", **extra):
    return {"symbol": symbol, "side": side, "quantity": quantity, "price": price, "recorded_at": at, **extra}


def option(side, quantity, price, at="2024-03-11T15:00:00Z", symbol=CALL):
    return fill(symbol, side, quantity, price, at, instrument="OPTION", multiplier=100, effect="OPEN" if side == "BUY" else "CLOSE")


def refused(code, *args, **kwargs):
    with pytest.raises(BookError) as caught:
        build_book(*args, **kwargs)
    assert caught.value.code == code


def test_average_cost_realised_profit_and_what_is_left_worked_out_by_hand():
    book = build_book([fill("NVDA", "BUY", 3, "100"), fill("NVDA", "BUY", 1, "120"), fill("NVDA", "SELL", 2, "130")], today=TODAY)
    # 4 shares cost 420, average 105. Selling 2 at 130 releases 210 of cost and realises 260 - 210 = 50.
    assert book["realized_usd"] == "50.00" and book["fills"] == 3 and book["fees_included"] is False
    assert book["positions"] == [{"symbol": "NVDA", "instrument": "EQUITY", "quantity": 2, "unit": "shares", "cost_usd": "210.00",
                                  "average_cost": "105.0000", "mark": None, "market_value_usd": None, "unrealized_usd": None}]
    assert book["positions_without_a_price"] == ["NVDA"] and book["unrealized_usd"] == "0.00"
    assert book["today"] == {"realized_usd": "50.00", "bought_usd": "420.00", "sold_usd": "260.00", "fills": 3}
    marked = build_book([fill("NVDA", "BUY", 3, "100"), fill("NVDA", "BUY", 1, "120"), fill("NVDA", "SELL", 2, "130")],
                        today=TODAY, marks={"NVDA": Decimal("101.50")})
    assert marked["positions"][0]["unrealized_usd"] == "-7.00" and marked["positions"][0]["market_value_usd"] == "203.00"
    assert marked["unrealized_usd"] == "-7.00" and marked["positions_without_a_price"] == []


def test_option_amounts_carry_the_multiplier_and_never_look_like_shares():
    book = build_book([option("BUY", 2, "2.50"), option("SELL", 1, "3.10")], today=TODAY, marks={CALL: "2.80"})
    # 2 contracts cost 500. Selling 1 at 3.10 brings 310 against 250 of cost: +60. One left, worth 280 against 250: +30.
    assert book["realized_usd"] == "60.00" and book["unrealized_usd"] == "30.00"
    assert book["positions"][0] == {"symbol": CALL, "instrument": "OPTION", "quantity": 1, "unit": "contracts", "cost_usd": "250.00",
                                    "average_cost": "2.5000", "mark": "2.80", "market_value_usd": "280.00", "unrealized_usd": "30.00"}


def test_a_position_closed_in_thirds_leaves_exactly_nothing():
    rows = [fill("AMD", "BUY", 2, "2.54"), fill("AMD", "BUY", 1, "5.22"), fill("AMD", "SELL", 2, "3"), fill("AMD", "BUY", 1, "5.31"),
            fill("AMD", "SELL", 2, "3")]
    book = build_book(rows, today=TODAY)
    assert book["positions"] == [] and book["realized_usd"] == "-3.61"          # paid 15.61, received 12.00


def test_days_are_new_york_days_and_fills_without_a_time_have_none():
    rows = [fill("NVDA", "BUY", 1, "100", "2024-03-08T20:59:00Z"), fill("NVDA", "SELL", 1, "110", "2024-03-12T03:30:00Z"),     # 23:30 on the 11th in New York
            fill("AMD", "BUY", 1, "50", None), fill("AMD", "SELL", 1, "40", "2024-03-11T14:00:00Z")]
    book = build_book(rows, today=TODAY)
    assert book["by_day"] == {"unknown": {"realized_usd": "0.00", "bought_usd": "50.00", "sold_usd": "0.00", "fills": 1},
                              "2024-03-08": {"realized_usd": "0.00", "bought_usd": "100.00", "sold_usd": "0.00", "fills": 1},
                              "2024-03-11": {"realized_usd": "0.00", "bought_usd": "0.00", "sold_usd": "150.00", "fills": 2}}
    assert book["realized_usd"] == "0.00" and book["today"]["fills"] == 2
    assert build_book(rows, today=date(2024, 3, 13))["today"] == {"realized_usd": "0.00", "bought_usd": "0.00", "sold_usd": "0.00", "fills": 0}


def test_an_option_past_its_expiry_is_listed_apart_and_not_booked_as_anything():
    rows = [option("BUY", 2, "2.50")]
    assert build_book(rows, today=date(2024, 4, 5))["positions"][0]["quantity"] == 2                 # the expiry day itself
    book = build_book(rows, today=date(2024, 4, 6), marks={CALL: "0.01"})
    assert book["positions"] == [] and book["realized_usd"] == "0.00" and book["unrealized_usd"] == "0.00"
    assert book["expired_options"] == [{"symbol": CALL, "contracts": 2, "paid_usd": "500.00",
                                        "outcome": "not recorded: it expired worthless or was exercised; check the app"}]
    assert "已过到期日" in daily_report(book) and "500.00" in daily_report(book)


@pytest.mark.parametrize("rows,code", [
    ([fill("NVDA", "SELL", 1, "100")], "SOLD_MORE_THAN_HELD"), ([fill("NVDA", "BUY", 1, "100"), fill("NVDA", "SELL", 2, "100")], "SOLD_MORE_THAN_HELD"),
    ([fill("NVDA", "HOLD", 1, "100")], "INVALID_EXECUTION"), ([fill("NVDA", "BUY", 1.5, "100")], "INVALID_EXECUTION"),
    ([fill("NVDA", "BUY", 0, "100")], "INVALID_EXECUTION"), ([fill("NVDA", "BUY", 1, "abc")], "INVALID_EXECUTION"),
    ([fill("NVDA", "BUY", 1, "-5")], "INVALID_EXECUTION"), ([fill("NVDA", "BUY", 1, "NaN")], "INVALID_EXECUTION"),
    ([fill("NVDA", "BUY", 1, "100", "yesterday")], "INVALID_EXECUTION_TIME"), ([fill("NVDA", "BUY", 1, "100", "2024-03-11T15:00:00")], "INVALID_EXECUTION_TIME"),
    ([fill(CALL, "BUY", 1, "2.5", instrument="OPTION")], "INVALID_EXECUTION"), ([fill("SPY", "BUY", 1, "2.5", instrument="OPTION", multiplier=100)], "INVALID_EXECUTION"),
    ([option("BUY", 1, "2.5"), fill(CALL, "SELL", 1, "2.5")], "INSTRUMENT_CHANGED_FOR_A_SYMBOL"), (["not a fill"], "INVALID_EXECUTION")])
def test_records_that_do_not_add_up_fail_the_book_instead_of_producing_a_number(rows, code):
    refused(code, rows, today=date(2024, 4, 30) if "SPY" in str(rows) and "OPTION" in str(rows) else TODAY)


def test_bad_inputs_to_the_book_are_refused():
    refused("INVALID_BOOK_DATE", [], today="2024-03-11")
    refused("INVALID_MARK", [fill("NVDA", "BUY", 1, "100")], today=TODAY, marks={"NVDA": "cheap"})
    empty = build_book([], today=TODAY)
    assert empty["positions"] == [] and empty["realized_usd"] == "0.00" and "没有持仓" in daily_report(empty)


def test_the_report_states_what_it_does_not_know():
    text = daily_report(build_book([fill("NVDA", "BUY", 3, "100"), option("BUY", 1, "2.50")], today=TODAY, marks={"NVDA": "104"}))
    assert "当日成交 2 笔" in text and "未计入任何费用" in text and "NVDA 3 股" in text and "浮动盈亏 12.00 美元" in text
    assert f"{CALL} 1 张（期权）" in text and "没有可用报价，浮动盈亏未知" in text and "其中 1 个持仓没有报价" in text
    assert "不是整个账户的账" in text


# ---- through the running system -------------------------------------------------------------------------------

def test_fills_reach_the_book_with_the_time_they_were_recorded(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        assert runtime.position_book()["fills"] == 0
        own_contracts(runtime, adapter, broker, clock, 2)
        book = runtime.position_book()
        assert book["positions"][0]["quantity"] == 2 and book["positions"][0]["cost_usd"] == "500.00" and book["today"]["bought_usd"] == "500.00"
        ticket_id = confirmed(runtime, {**SELL, "quantity": 1})
        tick(runtime, clock)
        broker.fill(adapter.intents[ticket_id]["order_id"], 1, "2.45")
        broker.hold(CALL, 1)
        runtime.reconcile()
        runtime.reconcile()
        book = runtime.position_book()
        assert book["realized_usd"] == "-5.00" and book["positions"][0]["quantity"] == 1 and book["fills"] == 2
        assert all(row["recorded_at"] for row in runtime.db.execute("SELECT recorded_at FROM executions"))
        shown = snapshot(runtime)["book"]                                              # the panel shows the same book, without prices
        assert shown["realized_usd"] == "-5.00" and shown["positions"][0]["mark"] is None


def test_the_daily_result_is_written_once_after_the_days_orders_have_ended(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)
        clock.value = clock.value.replace(**CLOSE_UTC)
        runtime.heartbeat()
        runtime.option_source.bid, runtime.option_source.ask = Decimal("2.70"), Decimal("2.80")
        assert runtime.close_of_day()["status"] == "CLOSE_OF_DAY_DONE"
        path = runtime.runtime_dir / "reports" / "result-2024-03-11.txt"
        text = path.read_text(encoding="utf-8")
        assert "当日成交 1 笔" in text and f"{CALL} 1 张（期权）" in text and "现价 2.75" in text and "浮动盈亏 25.00 美元" in text
        runtime.option_source.bid = Decimal("9.00")                                    # a later pass does not rewrite the day's result
        clock.value += timedelta(seconds=30)
        runtime.close_of_day()
        assert path.read_text(encoding="utf-8") == text
        assert runtime.db.execute("SELECT COUNT(*) FROM audit WHERE kind='DAILY_RESULT_REPORT'").fetchone()[0] == 1
        assert snapshot(runtime)["daily_result"]["date"] == "2024-03-11"


def test_no_result_is_written_while_an_order_of_the_day_is_still_unresolved(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket_id = confirmed(runtime)
        broker.fail_write = "timeout"                                         # nothing was created, and nobody can know that yet
        tick(runtime, clock)
        broker.fail_write = None
        clock.value = clock.value.replace(**CLOSE_UTC)
        runtime.heartbeat()
        assert runtime.close_of_day()["status"] == "CLOSE_OF_DAY_PENDING"
        assert not (runtime.runtime_dir / "reports" / "result-2024-03-11.txt").exists()


def test_a_journal_from_before_fill_times_keeps_its_fills_without_a_day(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)
        database = runtime.runtime_dir / "journal.sqlite3"
    old = sqlite3.connect(database)
    old.executescript("CREATE TABLE e2(id TEXT PRIMARY KEY,account TEXT NOT NULL,payload TEXT NOT NULL);"
                      "INSERT INTO e2 SELECT id,account,payload FROM executions; DROP TABLE executions; ALTER TABLE e2 RENAME TO executions;")
    old.commit()
    old.close()
    with system(tmp_path) as (runtime, adapter, broker, session, clock):               # the same folder, opened by the new version
        book = runtime.position_book()
        assert book["fills"] == 1 and book["positions"][0]["quantity"] == 1 and list(book["by_day"]) == ["unknown"]


def test_a_book_that_cannot_be_built_is_said_so_in_the_report_and_on_the_panel(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)
        runtime.db.execute("UPDATE executions SET payload=replace(payload,'\"BUY\"','\"SELL\"')")
        assert snapshot(runtime)["book"] == {"error": "SOLD_MORE_THAN_HELD"}
        clock.value = clock.value.replace(**CLOSE_UTC)
        runtime.heartbeat()
        runtime.close_of_day()
        text = (runtime.runtime_dir / "reports" / "result-2024-03-11.txt").read_text(encoding="utf-8")
        assert "无法生成当日盈亏" in text and "SOLD_MORE_THAN_HELD" in text


# ---- the daily loss stop ---------------------------------------------------------------------------------------

STOCK_BUY = {"symbol": "AMD", "side": "BUY", "quantity": 1, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}


def test_the_days_result_is_realised_today_plus_what_is_still_held():
    book = build_book([option("BUY", 2, "2.50"), option("SELL", 1, "2.00")], today=TODAY, marks={CALL: "2.10"})
    assert day_result(book) == Decimal("-90.00")                                       # -50 realised, -40 on the contract still held
    assert day_result(build_book([option("BUY", 2, "2.50")], today=TODAY)) == Decimal("0.00")      # no price: counted as zero, and listed


def test_the_limit_is_part_of_the_users_limits_and_does_not_change_older_limit_files():
    plain = limits()
    assert "max_daily_loss" not in plain.to_dict() and limits(max_daily_loss="200").to_dict()["max_daily_loss"] == "200"
    assert limits(max_daily_loss="200").policy_id() != plain.policy_id()
    for bad in ("0", "-5", 200, "abc", "1e3", ""):
        with pytest.raises(ValueError):
            limits(max_daily_loss=bad)


def test_reaching_the_limit_stops_new_entries_for_the_day_and_nothing_else(tmp_path):
    with system(tmp_path, policy=limits(max_daily_loss="20")) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)                             # 250 USD paid
        clock.value += timedelta(seconds=61)
        assert runtime.risk_check()["status"] == "WITHIN_DAILY_LOSS_LIMIT" and runtime.entries_blocked() is None
        assert runtime.risk_check()["status"] == "RISK_CHECK_NOT_DUE"                  # at most once a minute
        runtime.option_source.bid, runtime.option_source.ask = Decimal("2.20"), Decimal("2.30")       # now worth 225: down 25
        clock.value += timedelta(seconds=61)
        assert runtime.risk_check() == {"status": "DAILY_LOSS_STOP_RECORDED", "reason": "LIMIT_REACHED", "result": "-25.00"}
        block = runtime.entries_blocked()
        assert (block["date"], block["limit"], block["result"], block["unrealized"]) == ("2024-03-11", "20", "-25.00", "-25.00")
        assert snapshot(runtime)["entry_block"]["reason"] == "LIMIT_REACHED" and runtime.policy()["paused"] == 0        # stopped, not paused
        assert runtime.desk.submit(BUY) == {"status": "REJECTED", "reason": "DAILY_LOSS_STOP"}
        assert runtime.desk.submit(STOCK_BUY) == {"status": "REJECTED", "reason": "DAILY_LOSS_STOP"}
        runtime.option_source.bid, runtime.option_source.ask = Decimal("2.45"), Decimal("2.50")
        clock.value += timedelta(seconds=61)
        assert runtime.risk_check()["status"] == "DAILY_LOSS_STOP_ACTIVE"              # a recovery does not lift it
        ticket_id = confirmed(runtime, SELL)                                           # closing stays possible
        assert tick(runtime, clock)["limit_orders_sent"] == 1 and broker.writes()[-1][2] == "sell"
        assert len([write for write in broker.writes() if write[2] == "buy"]) == 1     # nothing new was bought
        clock.value += timedelta(days=1)                                               # a new New York day
        assert runtime.entries_blocked() is None


def test_a_ticket_confirmed_before_the_stop_is_not_sent_after_it(tmp_path):
    with system(tmp_path, policy=limits(max_daily_loss="20")) as (runtime, adapter, broker, session, clock):
        option_ticket = confirmed(runtime, {**BUY, "symbol": "SPY240405P480000"})
        stock = runtime.desk.submit(STOCK_BUY)
        runtime.desk.confirm(stock["ticket_id"])
        with runtime._transaction():
            runtime._audit("DAILY_LOSS_STOP", {"date": "2024-03-11", "reason": "LIMIT_REACHED", "limit": "20", "result": "-25.00"})
        tick(runtime, clock)
        assert "DAILY_LOSS_STOP" in state(runtime, option_ticket)[1] and "DAILY_LOSS_STOP" in state(runtime, stock["ticket_id"])[1]
        assert broker.writes() == []


def test_the_strategy_opens_nothing_while_the_stop_stands(tmp_path):
    import runpy
    from pathlib import Path
    desk_tests = runpy.run_path(str(Path(__file__).with_name("test_desk.py")))
    with desk_tests["system"](tmp_path, policy=desk_tests["limits"](max_daily_loss="50")) as (runtime, adapter, broker, session, clock):
        with runtime._transaction():
            runtime._audit("DAILY_LOSS_STOP", {"date": runtime._ny_date().isoformat(), "reason": "LIMIT_REACHED", "limit": "50", "result": "-60.00"})
        _, status = desk_tests["confirm_one"](runtime)
        assert status == "RISK_BLOCKED" and broker.writes() == []


def test_without_a_limit_there_is_no_stop_and_a_book_that_cannot_be_read_stops_entries(tmp_path):
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)
        runtime.option_source.bid, runtime.option_source.ask = Decimal("0.10"), Decimal("0.12")
        assert runtime.risk_check() == {"status": "NO_DAILY_LOSS_LIMIT"} and runtime.entries_blocked() is None
    with system(tmp_path / "b", policy=limits(max_daily_loss="20")) as (runtime, adapter, broker, session, clock):
        own_contracts(runtime, adapter, broker, clock, 1)
        runtime.db.execute("UPDATE executions SET payload=replace(payload,'\"BUY\"','\"SELL\"')")
        assert runtime.risk_check() == {"status": "DAILY_LOSS_STOP_RECORDED", "reason": "BOOK_UNREADABLE"}
        assert runtime.entries_blocked()["code"] == "SOLD_MORE_THAN_HELD"
        assert runtime.desk.submit(BUY)["reason"] == "DAILY_LOSS_STOP"
