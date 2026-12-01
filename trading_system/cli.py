"""Explicit foreground commands for the local/private coordinator."""
from __future__ import annotations

import argparse
from dataclasses import replace
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys

TradingRuntime = None  # Optional injected coordinator for offline boundary tests.

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))



def parser():
    result = argparse.ArgumentParser(description="Local capture/strategy/paper pilot; LIVE unavailable.")
    result.add_argument("--runtime-dir", default=None, help="Explicit non-synced absolute directory, or TRADING_RUNTIME_DIR")
    result.add_argument("--symbols", default="NVDA", help="Comma-separated stocks; benchmark is separate")
    result.add_argument("--benchmark", default="SPY")
    result.add_argument("--mode", choices=["ALERT_ONLY", "CONFIRM_BEFORE_SEND", "AUTO_EXECUTE"])
    result.add_argument("--environment", choices=["NONE", "SHADOW", "BROKER_PAPER"])
    result.add_argument("--account-scope", default=None, help="Retain saved scope unless explicitly changed")
    result.add_argument("--paper-account-id", help="Opaque REST paper ID is preserved as text; no implicit SDK-ID conversion")
    result.add_argument("--backend", choices=["REST_sim_trade", "CLI_sim_trade"],
                        help="Explicit paper-only backend; default loads no authentication. CLI_sim_trade uses --paper-cli")
    result.add_argument("--paper-config", help="Explicit private REST paper configuration; no login/keyring discovery")
    result.add_argument("--paper-cli", help="Explicit path of the official moomoo CLI for read-only paper discovery, or TRADING_PAPER_CLI")
    result.add_argument("--policy", help="JSON file with your limits for the strategy (shares and USD per order, working orders, "
                                         "stop handling). Without it the system trades one share with a 1000 USD limit and takes no tickets")
    commands = result.add_subparsers(dest="command", required=True)
    commands.add_parser("paper-discover", help="Read-only US paper reconciliation through the official CLI; refuses any token with trade permission")
    accept = commands.add_parser("paper-accept", help="Supervised check on the real paper account: places ONE 1-share buy at 1.00 USD "
                                                      "that cannot fill, reads it back and cancels it. Run it yourself, never automatically")
    accept.add_argument("--symbol", default="SPY", choices=["SPY", "QQQ"],
                        help="Only symbols far above 1 USD, so the 1.00 limit buy can never fill")
    accept_option = commands.add_parser("paper-accept-option", help="Supervised check on the real paper account, regular session only: places ONE "
                                        "buy of 1 option contract at 0.05 USD that cannot fill, reads it back and cancels it. "
                                        "Run it yourself, never automatically")
    accept_option.add_argument("--underlying", default="SPY", choices=["SPY", "QQQ"])
    ticket = commands.add_parser("ticket", help="Record one order of your own (limit, stop, stop-limit, trailing stop). "
                                                "Nothing is sent or armed until you confirm it with ticket-confirm")
    ticket.add_argument("--symbol", dest="ticket_symbol", required=True)
    ticket.add_argument("--side", choices=["BUY", "SELL"], required=True)
    ticket.add_argument("--quantity", type=int, required=True)
    ticket.add_argument("--type", dest="order_type", required=True,
                        choices=["LIMIT", "STOP", "STOP_LIMIT", "TRAILING_STOP", "TRAILING_STOP_LIMIT"])
    ticket.add_argument("--max-notional", required=True, help="Most this order may cost in USD, as text such as 1500")
    for flag in ("--limit-price", "--stop-price", "--trail-value", "--limit-offset"):
        ticket.add_argument(flag)
    ticket.add_argument("--trail-type", choices=["AMOUNT", "PERCENT"])
    ticket.add_argument("--target-price", help="On a SELL stop: also sell when the price reaches this level. One ticket, two levels, "
                                               "one sell only, whichever is reached first")
    ticket.add_argument("--after", dest="after_ticket", help="On a SELL stop: the id of a buy ticket; this one starts watching only "
                                                             "once that buy is filled in full")
    ticket.add_argument("--not-before", dest="not_before", help="On a limit order: a time of today in New York, as HH:MM inside regular "
                                                                 "hours. After you confirm it the order waits and is sent at that time")
    ticket.add_argument("--exit-stop", help="On a BUY limit: also record the sell ticket that waits for this buy, with this stop price")
    ticket.add_argument("--exit-target", help="With --exit-stop: the target price of that sell ticket")
    ticket.add_argument("--instrument", dest="instrument_type", choices=["EQUITY", "OPTION"], default="EQUITY",
                        help="OPTION: --symbol is a contract such as SPY261218C730000, --quantity is contracts, limit orders only")
    ticket.add_argument("--open-close", dest="open_close", choices=["OPEN", "CLOSE"],
                        help="Required for an option: BUY with OPEN, or SELL with CLOSE for contracts this system bought")
    for name, text in (("ticket-confirm", "Confirm a recorded ticket: a limit order is then sent by the watch loop, a stop starts watching quotes"),
                       ("ticket-cancel", "Withdraw a ticket that has not reached the broker")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("ticket_id")
    commands.add_parser("tickets", help="List recent tickets and their state")
    commands.add_parser("notify-test", help="Send one test notice to your phone through your own Telegram bot. "
                                            "Reads the bot token from your local settings file; never prints it")
    commands.add_parser("notify-chats", help="After you said hello to your bot in Telegram: list the chat ids that wrote to it, "
                                             "so you can put yours into the settings file. Shows no message text")
    idea = commands.add_parser("idea", help="Record one research idea: a note with a symbol, a direction, a reason, a source and an end date. "
                                            "It is shown on the panel; it is never an order")
    idea.add_argument("--symbol", dest="idea_symbol", required=True)
    idea.add_argument("--direction", required=True, choices=["LONG", "EXIT", "WATCH"])
    idea.add_argument("--thesis", required=True, help="The reason, in a sentence or two")
    idea.add_argument("--source", dest="idea_source", required=True, help="Where it comes from, for example tradingagents, alpha-lab or manual")
    idea.add_argument("--valid-until", required=True, help="YYYY-MM-DD, at most 90 days ahead")
    idea.add_argument("--reference", help="The report or file it is based on")
    idea.add_argument("--confidence", choices=["LOW", "MEDIUM", "HIGH"])
    for level, text in (("entry", "The price the source would buy at"), ("stop", "The price at which the source calls the idea wrong"),
                        ("target", "The price the source expects")):
        idea.add_argument("--" + level, dest="idea_" + level, help=text + ". Shown with the idea; never an order")
    commands.add_parser("ideas", help="List recorded ideas")
    alert = commands.add_parser("alert-add", help="A price alert: ring the phone when a stock is at or beyond a price. A reminder, never an "
                                                  "order. It is watched only while the watch loop runs with quotes")
    alert.add_argument("--symbol", dest="alert_symbol", required=True)
    alert_side = alert.add_mutually_exclusive_group(required=True)
    alert_side.add_argument("--above", dest="alert_above", help="Ring when the price is at or above this")
    alert_side.add_argument("--below", dest="alert_below", help="Ring when the price is at or below this")
    alert.add_argument("--note", dest="alert_note", default="", help="A few words shown with the alert")
    commands.add_parser("alerts", help="List price alerts")
    switch = commands.add_parser("phone-confirm", help="Allow or forbid saying yes from the phone to an order that already waits for "
                                                       "confirmation. Off by default. Nothing new can ever be started from the phone")
    switch.add_argument("phone_confirm", choices=["on", "off", "status"])
    sub = commands.add_parser("alert-remove", help="Remove a price alert")
    sub.add_argument("alert_id")
    limits = commands.add_parser("limits", help="Show your limits file, or change its numbers without editing JSON. The file is the one given "
                                                "with --policy, or %%LOCALAPPDATA%%\\TradingSystem\\limits.json. A running watch loop keeps "
                                                "its old limits until restarted")
    limits.add_argument("--set", dest="limit_set", nargs="+", metavar="NAME=VALUE",
                        help="max_quantity_per_order, max_notional_per_order, max_working_orders, order_quantity, max_daily_loss "
                             "(max_daily_loss= with nothing after it removes the daily loss stop)")
    for name, text in (("idea-dismiss", "Set an idea aside"), ("idea-take", "Mark an idea as taken up. This records that and nothing else")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("idea_id")
        if name == "idea-take":
            sub.add_argument("--ticket", dest="idea_ticket", help="The id of the ticket you recorded for this idea, to note it on the idea")
    sub = commands.add_parser("idea-import", help="Record the ideas in a JSON file written by a research tool: a list of up to 50 ideas")
    sub.add_argument("idea_file")
    commands.add_parser("positions", help="What this system holds and what it has made or lost, from its own recorded fills. "
                                          "Reads the journal only: no broker, no prices; fees are not included")
    options = commands.add_parser("option-check", help="Read-only: the real option chain of one underlying and the bid and ask of the "
                                                         "call nearest the money. No ledger entry, no account access, no order")
    options.add_argument("--underlying", required=True, help="A stock or ETF symbol such as SPY; index options are refused")
    options.add_argument("--days-from", type=int, default=7)
    options.add_argument("--days-to", type=int, default=21)
    history = commands.add_parser("vol-history", help="Read-only: fetch the daily implied and historical volatility of one underlying, "
                                                        "save it under the runtime folder and describe it. No account access, no order")
    history.add_argument("--underlying", required=True)
    history.add_argument("--years", type=int, default=3, help="How far back to page, about one year per page (1 to 12)")
    history.add_argument("--window", type=int, default=21, help="Trading days of the forward window for realised volatility")
    compare = commands.add_parser("vol-compare", help="Offline: compare your own volatility forecast (a CSV with columns date,forecast in "
                                                      "percent) with implied volatility on the saved history")
    compare.add_argument("--underlying", required=True)
    compare.add_argument("--forecast", required=True, help="Path of the forecast CSV")
    compare.add_argument("--window", type=int, default=21)
    sources = ["hyperliquid", "okx", "kraken", "binance", "polymarket", "kalshi"]
    ext = commands.add_parser("ext-quote", help="Read-only: one current reading from another market (a stock or index perpetual on "
                                                "Hyperliquid, a stock token on Binance, an event market on Polymarket or Kalshi). No account, no order")
    ext.add_argument("--source", required=True, choices=sources)
    ext.add_argument("--id", dest="external_id", required=True,
                     help="For example xyz:XYZ100, NVDA-USDT-SWAP, PF_NVDAXUSD, NVDABUSDT, a Polymarket slug, a Kalshi ticker")
    ext = commands.add_parser("ext-find", help="Read-only: look for instruments by a word, the most traded first")
    ext.add_argument("--source", required=True, choices=sources)
    ext.add_argument("--query", required=True, help="A word such as NVDA or fed; for Kalshi a series such as KXFED")
    ext = commands.add_parser("ext-history", help="Read-only: download candles of one instrument and save them under the runtime folder")
    ext.add_argument("--source", required=True, choices=["hyperliquid", "okx", "kraken", "binance"])
    ext.add_argument("--id", dest="external_id", required=True)
    ext.add_argument("--interval", default="1h", choices=["5m", "15m", "1h", "4h", "1d"])
    ext.add_argument("--days", type=int, default=400)
    ext = commands.add_parser("ext-alerts", help="Show or change the alert settings for readings from other markets: thresholds per group, "
                                                 "when alerts apply, on or off. Without options it only shows them")
    ext.add_argument("--set", dest="alert_set", action="append", default=[], metavar="GROUP=PERCENT",
                     help="New move threshold for one group, for example NVDA=1.5. May be given several times")
    ext.add_argument("--when", dest="alert_when", choices=["weekend_windows", "whenever_closed"],
                     help="weekend_windows: weekends and holidays only. whenever_closed: any time the US market is closed")
    ext.add_argument("--inconsistent", dest="alert_inconsistent", type=float, help="Points between venues beyond which one is left out")
    ext.add_argument("--trade-age", dest="alert_trade_age", type=float, help="Seconds after which a venue's last trade is too old to use")
    ext.add_argument("--add-group", dest="alert_add_group", metavar="NAME",
                     help="Add or replace a group, with --kind, --threshold and --members. Its members are added to the watchlist")
    ext.add_argument("--kind", dest="alert_kind", choices=["index", "stock"], default="stock")
    ext.add_argument("--threshold", dest="alert_threshold", type=float, default=3.0, help="Move threshold of the new group, in percent")
    ext.add_argument("--members", dest="alert_members", nargs="+", default=[], metavar="CODE",
                     help="Codes of the same stock on several venues, for example xyz:TSLA TSLA-USDT-SWAP PF_TSLAXUSD TSLABUSDT")
    ext.add_argument("--remove-group", dest="alert_remove_group", metavar="NAME")
    switch = ext.add_mutually_exclusive_group()
    switch.add_argument("--on", dest="alert_enabled", action="store_const", const=True, help="Turn alerts on")
    switch.add_argument("--off", dest="alert_enabled", action="store_const", const=False, help="Turn alerts off (readings are still recorded)")
    ext = commands.add_parser("ext-watch", help="Show or change what a snapshot reads. A perpetual or token code names its own venue; "
                                                "a Polymarket slug or Kalshi ticker needs --source")
    ext.add_argument("--source", dest="watch_source", choices=sources)
    ext.add_argument("--add", dest="watch_add", nargs="+", default=[], metavar="CODE")
    ext.add_argument("--remove", dest="watch_remove", nargs="+", default=[], metavar="CODE")
    ext = commands.add_parser("ext-snapshot", help="Read-only: read every item of <runtime>/external/watchlist.json once and append "
                                                   "the readings to today's file; with --every, keep doing so until stopped")
    ext.add_argument("--every", type=int, help="Seconds between snapshots (at least 30)")
    panel = commands.add_parser("ui", help="Local control panel in the browser, on 127.0.0.1 only. Same journal-only actions as "
                                           "the ticket commands; it never contacts a broker and never changes the mode")
    panel.add_argument("--port", type=int, default=8766)
    panel.add_argument("--no-browser", action="store_true", help="Do not open the browser; just print the address")
    panel.add_argument("--app-window", action="store_true", help="Show the panel in a window of its own (Edge or Chrome, no address "
                                                                 "bar); the default browser when neither is installed")
    guard = commands.add_parser("protect", help="Record one sell stop for the shares of a symbol this system holds: by stop price or by the "
                                                "most they may lose. A ticket like any other: confirm it with ticket-confirm")
    guard.add_argument("--symbol", dest="protect_symbol", required=True)
    level = guard.add_mutually_exclusive_group(required=True)
    level.add_argument("--stop-price", dest="protect_stop", help="The stop price per share")
    level.add_argument("--max-loss", dest="protect_loss", help="The most these shares may lose in USD, counted from their average cost")
    guard.add_argument("--today-only", dest="protect_today", action="store_true",
                       help="End the stop with today's close. Without this it stays across trading days until it fires or is withdrawn")
    looking = commands.add_parser("review", help="Read-only: what the ledger recorded on one New York date and what needs a look")
    looking.add_argument("--date", dest="review_date", help="YYYY-MM-DD; default is today in New York")
    looking.add_argument("--json", dest="review_json", action="store_true", help="The facts as JSON instead of the text")
    quality = commands.add_parser("tca", help="Read-only: how the filled stock orders of one New York date compare with the prices around "
                                              "them (arrival price, markouts, VWAP), from the ledger and the recorded quotes")
    quality.add_argument("--date", dest="tca_date", help="YYYY-MM-DD; default is today in New York")
    quality.add_argument("--json", dest="tca_json", action="store_true", help="The measurements as JSON instead of the text")
    every = commands.add_parser("start-all", help="Open the start file of each everyday part that is not running yet: collector, watch "
                                                  "loop, quote recorder, panel. Changes no setting and records no order")
    every.add_argument("--status", dest="parts_status", action="store_true", help="Only say which parts are running; start nothing")
    check = commands.add_parser("market-check", help="Read-only: fetch real 5-minute bars through the official CLI for one moment "
                                                     "and report coverage. No journal entry, no account access, no order")
    check.add_argument("--as-of", help="UTC moment such as 2026-11-27T17:00:10Z; default is now. Only the most recent session "
                                       "is fully inside the 100 bars the CLI returns, so an older moment reports HISTORY_WINDOW_TOO_SHORT")
    resolve = commands.add_parser("resolve-missing", help="State, after checking in the app, that an own order no longer listed ended "
                                                          "with no further fill; sends nothing to the broker")
    resolve.add_argument("client_id")
    commands.add_parser("doctor", help="Offline dependency and authentication readiness; no runtime or credentials")
    commands.add_parser("auth-status", help="Static paper-authorization evidence checklist; no login, credentials or requests")
    commands.add_parser("capture-once")
    commands.add_parser("status")
    recorder = commands.add_parser("quote-record", help="Read-only: record the quotes of the watched symbols every few seconds into "
                                                         "<runtime>/quotes/<date>.csv. Uses --paper-cli or TRADING_PAPER_CLI")
    recorder.add_argument("--every", type=int, default=5, help="Seconds between two reads, 2 or more (default 5)")
    recorder.add_argument("--add", dest="record_symbols", default="", help="More symbols to record, comma-separated, such as MU,AMD")
    recorder.add_argument("--status", dest="record_status", action="store_true", help="Only say what was recorded today")
    commands.add_parser("reconcile", help="Read/recover owned paper order state; never dispatch old proposals")
    watch = commands.add_parser("watch", help="Foreground loop only; no service or scheduled task is installed")
    watch.add_argument("--max-cycles", type=int)
    confirmation = commands.add_parser("confirm")
    confirmation.add_argument("proposal_id")
    cancellation = commands.add_parser("cancel", help="Cancel one owned client_id through VeighNa; acknowledgement requires reconciliation")
    cancellation.add_argument("client_id")
    pause = commands.add_parser("pause", help="Stop new submissions; does not cancel or flatten")
    pause.add_argument("--reason", default="operator pause")
    commands.add_parser("resume", help="Resume new signals only; never dispatch old alerts")
    replay = commands.add_parser("shadow-replay", help="Separate nonpersistent local VeighNa replay")
    replay.add_argument("--source", choices=["moomoo", "synthetic"], required=True)
    replay.add_argument("--csv", help="Explicit real CSV path; required with --source moomoo")
    replay.add_argument("--output", help="Explicit local JSON output path; never uploaded")
    return result


def _collector_side_jobs(folder):
    """What the collector does after each round beside its readings, or None when phone notices are not set up."""
    try:
        from trading_system import companion, notify, overnight, phone_view, telegram_commands
        from trading_system.cli_paper_read import configured_executable
        settings = notify.load_settings()
    except Exception:
        return None
    if settings is None:
        return None
    push = lambda text, urgent: notify.send(settings, text, urgent=urgent)

    def side_jobs():
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        companion.watchdog(folder, now=now, send=push)
        try:
            # Overnight prices for the price alerts. Reads market data only, and only while an overnight session is on.
            overnight.round_once(folder, now=now, send=push, symbols=lambda: phone_view.overnight_symbols(folder),
                                 reader=lambda names: overnight.read(configured_executable(), names),
                                 active_alerts=lambda: phone_view.overnight_alerts(folder),
                                 mark_reached=lambda alert_id, price: phone_view.overnight_reached(folder, alert_id, price),
                                 stop_levels=lambda: phone_view.overnight_stop_levels(folder))
        except Exception as error:
            print(json.dumps({"overnight_failed": type(error).__name__}), flush=True)
        companion.morning_brief(folder, now=now, send=push, sections=[
            lambda: phone_view.text(folder, "system"),
            lambda: phone_view.text(folder, "positions", quotes=lambda names: overnight.last_prices(configured_executable(), names)),
            lambda: overnight.text(folder, now=now, brief=True),
            lambda: phone_view.text(folder, "stops"), lambda: phone_view.text(folder, "tickets"), lambda: phone_view.text(folder, "ideas"),
            lambda: telegram_commands.describe(folder, now)])
    return side_jobs


def main(argv=None):
    args = parser().parse_args(argv)
    if args.command == "doctor":
        from trading_system.diagnostics import doctor
        print(json.dumps(doctor(), ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    if args.command == "auth-status":
        from trading_system.auth_contract import auth_status
        print(json.dumps(auth_status(), ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    if args.command == "paper-discover":
        from trading_system.cli_paper_read import configured_executable, read_only_cli_discovery
        value = read_only_cli_discovery(configured_executable(args.paper_cli))
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] == "PAPER_READ_ONLY_RECONCILED" else 1
    if args.command == "paper-accept":
        from trading_system.cli_paper_exec import supervised_acceptance
        from trading_system.cli_paper_read import configured_executable
        executable = configured_executable(args.paper_cli)
        if not executable:
            value = {"status": "NOT_CONFIGURED", "orders_placed": 0,
                     "reason": "Pass --paper-cli or set TRADING_PAPER_CLI to the official moomoo CLI path."}
        else:
            value = supervised_acceptance(executable, symbol=args.symbol)
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] == "ACCEPTED" else 1
    if args.command == "paper-accept-option":
        from trading_system.cli_paper_read import configured_executable
        from trading_system.option_acceptance import supervised_option_acceptance
        executable = configured_executable(args.paper_cli)
        if not executable:
            value = {"status": "NOT_CONFIGURED", "orders_placed": 0,
                     "reason": "Pass --paper-cli or set TRADING_PAPER_CLI to the official moomoo CLI path."}
        else:
            value = supervised_option_acceptance(executable, underlying=args.underlying)
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] == "ACCEPTED" else 1
    if args.command == "option-check":
        from trading_system.cli_paper_read import configured_executable
        from trading_system.option_marketdata import option_check
        try:
            value = option_check(configured_executable(args.paper_cli), underlying=args.underlying, days_from=args.days_from,
                                 days_to=args.days_to)
        except Exception as error:
            value = {"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:200], "orders_submitted": False}
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] in ("OPTION_DATA_READ", "CHAIN_READ_NO_CONTRACTS") else 1
    if args.command in ("notify-test", "notify-chats"):
        from trading_system import notify
        path = notify.settings_path()
        try:
            if args.command == "notify-chats":
                # Only the token is needed for this one, so the file may still lack a chat id.
                try:
                    token = json.loads(path.read_text(encoding="utf-8"))["telegram"]["bot_token"]
                except Exception:
                    raise notify.NotifyError("NOTIFY_SETTINGS_INVALID") from None
                value = {"status": "NOTIFY_CHATS", "chats": notify.recent_chats(token),
                         "next": "Put your chat_id into the settings file, then run notify-test."}
            else:
                settings = notify.load_settings()
                if settings is None:
                    raise notify.NotifyError("NOTIFY_NOT_CONFIGURED")
                notify.send(settings, "✅ Lévy Quant Trading System：通知已接通。这是一条测试消息。", urgent=True)
                value = {"status": "NOTIFY_TEST_SENT"}
        except notify.NotifyError as error:
            value = {"status": "FAILED", "code": error.code}
        value.update(settings_file=str(path) if path else None, orders_submitted=False)
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] != "FAILED" else 1
    if args.command == "limits":
        from trading_system import limits_file
        try:
            path = Path(args.policy) if args.policy else limits_file.default_path()
            if path is None:
                raise limits_file.LimitsError("NO_LIMITS_FILE")
            if args.limit_set:
                saved = limits_file.change(path, limits_file.parse_assignments(args.limit_set))
                value = {"status": "LIMITS_SAVED", "limits": saved, "note": limits_file.RESTART_NOTE}
            else:
                value = {"status": "LIMITS", "limits": limits_file.load(path).to_dict()}
            value.update(orders_submitted=False)
        except limits_file.LimitsError as error:
            value = {"status": "REJECTED", "reason": error.code, "orders_submitted": False}
        print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0 if value["status"] != "REJECTED" else 1
    if args.command in ("ext-quote", "ext-find", "ext-history", "ext-snapshot", "ext-alerts", "ext-watch"):
        from trading_system import external_store
        try:
            if args.command == "ext-quote":
                value = external_store.quote(source=args.source, identifier=args.external_id)
            elif args.command == "ext-find":
                value = external_store.find(source=args.source, query=args.query)
            else:
                from trading_system.runtime import resolve_runtime_dir
                folder = resolve_runtime_dir(args.runtime_dir)
                if args.command == "ext-watch":
                    items = external_store.change_watchlist(folder, add=[(args.watch_source, name) for name in args.watch_add],
                                                            remove=[(args.watch_source, name) for name in args.watch_remove])
                    value = {"status": "EXTERNAL_WATCHLIST", "watching": items, "orders_submitted": False,
                             "note": "A change takes effect at the next snapshot."}
                elif args.command == "ext-alerts":
                    from datetime import datetime, timezone
                    from trading_system import external_alerts
                    thresholds = {}
                    for item in args.alert_set:
                        name, separator, percent = item.partition("=")
                        try:
                            thresholds[name.strip()] = float(percent)
                        except ValueError:
                            separator = ""
                        if not separator or not name.strip():
                            raise external_alerts.ExternalDataError("USE_GROUP_EQUALS_PERCENT")
                    if args.alert_remove_group:
                        external_alerts.remove_group(folder, args.alert_remove_group)
                    if args.alert_add_group:
                        external_alerts.add_group(folder, name=args.alert_add_group, kind=args.alert_kind, move_percent=args.alert_threshold,
                                                  members=args.alert_members)
                    if thresholds or args.alert_when or args.alert_enabled is not None or args.alert_inconsistent is not None or args.alert_trade_age is not None:
                        external_alerts.change_rules(folder, thresholds=thresholds, when=args.alert_when, enabled=args.alert_enabled,
                                                     inconsistent_points=args.alert_inconsistent, max_trade_age_seconds=args.alert_trade_age)
                    value = external_alerts.describe(folder, now=datetime.now(timezone.utc))
                elif args.command == "ext-history":
                    value = external_store.download_history(folder, source=args.source, identifier=args.external_id,
                                                            interval=args.interval, days=args.days)
                elif args.every is not None:
                    from trading_system import single
                    try:
                        collector_lock = single.hold(folder / "external" / "collector.lock")
                    except single.AlreadyRunning:
                        raise RuntimeError("A collector is already running for this folder. Use that one, or close its window first.") from None
                    listen = listener_lock = None
                    try:
                        from trading_system import notify, telegram_commands
                        settings = notify.load_settings()
                        if settings is not None:
                            # One listener per bot: two would take each other's messages and the owner would get no answer.
                            listener_lock = single.hold(Path(notify.settings_path()).with_name("telegram-listener.lock"))
                        if settings is not None:
                            from trading_system import overnight, phone_view
                            from trading_system.cli_paper_read import configured_executable as _quote_cli
                            # The positions view reads one market-data quote for a price; no account is read.
                            _last = lambda names: overnight.last_prices(_quote_cli(), names)
                            listen = lambda seconds: telegram_commands.listen(
                                folder, seconds, settings=settings, view=lambda what: phone_view.text(folder, what, quotes=_last),
                                stop=lambda symbol, basis, value: phone_view.set_stop(folder, symbol, basis, value, quotes=_last),
                                stop_confirm=lambda code: phone_view.confirm_stop(folder, code),
                                limit=lambda name, value: phone_view.request_limit(folder, name, value),
                                price_alert=lambda symbol, side, price: phone_view.set_price_alert(folder, symbol, side, price),
                                confirm=lambda code: phone_view.confirm(folder, code))
                    except Exception:
                        listen = None                        # notices are not set up, or their settings cannot be read: just wait
                    value = external_store.collect(folder, every=args.every, send=external_store._telegram(), listen=listen,
                                                   each_round=_collector_side_jobs(folder))
                else:
                    value = external_store.snapshot(folder, send=external_store._telegram())
        except Exception as error:
            value = {"status": "FAILED", "error_type": type(error).__name__, "code": getattr(error, "code", None),
                     "reason": str(error)[:200], "orders_submitted": False}
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"].startswith("EXTERNAL_") and value["status"] != "EXTERNAL_SNAPSHOT_FAILED" else 1
    if args.command == "review":
        from trading_system import day_review
        try:
            if args.review_json:
                print(json.dumps(day_review.review(args.runtime_dir, day=args.review_date), ensure_ascii=False, indent=2, allow_nan=False))
            else:
                sys.stdout.buffer.write((day_review.text(args.runtime_dir, day=args.review_date) + "\n").encode("utf-8"))
                sys.stdout.flush()
        except Exception as error:
            print(json.dumps({"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:200], "orders_submitted": False}))
            return 1
        return 0
    if args.command == "tca":
        from trading_system import execution_quality
        try:
            if args.tca_json:
                print(json.dumps(execution_quality.analyse(args.runtime_dir, day=args.tca_date), ensure_ascii=False, indent=2, allow_nan=False))
            else:
                sys.stdout.buffer.write((execution_quality.text(args.runtime_dir, day=args.tca_date) + "\n").encode("utf-8"))
                sys.stdout.flush()
        except Exception as error:
            print(json.dumps({"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:200], "orders_submitted": False}))
            return 1
        return 0
    if args.command == "start-all":
        from trading_system import launcher
        try:
            value = launcher.start(args.runtime_dir, Path(__file__).resolve().parents[1] / "scripts", status_only=args.parts_status)
        except Exception as error:
            value = {"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:200], "orders_submitted": False}
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] != "FAILED" else 1
    if args.command == "quote-record":
        from trading_system import quote_recorder
        from trading_system.cli_paper_read import configured_executable
        try:
            extra = tuple(name.strip().upper() for name in args.record_symbols.split(",") if name.strip())
            value = quote_recorder.main(args.runtime_dir, configured_executable(args.paper_cli), every=args.every, extra_symbols=extra,
                                        status_only=args.record_status)
        except Exception as error:
            value = {"status": "FAILED", "error_type": type(error).__name__, "code": getattr(error, "code", None),
                     "reason": str(error)[:200], "orders_submitted": False}
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] != "FAILED" else 1
    if args.command in ("vol-history", "vol-compare"):
        from trading_system.runtime import resolve_runtime_dir
        from trading_system.volatility_data import vol_compare, vol_history
        try:
            folder = resolve_runtime_dir(args.runtime_dir)
            if args.command == "vol-history":
                from trading_system.cli_paper_read import configured_executable
                value = vol_history(configured_executable(args.paper_cli), underlying=args.underlying, years=args.years,
                                    runtime_dir=folder, window=args.window)
            else:
                value = vol_compare(underlying=args.underlying, runtime_dir=folder, forecast_csv=args.forecast, window=args.window)
        except Exception as error:
            value = {"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:200], "orders_submitted": False}
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] in ("VOLATILITY_HISTORY_SAVED", "FORECAST_COMPARED") else 1
    if args.command == "market-check":
        from datetime import datetime, timezone
        from trading_system.cli_marketdata import market_check
        from trading_system.cli_paper_read import configured_executable
        from trading_system.runtime import resolve_runtime_dir
        try:
            moment = (datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of else datetime.now(timezone.utc))
            if moment.tzinfo is None:
                raise ValueError("--as-of needs a time zone, for example a trailing Z.")
            value = market_check(configured_executable(args.paper_cli), symbols=tuple(args.symbols.split(",")),
                                 benchmark=args.benchmark, as_of=moment, runtime_dir=resolve_runtime_dir(args.runtime_dir))
        except Exception as error:
            value = {"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:200], "orders_submitted": False}
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if value["status"] == "BARS_READ" else 1
    from trading_system.runtime import RuntimeConfig
    runtime_type = globals().get("TradingRuntime")
    if runtime_type is None:
        from trading_system.runtime import TradingRuntime as runtime_type
    try:
        policy = None
        if args.policy:
            from trading_system.policy import StrategyPolicy
            raw = Path(args.policy).read_bytes()
            if len(raw) > 64 * 1024:
                raise ValueError("The policy file is too large.")
            policy = StrategyPolicy.from_dict(json.loads(raw.decode("utf-8-sig")))
    except Exception as error:
        print(json.dumps({"status": "FAILED", "error_type": type(error).__name__,
                          "reason": "The policy file could not be read or is not valid: " + str(error)[:160]}))
        return 1
    try:
        config = RuntimeConfig(runtime_dir=args.runtime_dir, symbols=tuple(args.symbols.split(",")),
            benchmark=args.benchmark, automation_mode=args.mode, execution_environment=args.environment,
            account_scope=args.account_scope, paper_account_id=args.paper_account_id, policy=policy,
            close_lead_minutes=policy.close_lead_minutes if policy else 5)
    except Exception as error:
        print(json.dumps({"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:240]}))
        return 1
    if args.command == "ui":
        from trading_system.ui import panel_config, serve
        # Mode, environment and account stay exactly as saved, whatever was passed on this command line.
        quiet = panel_config(config)

        def ready(address, _server):
            print(json.dumps({"status": "PANEL_READY", "address": address, "stop": "Ctrl+C",
                              "reaches_broker": False, "limits_loaded": policy is not None}, indent=2), flush=True)
            if not args.no_browser:
                from trading_system import launcher
                launcher.open_window(address, app=args.app_window)
        try:
            from trading_system.runtime import resolve_runtime_dir
            if not (resolve_runtime_dir(args.runtime_dir) / "journal.sqlite3").is_file():
                # The panel never creates a ledger: a mistyped folder must not quietly become a new, empty system.
                raise RuntimeError("There is no journal in this runtime folder. Run status or watch there first, then start the panel.")
            with runtime_type(quiet):            # fail now, with a clear message, if the runtime folder is not usable
                pass
            limits_path = Path(args.policy) if args.policy else None

            def open_panel_runtime():
                # The limits file is read again for each request, so a change made here or by the `limits` command shows at once.
                current = quiet
                if limits_path is not None:
                    try:
                        from dataclasses import replace
                        from trading_system import limits_file
                        current = replace(quiet, policy=limits_file.load(limits_path))
                    except Exception:
                        current = quiet                      # an unreadable file: keep the limits this panel started with
                return runtime_type(current)
            value = serve(open_panel_runtime, port=args.port, ready=ready, limits_path=limits_path)
        except KeyboardInterrupt:
            value = {"status": "STOPPED"}
        except Exception as error:
            print(json.dumps({"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:240]}))
            return 1
        print(json.dumps(value))
        return 0
    try:
        if args.command == "shadow-replay":
            # REPLAY never opens the active journal or reads its saved mode.
            # It cannot bootstrap a paper adapter even if policy was AUTO.
            value = _shadow_replay(args)
            print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
            return 0
        with ExitStack() as stack:
            runtime = stack.enter_context(runtime_type(config))
            if args.policy:
                # A running watch loop takes up a changed daily loss limit or gap rule from this file without a restart.
                runtime.limits_path = Path(args.policy)
            # While a watch loop is running it owns the account. A confirmation from
            # this second process is handed to that loop instead of dispatching here.
            # With the official CLI configured, bars and quotes come from it, with the
            # same quote-only token as paper trading. Otherwise the desktop source is used.
            from trading_system.cli_paper_read import configured_executable as _configured_cli
            official_cli = _configured_cli(args.paper_cli)
            market_source = None
            if official_cli and args.command in {"capture-once", "watch", "confirm"}:
                from trading_system.cli_marketdata import OfficialCliMarketSource
                market_source = OfficialCliMarketSource(official_cli)
                if callable(getattr(runtime, "set_market_source", None)):
                    runtime.set_market_source(market_source)
            queue_confirmation = args.command == "confirm" and getattr(runtime, "_watch_alive", lambda: False)()
            can_configure = (args.command in {"capture-once", "watch", "confirm", "reconcile", "cancel", "resolve-missing"}
                             and not queue_confirmation)
            if can_configure and args.paper_config and not args.backend:
                raise ValueError("--paper-config requires an explicit --backend REST_sim_trade.")
            if can_configure and args.backend == "CLI_sim_trade":
                if runtime.policy()["environment"] != "BROKER_PAPER":
                    raise ValueError("An explicit BROKER_PAPER environment is required before configuring a backend.")
                for stored in runtime.db.execute("SELECT payload FROM broker_states"):
                    if json.loads(stored["payload"]).get("backend") != args.backend:
                        raise ValueError("Saved backend differs; no implicit account migration is permitted.")
                from trading_system.cli_paper_exec import build_cli_paper_adapter
                from trading_system.cli_paper_read import configured_executable
                from trading_system.marketdata import make_quote_provider
                # The per-order limits come from the user's policy file; without one, one share and 1000 USD.
                adapter = build_cli_paper_adapter(configured_executable(args.paper_cli),
                    max_order_notional=float(policy.max_notional_per_order) if policy else 1000)
                # The margin switch of the user's limits file; off without one. Read at start, like every other limit.
                adapter.use_buying_power = bool(policy is not None and policy.use_margin)
                if getattr(adapter, "status", "NOT_CONFIGURED") in {"READY", "SUBMISSION_UNKNOWN"}:
                    if args.paper_account_id is not None and args.paper_account_id != adapter.account_id:
                        raise ValueError("The given paper ID does not match the account selected through the official CLI.")
                    # This backend has no broker-side order duration, so the runtime must manage it.
                    runtime.config = replace(runtime.config, paper_account_id=adapter.account_id, manage_order_expiry=True)
                    runtime.bind_paper_adapter(adapter, make_quote_provider(runtime_dir=runtime.runtime_dir, source=market_source))
                    from trading_system.paper_gateway import PaperGatewaySession
                    # Option orders are routed only with the user's option limits and this account's option acceptance.
                    option_limits = policy.options if policy else None
                    with_options = option_limits is not None and getattr(adapter, "option_enabled", False) is True
                    session = stack.enter_context(PaperGatewaySession(runtime_dir=runtime.runtime_dir / "veighna-paper", adapter=adapter,
                        max_shares=policy.max_quantity_per_order if policy else 1,
                        max_contracts=option_limits.max_contracts_per_order if with_options else 0))
                    runtime.order_dispatcher = session
                    if with_options:
                        # Option premium is bounded by the option limits, not by the stock notional limit.
                        adapter.max_option_premium = option_limits.max_premium_per_order
                        from trading_system.option_marketdata import OfficialCliOptionSource
                        runtime.option_source = OfficialCliOptionSource(configured_executable(args.paper_cli))
                else:
                    runtime.paper_adapter = adapter
            elif can_configure and args.backend:
                if runtime.policy()["environment"] != "BROKER_PAPER":
                    raise ValueError("An explicit BROKER_PAPER environment is required before configuring a backend.")
                for stored in runtime.db.execute("SELECT payload FROM broker_states"):
                    saved = json.loads(stored["payload"])
                    if saved.get("backend") != args.backend:
                        raise ValueError("Saved backend differs; no implicit SDK/REST account migration is permitted.")
                from trading_system.marketdata import make_quote_provider
                from trading_system.rest_transport import build_rest_paper_adapter
                provider = make_quote_provider(runtime_dir=runtime.runtime_dir, source=market_source)
                adapter = build_rest_paper_adapter(backend=args.backend, config_path=args.paper_config,
                    quote_provider=provider, persist_state=None)
                if getattr(adapter, "status", "NOT_CONFIGURED") in {"READY", "SUBMISSION_UNKNOWN"}:
                    if args.paper_account_id is not None and args.paper_account_id != adapter.account_id:
                        raise ValueError("CLI paper ID does not match the explicitly configured REST account string.")
                    runtime.config = replace(runtime.config, paper_account_id=adapter.account_id)
                    runtime.bind_paper_adapter(adapter, provider)
                    from trading_system.paper_gateway import PaperGatewaySession
                    session = stack.enter_context(PaperGatewaySession(runtime_dir=runtime.runtime_dir / "veighna-paper", adapter=adapter))
                    runtime.order_dispatcher = session
                else:
                    runtime.paper_adapter = adapter
            if args.command == "capture-once":
                value = runtime.capture_once()
            elif args.command == "status":
                value = runtime.status()
            elif args.command == "reconcile":
                value = runtime.reconcile()
            elif args.command == "watch":
                value = runtime.watch(max_cycles=args.max_cycles)
            elif args.command == "confirm":
                value = (runtime.request_confirmation(args.proposal_id) if queue_confirmation
                         else runtime.confirm(args.proposal_id))
            elif args.command == "resolve-missing":
                value = runtime.resolve_missing(args.client_id)
            elif args.command == "protect":
                value = runtime.desk.protect(args.protect_symbol, stop_price=args.protect_stop, max_loss=args.protect_loss,
                                             today_only=args.protect_today)
            elif args.command == "ticket":
                fields = {"symbol": args.ticket_symbol, "side": args.side, "quantity": args.quantity,
                          "order_type": args.order_type, "max_notional": args.max_notional}
                for name in ("limit_price", "stop_price", "trail_type", "trail_value", "limit_offset", "open_close",
                             "target_price", "after_ticket", "not_before"):
                    if getattr(args, name) is not None:
                        fields[name] = getattr(args, name)
                if args.instrument_type != "EQUITY":
                    fields["instrument_type"] = args.instrument_type
                if args.exit_target is not None and args.exit_stop is None:
                    value = {"status": "REJECTED", "reason": "EXIT_TARGET_NEEDS_EXIT_STOP"}
                elif args.exit_stop is not None:
                    value = runtime.desk.submit_with_exit(fields, stop_price=args.exit_stop, target_price=args.exit_target)
                else:
                    value = runtime.desk.submit(fields)
            elif args.command == "phone-confirm":
                from trading_system.phone_confirm import PhoneConfirm
                gate = PhoneConfirm(runtime)
                value = (gate.set(args.phone_confirm == "on") if args.phone_confirm != "status"
                         else {"status": "PHONE_CONFIRM_ON" if gate.enabled() else "PHONE_CONFIRM_OFF", "orders_submitted": False})
            elif args.command in ("alert-add", "alerts", "alert-remove"):
                from trading_system.price_alerts import PriceAlerts
                alerts = PriceAlerts(runtime)
                if args.command == "alert-add":
                    value = alerts.add(symbol=args.alert_symbol.upper(), side="ABOVE" if args.alert_above is not None else "BELOW",
                                       price=args.alert_above if args.alert_above is not None else args.alert_below, note=args.alert_note)
                elif args.command == "alerts":
                    from datetime import datetime, timezone
                    from trading_system import overnight
                    value = {"status": "OK", "alerts": alerts.list(), "watched": alerts.watched(), "orders_submitted": False,
                             "overnight": overnight.describe(runtime.runtime_dir, now=datetime.now(timezone.utc))}
                else:
                    value = alerts.remove(args.alert_id)
            elif args.command in ("idea", "ideas", "idea-dismiss", "idea-take", "idea-import"):
                from trading_system.ideas import IdeaBook
                book = IdeaBook(runtime)
                if args.command == "idea":
                    fields = {"symbol": args.idea_symbol.upper(), "direction": args.direction, "thesis": args.thesis, "source": args.idea_source,
                              "valid_until": args.valid_until}
                    for name in ("reference", "confidence"):
                        if getattr(args, name) is not None:
                            fields[name] = getattr(args, name)
                    for name in ("entry", "stop", "target"):
                        if getattr(args, "idea_" + name) is not None:
                            fields[name] = getattr(args, "idea_" + name)
                    value = book.add(fields)
                elif args.command == "ideas":
                    value = {"status": "OK", "ideas": book.list(), "orders_submitted": False}
                elif args.command == "idea-import":
                    try:
                        source = Path(args.idea_file)
                        if source.stat().st_size > 200_000:              # fifty short notes are far below this
                            raise ValueError("too large")
                        items = json.loads(source.read_text(encoding="utf-8-sig"))
                    except (OSError, ValueError):
                        value = {"status": "REJECTED", "reason": "IDEA_FILE_UNREADABLE"}
                    else:
                        value = book.add_many(items)
                else:
                    value = book.dismiss(args.idea_id) if args.command == "idea-dismiss" else book.take(args.idea_id, args.idea_ticket)
            elif args.command == "positions":
                value = {"status": "POSITION_BOOK", **runtime.position_book(), "orders_submitted": False}
            elif args.command == "ticket-confirm":
                value = runtime.desk.confirm(args.ticket_id)
            elif args.command == "ticket-cancel":
                value = runtime.desk.cancel(args.ticket_id)
            elif args.command == "tickets":
                value = {"status": "OK", "tickets": runtime.desk.list()}
            elif args.command == "cancel":
                value = runtime.cancel(args.client_id)
            elif args.command == "pause":
                value = runtime.pause(args.reason)
            elif args.command == "resume":
                value = runtime.resume()
            # Say why the paper backend is not available, instead of a bare NOT_CONFIGURED.
            backend = getattr(runtime, "paper_adapter", None)
            reason = getattr(backend, "reason", None)
            if isinstance(value, dict) and isinstance(reason, str) and getattr(backend, "status", None) == "NOT_CONFIGURED":
                value = {**value, "paper_backend_reason": reason}
        print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except KeyboardInterrupt:
        print(json.dumps({"status": "STOPPED", "cancelled": False, "flattened": False}))
        return 0
    except Exception as error:
        print(json.dumps({"status": "FAILED", "error_type": type(error).__name__, "reason": str(error)[:240]}))
        return 1


def _shadow_replay(args):
    from trading_system.replay import make_synthetic_intraday_prices, parse_intraday_csv
    from trading_system.veighna_bridge import run_shadow_replay
    from trading_system.runtime import resolve_runtime_dir
    directory = resolve_runtime_dir(args.runtime_dir)
    if args.source == "moomoo":
        if not args.csv:
            raise ValueError("--source moomoo requires an explicit --csv; no synthetic fallback.")
        path = Path(args.csv)
        if path.stat().st_size > 8*1024*1024:
            raise ValueError("Intraday CSV exceeds 8 MiB.")
        bars = parse_intraday_csv(path.read_bytes(), benchmark=args.benchmark)
        benchmark = args.benchmark
    else:
        if args.csv:
            raise ValueError("Synthetic replay must not label a supplied CSV as generated data.")
        bars = make_synthetic_intraday_prices()
        benchmark = "BENCH"
    value = run_shadow_replay(bars, runtime_dir=directory / "veighna-replay", benchmark=benchmark, source=args.source)
    if args.output:
        output = Path(args.output).resolve()
        if any("dropbox" in part.casefold() for part in output.parts):
            raise ValueError("Execution reports belong in the non-synced runtime directory.")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        value = {"status": value["status"], "source": value["source"], "execution_environment": "SHADOW",
                 "orders": len(value["orders"]), "trades": len(value["trades"]), "reconciliation": value["reconciliation"]}
    return value


if __name__ == "__main__":
    raise SystemExit(main())
