"""Ideas are notes. These tests hold them to that: checked, dated, listed, and never an order."""
from datetime import date, datetime, timezone
import json
from pathlib import Path
import runpy

import pytest

from trading_system import cli, ideas, notify, ui
from trading_system.ideas import IdeaBook, IdeaError, validate
from trading_system.policy import StrategyPolicy
from trading_system.runtime import RuntimeConfig, TradingRuntime
from trading_system.veighna_bridge import BridgeError

HELPERS = runpy.run_path(str(Path(__file__).with_name("test_cli_runtime_integration.py")))["HELPERS"]
TODAY = date(2024, 3, 11)
IDEA = {"symbol": "NVDA", "direction": "LONG", "thesis": "Data-centre demand is still ahead of supply.", "source": "tradingagents",
        "valid_until": "2024-03-25"}
LIMITS = StrategyPolicy(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000", max_working_orders=2,
                        flatten_before_close=False)


class Clock:
    def __init__(self):
        self.now = datetime(2024, 3, 11, 15, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


@pytest.fixture
def runtime(tmp_path):
    clock = Clock()
    config = RuntimeConfig(runtime_dir=tmp_path / "runtime", symbols=("NVDA",), automation_mode="CONFIRM_BEFORE_SEND",
                           execution_environment="BROKER_PAPER", policy=LIMITS)
    with TradingRuntime(config, market_state=HELPERS["market_state"], next_capture_at=lambda now: now, clock=clock) as rt:
        rt.test_clock = clock
        yield rt


def test_a_checked_idea_keeps_only_the_known_fields():
    idea = validate({**IDEA, "confidence": "HIGH", "reference": "reports/NVDA 2024-03-11.md"}, today=TODAY)
    assert idea == {**IDEA, "confidence": "HIGH", "reference": "reports/NVDA 2024-03-11.md", "entry": None, "stop": None, "target": None}
    assert validate(IDEA, today=TODAY)["reference"] is None and validate(IDEA, today=TODAY)["confidence"] is None
    assert validate({**IDEA, "thesis": "  two\x00 lines\n\n here \x1b[31m "}, today=TODAY)["thesis"] == "two lines here [31m"


@pytest.mark.parametrize("change,code", [
    ({"quantity": 100}, "UNKNOWN_IDEA_FIELD"), ({"order_type": "MARKET"}, "UNKNOWN_IDEA_FIELD"),
    ({"symbol": "nvda"}, "INVALID_IDEA_SYMBOL"), ({"symbol": "NVDA; DROP"}, "INVALID_IDEA_SYMBOL"), ({"symbol": 5}, "INVALID_IDEA_SYMBOL"),
    ({"direction": "SHORT"}, "INVALID_IDEA_DIRECTION"), ({"direction": "BUY"}, "INVALID_IDEA_DIRECTION"),
    ({"source": "Trading Agents"}, "INVALID_IDEA_SOURCE"), ({"source": ""}, "INVALID_IDEA_SOURCE"),
    ({"valid_until": None}, "IDEA_NEEDS_AN_END_DATE"), ({"valid_until": "2024-02-30"}, "IDEA_NEEDS_AN_END_DATE"),
    ({"valid_until": "25/03/2024"}, "IDEA_NEEDS_AN_END_DATE"), ({"valid_until": "2024-03-10"}, "IDEA_END_DATE_OUT_OF_RANGE"),
    ({"valid_until": "2024-06-10"}, "IDEA_END_DATE_OUT_OF_RANGE"),
    ({"thesis": ""}, "INVALID_IDEA_THESIS"), ({"thesis": "x" * 601}, "INVALID_IDEA_THESIS"), ({"thesis": ["a"]}, "INVALID_IDEA_THESIS"),
    ({"reference": "r" * 241}, "INVALID_IDEA_REFERENCE"), ({"confidence": "CERTAIN"}, "INVALID_IDEA_CONFIDENCE"),
])
def test_a_bad_idea_is_refused_with_its_reason(change, code):
    with pytest.raises(IdeaError) as refused:
        validate({**IDEA, **change}, today=TODAY)
    assert refused.value.code == code
    for loose in ("x", None, [IDEA]):
        with pytest.raises(IdeaError):
            validate(loose, today=TODAY)


def test_the_last_day_allowed_is_ninety_days_ahead_and_today_is_allowed():
    assert validate({**IDEA, "valid_until": "2024-03-11"}, today=TODAY)["valid_until"] == "2024-03-11"
    assert validate({**IDEA, "valid_until": "2024-06-09"}, today=TODAY)["valid_until"] == "2024-06-09"


def test_recording_an_idea_writes_a_note_and_nothing_that_could_become_an_order(runtime):
    book = IdeaBook(runtime)
    tables = ("intents", "order_intents", "executions", "tickets", "proposals")
    present = {row[0] for row in runtime.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    before = {name: runtime.db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in tables if name in present}
    assert before                                                 # the comparison below is about real tables
    recorded = book.add(IDEA)
    assert recorded["status"] == "IDEA_RECORDED" and recorded["orders_submitted"] is False and recorded["idea_id"].startswith("D")
    assert book.take(recorded["idea_id"])["status"] == "TAKEN"
    assert {name: runtime.db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in before} == before
    assert runtime.paper_adapter is None and runtime.desk.list() == []
    kinds = [row[0] for row in runtime.db.execute("SELECT kind FROM audit")]
    assert "IDEA_RECORDED" in kinds and "IDEA_STATUS" in kinds
    source = Path(ideas.__file__).read_text(encoding="utf-8")
    for name in ("desk", "adapter", "dispatcher", "submit", "send_order"):      # the module has no way to reach an order
        assert f".{name}" not in source


def test_the_same_idea_on_the_same_day_is_recorded_once_and_a_refusal_changes_nothing(runtime):
    book = IdeaBook(runtime)
    first = book.add(IDEA)
    again = book.add(dict(IDEA))
    assert again["status"] == "ALREADY_RECORDED" and again["idea_id"] == first["idea_id"]
    assert book.add({**IDEA, "direction": "SHORT"}) == {"status": "REJECTED", "reason": "INVALID_IDEA_DIRECTION"}
    assert book.add({**IDEA, "direction": "EXIT"})["status"] == "IDEA_RECORDED"
    assert len(book.list()) == 2


def test_an_idea_can_be_set_aside_or_taken_once_and_an_unknown_one_is_an_error(runtime):
    book = IdeaBook(runtime)
    one, two = book.add(IDEA)["idea_id"], book.add({**IDEA, "symbol": "AMD"})["idea_id"]
    assert book.dismiss(one)["status"] == "DISMISSED" and book.take(two)["status"] == "TAKEN"
    assert "REJECTED" in book.take(one)["change"] and book.take(one)["status"] == "DISMISSED"
    for unknown in ("D-nothing", 7, None):
        with pytest.raises(BridgeError):
            book.dismiss(unknown)


def test_an_idea_expires_the_day_after_its_end_date_in_new_york(runtime):
    book = IdeaBook(runtime)
    idea_id = book.add({**IDEA, "valid_until": "2024-03-12"})["idea_id"]
    runtime.test_clock.now = datetime(2024, 3, 13, 3, 0, tzinfo=timezone.utc)       # still 12 March in New York
    assert book.list()[0]["status"] == "NEW"
    runtime.test_clock.now = datetime(2024, 3, 13, 15, 0, tzinfo=timezone.utc)
    assert book.list()[0]["status"] == "EXPIRED"
    assert "REJECTED" in book.take(idea_id)["change"]


def test_open_ideas_come_first_and_the_list_is_bounded(runtime, monkeypatch):
    book = IdeaBook(runtime)
    first = book.add(IDEA)["idea_id"]
    book.dismiss(first)
    runtime.test_clock.now = datetime(2024, 3, 11, 16, 0, tzinfo=timezone.utc)
    book.add({**IDEA, "symbol": "AMD"})
    assert [idea["symbol"] for idea in book.list()] == ["AMD", "NVDA"] and len(book.list(limit=1)) == 1
    monkeypatch.setattr(ideas, "MAX_OPEN", 1)
    assert book.add({**IDEA, "symbol": "MU"}) == {"status": "REJECTED", "reason": "TOO_MANY_OPEN_IDEAS"}


def test_a_file_of_ideas_is_checked_one_by_one(runtime):
    book = IdeaBook(runtime)
    result = book.add_many([IDEA, {**IDEA, "symbol": "AMD", "direction": "WATCH"}, {**IDEA, "quantity": 9}, "text", IDEA])
    assert result == {"status": "IDEAS_IMPORTED", "recorded": 2, "already_recorded": 1, "orders_submitted": False,
                      "rejected": [{"index": 2, "reason": "UNKNOWN_IDEA_FIELD"}, {"index": 3, "reason": "UNKNOWN_IDEA_FIELD"}]}
    for bad in ([], {"ideas": [IDEA]}, [IDEA] * 51, "x"):
        assert book.add_many(bad) == {"status": "REJECTED", "reason": "IDEA_FILE_MUST_HOLD_1_TO_50_IDEAS"}


def test_the_panel_shows_ideas_and_its_actions_only_touch_the_note(runtime):
    added = ui.act(runtime, "idea-add", {"idea": IDEA})
    assert added["status"] == "IDEA_RECORDED"
    state = ui.snapshot(runtime)
    assert state["ideas"][0]["symbol"] == "NVDA" and state["ideas"][0]["status"] == "NEW" and state["tickets"] == []
    assert ui.act(runtime, "idea-add", {"idea": {**IDEA, "quantity": 3}}) == {"status": "REJECTED", "reason": "UNKNOWN_IDEA_FIELD"}
    assert ui.act(runtime, "idea-add", {}) == {"status": "REJECTED", "reason": "UNKNOWN_IDEA_FIELD"}
    assert ui.act(runtime, "idea-take", {"id": 5}) == {"status": "REJECTED", "reason": "INVALID_ID"}
    assert ui.act(runtime, "idea-dismiss", {"id": "D-unknown"})["status"] == "FAILED"
    assert ui.act(runtime, "idea-take", {"id": added["idea_id"]})["status"] == "TAKEN"
    assert ui.snapshot(runtime)["tickets"] == [] and ui.snapshot(runtime)["working_orders"] == []


def test_the_page_only_prefills_the_ticket_form_from_an_idea():
    script = (ui.STATIC / "app.js").read_text(encoding="utf-8")
    body = script[script.index("function useIdea"):script.index("async function ideaAction")]
    assert "api(" not in body and "submit" not in body and "ticket-confirm" not in body
    page = (ui.STATIC / "index.html").read_text(encoding="utf-8")
    assert 'id="idea-form"' in page and 'id="idea-rows"' in page


def test_the_commands_record_list_import_and_close_ideas(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_utc_now", lambda: datetime(2024, 3, 11, 15, 0, tzinfo=timezone.utc), raising=False)
    base = ["--runtime-dir", str(tmp_path / "runtime")]
    until = (datetime.now(timezone.utc).date()).isoformat()

    def run(*words):
        code = cli.main([*base, *words])
        return code, json.loads(capsys.readouterr().out)

    assert cli.main([*base, "status"]) == 0
    capsys.readouterr()
    code, recorded = run("idea", "--symbol", "nvda", "--direction", "LONG", "--thesis", "Demand ahead of supply.", "--source", "manual",
                         "--valid-until", until, "--confidence", "LOW")
    assert code == 0 and recorded["status"] == "IDEA_RECORDED" and recorded["symbol"] == "NVDA" and recorded["orders_submitted"] is False
    file = tmp_path / "ideas.json"
    file.write_text("\ufeff" + json.dumps([{**IDEA, "symbol": "AMD", "valid_until": until}, {**IDEA, "valid_until": "1999-01-01"}]), encoding="utf-8")
    code, imported = run("idea-import", str(file))
    assert imported["recorded"] == 1 and imported["rejected"] == [{"index": 1, "reason": "IDEA_END_DATE_OUT_OF_RANGE"}]
    assert run("idea-import", str(tmp_path / "missing.json"))[1] == {"status": "REJECTED", "reason": "IDEA_FILE_UNREADABLE"}
    file.write_text("[" + " " * 200_001 + "]", encoding="utf-8")
    assert run("idea-import", str(file))[1]["reason"] == "IDEA_FILE_UNREADABLE"
    code, listed = run("ideas")
    assert [idea["symbol"] for idea in listed["ideas"]] == ["AMD", "NVDA"] or {idea["symbol"] for idea in listed["ideas"]} == {"AMD", "NVDA"}
    assert run("idea-dismiss", recorded["idea_id"])[1]["status"] == "DISMISSED"
    assert "REJECTED" in run("idea-take", recorded["idea_id"])[1]["change"]


def test_the_phone_notice_for_an_idea_is_silent_and_says_it_is_not_an_order():
    message = notify.message_for("IDEA_RECORDED", {"idea_id": "D1", "symbol": "NVDA", "direction": "LONG", "source": "tradingagents",
                                                   "valid_until": "2024-03-25"})
    text = json.dumps(message, ensure_ascii=False)
    assert "NVDA" in text and "不是订单" in text


def test_the_panel_links_to_the_research_site_and_reads_nothing_from_it():
    page = (ui.STATIC / "index.html").read_text(encoding="utf-8")
    script = (ui.STATIC / "app.js").read_text(encoding="utf-8")
    assert 'href="https://research.levyquant.ai/" target="_blank" rel="noopener noreferrer"' in page
    assert 'RESEARCH_SITE + "?q=" + encodeURIComponent(idea.symbol)' in script
    # A link the person follows, never a request the panel makes: every call the page makes goes to its own server.
    assert "fetch(RESEARCH" not in script and "research.levyquant.ai" not in Path(ui.__file__).read_text(encoding="utf-8")
    assert "research.levyquant.ai" not in Path(ideas.__file__).read_text(encoding="utf-8")


# ---- price levels and the ticket a person recorded for an idea ------------------------------------------

def test_an_idea_may_name_an_entry_a_stop_and_a_target_and_a_long_view_needs_them_in_order():
    idea = validate({**IDEA, "entry": "100", "stop": "95.5", "target": "120.25"}, today=TODAY)
    assert (idea["entry"], idea["stop"], idea["target"]) == ("100", "95.5", "120.25")
    assert validate({**IDEA, "stop": "95", "target": "120"}, today=TODAY)["entry"] is None
    assert validate({**IDEA, "direction": "EXIT", "entry": "100", "stop": "120"}, today=TODAY)["stop"] == "120"   # only a long view is ordered
    for levels, code in (({"entry": "100", "stop": "100"}, "IDEA_PRICES_OUT_OF_ORDER"), ({"entry": "100", "target": "90"}, "IDEA_PRICES_OUT_OF_ORDER"),
                         ({"stop": "120", "target": "110"}, "IDEA_PRICES_OUT_OF_ORDER"), ({"entry": "0"}, "INVALID_IDEA_PRICE"),
                         ({"entry": "-5"}, "INVALID_IDEA_PRICE"), ({"entry": 100}, "INVALID_IDEA_PRICE"), ({"entry": "1e3"}, "INVALID_IDEA_PRICE"),
                         ({"target": "100.12345"}, "INVALID_IDEA_PRICE"), ({"stop": "abc"}, "INVALID_IDEA_PRICE")):
        with pytest.raises(IdeaError) as refused:
            validate({**IDEA, **levels}, today=TODAY)
        assert refused.value.code == code, levels


TICKET = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}


def test_the_ticket_a_person_recorded_can_be_noted_on_the_idea_and_nothing_else_changes(runtime):
    book = IdeaBook(runtime)
    idea_id = book.add({**IDEA, "symbol": "AMD", "entry": "99.50"})["idea_id"]
    other = book.add({**IDEA, "symbol": "MU"})["idea_id"]
    ticket = runtime.desk.submit(TICKET)
    assert ticket["status"] == "AWAITING_CONFIRMATION"
    before = [dict(row) for row in runtime.db.execute("SELECT * FROM tickets")]
    assert "no such ticket" in book.take(idea_id, "T-unknown")["change"] and "no such ticket" in book.take(idea_id, 5)["change"]
    assert "another symbol" in book.take(other, ticket["ticket_id"])["change"]
    assert book.list()[0]["status"] == "NEW"                                       # the refusals left both ideas open
    taken = book.take(idea_id, ticket["ticket_id"])
    assert taken["status"] == "TAKEN" and taken["ticket_id"] == ticket["ticket_id"]
    assert [dict(row) for row in runtime.db.execute("SELECT * FROM tickets")] == before      # the ticket itself was not touched
    shown = next(idea for idea in book.list() if idea["idea_id"] == idea_id)
    assert shown["ticket_status"] == "AWAITING_CONFIRMATION" and shown["fills"] == []
    # A fill of that ticket's order, as the watch loop records it, shows up beside the idea.
    runtime.db.execute("INSERT INTO executions(id,account,payload,recorded_at) VALUES(?,?,?,?)",
                       ("e1", "a", json.dumps({"client_id": ticket["ticket_id"], "symbol": "AMD", "side": "BUY", "quantity": 2, "price": "99.40"}), "2024-03-11T15:01:00Z"))
    runtime.db.execute("INSERT INTO executions(id,account,payload,recorded_at) VALUES(?,?,?,?)",
                       ("e2", "a", json.dumps({"client_id": "T-someone-else", "symbol": "AMD", "side": "BUY", "quantity": 9, "price": "1"}), "2024-03-11T15:02:00Z"))
    shown = next(idea for idea in book.list() if idea["idea_id"] == idea_id)
    assert shown["fills"] == [{"side": "BUY", "quantity": 2, "price": "99.40"}]
    assert "ticket_status" not in next(idea for idea in book.list() if idea["idea_id"] == other)


def test_a_journal_from_before_the_ticket_note_gains_the_column(runtime):
    runtime.db.executescript("DROP TABLE IF EXISTS ideas; CREATE TABLE ideas(id TEXT PRIMARY KEY,created_at TEXT NOT NULL,payload TEXT NOT NULL,"
                             "status TEXT NOT NULL,status_at TEXT NOT NULL,note TEXT NOT NULL);")
    runtime.db.execute("INSERT INTO ideas VALUES(?,?,?,?,?,?)", ("Dold", "2024-03-11T15:00:00Z", json.dumps(IDEA), "NEW", "2024-03-11T15:00:00Z", "n"))
    shown = IdeaBook(runtime).list()[0]
    assert shown["idea_id"] == "Dold" and shown["ticket_id"] is None and shown["entry"] is None


def test_the_panel_and_the_command_note_the_ticket_and_the_page_fills_the_limit_from_the_entry(runtime):
    added = ui.act(runtime, "idea-add", {"idea": {**IDEA, "symbol": "AMD", "entry": "99.50", "stop": "95", "target": "110"}})
    assert added["status"] == "IDEA_RECORDED" and added["target"] == "110"
    ticket = ui.act(runtime, "ticket", {"ticket": TICKET})
    assert ui.act(runtime, "idea-take", {"id": added["idea_id"], "ticket": 7}) == {"status": "REJECTED", "reason": "INVALID_ID"}
    assert ui.act(runtime, "idea-take", {"id": added["idea_id"], "ticket": ticket["ticket_id"]})["ticket_id"] == ticket["ticket_id"]
    assert ui.snapshot(runtime)["ideas"][0]["ticket_status"] == "AWAITING_CONFIRMATION"
    script = (ui.STATIC / "app.js").read_text(encoding="utf-8")
    body = script[script.index("function useIdea"):script.index("async function ideaAction")]
    assert "form.elements.limit_price.value = idea.entry" in body and "api(" not in body      # filling the form still records nothing
