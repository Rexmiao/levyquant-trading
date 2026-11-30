"""Offline-only: the review of one day, read from the ledger alone."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from trading_system import day_review, telegram_commands, ui
from trading_system.cli import main

NOW = datetime(2026, 11, 30, 22, 0, tzinfo=timezone.utc)
STOP = {"symbol": "MU", "side": "SELL", "quantity": 900, "order_type": "STOP"}
BUY = {"symbol": "MU", "side": "BUY", "quantity": 900, "order_type": "LIMIT"}


def ledger(folder, events, tickets=()):
    folder.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(folder / "journal.sqlite3")
    connection.execute("CREATE TABLE audit(id INTEGER PRIMARY KEY, at TEXT, kind TEXT, payload TEXT)")
    connection.execute("CREATE TABLE tickets(id TEXT PRIMARY KEY, spec TEXT)")
    connection.executemany("INSERT INTO audit(at,kind,payload) VALUES(?,?,?)", [(at, kind, json.dumps(payload)) for at, kind, payload in events])
    connection.executemany("INSERT INTO tickets VALUES(?,?)", [(name, json.dumps(spec)) for name, spec in tickets])
    connection.commit()
    connection.close()
    return folder


DAY = [("2026-11-30T14:03:53Z", "WATCH_STARTED", {}),
       ("2026-11-30T14:44:06Z", "TICKET_RECORDED", {"ticket_id": "T1"}),
       ("2026-11-30T14:45:47Z", "FILL_RECORDED", {"side": "BUY", "symbol": "MU", "quantity": 900, "price": "686.88"}),
       ("2026-11-30T15:00:11Z", "DAILY_LOSS_STOP", {"reason": "LIMIT_REACHED", "result": "-702.00", "limit": "50"}),
       ("2026-11-30T15:00:14Z", "CAPTURE_COMMITTED", {}),
       ("2026-11-30T15:05:12Z", "DATA_REVISION_BLOCKED", {}), ("2026-11-30T15:10:12Z", "DATA_REVISION_BLOCKED", {}),
       ("2026-11-30T15:20:56Z", "TICKET_RECORDED", {"ticket_id": "T2"}),
       ("2026-11-30T20:26:01Z", "TICKET_STATUS", {"ticket_id": "T2", "status": "CANCELLED"}),
       ("2026-11-30T20:55:02Z", "CLOSE_WINDOW_ENTERED", {}),
       ("2026-11-30T20:55:02Z", "DAILY_CANCEL_REPORT", {"cancelled_orders": 0, "final": True}),
       ("2026-11-30T20:55:03Z", "DAILY_RESULT_REPORT", {"text": "x"}),
       ("2026-12-01T01:00:00Z", "WATCH_STOPPED", {}),                       # 20:00 New York: still the same New York day
       ("2026-12-01T14:35:00Z", "CAPTURE_COMMITTED", {})]                   # the next day: not in this review


def test_the_review_says_what_the_ledger_recorded_that_day_in_new_york_time(tmp_path):
    folder = ledger(tmp_path / "run", DAY, [("T1", BUY), ("T2", STOP)])
    seen = day_review.review(folder, day="2026-11-30")
    assert seen["watch"] == [("09:03", "started"), ("20:00", "stopped")] and seen["events"] == 13 and seen["orders_submitted"] is False
    assert seen["captures"] == {"committed": 1, "DATA_REVISION_BLOCKED": 2, "volume_corrections_kept_first": 0}
    assert seen["close_of_day"] == {"entered": "15:55", "cancelled_orders": 0, "result_written": True}
    assert [at for at, _ in seen["needs_a_look"]] == ["10:00", "10:05", "15:26"]
    words = day_review.text(folder, now=NOW)
    for part in ("📋 2026-11-30 复盘", "盯盘：09:03 启动，20:00 停止", "票据：记录 2 张，撤回 1 张", "09:44 记录 买入 MU 900 股（限价）",
                 "09:45 买入 MU 900，价格 686.88", "止损触发：0 次", "成功 1 次；行情方改了已记录的 K 线，被拦 2 次（第一次 10:05）",
                 "收盘前任务：15:55 运行，撤掉 0 张未成交订单，当日结果已写出", "10:00 当日亏损到线（当日结果 -702.00 美元，上限 50 美元）",
                 "15:26 止损被撤回：卖出 MU 900 股（止损），之后这些股票没有止损", "不含手工在 App 里下的单"):
        assert part in words, part
    assert len(words) < 3500
    quiet = day_review.text(folder, day="2026-12-01")
    assert "策略采集：成功 1 次。" in quiet and "没有需要特别看的事" in quiet and "这一天没有启动记录" in quiet
    assert "没有任何记录" in day_review.text(folder, day="2026-12-02")


def test_a_withdrawn_buy_or_an_unconfirmed_stop_is_not_called_a_lost_stop(tmp_path):
    events = [("2026-11-30T15:00:00Z", "TICKET_STATUS", {"ticket_id": "T1", "status": "CANCELLED", "was": "AWAITING_CONFIRMATION"}),
              ("2026-11-30T15:01:00Z", "TICKET_STATUS", {"ticket_id": "T2", "status": "CANCELLED", "was": "AWAITING_CONFIRMATION"}),
              ("2026-11-30T15:02:00Z", "TICKET_STATUS", {"ticket_id": "T3", "status": "CANCELLED", "was": "ARMED",
                                                         "stop_withdrawn": {"symbol": "MU", "quantity": 900, "was_watching": True}}),
              ("2026-11-30T15:03:00Z", "TICKET_STATUS", {"ticket_id": "T1", "status": "NOT_SENT"})]
    folder = ledger(tmp_path / "run", events, [("T1", BUY), ("T2", STOP), ("T3", STOP)])
    seen = day_review.review(folder, day="2026-11-30")
    assert [guarded for _, _, guarded in seen["tickets_withdrawn"]] == [False, False, True]
    assert [what for _, what in seen["needs_a_look"]] == ["止损被撤回：卖出 MU 900 股（止损），之后这些股票没有止损",
                                                          "已确认的票据没有发出：买入 MU 900 股（限价）"]


def test_the_review_reads_only_and_never_creates_a_ledger(tmp_path):
    assert day_review.review(tmp_path / "none", now=NOW)["status"] == "NO_LEDGER" and not (tmp_path / "none").exists()
    assert "还没有交易账本" in day_review.text(tmp_path / "none", now=NOW)
    source = Path(day_review.__file__).read_text(encoding="utf-8")
    assert "mode=ro" in source
    for word in ("desk", "adapter", "dispatcher", ".submit(", ".confirm(", ".cancel(", "TradingRuntime", "INSERT", "UPDATE", "DELETE"):
        assert word not in source, word


def test_the_command_the_phone_and_the_panel_show_the_same_review(tmp_path, capsysbinary):
    folder = ledger(tmp_path / "run", DAY, [("T1", BUY), ("T2", STOP)])
    assert main(["--runtime-dir", str(folder), "review", "--date", "2026-11-30"]) == 0
    printed = capsysbinary.readouterr().out.decode("utf-8")
    assert printed.strip() == day_review.text(folder, day="2026-11-30")
    assert main(["--runtime-dir", str(folder), "review", "--date", "2026-11-30", "--json"]) == 0
    assert json.loads(capsysbinary.readouterr().out.decode("utf-8"))["status"] == "DAY_REVIEW"
    assert main(["--runtime-dir", str(folder), "review", "--date", "yesterday"]) == 1
    asked = []
    answer = telegram_commands.handle(folder, "复盘", now=NOW, view=lambda what: asked.append(what) or "ok")
    assert answer == "ok" and asked == ["review"] and telegram_commands.handle(folder, "review", now=NOW, view=lambda what: what) == "review"
    assert "复盘 / review" in telegram_commands.GUIDE
    static = Path(ui.__file__).with_name("ui_static")
    assert 'id="review-body"' in (static / "index.html").read_text(encoding="utf-8")
    script = (static / "app.js").read_text(encoding="utf-8")
    assert "state.review" in script and '"review.title": "当日复盘"' in script
