"""Offline-only: how a filled order compares with the prices around it, from a ledger and recorded quotes made for the test."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

from trading_system import execution_quality, telegram_commands
from trading_system.cli import main

SENT = datetime(2026, 12, 1, 15, 0, 0, tzinfo=timezone.utc)                  # 10:00:00 New York
NOW = datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)
stamp = lambda moment: moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def ledger(folder, orders):
    """orders: (id, side, quantity, fill price, limit, quote price or None, origin)"""
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / "journal.sqlite3")
    connection.execute("CREATE TABLE executions(id TEXT PRIMARY KEY, account TEXT, payload TEXT, recorded_at TEXT)")
    connection.execute("CREATE TABLE intents(id TEXT PRIMARY KEY, proposal_id TEXT, created_at TEXT, owner TEXT, status TEXT, payload TEXT, receipt TEXT)")
    for number, (name, side, quantity, price, limit, quote, origin) in enumerate(orders):
        payload = {"symbol": "MU", "side": side, "quantity": quantity, "price": limit, "origin": origin, "quote_at": stamp(SENT)}
        if quote is not None:
            payload["quote_price"] = quote
        connection.execute("INSERT INTO intents VALUES(?,?,?,?,?,?,?)", (name, None, stamp(SENT), "o", "FILLED_ALL", json.dumps(payload), None))
        connection.execute("INSERT INTO executions VALUES(?,?,?,?)", ("e" + str(number), "a", json.dumps(
            {"client_id": name, "symbol": "MU", "side": side, "quantity": quantity, "price": price}), stamp(SENT + timedelta(seconds=30))))
    connection.commit()
    connection.close()
    return folder


def quotes(folder, looks, *, late_close=None):
    """looks: (seconds after the send, price, cumulative volume, cumulative turnover). Each look is a second old."""
    path = folder / "quotes"
    path.mkdir(parents=True, exist_ok=True)
    lines = ["observed_at,symbol,last_price,data_time,volume,turnover,pre_price,pre_volume,after_price,after_volume,overnight_price,overnight_volume"]
    for seconds, price, volume, turnover in looks:
        seen = SENT + timedelta(seconds=seconds)
        lines.append(f"{stamp(seen)},MU,{price},{stamp(seen - timedelta(seconds=1))},{volume},{turnover},,,,,,")
    if late_close is not None:
        price, volume, turnover = late_close                                   # the closing print, read a minute after the close
        close = datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc)
        lines.append(f"{stamp(close + timedelta(seconds=60))},MU,{price},{stamp(close)},{volume},{turnover},,,,,,")
        lines.append(f"{stamp(close + timedelta(hours=3))},MU,{price},{stamp(close)},{volume},{turnover},,,,,,")      # the same figures, hours later
    (path / "2026-12-01.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


LOOKS = [(-4, "100.00", 1000, 100000), (2, "100.10", 1100, 110010), (60, "100.50", 2000, 200400), (300, "101.00", 3000, 300900),
         (1800, "99.00", 9000, 900000)]


def test_a_buy_is_measured_against_arrival_its_limit_what_came_after_and_vwap(tmp_path):
    folder = ledger(tmp_path / "run", [("T1", "BUY", 100, "100.20", "100.30", "100.05", "TICKET")])
    quotes(folder, LOOKS, late_close=("102.00", 10000, 1005000))
    seen = execution_quality.analyse(folder, day="2026-12-01")
    order = seen["orders"][0]
    assert order["arrival_price"] == "100.0500" and order["arrival_source"] == "ORDER"
    assert order["slippage_per_share"] == "0.1500" and order["slippage_usd"] == "15.00" and order["slippage_bps"] == 15.0   # paid 0.15 more: a cost
    assert order["better_than_limit_bps"] == 10.0                               # 100.30 allowed, 100.20 paid
    assert order["markout_bps"] == {"1m": 29.9, "5m": 79.8, "30m": -119.8}      # from the fill price, positive is in the order's favour
    assert order["vwap_5m_after_send"] == "100.4500" and order["against_vwap_5m_bps"] == -24.9      # (300900-100000)/(3000-1000); bought under it
    assert order["day_vwap"] == "100.5000" and order["last_regular_price"] == "102.0000"            # the closing print read late still counts
    assert order["against_last_price_bps"] == 179.6 and order["seconds_until_fill_was_known"] == 30
    assert seen["total_slippage_usd"] == "15.00" and seen["fills_are_simulated"] is True and seen["orders_submitted"] is False
    words = execution_quality.text(folder, now=NOW)
    for part in ("10:00:00 买入 MU 100 股，成交均价 100.2", "到达价 100.05：比到达价多花 15.00 美元（15 个基点）", "成交比限价好 10 个基点",
                 "1 分钟 +29.9 个基点，5 分钟 +79.8 个基点，30 分钟 -119.8 个基点", "买得比它便宜 24.9 个基点", "浮盈 179.6 个基点",
                 "合计：相对到达价多花 15.00 美元", "模拟账户的成交"):
        assert part in words, part


def test_a_sell_counts_the_other_way_round(tmp_path):
    folder = ledger(tmp_path / "run", [("C1", "SELL", 100, "99.90", "99.50", "100.05", "TRIGGER")])
    quotes(folder, LOOKS)
    order = execution_quality.analyse(folder, day="2026-12-01")["orders"][0]
    assert order["slippage_usd"] == "15.00" and order["slippage_bps"] == 15.0       # sold 0.15 under arrival: a cost
    assert order["better_than_limit_bps"] == 40.2                                   # sold above its limit
    assert order["markout_bps"]["5m"] == -110.1 and order["markout_bps"]["30m"] == 90.1   # the price went up after the sale, then down
    assert order["against_vwap_5m_bps"] == 54.8                                     # sold under the average of those minutes
    words = execution_quality.text(folder, now=NOW)
    assert "（止损触发的卖单）" in words and "卖得比它低 54.8 个基点" in words


def test_an_order_without_a_kept_arrival_price_uses_a_recorded_quote_or_says_it_is_unknown(tmp_path):
    folder = ledger(tmp_path / "near", [("T1", "BUY", 10, "100.20", "100.30", None, "TICKET")])
    quotes(folder, LOOKS)
    order = execution_quality.analyse(folder, day="2026-12-01")["orders"][0]
    assert order["arrival_price"] == "100.0000" and order["arrival_source"] == "RECORDED_QUOTE"      # the look four seconds before the send
    folder = ledger(tmp_path / "none", [("T1", "BUY", 10, "100.20", "100.30", None, "TICKET")])
    quotes(folder, [(-40, "100.00", 1000, 100000), (30, "100.10", 1100, 110010)])                   # nothing within 15 seconds
    seen = execution_quality.analyse(folder, day="2026-12-01")
    order = seen["orders"][0]
    assert order["arrival_price"] is None and order["slippage_usd"] is None and order["markout_bps"] == {"1m": None, "5m": None, "30m": None}
    assert seen["total_slippage_usd"] is None and seen["orders_without_an_arrival_price"] == 1
    words = execution_quality.text(folder, now=NOW)
    assert "到达价：未知" in words and "没有那段时间的报价记录" in words


def test_a_price_that_stood_still_after_the_close_is_not_taken_for_a_price_of_that_moment(tmp_path):
    late = datetime(2026, 12, 1, 20, 59, 0, tzinfo=timezone.utc)                    # an order one minute before the close
    folder = tmp_path / "run"
    ledger(folder, [])
    connection = sqlite3.connect(folder / "journal.sqlite3")
    connection.execute("INSERT INTO intents VALUES(?,?,?,?,?,?,?)", ("T9", None, stamp(late), "o", "FILLED_ALL", json.dumps(
        {"symbol": "MU", "side": "BUY", "quantity": 1, "price": "101", "quote_price": "100.9", "origin": "TICKET"}), None))
    connection.execute("INSERT INTO executions VALUES(?,?,?,?)", ("e9", "a", json.dumps(
        {"client_id": "T9", "symbol": "MU", "side": "BUY", "quantity": 1, "price": "100.95"}), stamp(late + timedelta(seconds=5))))
    connection.commit()
    connection.close()
    quotes(folder, [], late_close=("102.00", 10000, 1005000))
    order = execution_quality.analyse(folder, day="2026-12-01")["orders"][0]
    assert order["markout_bps"] == {"1m": None, "5m": None, "30m": None}            # the looks after the close are not markouts
    assert order["last_regular_price"] == "102.0000"                                # but the close itself is known


def test_reading_only_and_the_same_text_on_the_command_line_and_the_phone(tmp_path, capsysbinary):
    assert execution_quality.analyse(tmp_path / "none", now=NOW)["status"] == "NO_LEDGER" and not (tmp_path / "none").exists()
    folder = ledger(tmp_path / "run", [("T1", "BUY", 100, "100.20", "100.30", "100.05", "TICKET")])
    quotes(folder, LOOKS)
    assert "这一天没有成交的订单" in execution_quality.text(folder, day="2026-12-02")
    assert main(["--runtime-dir", str(folder), "tca", "--date", "2026-12-01"]) == 0
    assert capsysbinary.readouterr().out.decode("utf-8").strip() == execution_quality.text(folder, day="2026-12-01")
    assert main(["--runtime-dir", str(folder), "tca", "--date", "2026-12-01", "--json"]) == 0
    assert json.loads(capsysbinary.readouterr().out.decode("utf-8"))["status"] == "EXECUTION_QUALITY"
    for word in ("成交质量", "tca", "滑点"):
        assert telegram_commands.handle(folder, word, now=NOW, view=lambda what: what) == "fills"
    source = Path(execution_quality.__file__).read_text(encoding="utf-8")
    assert "mode=ro" in source
    for word in ("desk", "adapter", "dispatcher", ".submit(", ".confirm(", ".cancel(", "TradingRuntime", "INSERT", "UPDATE", "DELETE"):
        assert word not in source, word
