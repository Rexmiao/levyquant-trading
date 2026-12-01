"""A local control panel in the browser, next to the command line.

It shows what the command line shows (mode, working orders, tickets, the daily
report) and offers the same journal-only actions: record, confirm or withdraw a
ticket, queue the confirmation of a strategy proposal, pause and resume. It is
a second way to give the commands that already exist, not a second order path:

- This process never holds a broker adapter and never contacts a broker. A
  confirmed ticket is sent, as always, by the running ``watch`` loop.
- It never changes the mode, the environment or the account: the runtime is
  opened with those left as saved.
- It listens on 127.0.0.1 only. Every request must name this host, and every
  API call must carry a token that is created at start-up and handed only to
  the page this server itself serves. Another web page open in the same
  browser can therefore neither read the state nor give a command.
"""
from __future__ import annotations

from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
import hmac
import json
from pathlib import Path
import secrets

STATIC = Path(__file__).with_name("ui_static")
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8"), "/favicon.svg": ("favicon.svg", "image/svg+xml")}
MAX_BODY = 16 * 1024
TICKET_FIELDS = ("symbol", "side", "quantity", "order_type", "max_notional", "limit_price", "stop_price", "trail_type",
                 "trail_value", "limit_offset", "instrument_type", "open_close", "target_price", "not_before")
_UNKNOWN = ("SUBMITTING", "SUBMISSION_UNKNOWN", "PERSISTENCE_FAILED")


def panel_config(config):
    """The same runtime folder and limits, with mode, environment and account left exactly as saved."""
    return replace(config, automation_mode=None, execution_environment=None, account_scope=None, paper_account_id=None)


class PanelHTTPServer(ThreadingHTTPServer):
    """One panel per port. Windows would otherwise let a second process bind the same address and take turns answering."""
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def snapshot(runtime, *, limits_editable=False):
    """Everything the page shows. Journal reads only; no account number, no amounts from the broker."""
    from .cli_paper_exec import acceptance_recorded
    status = runtime.status()
    policy = status["policy"]
    working = []
    for intent in runtime._working_intents():
        payload = json.loads(intent["payload"])
        working.append({"id": intent["id"], "status": intent["status"], "created_at": intent["created_at"],
                        "symbol": payload.get("symbol"), "side": payload.get("side"), "quantity": payload.get("quantity"),
                        "price": payload.get("price"), "origin": payload.get("origin", "SIGNAL")})
    report = runtime._last_close_report()
    events = [{"at": row["at"], "kind": row["kind"]} for row in
              runtime.db.execute("SELECT at,kind FROM audit ORDER BY id DESC LIMIT 40")]
    limits = runtime.config.policy.to_dict() if runtime.config.policy is not None else None
    try:
        from .external_store import latest_readings
        from .veighna_bridge import _at
        external = latest_readings(runtime.runtime_dir, now=_at(runtime.clock()))      # saved files only; the panel fetches nothing
    except Exception:
        external = []
    try:
        from . import external_alerts
        from .veighna_bridge import _at
        alert_settings = external_alerts.describe(runtime.runtime_dir, now=_at(runtime.clock()))
        alert_settings.pop("settings_file", None)        # a path on this computer is of no use to the page
        from .external_store import load_watchlist
        alert_settings["watching"] = [{"source": source, "id": name} for source, name in load_watchlist(runtime.runtime_dir)]
    except Exception as error:
        alert_settings = {"error": getattr(error, "code", type(error).__name__)}
    try:
        book = runtime.position_book()                    # from the journal alone: no price is fetched here
    except Exception as error:
        book = {"error": getattr(error, "code", type(error).__name__)}
    return {"mode": policy["mode"], "environment": policy["environment"], "paused": bool(policy["paused"]),
            "watch_loop_running": runtime._watch_alive(), "acceptance_recorded": acceptance_recorded(),
            "unknown_outcomes": status["unresolved_intents"], "working_orders": working,
            "tickets": runtime.desk.list(limit=50),
            "proposals": [{key: row[key] for key in ("id", "created_at", "status", "reason", "mode")} for row in status["recent_proposals"]],
            "limits": limits, "limits_editable": bool(limits_editable), "symbols": list(runtime.symbols),
            "report": {"date": report.get("date"), "text": report.get("report"), "final": report.get("final")},
            "ideas": _ideas(runtime), "price_alerts": _price_alerts(runtime), "overnight": _overnight(runtime), "quote_record": _quote_record(runtime), "review": _review(runtime), "fills": _fills(runtime), "phone_confirm": _phone_confirm(runtime), "external": external, "alert_settings": alert_settings, "notices_configured": _notices_configured(), "book": book, "entry_block": runtime.entries_blocked(), "daily_result": {key: runtime._last_daily_result().get(key) for key in ("date", "text")},
            "events": events, "counts": status["counts"], "live_supported": False}


def _phone_confirm(runtime):
    from .phone_confirm import PhoneConfirm
    try:
        return PhoneConfirm(runtime).enabled()
    except Exception:
        return False


def _overnight(runtime):
    """What the collector last read in the overnight session. From its own file; the panel reads no market."""
    from . import overnight
    from .veighna_bridge import _at
    try:
        return overnight.describe(runtime.runtime_dir, now=_at(runtime.clock()))
    except Exception:
        return None


def _review(runtime):
    """The review of today from the ledger, in words. Read-only; None when it cannot be built."""
    from . import day_review
    from .veighna_bridge import _at
    try:
        now = _at(runtime.clock())
        return {"date": day_review.review(runtime.runtime_dir, now=now)["date"], "text": day_review.text(runtime.runtime_dir, now=now)}
    except Exception:
        return None


def _fills(runtime):
    """How today's filled orders compare with the prices around them, in words. Read-only; None when it cannot be built."""
    from . import execution_quality
    from .veighna_bridge import _at
    try:
        return {"text": execution_quality.text(runtime.runtime_dir, now=_at(runtime.clock()))}
    except Exception:
        return None


def _quote_record(runtime):
    """What the quote recorder wrote today and whether it runs. From its own file; the panel reads no market and starts nothing."""
    from . import quote_recorder
    from .veighna_bridge import _at
    try:
        shown = quote_recorder.describe(runtime.runtime_dir, now=_at(runtime.clock()))
        return {"running": quote_recorder.running(runtime.runtime_dir), "lines_today": shown["lines_today"],
                "newest_line_age_seconds": shown["newest_line_age_seconds"], "file": shown["file"]}
    except Exception:
        return None


def _price_alerts(runtime):
    from .price_alerts import PriceAlerts
    try:
        return PriceAlerts(runtime).list()
    except Exception:
        return []


def _ideas(runtime):
    from .ideas import IdeaBook
    try:
        return IdeaBook(runtime).list(limit=40)
    except Exception:
        return []


def _notices_configured():
    """Whether the local settings for phone notices exist and can be read. Never the settings themselves."""
    from . import notify
    try:
        return notify.load_settings() is not None
    except notify.NotifyError:
        return False


def act(runtime, action, body, *, limits_path=None):
    """One command. Each is journal-only, exactly like its command-line twin."""
    try:
        if action == "limits-change":
            return _change_limits(runtime, body, limits_path)
        return _act(runtime, action, body)
    except Exception as error:                  # for example an id that is not in the journal
        return {"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:240]}


def _change_limits(runtime, body, limits_path):
    """The same five numbers the `limits` command changes, in the file this panel was started with."""
    from . import limits_file
    if limits_path is None:
        return {"status": "REJECTED", "reason": "NO_LIMITS_FILE"}
    if not isinstance(body, dict) or set(body) != {"limits"}:
        return {"status": "REJECTED", "reason": "INVALID_REQUEST"}
    try:
        saved = limits_file.change(limits_path, body["limits"])
    except limits_file.LimitsError as error:
        return {"status": "REJECTED", "reason": error.code}
    runtime._audit("LIMITS_FILE_CHANGED", {name: saved.get(name) for name in limits_file.EDITABLE})
    return {"status": "LIMITS_SAVED", "limits": saved, "note": limits_file.RESTART_NOTE}


def _act(runtime, action, body):
    if not isinstance(body, dict):
        return {"status": "REJECTED", "reason": "INVALID_REQUEST"}
    if action == "ticket":
        fields = body.get("ticket")
        if not isinstance(fields, dict) or not set(fields) <= set(TICKET_FIELDS):
            return {"status": "REJECTED", "reason": "UNKNOWN_TICKET_FIELD"}
        leaving = body.get("exit")
        if leaving is None:
            return runtime.desk.submit(fields)
        # A buy with its exit: two tickets, the second waiting for the first to fill.
        if not isinstance(leaving, dict) or not set(leaving) <= {"stop_price", "target_price"} or "stop_price" not in leaving:
            return {"status": "REJECTED", "reason": "UNKNOWN_TICKET_FIELD"}
        result = runtime.desk.submit_with_exit(fields, stop_price=leaving["stop_price"], target_price=leaving.get("target_price"))
        if result["status"] == "REJECTED":
            return {"status": "REJECTED", "reason": result["reason"], **({"warning": result["note"]} if "note" in result else {})}
        return {**result["entry"], "exit_ticket_id": result["exit"]["ticket_id"], "exit_order": result["exit"]["order"]}
    if action == "protect":
        # A sell stop for shares the system holds, by stop price or by the most they may lose. A ticket: it still waits for confirmation.
        if not isinstance(body, dict) or not {"symbol"} < set(body) <= {"symbol", "stop_price", "max_loss", "today_only"}:
            return {"status": "REJECTED", "reason": "UNKNOWN_TICKET_FIELD"}
        return runtime.desk.protect(body.get("symbol"), stop_price=body.get("stop_price"), max_loss=body.get("max_loss"),
                                    today_only=body.get("today_only", False))
    if action in ("ticket-confirm", "ticket-cancel", "confirm"):
        identifier = body.get("id")
        if not isinstance(identifier, str) or not 1 <= len(identifier) <= 80:
            return {"status": "REJECTED", "reason": "INVALID_ID"}
        if action == "ticket-confirm":
            return runtime.desk.confirm(identifier)
        if action == "ticket-cancel":
            # One click must not take a stop away from shares: the panel asks first and then says so here.
            if body.get("sure") is not True and runtime.desk.guards_shares(identifier):
                return {"status": "REJECTED", "reason": "WITHDRAWING_A_STOP_NEEDS_A_SECOND_YES"}
            return runtime.desk.cancel(identifier)
        # A strategy proposal is only ever queued for the watch loop, which owns the account.
        return _without_policy(runtime.request_confirmation(identifier))
    if action in ("alert-group-add", "alert-group-remove", "watch-add", "watch-remove"):
        # What is read and how it is grouped for reminders. Nothing here touches an order.
        from . import external_alerts, external_store
        try:
            if action == "alert-group-add":
                if set(body) != {"name", "kind", "move_percent", "members"}:
                    return {"status": "REJECTED", "reason": "INVALID_REQUEST"}
                external_alerts.add_group(runtime.runtime_dir, **body)
            elif action == "alert-group-remove":
                if set(body) != {"name"}:
                    return {"status": "REJECTED", "reason": "INVALID_REQUEST"}
                external_alerts.remove_group(runtime.runtime_dir, body["name"])
            else:
                if not set(body) <= {"source", "id"} or "id" not in body:
                    return {"status": "REJECTED", "reason": "INVALID_REQUEST"}
                pair = [(body.get("source") or None, body["id"])]
                external_store.change_watchlist(runtime.runtime_dir, **({"add": pair} if action == "watch-add" else {"remove": pair}))
        except external_alerts.ExternalDataError as error:
            return {"status": "REJECTED", "reason": error.code}
        return {"status": "EXTERNAL_SETTINGS_SAVED"}
    if action == "phone-confirm":
        # The owner's switch for saying yes from the phone. Turning it on or off sends nothing.
        from .phone_confirm import PhoneConfirm
        if set(body) != {"enabled"} or type(body["enabled"]) is not bool:
            return {"status": "REJECTED", "reason": "INVALID_REQUEST"}
        return PhoneConfirm(runtime).set(body["enabled"])
    if action in ("price-alert-add", "price-alert-remove"):
        # A reminder about a price. Setting or removing one never makes an order.
        from .price_alerts import PriceAlerts
        alerts = PriceAlerts(runtime)
        if action == "price-alert-add":
            if set(body) - {"note"} != {"symbol", "side", "price"}:
                return {"status": "REJECTED", "reason": "INVALID_REQUEST"}
            return alerts.add(symbol=body["symbol"], side=body["side"], price=body["price"], note=body.get("note", ""))
        identifier = body.get("id")
        if not isinstance(identifier, str) or not 1 <= len(identifier) <= 80:
            return {"status": "REJECTED", "reason": "INVALID_ID"}
        return alerts.remove(identifier)
    if action in ("idea-add", "idea-dismiss", "idea-take"):
        # Notes about research. Recording, setting aside or marking one never makes an order.
        from .ideas import IdeaBook
        book = IdeaBook(runtime)
        if action == "idea-add":
            return book.add(body.get("idea"))
        identifier = body.get("id")
        if not isinstance(identifier, str) or not 1 <= len(identifier) <= 80:
            return {"status": "REJECTED", "reason": "INVALID_ID"}
        if action == "idea-dismiss":
            return book.dismiss(identifier)
        ticket = body.get("ticket")
        if ticket is not None and (not isinstance(ticket, str) or not 1 <= len(ticket) <= 80):
            return {"status": "REJECTED", "reason": "INVALID_ID"}
        return book.take(identifier, ticket)
    if action == "notify-test":
        # One message to the owner's own phone, on the owner's click. Nothing about orders.
        from . import notify
        try:
            settings = notify.load_settings()
            if settings is None:
                return {"status": "REJECTED", "reason": "NOTIFY_NOT_CONFIGURED"}
            notify.send(settings, "✅ Lévy Quant Trading System：这是从面板发出的测试消息。", urgent=True)
        except notify.NotifyError as error:
            return {"status": "REJECTED", "reason": error.code}
        return {"status": "NOTIFY_TEST_SENT"}
    if action == "alert-settings":
        # Reminders about other markets only: thresholds, when they apply, on or off. Nothing here touches an order.
        from . import external_alerts
        thresholds, when, enabled = body.get("thresholds"), body.get("when"), body.get("enabled")
        if set(body) - {"thresholds", "when", "enabled"} or (thresholds is not None and not isinstance(thresholds, dict)):
            return {"status": "REJECTED", "reason": "INVALID_REQUEST"}
        try:
            external_alerts.change_rules(runtime.runtime_dir, thresholds=thresholds, when=when, enabled=enabled)
        except external_alerts.ExternalDataError as error:
            return {"status": "REJECTED", "reason": error.code}
        return {"status": "ALERT_SETTINGS_SAVED"}
    if action == "pause":
        return _without_policy(runtime.pause("paused from the local panel"))
    if action == "resume":
        return _without_policy(runtime.resume())
    return {"status": "REJECTED", "reason": "UNKNOWN_ACTION"}


def _without_policy(result):
    """These answers carry the whole saved policy row, account scope included. The page needs none of it."""
    return {key: value for key, value in result.items() if key != "policy"} if isinstance(result, dict) else result


def make_handler(open_runtime, token, port, limits_path=None):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    origins = {"http://" + host for host in hosts}

    class Handler(BaseHTTPRequestHandler):
        server_version = "TradingSystemPanel"
        timeout = 5                                # a connection that sends nothing, or less than it announced, is dropped

        def log_message(self, *_args):             # nothing is written to the console per request
            return

        def _send(self, code, body, kind="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(data)

        def _local(self):
            # A page on another site that resolves its own name to 127.0.0.1 would send its own host name.
            return self.headers.get("Host") in hosts

        def _authorised(self):
            given = self.headers.get("X-Panel-Token", "")
            origin = self.headers.get("Origin")
            # Compared as bytes: text that is not ASCII must be refused, not raise.
            return hmac.compare_digest(given.encode("utf-8", "replace"), token.encode("ascii")) and (origin is None or origin in origins)

        def _run(self, function):
            try:
                with open_runtime() as runtime:
                    return 200, function(runtime)
            except Exception as error:               # the page must get an answer, never a dropped connection
                return 200, {"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:240]}

        def do_GET(self):
            if not self._local():
                return self._send(403, {"status": "REJECTED", "reason": "NOT_LOCAL"})
            path = self.path.split("?", 1)[0]
            if path in FILES:
                name, kind = FILES[path]
                data = (STATIC / name).read_bytes()
                if name == "index.html":
                    data = data.replace(b"__PANEL_TOKEN__", token.encode("ascii"))
                return self._send(200, data, kind)
            if path == "/api/state":
                if not self._authorised():
                    return self._send(403, {"status": "REJECTED", "reason": "TOKEN_REQUIRED"})
                return self._send(*self._run(lambda runtime: snapshot(runtime, limits_editable=limits_path is not None)))
            return self._send(404, {"status": "REJECTED", "reason": "NOT_FOUND"})

        def do_POST(self):
            if not self._local():
                return self._send(403, {"status": "REJECTED", "reason": "NOT_LOCAL"})
            if not self._authorised():
                return self._send(403, {"status": "REJECTED", "reason": "TOKEN_REQUIRED"})
            path = self.path.split("?", 1)[0]
            if not path.startswith("/api/act/") or self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                return self._send(404, {"status": "REJECTED", "reason": "NOT_FOUND"})
            try:
                length = int(self.headers.get("Content-Length", ""))
                if not 0 <= length <= MAX_BODY:
                    raise ValueError
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            except (ValueError, UnicodeDecodeError, RecursionError, OSError):
                return self._send(400, {"status": "REJECTED", "reason": "INVALID_REQUEST"})
            action = path[len("/api/act/"):]
            return self._send(*self._run(lambda runtime: act(runtime, action, body, limits_path=limits_path)))

    return Handler


def serve(open_runtime, *, port=8766, token=None, ready=None, limits_path=None):
    """Serve the panel on 127.0.0.1 until interrupted. ``open_runtime`` returns a fresh runtime as a context manager."""
    if type(port) is not int or not 1024 <= port <= 65535:
        raise ValueError("The panel port must be between 1024 and 65535.")
    token = token or secrets.token_urlsafe(32)
    # One thread per request, so a stalled connection cannot freeze the panel. Each request opens its own ledger connection.
    try:
        server = PanelHTTPServer(("127.0.0.1", port), make_handler(open_runtime, token, port, limits_path))    # never 0.0.0.0
    except OSError:
        raise RuntimeError(f"A panel is already running at http://127.0.0.1:{port}/ . Use that one, or close its window first.") from None
    server.daemon_threads = True
    address = f"http://127.0.0.1:{port}/"
    if ready is not None:
        ready(address, server)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return {"status": "STOPPED", "address": address}
