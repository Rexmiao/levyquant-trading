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
SCRIPT = (ROOT / "hf_space" / "app.js").read_text(encoding="utf-8")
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
                "engine.idle", "engine.loading", "engine.failed", "engine.ready", "engine.mismatch"):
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
