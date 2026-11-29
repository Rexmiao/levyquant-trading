"use strict";
/* The command line of the trading system, as a terminal in the page.
   The ticket commands are answered by the system's own order checks (demo_engine.desk in Pyodide).
   Tickets exist in this tab only. Output is always inserted as text. Loaded after app.js and uses its helpers. */

const TICKET_FLAGS = { "--symbol": "symbol", "--side": "side", "--quantity": "quantity", "--type": "order_type", "--max-notional": "max_notional",
                       "--limit-price": "limit_price", "--stop-price": "stop_price", "--trail-type": "trail_type", "--trail-value": "trail_value",
                       "--limit-offset": "limit_offset" };
const TICKET_REQUIRED = ["--symbol", "--side", "--quantity", "--type", "--max-notional"];
const CHOICES = { "--side": ["BUY", "SELL"], "--type": ["LIMIT", "STOP", "STOP_LIMIT", "TRAILING_STOP", "TRAILING_STOP_LIMIT"],
                  "--trail-type": ["AMOUNT", "PERCENT"] };
/* Real commands that need the user's own computer, the official broker tool and a paper account. */
const LOCAL_ONLY = ["watch", "paper-accept", "paper-discover", "market-check", "option-check", "reconcile", "capture-once", "confirm",
                    "cancel", "pause", "resume", "resolve-missing", "doctor", "auth-status", "shadow-replay", "ui"];
const MAX_BLOCKS = 60;

const history = [];
let historyAt = 0;
let waiting = null;                    // a command typed before the order logic had loaded

function words(line) {
  const found = [];
  const pattern = /"([^"]*)"|'([^']*)'|(\S+)/g;
  let match;
  while ((match = pattern.exec(line)) !== null) found.push(match[1] ?? match[2] ?? match[3]);
  return found;
}
function print(command, body, hints) {
  const screen = $("#term-screen");
  const block = el("div", null, el("div", { class: "line" }, "PS> trading-system " + command));
  if (typeof body === "string") block.append(el("div", { class: "said" }, body));
  else block.append(el("pre", null, JSON.stringify(body, null, 2)));
  if (hints && hints.length) {
    const row = el("div", { class: "hint" });
    for (const [label, next] of hints) {
      const fill = el("button", { type: "button", class: "ghost" }, label);
      fill.addEventListener("click", () => { $("#term-input").value = next; $("#term-input").focus(); });
      row.append(fill);
    }
    block.append(row);
  }
  screen.append(block);
  while (screen.children.length > MAX_BLOCKS) screen.firstChild.remove();
  screen.scrollTop = screen.scrollHeight;
}
function usage(message) {
  return "usage: trading-system ticket --symbol SYMBOL --side {BUY,SELL} --quantity N --type {LIMIT,STOP,STOP_LIMIT,TRAILING_STOP,TRAILING_STOP_LIMIT} "
    + "--max-notional USD [--limit-price P] [--stop-price P] [--trail-type {AMOUNT,PERCENT}] [--trail-value V] [--limit-offset P]\n"
    + "error: " + message;
}
function parseTicket(args) {
  const ticket = {};
  const seen = new Set();
  for (let i = 0; i < args.length; i += 2) {
    const flag = args[i];
    const value = args[i + 1];
    if (!(flag in TICKET_FLAGS)) return { error: "unrecognized arguments: " + flag };
    if (value === undefined || value.startsWith("--")) return { error: "argument " + flag + ": expected one argument" };
    if (CHOICES[flag] && !CHOICES[flag].includes(value)) return { error: "argument " + flag + ": invalid choice: '" + value + "'" };
    if (flag === "--quantity") {
      if (!/^-?[0-9]+$/.test(value)) return { error: "argument --quantity: invalid int value: '" + value + "'" };
      ticket.quantity = Number(value);
    } else {
      ticket[TICKET_FLAGS[flag]] = value;
    }
    seen.add(flag);
  }
  const missing = TICKET_REQUIRED.filter((flag) => !seen.has(flag));
  if (missing.length) return { error: "the following arguments are required: " + missing.join(", ") };
  return { ticket };
}

function run(line) {
  const typed = line.trim();
  if (!typed) return;
  let args = words(typed);
  // Accept the command as it is written on a real computer, too.
  if (args[0] === "trading-system") args = args.slice(1);
  else if (args.slice(0, 3).join(" ") === "python -m trading_system") args = args.slice(3);
  const shown = args.join(" ");
  const command = args[0];
  const rest = args.slice(1);
  if (command === "clear" || command === "cls") { $("#term-screen").replaceChildren(); return; }
  if (command === "help" || command === "--help" || command === "-h" || command === undefined) { print(shown || "help", t("term.help")); return; }
  if (LOCAL_ONLY.includes(command)) { print(shown, t("term.local", { command })); return; }
  if (!["ticket", "tickets", "ticket-confirm", "ticket-cancel", "status"].includes(command)) { print(shown, t("term.unknown", { command })); return; }
  if (!engine) {
    waiting = typed;
    print(shown, t("term.loading"));
    begin();
    return;
  }
  const limits = formValues().limits;
  if (command === "status") {
    print(shown, { status: "READY", policy: { mode: "CONFIRM_BEFORE_SEND", environment: "BROKER_PAPER", paused: 0 }, watch_loop_alive: false,
                   live_supported: false, demo: "browser demo: tickets live in this tab only; no broker, no account, nothing is sent" });
    return;
  }
  let request;
  if (command === "ticket") {
    const parsed = parseTicket(rest);
    if (parsed.error) { print(shown, usage(parsed.error)); return; }
    request = { action: "ticket", ticket: parsed.ticket, limits };
  } else if (command === "tickets") {
    if (rest.length) { print(shown, "error: unrecognized arguments: " + rest.join(" ")); return; }
    request = { action: "tickets", limits };
  } else {
    if (rest.length !== 1) { print(shown, "usage: trading-system " + command + " ticket_id\nerror: the following arguments are required: ticket_id"); return; }
    request = { action: command, id: rest[0], limits };
  }
  let answer;
  try { answer = JSON.parse(engine.desk(JSON.stringify(request))); } catch (error) { answer = { status: "FAILED", error_type: "Error", reason: "The demo could not run this command." }; }
  const hints = [];
  const offer = (ticket) => {
    if (ticket.status === "AWAITING_CONFIRMATION") hints.push([t("term.fill.confirm"), "ticket-confirm " + ticket.ticket_id]);
    if (["AWAITING_CONFIRMATION", "PENDING_SEND", "ARMED"].includes(ticket.status)) hints.push([t("term.fill.withdraw"), "ticket-cancel " + ticket.ticket_id]);
  };
  if (answer.ticket_id && !answer.confirmation && !answer.cancellation) offer(answer);
  if (Array.isArray(answer.tickets) && answer.tickets.length) offer(answer.tickets[0]);
  print(shown, answer, hints);
}

/* The ticket form above, written as the command a person types, with what that command prints.
   The answer comes from the same checks as the terminal's `ticket`, asked not to record anything. */
const FLAG_ORDER = ["--symbol", "--side", "--quantity", "--type", "--limit-price", "--stop-price", "--trail-type", "--trail-value", "--limit-offset", "--max-notional"];
function ticketCommand(ticket) {
  const parts = ["ticket"];
  for (const flag of FLAG_ORDER) {
    const value = ticket[TICKET_FLAGS[flag]];
    if (value === undefined) continue;
    const text = String(value).replace(/["']/g, "");
    parts.push(flag, text === "" || /\s/.test(text) ? '"' + text + '"' : text);
  }
  return parts.join(" ");
}
function showMirror() {
  const { ticket, limits, working_buy_orders } = formValues();
  const command = ticketCommand(ticket);
  let body;
  if (!engine) {
    body = el("div", { class: "said" }, t("mirror.wait"));
  } else {
    const parsed = parseTicket(words(command).slice(1));
    if (parsed.error) {
      body = el("pre", null, usage(parsed.error));
    } else {
      let answer;
      try { answer = JSON.parse(engine.desk(JSON.stringify({ action: "ticket-preview", ticket: parsed.ticket, limits, working_buy_orders }))); }
      catch (error) { answer = { status: "FAILED", error_type: "Error", reason: "The demo could not run this command." }; }
      body = el("pre", null, JSON.stringify(answer, null, 2));
    }
  }
  $("#mirror-screen").replaceChildren(el("div", { class: "line" }, "PS> trading-system " + command), body);
  $("#mirror-run").dataset.command = command;
}

function startTerminal() {
  const input = $("#term-input");
  $("#term-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const line = input.value;
    if (line.trim()) { history.push(line); historyAt = history.length; }
    input.value = "";
    run(line);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
    if (!history.length) return;
    event.preventDefault();
    historyAt = Math.max(0, Math.min(history.length, historyAt + (event.key === "ArrowUp" ? -1 : 1)));
    input.value = history[historyAt] ?? "";
  });
  input.addEventListener("focus", begin, { once: true });
  for (const button of document.querySelectorAll("#terminal [data-command]")) {
    button.addEventListener("click", () => { history.push(button.dataset.command); historyAt = history.length; run(button.dataset.command); });
  }
  // A command typed while the order logic was still loading runs once it is there.
  window.onEngineReady = () => { if (waiting) { const line = waiting; waiting = null; run(line); } };
  $("#mirror-run").addEventListener("click", () => {
    const line = $("#mirror-run").dataset.command;
    if (!line) return;
    history.push(line); historyAt = history.length;
    run(line);
    $("#terminal").scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
  });
  print("help", t("term.help"));
  showMirror();
}
startTerminal();
