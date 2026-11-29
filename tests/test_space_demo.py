"""Offline: the browser demo runs the real order logic, and its glue behaves as the page says."""
import hashlib
import importlib.util
import json
from pathlib import Path
import re

import pytest

from trading_system import desk

ROOT = Path(__file__).resolve().parents[1]
SPACE = ROOT / "hf_space" / "py"
spec = importlib.util.spec_from_file_location("demo_engine", SPACE / "demo_engine.py")
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)

LIMITS = {"max_quantity_per_order": 5, "max_notional_per_order": "2000", "max_working_orders": 2}
TRAIL = {"symbol": "DEMO", "side": "SELL", "quantity": 1, "order_type": "TRAILING_STOP", "trail_type": "AMOUNT",
         "trail_value": "2", "max_notional": "500"}


def call(function, ticket, **more):
    return json.loads(function(json.dumps({"limits": LIMITS, "ticket": ticket, **more})))


def quotes(*prices, age=0):
    return [{"price": None if price is None else f"{price:.2f}", "age": age} for price in prices]


def test_the_demo_ships_the_repository_modules_byte_for_byte():
    manifest = json.loads((SPACE / "SOURCE.json").read_text(encoding="utf-8"))["sha256"]
    assert set(manifest) == {"orders.py", "options.py", "triggers.py", "policy.py"}
    for name, digest in manifest.items():
        source = (ROOT / "trading_system" / name).read_bytes()
        assert (SPACE / "trading_system" / name).read_bytes() == source, f"run scripts/build_space.py: {name} is out of date"
        assert hashlib.sha256(source).hexdigest() == digest


def test_the_rules_restated_for_the_browser_match_the_order_desk():
    assert engine.UNPROTECTED_AFTER_SECONDS == desk.UNPROTECTED_AFTER_SECONDS
    source = (ROOT / "trading_system" / "desk.py").read_text(encoding="utf-8")
    for code in ("MARKET_ORDERS_NOT_AVAILABLE_YET", "EXTENDED_HOURS_NOT_AVAILABLE_YET", "STOP_NEEDS_PROTECTED_LIMIT_SETTING",
                 "QUANTITY_EXCEEDS_POLICY", "UNKNOWN_TICKET_FIELD"):
        assert code in source
    assert set(engine.TICKET_FIELDS) < set(desk._SPEC_FIELDS)


def test_a_valid_ticket_returns_the_text_a_person_confirms():
    limit = call(engine.check, {"symbol": "DEMO", "side": "BUY", "quantity": 2, "order_type": "LIMIT",
                                "limit_price": "99.50", "max_notional": "500"})
    assert limit["ok"] and limit["routing"] == "NATIVE" and not limit["trigger"]
    assert "BUY, 2, DEMO, LIMIT, limit 99.50" in limit["text"]
    trail = call(engine.check, TRAIL)
    assert trail["ok"] and trail["routing"] == "SYNTHETIC" and trail["trigger"] and "synthetic" in trail["text"]


@pytest.mark.parametrize("change,code", [({"quantity": 6}, "QUANTITY_EXCEEDS_POLICY"), ({"quantity": 1.5}, "INVALID_QUANTITY"),
    ({"order_type": "MARKET", "trail_type": None, "trail_value": None}, "MARKET_ORDERS_NOT_AVAILABLE_YET"),
    ({"side": "BUY", "max_notional": "9000"}, "NOTIONAL_CAP_EXCEEDS_POLICY"), ({"trail_value": "abc"}, "INVALID_TRAIL_VALUE"),
    ({"leverage": 2}, "UNKNOWN_TICKET_FIELD"), ({"side": "SHORT"}, "INVALID_SIDE")])
def test_a_bad_ticket_is_refused_with_the_code_of_the_real_checks(change, code):
    ticket = {key: value for key, value in {**TRAIL, **change}.items() if value is not None}
    assert call(engine.check, ticket) == {"ok": False, "code": code}


def test_too_many_working_buy_orders_are_refused():
    buy = {"symbol": "DEMO", "side": "BUY", "quantity": 1, "order_type": "LIMIT", "limit_price": "10", "max_notional": "100"}
    assert call(engine.check, buy, working_buy_orders=2) == {"ok": False, "code": "TOO_MANY_WORKING_ORDERS"}


def test_a_trailing_stop_follows_the_price_up_and_fires_once_with_a_protected_limit():
    result = call(engine.simulate, TRAIL, path=quotes(100, 103, 102, 100.5, 90))
    rows = result["rows"]
    assert result["ok"] and result["fired"] and len(rows) == 4               # the walk ends at the fire
    assert [row["stop"] for row in rows] == ["98.00", "101.00", "101.00", "101.00"]      # never loosened
    assert [row["action"] for row in rows] == ["HOLD", "HOLD", "HOLD", "FIRE"]
    assert rows[-1]["child_limit"] == "100.49" and rows[-1]["child_marketable"] is True and "LIMIT" in rows[-1]["child"]


def test_a_gap_through_the_protected_limit_is_reported_as_not_marketable():
    result = call(engine.simulate, TRAIL, path=quotes(100, 100.2, 93))
    assert result["fired"] and result["rows"][-1]["child_marketable"] is False


def test_stale_quotes_never_fire_and_are_flagged_as_not_protecting_after_a_minute():
    stale = call(engine.simulate, TRAIL, path=quotes(100, age=0) + quotes(*[80] * 13, age=30))
    assert not stale["fired"] and {row["action"] for row in stale["rows"][1:]} == {"HOLD_STALE"}
    flags = [row["unprotected"] for row in stale["rows"]]
    assert flags[:12] == [False] * 12 and flags[12:] == [True, True]         # from the 60th second without a quote
    missing = call(engine.simulate, TRAIL, path=quotes(100, None, None))
    assert [row["action"] for row in missing["rows"]] == ["HOLD", "HOLD_STALE", "HOLD_STALE"]


def test_a_trail_larger_than_the_price_ends_the_walk_with_the_real_error_and_a_limit_ticket_is_not_simulated():
    impossible = call(engine.simulate, {**TRAIL, "trail_value": "150"}, path=quotes(100, 99))
    assert impossible["ok"] and impossible["error"] == "TRAIL_EXCEEDS_PRICE" and not impossible["fired"]
    limit = {"symbol": "DEMO", "side": "BUY", "quantity": 1, "order_type": "LIMIT", "limit_price": "10", "max_notional": "100"}
    assert call(engine.simulate, limit, path=quotes(100)) == {"ok": False, "code": "NOT_A_TRIGGER_ORDER"}
    assert call(engine.simulate, TRAIL, path=[]) == {"ok": False, "code": "INVALID_PRICE_PATH"}


def test_a_buy_stop_and_a_stop_limit_work_through_the_same_path():
    buy = call(engine.simulate, {"symbol": "DEMO", "side": "BUY", "quantity": 1, "order_type": "STOP", "stop_price": "105",
                                 "max_notional": "500"}, path=quotes(100, 104, 105.5))
    assert buy["fired"] and buy["rows"][-1]["child_side"] == "BUY" and buy["rows"][-1]["child_limit"] == "105.53"
    stop_limit = call(engine.simulate, {"symbol": "DEMO", "side": "SELL", "quantity": 1, "order_type": "STOP_LIMIT",
                                        "stop_price": "95", "limit_price": "94.50", "max_notional": "500"}, path=quotes(100, 94.8))
    assert stop_limit["fired"] and stop_limit["rows"][-1]["child_limit"] == "94.50"

# ---- the page itself ----------------------------------------------------------------------------------

PAGE = (ROOT / "hf_space" / "index.html").read_text(encoding="utf-8")
SCRIPT = (ROOT / "hf_space" / "app.js").read_text(encoding="utf-8") + (ROOT / "hf_space" / "terminal.js").read_text(encoding="utf-8")
ZH_BLOCK = SCRIPT.split("const ZH = {", 1)[1].split("const EN_EXTRA = {", 1)[0]
EN_BLOCK = SCRIPT.split("const EN_EXTRA = {", 1)[1].split("const CODES = {", 1)[0]
KEY = re.compile(r'"([A-Za-z0-9_.]+)":\s*"')


def test_every_text_on_the_page_exists_in_both_languages():
    in_page = set(re.findall(r'data-i18n(?:-label)?="([^"]+)"', PAGE))
    chinese, english_extra = set(KEY.findall(ZH_BLOCK)), set(KEY.findall(EN_BLOCK))
    assert in_page - chinese == set()                         # nothing on the page stays English in Chinese mode
    used = {key for key in re.findall(r'\bt\("([A-Za-z0-9_.]+)"', SCRIPT) if not key.endswith(".")}   # "act." is a prefix
    assert used - chinese == set()
    assert used - english_extra - in_page == {"title"}      # English comes from the page or EN_EXTRA; the title from <title>
    # Keys built at run time: one per decision of the trigger logic, and the loader states.
    for key in ("act.HOLD", "act.HOLD_STALE", "act.HOLD_FUTURE", "act.FIRE", "act.FIRE_CHILD_REJECTED",
                "engine.idle", "engine.loading", "engine.failed", "engine.ready", "engine.mismatch", "term.help", "term.local"):
        assert key in chinese and (key in english_extra or key in in_page), key


def test_links_that_leave_the_page_open_in_a_new_tab():
    # Inside the Hugging Face frame, a site that forbids framing would show a blank page.
    for link in re.findall(r"<a [^>]*>", PAGE):
        if 'href="http' in link:
            assert 'target="_blank"' in link and 'rel="noopener noreferrer"' in link, link


def test_the_page_never_builds_markup_from_text_and_runs_no_visitor_input_as_code():
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert forbidden not in SCRIPT, forbidden
    assert SCRIPT.count("runPython(") == 1 and "runPython(`" not in SCRIPT      # one fixed import, nothing interpolated


def test_the_space_header_is_a_static_space_within_the_limits_of_the_host():
    header = (ROOT / "hf_space" / "README.md").read_text(encoding="utf-8").split("---")[1]
    fields = dict(line.split(": ", 1) for line in header.strip().splitlines())
    assert fields["sdk"] == "static" and fields["license"] == "mit" and len(fields["short_description"]) <= 60
    assert {fields["colorFrom"], fields["colorTo"]} <= {"red", "yellow", "green", "blue", "indigo", "purple", "pink", "gray"}


# ---- more of the glue ----------------------------------------------------------------------------------

def test_empty_required_fields_give_the_codes_of_the_real_checks():
    assert call(engine.check, {**TRAIL, "symbol": ""}) == {"ok": False, "code": "INVALID_SYMBOL"}
    assert call(engine.check, {**TRAIL, "max_notional": ""}) == {"ok": False, "code": "INVALID_MAX_NOTIONAL"}
    assert call(engine.check, TRAIL, working_buy_orders=-1) == {"ok": False, "code": "INVALID_WORKING_ORDER_COUNT"}


@pytest.mark.parametrize("path", [["100"], [{"price": "abc"}], [{"price": "100", "age": "soon"}], [{"price": "100", "age": float("nan")}],
                                  quotes(*[100] * 401)])
def test_a_malformed_price_path_is_refused_instead_of_crashing(path):
    assert call(engine.simulate, TRAIL, path=path) == {"ok": False, "code": "INVALID_PRICE_PATH"}


def test_quote_gaps_shorter_than_a_minute_are_not_flagged_and_the_count_restarts_after_a_good_quote():
    path = quotes(100) + quotes(*[99.5] * 11, age=30) + quotes(99.6) + quotes(*[99.5] * 3, age=30)
    rows = call(engine.simulate, TRAIL, path=path)["rows"]
    assert not any(row["unprotected"] for row in rows)        # 55 s without a quote, a good one, then 15 s


def test_percent_trails_and_trailing_stop_limits_and_a_quote_from_the_future():
    percent = call(engine.simulate, {**TRAIL, "trail_type": "PERCENT", "trail_value": "2"}, path=quotes(100, 110, 107))
    assert percent["fired"] and percent["rows"][1]["stop"] == "107.80"
    offset = call(engine.simulate, {**TRAIL, "order_type": "TRAILING_STOP_LIMIT", "limit_offset": "0.50"}, path=quotes(100, 97.9))
    assert offset["fired"] and offset["rows"][-1]["child_limit"] == "97.50"
    future = call(engine.simulate, TRAIL, path=quotes(100, age=0) + quotes(50, age=-30))
    assert [row["action"] for row in future["rows"]] == ["HOLD", "HOLD_FUTURE"] and not future["fired"]


# ---- the terminal in the browser answers as the real desk does -----------------------------------------

def test_the_demo_terminal_gives_the_real_desks_answers_field_by_field(tmp_path):
    import runpy
    from trading_system.policy import StrategyPolicy
    integration = runpy.run_path(str(Path(__file__).with_name("test_cli_runtime_integration.py")))
    limits = {"max_quantity_per_order": 5, "max_notional_per_order": "2000", "max_working_orders": 1}
    policy = StrategyPolicy(strategy_id="rth_momentum6", flatten_before_close=False, **limits)
    buy = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}
    stop = {"symbol": "AMD", "side": "SELL", "quantity": 1, "order_type": "TRAILING_STOP", "trail_type": "AMOUNT", "trail_value": "2",
            "max_notional": "500"}
    refusals = [{**buy, "quantity": 9, "max_notional": "1500"}, {**buy, "symbol": "NVDA"}, {**buy, "order_type": "MARKET", "limit_price": None},
                {**buy, "leverage": 2}, {**buy, "limit_price": "99.505"}, {**buy, "max_notional": "9000"}]
    demo = engine.DemoDesk()
    same = lambda real, mine, keys: {key: real.get(key) for key in keys} == {key: mine.get(key) for key in keys}
    shown = ("status", "reason", "order", "routing", "child_order", "warning", "confirmation", "cancellation")
    with integration["system"](tmp_path, policy=policy) as (runtime, adapter, broker, session, clock):
        runtime.db.execute("DELETE FROM leases WHERE name='watch'")            # as in the browser: no watch loop is running
        assert set(runtime.symbols) == set(engine.STRATEGY_SYMBOLS)
        for fields in refusals:
            fields = {key: value for key, value in fields.items() if value is not None}
            assert runtime.desk.submit(fields) == demo.submit(fields, limits), fields
        real, mine = runtime.desk.submit(buy), demo.submit(buy, limits)
        assert same(real, mine, shown) and set(real) == set(mine)
        real_stop, mine_stop = runtime.desk.submit(stop), demo.submit(stop, limits)
        assert same(real_stop, mine_stop, shown)
        assert same(runtime.desk.confirm(real["ticket_id"]), demo.confirm(mine["ticket_id"], limits), shown)          # PENDING_SEND + warning
        assert same(runtime.desk.confirm(real["ticket_id"]), demo.confirm(mine["ticket_id"], limits), shown)          # not awaiting any more
        assert same(runtime.desk.confirm(real_stop["ticket_id"]), demo.confirm(mine_stop["ticket_id"], limits), shown)  # ARMED + warning
        second_real, second_mine = runtime.desk.submit({**buy, "limit_price": "98.00"}), demo.submit({**buy, "limit_price": "98.00"}, limits)
        assert same(second_real, second_mine, shown)                                   # one buy is already working: refused the same way
        listed_real, listed_mine = runtime.desk.list(), demo.list()
        assert len(listed_real) == len(listed_mine) == 2
        assert all(same(a, b, shown) for a, b in zip(sorted(listed_real, key=lambda t: t["order"]), sorted(listed_mine, key=lambda t: t["order"])))
        assert same(runtime.desk.cancel(real["ticket_id"]), demo.cancel(mine["ticket_id"]), shown)
        assert same(runtime.desk.cancel(real["ticket_id"]), demo.cancel(mine["ticket_id"]), shown)                  # nothing left to withdraw
        assert broker.writes() == []


def test_the_demo_terminal_command_entry_point():
    limits = {"max_quantity_per_order": 5, "max_notional_per_order": "2000", "max_working_orders": 1}
    run = lambda **request: json.loads(engine.desk(json.dumps({"limits": limits, **request})))
    assert run(action="reset") == {"status": "OK"} and run(action="tickets") == {"status": "OK", "tickets": []}
    ticket = run(action="ticket", ticket={"symbol": "AMD", "side": "BUY", "quantity": 1, "order_type": "LIMIT", "limit_price": "10.00",
                                          "max_notional": "100"})
    assert ticket["status"] == "AWAITING_CONFIRMATION" and ticket["ticket_id"].startswith("T") and len(ticket["ticket_id"]) == 41
    assert run(action="ticket-confirm", id=ticket["ticket_id"])["status"] == "PENDING_SEND"
    assert run(action="ticket-cancel", id=ticket["ticket_id"])["status"] == "CANCELLED"
    assert run(action="ticket-confirm", id="T-nothing") == {"status": "FAILED", "error_type": "BridgeError", "reason": "Unknown ticket."}
    assert run(action="ticket", ticket="x")["status"] == "REJECTED" and run(action="sell-everything")["status"] == "FAILED"
    assert json.loads(engine.desk("not json"))["status"] == "REJECTED"
    assert len(run(action="tickets")["tickets"]) == 1 and run(action="reset") == {"status": "OK"} and run(action="tickets")["tickets"] == []


def test_the_preview_prints_what_the_ticket_command_would_and_records_nothing():
    limits = {"max_quantity_per_order": 5, "max_notional_per_order": "2000", "max_working_orders": 1}
    buy = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}
    run = lambda **request: json.loads(engine.desk(json.dumps({"limits": limits, **request})))
    assert run(action="reset") == {"status": "OK"}
    shown = run(action="ticket-preview", ticket=buy)
    assert shown["status"] == "AWAITING_CONFIRMATION" and run(action="ticket-preview", ticket=buy) == shown      # asking twice changes nothing
    assert run(action="tickets") == {"status": "OK", "tickets": []}
    assert run(action="ticket", ticket=buy) == shown                              # the command then prints exactly what was shown
    assert run(action="ticket-preview", ticket=buy)["ticket_id"] != shown["ticket_id"]
    for fields, reason in (({**buy, "symbol": "NVDA"}, "SYMBOL_IS_MANAGED_BY_THE_STRATEGY"), ({**buy, "quantity": 9, "max_notional": "1500"}, "QUANTITY_EXCEEDS_POLICY"),
                           ({**buy, "leverage": 2}, "UNKNOWN_TICKET_FIELD"), ("x", "UNKNOWN_TICKET_FIELD")):
        assert run(action="ticket-preview", ticket=fields) == {"status": "REJECTED", "reason": reason}
    # The form's what-if number of buy orders working elsewhere counts on top of this tab's own.
    assert run(action="ticket-preview", ticket=buy, working_buy_orders=1) == {"status": "REJECTED", "reason": "TOO_MANY_WORKING_ORDERS"}
    assert run(action="ticket-preview", ticket=buy, working_buy_orders=-1) == {"status": "REJECTED", "reason": "INVALID_WORKING_ORDER_COUNT"}
    assert len(run(action="tickets")["tickets"]) == 1


def test_the_ticket_demo_shows_its_command_line_beside_the_form():
    assert PAGE.index('id="verdict"') < PAGE.index('id="mirror"') < PAGE.index('id="walk"') < PAGE.index('id="terminal"')
    terminal = (ROOT / "hf_space" / "terminal.js").read_text(encoding="utf-8")
    body = terminal[terminal.index("function showMirror"):terminal.index("function startTerminal")]
    assert '"ticket-preview"' in body and 'action: "ticket"' not in body         # following the form never records a ticket


@pytest.mark.parametrize("folder", ["hf_space", "trading_system/ui_static"])
def test_every_visit_opens_in_english_and_chinese_lasts_for_the_tab_only(folder):
    script = (ROOT / folder / "app.js").read_text(encoding="utf-8")
    page = (ROOT / folder / "index.html").read_text(encoding="utf-8")
    assert 'let language = "en";' in script and "navigator.language" not in script        # English first, whatever the browser says
    assert 'localStorage.removeItem("levyquant.uiLanguage")' in script                    # a choice kept by an older version is cleared
    assert 'sessionStorage.setItem("levyquant.uiLanguage"' in script and 'sessionStorage.getItem("levyquant.uiLanguage")' in script
    assert 'localStorage.setItem("levyquant.uiLanguage"' not in script and 'localStorage.getItem("levyquant.uiLanguage")' not in script
    assert "document.cookie" not in script
    # The switch has two labelled ends and says which one is chosen.
    assert 'id="language" class="langswitch" role="switch" aria-checked="false"' in page
    assert '<span data-lang="en">EN</span><span data-lang="zh" lang="zh-CN">中</span>' in page
    assert '.setAttribute("aria-checked", language === "zh" ? "true" : "false")' in script


@pytest.mark.parametrize("folder", ["hf_space", "trading_system/ui_static"])
def test_the_tab_icon_is_the_shared_one_and_each_page_names_it(folder):
    import hashlib
    icon = (ROOT / folder / "favicon.svg").read_bytes()
    # The same bytes as the icon of the main site: copied, never redrawn.
    assert hashlib.sha256(icon).hexdigest() == "427fa90bb76d09b06b7494d0d3b91236c3467fe798c3dc759426d4db060b1a21"
    assert '<link rel="icon" href="favicon.svg" type="image/svg+xml">' in (ROOT / folder / "index.html").read_text(encoding="utf-8")
    assert b"<script" not in icon and b"href" not in icon                 # a drawing only: nothing that runs or loads


def test_the_panel_serves_its_icon():
    from trading_system import ui
    assert ui.FILES["/favicon.svg"] == ("favicon.svg", "image/svg+xml") and (ui.STATIC / "favicon.svg").is_file()
