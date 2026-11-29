"""Offline-only: the local browser panel. It writes the journal like the ticket commands and never reaches a broker."""
from http.client import HTTPConnection
from http.server import HTTPServer
import json
from pathlib import Path
import runpy
import socket
import threading

import pytest

from trading_system import ui
from trading_system.policy import StrategyPolicy
from trading_system.runtime import RuntimeConfig, TradingRuntime

HELPERS = runpy.run_path(str(Path(__file__).with_name("test_cli_runtime_integration.py")))["HELPERS"]
LIMITS = StrategyPolicy(strategy_id="rth_momentum6", max_quantity_per_order=5, max_notional_per_order="2000", max_working_orders=2,
                        flatten_before_close=False)
TICKET = {"symbol": "AMD", "side": "BUY", "quantity": 2, "order_type": "LIMIT", "limit_price": "99.50", "max_notional": "500"}
TOKEN = "test-token-not-a-secret"


def opener(tmp_path, *, mode="CONFIRM_BEFORE_SEND", policy=LIMITS):
    """Create the journal as `watch` would, then return what the panel uses to open it for each request."""
    first = RuntimeConfig(runtime_dir=tmp_path / "runtime", symbols=("NVDA",), automation_mode=mode,
                          execution_environment="BROKER_PAPER", policy=policy)
    with TradingRuntime(first, market_state=HELPERS["market_state"], next_capture_at=lambda now: now):
        pass
    quiet = ui.panel_config(first)
    return lambda: TradingRuntime(quiet, market_state=HELPERS["market_state"], next_capture_at=lambda now: now)


def test_the_panel_never_changes_mode_environment_or_account(tmp_path):
    open_runtime = opener(tmp_path)
    config = ui.panel_config(RuntimeConfig(runtime_dir=tmp_path / "runtime", automation_mode="AUTO_EXECUTE",
                                           execution_environment="NONE", account_scope="other", paper_account_id="1"))
    assert (config.automation_mode, config.execution_environment, config.account_scope, config.paper_account_id) == (None,) * 4
    with open_runtime() as runtime:
        before = runtime.policy()
        state = ui.snapshot(runtime)
    with TradingRuntime(config, market_state=HELPERS["market_state"], next_capture_at=lambda now: now) as runtime:
        assert runtime.policy() == before                       # opened with other wishes, nothing moved
    assert state["mode"] == "CONFIRM_BEFORE_SEND" and state["environment"] == "BROKER_PAPER" and state["live_supported"] is False


def test_the_snapshot_shows_tickets_limits_and_warnings_but_no_account_details(tmp_path):
    open_runtime = opener(tmp_path)
    with open_runtime() as runtime:
        recorded = ui.act(runtime, "ticket", {"ticket": TICKET})
        assert recorded["status"] == "AWAITING_CONFIRMATION" and "BUY, 2, AMD, LIMIT" in recorded["order"]
        confirmed = ui.act(runtime, "ticket-confirm", {"id": recorded["ticket_id"]})
        assert confirmed["status"] == "PENDING_SEND" and "NO WATCH LOOP" in confirmed["warning"]
        state = ui.snapshot(runtime)
    assert state["watch_loop_running"] is False and state["paused"] is False and state["unknown_outcomes"] == 0
    assert state["tickets"][0]["status"] == "PENDING_SEND" and "NO WATCH LOOP" in state["tickets"][0]["warning"]
    assert state["limits"]["max_quantity_per_order"] == 5 and state["symbols"] == ["NVDA"] and state["working_orders"] == []
    assert {event["kind"] for event in state["events"]} >= {"TICKET_RECORDED", "TICKET_STATUS"}
    assert all(set(event) == {"at", "kind"} for event in state["events"])          # event payloads are not exposed
    text = json.dumps(state)
    assert "account_id" not in text and "9990001" not in text


def test_every_action_is_journal_only_and_bad_requests_are_refused(tmp_path):
    open_runtime = opener(tmp_path)
    with open_runtime() as runtime:
        assert runtime.paper_adapter is None and runtime.order_dispatcher is None        # the panel holds no route to a broker
        ticket = ui.act(runtime, "ticket", {"ticket": TICKET})["ticket_id"]
        assert ui.act(runtime, "ticket-cancel", {"id": ticket})["status"] == "CANCELLED"
        assert ui.act(runtime, "pause", {})["status"] == "PAUSED" and ui.snapshot(runtime)["paused"] is True
        assert ui.act(runtime, "resume", {})["status"] == "RESUMED"
        # A strategy proposal is only queued for the watch loop; with none running it is refused, never sent from here.
        assert ui.act(runtime, "confirm", {"id": "P-unknown"})["status"] == "FAILED"
        for action, body, reason in (("ticket", {"ticket": {**TICKET, "leverage": 2}}, "UNKNOWN_TICKET_FIELD"), ("ticket", {"ticket": "x"}, "UNKNOWN_TICKET_FIELD"),
                                     ("ticket-confirm", {"id": 5}, "INVALID_ID"), ("ticket-cancel", {}, "INVALID_ID"),
                                     ("sell-everything", {}, "UNKNOWN_ACTION"), ("pause", [], "INVALID_REQUEST")):
            assert ui.act(runtime, action, body) == {"status": "REJECTED", "reason": reason}
        refused = ui.act(runtime, "ticket", {"ticket": {**TICKET, "quantity": 50, "max_notional": "9000"}})
        assert refused["status"] == "REJECTED"
    with opener(tmp_path / "nolimits", policy=None)() as runtime:
        assert ui.snapshot(runtime)["limits"] is None and ui.act(runtime, "ticket", {"ticket": TICKET})["status"] == "REJECTED"


# ---- over HTTP ------------------------------------------------------------------------------------------

@pytest.fixture
def panel(tmp_path, monkeypatch):
    for name in ("connect", "connect_ex"):                    # this test talks to its own server on 127.0.0.1 only
        monkeypatch.undo()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = ui.ThreadingHTTPServer(("127.0.0.1", port), ui.make_handler(opener(tmp_path), TOKEN, port))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def call(method, path, *, body=None, token=TOKEN, host=None, origin=None, kind="application/json"):
        connection = HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{port}"}
        if token is not None:
            headers["X-Panel-Token"] = token
        if origin is not None:
            headers["Origin"] = origin
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = kind
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        return response.status, raw, dict(response.getheaders())

    yield call, port
    server.shutdown()
    server.server_close()


def test_the_page_carries_the_token_and_the_state_needs_it(panel):
    call, port = panel
    status, page, headers = call("GET", "/", token=None)
    assert status == 200 and TOKEN.encode() in page and b"__PANEL_TOKEN__" not in page
    assert headers["X-Frame-Options"] == "DENY" and "default-src 'self'" in headers["Content-Security-Policy"]
    assert "Access-Control-Allow-Origin" not in headers          # no other site may read anything
    assert call("GET", "/app.js", token=None)[0] == 200 and call("GET", "/style.css", token=None)[0] == 200
    assert call("GET", "/../cli.py", token=None)[0] == 404 and call("GET", "/api/state", token=None)[0] == 403
    assert call("GET", "/api/state", token="wrong")[0] == 403
    status, raw, _ = call("GET", "/api/state")
    assert status == 200 and json.loads(raw)["mode"] == "CONFIRM_BEFORE_SEND"


def test_requests_from_another_site_or_another_host_name_are_refused(panel):
    call, port = panel
    assert call("GET", "/", token=None, host="evil.example")[0] == 403                    # a name that merely resolves to 127.0.0.1
    assert call("GET", "/api/state", host=f"evil.example:{port}")[0] == 403
    assert call("POST", "/api/act/pause", body={}, origin="https://evil.example")[0] == 403
    assert call("POST", "/api/act/pause", body={}, token=None)[0] == 403
    assert call("POST", "/api/act/pause", body={}, kind="text/plain")[0] == 404            # a form post cannot be JSON
    assert call("POST", "/api/act/ticket", body={"ticket": {"symbol": "A" * 20000}})[0] == 400
    assert json.loads(call("GET", "/api/state")[1])["paused"] is False                     # none of it had any effect


def test_a_ticket_can_be_recorded_confirmed_and_withdrawn_through_the_panel(panel):
    call, port = panel
    origin = f"http://127.0.0.1:{port}"
    recorded = json.loads(call("POST", "/api/act/ticket", body={"ticket": TICKET}, origin=origin)[1])
    assert recorded["status"] == "AWAITING_CONFIRMATION"
    confirmed = json.loads(call("POST", "/api/act/ticket-confirm", body={"id": recorded["ticket_id"]}, origin=origin)[1])
    assert confirmed["status"] == "PENDING_SEND"
    withdrawn = json.loads(call("POST", "/api/act/ticket-cancel", body={"id": recorded["ticket_id"]})[1])
    assert withdrawn["status"] == "CANCELLED"
    state = json.loads(call("GET", "/api/state")[1])
    assert state["tickets"][0]["status"] == "CANCELLED" and state["working_orders"] == []


def test_the_panel_binds_to_this_computer_only_and_the_page_builds_no_markup_from_data():
    source = Path(ui.__file__).read_text(encoding="utf-8")
    assert 'HTTPServer(("127.0.0.1", port)' in source and "0.0.0.0" not in source.replace("# never 0.0.0.0", "")
    script = (ui.STATIC / "app.js").read_text(encoding="utf-8")
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert forbidden not in script, forbidden
    with pytest.raises(ValueError):
        ui.serve(lambda: None, port=80)


# ---- found by independent review ------------------------------------------------------------------------

def test_a_silent_connection_does_not_freeze_the_panel(panel):
    call, port = panel
    idle = socket.create_connection(("127.0.0.1", port))          # connects and then says nothing
    try:
        assert call("GET", "/api/state")[0] == 200                # the panel still answers, and Pause would still work
        assert json.loads(call("POST", "/api/act/pause", body={})[1])["status"] == "PAUSED"
    finally:
        idle.close()


def test_malformed_requests_get_an_answer_instead_of_a_dropped_connection(panel):
    call, port = panel
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    connection.putrequest("GET", "/api/state", skip_host=True)
    connection.putheader("Host", f"127.0.0.1:{port}")
    connection.putheader("X-Panel-Token", "\u00e9".encode("latin-1"))      # not ASCII
    connection.endheaders()
    assert connection.getresponse().status == 403
    connection.close()
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    body = b"[" * 15000                                             # nested far too deep for a JSON reader
    connection.request("POST", "/api/act/pause", body=body, headers={"Host": f"127.0.0.1:{port}", "X-Panel-Token": TOKEN,
                                                                      "Content-Type": "application/json"})
    assert connection.getresponse().status == 400
    connection.close()
    assert json.loads(call("GET", "/api/state")[1])["paused"] is False


def test_answers_to_pause_resume_and_proposal_confirmation_do_not_carry_the_saved_account(tmp_path):
    first = RuntimeConfig(runtime_dir=tmp_path / "runtime", symbols=("NVDA",), automation_mode="CONFIRM_BEFORE_SEND",
                          execution_environment="BROKER_PAPER", account_scope="acct-7781", policy=LIMITS)
    with TradingRuntime(first, market_state=HELPERS["market_state"], next_capture_at=lambda now: now):
        pass
    with TradingRuntime(ui.panel_config(first), market_state=HELPERS["market_state"], next_capture_at=lambda now: now) as runtime:
        for action in ("pause", "resume"):
            answer = ui.act(runtime, action, {})
            assert "policy" not in answer and "acct-7781" not in json.dumps(answer)
        assert "acct-7781" not in json.dumps(ui.snapshot(runtime))


def test_the_panel_command_refuses_a_folder_without_a_journal(tmp_path, capsys):
    from trading_system import cli
    assert cli.main(["--runtime-dir", str(tmp_path / "typo"), "ui", "--no-browser", "--port", "8799"]) == 1
    assert "no journal" in json.loads(capsys.readouterr().out)["reason"]
    assert not (tmp_path / "typo" / "journal.sqlite3").exists()      # and it did not create one


def test_the_panel_can_record_an_option_ticket_with_the_same_checks_as_the_command_line(tmp_path):
    from trading_system.ui import TICKET_FIELDS, act
    from tests.test_option_desk import BUY, CALL, limits, system
    assert {"instrument_type", "open_close"} <= set(TICKET_FIELDS)
    with system(tmp_path) as (runtime, adapter, broker, session, clock):
        ticket = act(runtime, "ticket", {"ticket": BUY})
        assert ticket["status"] == "AWAITING_CONFIRMATION" and "TO OPEN" in ticket["order"].upper()
        assert act(runtime, "ticket", {"ticket": {**BUY, "open_close": "CLOSE"}})["reason"] == "SHORT_OPTIONS_NOT_AVAILABLE_YET"
        assert act(runtime, "ticket", {"ticket": {**BUY, "symbol": "SPX240405C5000000"}})["reason"] == "INDEX_OPTIONS_NOT_SUPPORTED"
        assert act(runtime, "ticket", {"ticket": {**BUY, "strategy": "x"}})["reason"] == "UNKNOWN_TICKET_FIELD"
        assert broker.writes() == []
    with system(tmp_path / "b", policy=limits(options=None), max_contracts=0) as (runtime, adapter, broker, session, clock):
        assert act(runtime, "ticket", {"ticket": BUY}) == {"status": "REJECTED", "reason": "OPTION_LIMITS_REQUIRED"}


# ---- limits: changed on the panel or by the command, never by hand-editing JSON ---------------------------

def _limits(tmp_path):
    path = tmp_path / "limits.json"
    path.write_text(json.dumps({"strategy_id": "rth_momentum6", "max_quantity_per_order": 1, "max_notional_per_order": "1000",
                                "max_working_orders": 1, "flatten_before_close": False, "order_quantity": 1, "max_daily_loss": "50"}), encoding="utf-8")
    return path


def test_the_five_numbers_of_the_limits_file_can_be_changed_and_a_bad_change_leaves_the_file_alone(tmp_path):
    from trading_system import limits_file
    path = _limits(tmp_path)
    saved = limits_file.change(path, {"max_quantity_per_order": 3, "max_notional_per_order": " 2500 ", "max_daily_loss": ""})
    assert saved["max_quantity_per_order"] == 3 and saved["max_notional_per_order"] == "2500" and "max_daily_loss" not in saved
    assert limits_file.load(path).flatten_before_close is False and json.loads(path.read_text(encoding="utf-8"))["strategy_id"] == "rth_momentum6"
    before = path.read_bytes()
    for updates, code in (({"allow_short": True}, "UNKNOWN_LIMIT"), ({"stop_child": "MARKET"}, "UNKNOWN_LIMIT"), ({}, "UNKNOWN_LIMIT"), ("x", "UNKNOWN_LIMIT"),
                          ({"max_quantity_per_order": "3"}, "LIMIT_MUST_BE_A_WHOLE_NUMBER"), ({"max_quantity_per_order": 0}, "INVALID_POLICY_QUANTITY"),
                          ({"order_quantity": 9}, "INVALID_POLICY_QUANTITY"), ({"max_notional_per_order": 5}, "LIMIT_MUST_BE_AN_AMOUNT"),
                          ({"max_notional_per_order": "-5"}, "INVALID_POLICY_NOTIONAL"), ({"max_daily_loss": "abc"}, "INVALID_DAILY_LOSS_LIMIT"),
                          ({"max_working_orders": 1000}, "INVALID_POLICY_WORKING_ORDERS")):
        with pytest.raises(limits_file.LimitsError) as refused:
            limits_file.change(path, updates)
        assert refused.value.code == code, updates
    assert path.read_bytes() == before and not path.with_name("limits.json.tmp").exists()
    for bad, code in ((b"not json", "LIMITS_FILE_NOT_JSON"), (b"[1]", "LIMITS_FILE_NOT_JSON"), (b'{"leverage": 2}', "INVALID_POLICY_FIELDS")):
        path.write_bytes(bad)
        with pytest.raises(limits_file.LimitsError) as refused:
            limits_file.change(path, {"max_quantity_per_order": 2})
        assert refused.value.code == code and path.read_bytes() == bad            # an invalid file is never patched blind
    with pytest.raises(limits_file.LimitsError):
        limits_file.load(tmp_path / "missing.json")
    assert limits_file.parse_assignments(["max_quantity_per_order=2", "max_daily_loss=", "max_notional_per_order=300"]) == {
        "max_quantity_per_order": 2, "max_daily_loss": "", "max_notional_per_order": "300"}
    for items in (["allow_short=true"], ["max_quantity_per_order"], ["max_quantity_per_order=two"]):
        with pytest.raises(limits_file.LimitsError):
            limits_file.parse_assignments(items)


def test_the_panel_changes_the_limits_file_it_was_started_with_and_only_that(tmp_path):
    path = _limits(tmp_path)
    with opener(tmp_path)() as runtime:
        assert ui.snapshot(runtime)["limits_editable"] is False and ui.snapshot(runtime, limits_editable=True)["limits_editable"] is True
        assert ui.act(runtime, "limits-change", {"limits": {"max_quantity_per_order": 2}}) == {"status": "REJECTED", "reason": "NO_LIMITS_FILE"}
        saved = ui.act(runtime, "limits-change", {"limits": {"max_quantity_per_order": 2, "max_daily_loss": "75"}}, limits_path=path)
        assert saved["status"] == "LIMITS_SAVED" and saved["limits"]["max_quantity_per_order"] == 2 and "restart" in saved["note"]
        assert ui.act(runtime, "limits-change", {"limits": {"allow_short": True}}, limits_path=path) == {"status": "REJECTED", "reason": "UNKNOWN_LIMIT"}
        assert ui.act(runtime, "limits-change", {"limits": {"max_quantity_per_order": 2}, "path": "C:/other.json"}, limits_path=path)["reason"] == "INVALID_REQUEST"
        kinds = [row[0] for row in runtime.db.execute("SELECT kind FROM audit")]
        assert kinds.count("LIMITS_FILE_CHANGED") == 1
        assert runtime.policy()["mode"] == "CONFIRM_BEFORE_SEND"                 # the mode is not a limit and did not move
    assert json.loads(path.read_text(encoding="utf-8"))["max_daily_loss"] == "75"


def test_the_limits_command_shows_and_changes_the_file(tmp_path, capsys):
    from trading_system import cli
    path = _limits(tmp_path)
    assert cli.main(["--policy", str(path), "limits"]) == 0
    assert json.loads(capsys.readouterr().out)["limits"]["max_daily_loss"] == "50"
    assert cli.main(["--policy", str(path), "limits", "--set", "max_quantity_per_order=2", "max_notional_per_order=1500"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["status"] == "LIMITS_SAVED" and answer["limits"]["max_notional_per_order"] == "1500" and answer["orders_submitted"] is False
    assert cli.main(["--policy", str(path), "limits", "--set", "allow_short=true"]) == 1
    assert json.loads(capsys.readouterr().out) == {"status": "REJECTED", "reason": "UNKNOWN_LIMIT", "orders_submitted": False}
    assert cli.main(["--policy", str(tmp_path / "missing.json"), "limits"]) == 1


# ---- one at a time -------------------------------------------------------------------------------------

def test_a_second_holder_of_a_lock_is_refused_until_the_first_lets_go(tmp_path):
    from trading_system import single
    first = single.hold(tmp_path / "deep" / "collector.lock")
    with pytest.raises(single.AlreadyRunning):
        single.hold(tmp_path / "deep" / "collector.lock")
    first.close()
    first.close()                                                         # closing twice is harmless
    with single.hold(tmp_path / "deep" / "collector.lock"):
        with pytest.raises(single.AlreadyRunning):
            single.hold(tmp_path / "deep" / "collector.lock")


def test_a_second_panel_on_the_same_port_is_refused_with_a_plain_message(monkeypatch):
    for name in ("connect", "connect_ex"):
        monkeypatch.undo()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    first = ui.PanelHTTPServer(("127.0.0.1", port), ui.make_handler(lambda: None, TOKEN, port))
    try:
        with pytest.raises(RuntimeError, match="already running"):
            ui.serve(lambda: None, port=port, token=TOKEN)
    finally:
        first.server_close()


def test_a_second_collector_for_the_same_folder_is_refused(tmp_path, capsys):
    from trading_system import cli, single
    held = single.hold(tmp_path / "external" / "collector.lock")
    try:
        assert cli.main(["--runtime-dir", str(tmp_path), "ext-snapshot", "--every", "300"]) == 1
        answer = json.loads(capsys.readouterr().out)
        assert answer["status"] == "FAILED" and "already running" in answer["reason"]
    finally:
        held.close()
