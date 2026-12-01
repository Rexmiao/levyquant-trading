# Lévy Quant Trading System

**English** · [简体中文](README.zh-CN.md)

**[Try the order desk demo in your browser](https://trading.levyquant.ai/)**: the system's own order checks and stop logic, with synthetic prices and no broker.

**[Quick start](docs/QUICKSTART.md)**: everyday use on one page, with one file to double-click.

A local trading back end for US stocks that runs on your own computer and connects to a moomoo **paper** (simulated) account. It captures 5-minute bars, produces signals, applies risk limits, sends orders, and reconciles every order against the broker.

It is built to be followed: the code, the specification and the validation record are public so that you can set up the same system with your own paper account. Your account, ledger, market data and credentials never leave your machine.

> **Status: early, paper trading only.** Live (real-money) trading is not implemented. On a real paper account the only order activity accepted so far is one limit order placed, read back and cancelled, on a day the market was closed. Fills, sells, stops and a full trading day have been tested offline only. See [what is verified](#what-is-verified).

Not affiliated with or endorsed by moomoo, Futu or the VeighNa project; those names belong to their owners. This is software for learning and research, provided as is. Nothing here is investment advice.

## What it does

- **Three ways to run**, with the same strategy engine underneath:
  - `ALERT_ONLY`: records what it would have done. Sends nothing.
  - `CONFIRM_BEFORE_SEND`: shows the exact order and waits for you to confirm it. A strategy order must be confirmed within 120 seconds of the end of its 5-minute bar, with `confirm` and the proposal id that `status` shows. A ticket can be confirmed any time that day with `ticket-confirm`; the watch loop then has 120 seconds to send it.
  - `AUTO_EXECUTE`: sends on its own.
- **Order tickets** for orders you decide yourself: limit, stop, stop-limit, trailing stop, trailing stop-limit.
- **Your limits, not defaults**: shares per order, USD per buy order, number of working orders. They come from a file you write. Strategy orders are also held to two built-in limits: a position of at most 20% of account equity, and 20% of equity kept in cash.
- **Journal first**: every order the watch loop sends is written to a local ledger before the broker is called. (The single `paper-accept` test order is the exception: it is not written to the ledger.) Nothing is sent twice. An order with an unknown outcome blocks further sending until it is reconciled.
- **Only its own positions**: it sells at most the number of shares it bought itself, and never touches orders it did not create. Shares of one symbol are interchangeable, so do not trade by hand a symbol the program also trades.
- **End of day**: while `watch` is running with the paper backend, it cancels its own unfilled orders in the last 5 minutes before the close and writes a daily report (in Chinese). If `watch` is not running then, nothing is cancelled and no report is written: check the app yourself, because the program cannot rely on the order expiring at the broker.

### Limits you should know

- The paper account natively supports limit and market orders only. Stops and trailing stops are **synthetic**: this program watches quotes and sends a limit order when the trigger fires. They do not rest at the broker, so they protect nothing while the program or its quotes are not running. The program says so on the ticket when that happens.
- It is not fast. Signals come from completed 5-minute bars, stops are checked about every 5 seconds, and placing one order takes a few seconds. It suits minute-level and slower strategies.
- One order of the system can be working at a time for now.
- A limit ticket can carry a time of today (New York, inside regular hours) before which it is not sent: you confirm it now, it waits, and the watch loop sends it at that time with every usual check. If no watch loop runs at that time it is not sent late.
- A sell stop can carry a target price as well, and can wait for a buy ticket to be filled: one ticket watching two levels, one sell only, whichever level is reached first. When a buy and its exit are recorded together, the exit is confirmed first: the buy is refused until its exit is confirmed or withdrawn, so a buy is never filled while its exit is still waiting for a yes. Once either level is reached the ticket has done its one sell and watches nothing more; if that sell is not filled, the shares have no stop. Like every stop here it is watched by this program, not held at the broker, and it ends with the trading day.
- Not available yet: market-order tickets, extended-hours tickets, bracket and OCO orders held at the broker, flattening positions before the close, options, short selling.
- One strategy is included: a 5-minute intraday momentum rule.

## How it fits together

```
your computer                                    moomoo
┌───────────────────────────────────────────┐   ┌─────────────────┐
│ watch loop                                │   │                 │
│  bars → signal → risk checks → order      │──▶│  paper account  │
│  tickets, stops, reconcile, daily report  │◀──│                 │
│                                           │   └─────────────────┘
│ ledger (SQLite), snapshots, reports       │      through the official
│ kept outside any cloud-synced folder      │      moomoo command-line tool
└───────────────────────────────────────────┘
```

Orders go through [VeighNa](https://www.vnpy.com/)'s order management and the official `moomoo` command-line tool. The program runs that tool with a fixed, allow-listed set of commands and refuses to start any other.

## Set up

Requirements: Windows, Python 3.12, a moomoo account with US paper trading, and the official `moomoo` command-line tool installed. Examples are PowerShell.

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -c requirements.lock -e '.[veighna,test]'

# The ledger, market data and reports live here. Use a local folder that is
# NOT synced by Dropbox, OneDrive or similar: a synced SQLite file gets corrupted.
$env:TRADING_RUNTIME_DIR = Join-Path $env:LOCALAPPDATA 'TradingSystem\runtime'

& $py -m pytest          # offline tests; no network, no broker
& $py -m trading_system doctor
```

### Sign in without granting anything live

Sign in yourself with the official tool: `& "$env:LOCALAPPDATA\MoomooCLI\bin\moomoo.exe" auth login` (or just `moomoo auth login` if the tool is on your PATH). On the consent page:

- **untick both trading permissions**, and
- **do not select any account**.

Leave only the market-data permissions. Afterwards `auth status` should show no trading permission and no account. With such a sign-in the tool can still read the paper account and place and cancel paper orders. That is what was observed with the official tool v0.6.0 in November 2026; it is an observation, not a commitment by moomoo, and it may change.

This program runs the tool's own status command before it reads anything, and again before every order and cancel, and stops if the sign-in reports a trading permission or a bound account. That is the tool's local report, not a check with the server. The program never signs in for you and never reads the token.

### Check the connection (read-only)

```powershell
$cli = "$env:LOCALAPPDATA\MoomooCLI\bin\moomoo.exe"

# Summary of your paper account: no account number, no amounts, nothing placed
& $py -m trading_system --paper-cli $cli paper-discover

# Real 5-minute bars for one moment; no ledger entry, no account access, no order
# (the bars it read are saved under snapshots\ in the runtime folder)
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR --paper-cli $cli --symbols NVDA --benchmark SPY market-check
```

### Look at real option data (read-only)

```powershell
# The option chain of one underlying, and the bid and ask of the call nearest the money.
# Market data only: no ledger entry, no account access, no order, no file written.
& $py -m trading_system --paper-cli $cli option-check --underlying SPY
```

The answer says whether the quote could be acted on (inside the regular session, under 5 seconds old, two-sided) and, if not, why. Options cannot be traded through this system yet; see the [options design](docs/OPTIONS_DESIGN.md).

### Volatility history: what options priced in against what then happened (read-only)

```powershell
# Daily implied and historical volatility of one underlying, about one year per page.
# Market data only: no account access, no order. Saved to <runtime>\volatility\SPY.csv
& $py -m trading_system --paper-cli $cli --runtime-dir $env:TRADING_RUNTIME_DIR vol-history --underlying SPY --years 3

# Offline: is your own forecast closer than the market's price to what was then realised?
# The file has two columns, date,forecast (percent, annualised, for the next 21 trading days).
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR vol-compare --underlying SPY --forecast my_forecast.csv
```

The first command reports how often and by how much implied volatility was above the volatility realised over the following 21 trading days. The second compares a forecast with implied volatility on the same dates. Both describe the past from overlapping windows, without costs; neither is a trading rule. A forecast only counts if each value was made with data up to its own date.

### Readings from markets that are open when the stock market is closed (read-only)

Six public services are read without an account or a key: stock and index perpetual contracts on Hyperliquid, OKX and Kraken Futures, stock tokens on Binance's market-data host, and event markets on Polymarket and Kalshi. Nothing is installed and nothing can be ordered there. The same stock has a different code on each venue; [which code means what](docs/EXTERNAL_MARKETS.md) is a reference of its own, built from each venue's instrument list.

```powershell
# One reading: the Nasdaq-100 perpetual, a stock token, an event market
& $py -m trading_system ext-quote --source hyperliquid --id xyz:XYZ100
& $py -m trading_system ext-quote --source binance --id NVDABUSDT

# Look for instruments: a word, or for Kalshi a series or one event of it
& $py -m trading_system ext-find --source polymarket --query fed
& $py -m trading_system ext-find --source kalshi --query KXFED-26DEC

# Save candles, and record the watchlist every five minutes until stopped
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR ext-history --source hyperliquid --id xyz:NVDA --interval 1h
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR ext-snapshot --every 300
```

What is recorded is listed in `external\watchlist.json` under the runtime folder, which is yours to edit. While the US market is closed, each snapshot also builds one composite reading per group of venues (the median of their moves since the last US close, leaving out a venue whose last trade is more than five minutes old or that disagrees with the others) and raises an alert when it passes your threshold in `external\alerts.json`. The starting thresholds (1.2% for the Nasdaq-100 group, 1.0% for the S&P 500 group, 2.3% for Nvidia) and the times at which alerts apply (weekends and holidays only) follow a study of 29 weekends by the research project; they are yours to change. An alert is written to `external\alerts\` and, if notices are set up, rings your phone. None of these files needs editing by hand. The local panel has an "Other markets" section across the page: a table of groups with each threshold in a box you can change, a form to add a group, and a table of every venue with a button to stop reading it and a field to read one more. The same from the command line: `ext-alerts --set NVDA=1.5 --when whenever_closed`, `ext-alerts --add-group TSLA --kind stock --threshold 3 --members xyz:TSLA TSLA-USDT-SWAP PF_TSLAXUSD TSLABUSDT`, `ext-alerts --remove-group TSLA`, `ext-watch --add xyz:AAPL`, `ext-watch --remove xyz:AAPL`. Without options `ext-alerts` and `ext-watch` only show what is set. It is a reminder, not a signal. These are readings of other markets, not prices of the stocks themselves: at the weekend a perpetual or a token can trade away from the share it names. They feed no signal and no order yet.

### Notices on your phone (optional)

The watch loop can tell you through your own Telegram bot when something needs you (an order with an unknown outcome, the daily loss stop, a stop that is not protecting, the loop stopping) and, silently, when something happened (an order sent, a fill, the day's result). From the phone you can also ask for the current readings and change the reminder settings with a few fixed sentences (below); nothing about orders or trading can be done from there.

1. In Telegram, talk to `@BotFather`, send `/newbot` and follow it. It gives you a bot token. Keep it to yourself.
2. Create the file `%LOCALAPPDATA%\TradingSystem\notify.json` with `{"telegram": {"bot_token": "<the token>", "chat_id": "0"}}`.
3. Send any message to your new bot in Telegram, then run `notify-chats` and copy your `chat_id` into the file.
4. Run `notify-test`. Your phone should ring.

```powershell
& $py -m trading_system notify-chats
& $py -m trading_system notify-test
```

While `ext-snapshot --every` is running it also listens to your bot between two snapshots. Only messages from your own private chat are carried out, and only these:

| Send | What happens |
| --- | --- |
| `status` or `状态` | the reminder settings and the latest reading of each group |
| `set NVDA 1.5` or `阈值 NVDA 1.5` | the alert threshold of that group becomes 1.5% |
| `alerts on` / `alerts off`, or `提醒 开` / `提醒 关` | reminders on or off; readings are recorded either way |
| `when weekend` / `when closed`, or `时段 周末` / `时段 休市` | when reminders apply |
| `positions` or `持仓` | what this system holds and its result, from the ledger (no live prices) |
| `tickets` or `票据` | the latest tickets and their state |
| `ideas` or `想法` | the open research ideas |
| `system` or `系统` | the mode, whether the watch loop runs, orders with an unknown outcome |
| `prices` or `价格` | your price alerts |
| `stops` or `止损` | shares this system holds that no stop of today is watching |
| `overnight` or `夜盘` | the latest prices of the overnight session (20:00 to 04:00 New York) |
| `review` or `复盘` | what the ledger recorded today and what needs a look |
| `tca` or `成交质量` | today's filled orders against the price they were sent on, the prices after, and VWAP (paper fills: the simulator decides them) |
| `loss limit 15000` or `亏损上限 15000` | change the daily loss limit (`off` / `关` for none); takes effect after the button under the answer or its four digits |
| `gap 5` or `跳空 5` | after a gap, a fired sell stop still sells down to 5% under the stop, priced from the price then seen; further down nothing is sold and the phone rings (`off` / `关` for none) |
| `stop MU 673` or `止损 MU 673` | record a sell stop at that price for the MU shares the system holds; the answer gives a four-digit code |
| `stop MU loss 10000` or `止损 MU 亏 10000` | the same, with the stop price worked out so that those shares lose at most that many USD from their cost |
| the button under that answer, or the four digits alone (`4821`; `confirm stop 4821` works too) | the confirmation: only now does the stop start watching. It then stays in force across trading days until it fires or you withdraw it at the computer; it is watched in regular hours only |
| `price NVDA above 200` or `价格 NVDA 高于 200` | ring when that stock is at or beyond that price (by day: watched while the watch loop runs; in the overnight session: watched by the collector with moomoo overnight prices) |
| `confirm` or `确认` | only after `phone-confirm on` at the computer: what waits for your yes, each with a one-time code; `confirm 4821` says yes to that one |
| `help` or `帮助` | this list |

A message from anybody else, in a group, or older than two minutes is dropped without an answer. Recording or cancelling an order, changing the mode or the limits, pausing and resuming cannot be done from Telegram, by design. Confirming is off unless you turn it on with `phone-confirm on`, and then covers only an order that already waits, through a one-time code.

The file stays on your computer; it is not in the repository and neither command prints the token. Messages contain no account or order numbers. A process that has died cannot say so: a notice that the loop stopped is sent only when it stops in an orderly way.

### Accept the execution path yourself

This places **one real order on your paper account**: buy 1 share at 1.00 USD, which cannot fill, then reads it back and cancels it. Run it once, by hand. The order path stays closed until it has passed on your computer for your paper account: when every check passes and the test order is confirmed cancelled, it writes a small local record and only then will `--backend CLI_sim_trade` create an adapter. No flag or setting opens it. The record is kept in your local user folder, outside the repository. It stores a hash of the account number, not the number itself, but treat the file as private and do not share it.

```powershell
& $py -m trading_system --paper-cli $cli paper-accept
```

Option orders have their own acceptance, run after the one above and only during the regular session. It places **one real order on your paper account**: buy 1 call contract on SPY at 0.05 USD, in a contract whose bid is at least 1.00 USD, so it cannot fill; then reads it back and cancels it. If it filled anyway, the cost would be 5 USD of paper money and one contract to close by hand in the app. Nothing is sent when the market is closed, the quote is older than 5 seconds or the bid is below 1.00 USD. A pass writes a second local record. No command places option orders yet, so for now the record only prepares the next step.

```powershell
& $py -m trading_system --paper-cli $cli paper-accept-option
```

After that, and with an `options` part in your limits file, an option ticket is recorded and confirmed like any other ticket. Limit orders only: buy to open, or sell to close contracts the program itself bought. `--quantity` is contracts and `--limit-price` is the premium per share.

```powershell
& $py -m trading_system @common ticket --instrument OPTION --open-close OPEN --symbol SPY261218C730000 --side BUY --quantity 1 --type LIMIT --limit-price 2.50 --max-notional 300
```

This path has been tested against a fake broker only. No option order placed through a ticket has reached the paper account yet.

## Use it

### 1. Write your limits

There are no default limits for tickets. Put your own numbers in a JSON file outside the repository:

```json
{"strategy_id": "rth_momentum6", "max_quantity_per_order": 1, "max_notional_per_order": "1000",
 "max_working_orders": 1, "flatten_before_close": false, "order_quantity": 1}
```

You do not have to edit the file by hand afterwards: `limits` shows it, `limits --set max_quantity_per_order=2 max_daily_loss=75` changes it (checked first; a refused change leaves the file as it was), and the panel has the same under "Change the limits". A watch loop that is already running keeps its old limits until you restart it.

Margin is off. Buys are checked against cash (`max(0, balance - hold)`), never against buying power. `limits --set use_margin=on` (or the switch on the panel) changes that for stock buys from a ticket: they are then checked against the long buying power the broker states for the paper account, a figure that is missing is never replaced by cash, and every other limit still applies. A loss can then be larger than your cash. Options and the strategy's own orders use cash either way. `use_margin=off` switches it off again.

`order_quantity` is how many shares the strategy trades each time. `flatten_before_close` must be `false` for now. Without a limits file the program trades one share with a 1000 USD limit and takes no tickets.

### 2. Start the watch loop

Start with `ALERT_ONLY`. It captures bars and records signals, and sends no order. (With the options below it reads your paper account list once at start, to select the account.)

```powershell
$common = @('--runtime-dir', $env:TRADING_RUNTIME_DIR, '--paper-cli', $cli, '--policy', 'C:\path\to\limits.json',
            '--symbols', 'NVDA', '--benchmark', 'SPY', '--environment', 'BROKER_PAPER', '--backend', 'CLI_sim_trade')

& $py -m trading_system @common --mode ALERT_ONLY watch
```

`watch` runs in the foreground until you stop it. It installs no service and no scheduled task. When you are ready for orders, restart it with `--mode CONFIRM_BEFORE_SEND`.

### 3. Give it orders from a second terminal

These commands only write to the local ledger. **The running watch loop is what sends a confirmed ticket to the paper account.**

Tickets need the watch loop running in `CONFIRM_BEFORE_SEND`, so restart it in that mode first. A ticket recorded while the mode is `ALERT_ONLY` is marked `ALERT_ONLY_NOT_ACTIVE` and can never be confirmed; create it again after switching.

```powershell
# A new terminal knows none of the variables above. In the repository folder, set them again first:
$py = '.\.venv\Scripts\python.exe'
$cli = "$env:LOCALAPPDATA\MoomooCLI\bin\moomoo.exe"
$env:TRADING_RUNTIME_DIR = Join-Path $env:LOCALAPPDATA 'TradingSystem\runtime'
$common = @('--runtime-dir', $env:TRADING_RUNTIME_DIR, '--paper-cli', $cli, '--policy', 'C:\path\to\limits.json',
            '--symbols', 'NVDA', '--benchmark', 'SPY', '--environment', 'BROKER_PAPER', '--backend', 'CLI_sim_trade')

# Record a limit buy. In CONFIRM_BEFORE_SEND nothing is sent until you confirm it.
# (In AUTO_EXECUTE a ticket is confirmed at once and the watch loop sends it.)
& $py -m trading_system @common ticket --symbol AMD --side BUY --quantity 1 --type LIMIT --limit-price 100.00 --max-notional 150

# The reply shows the exact order text and a ticket_id. Confirm it with that id:
& $py -m trading_system @common ticket-confirm 'TICKET_ID'

# A trailing stop: sell 1 share once the price falls 2 USD from the highest price seen after you confirm it.
# It also needs ticket-confirm before it watches anything, and it only sells shares this system bought.
& $py -m trading_system @common ticket --symbol AMD --side SELL --quantity 1 --type TRAILING_STOP --trail-type AMOUNT --trail-value 2 --max-notional 500

& $py -m trading_system @common tickets            # list tickets and their state
& $py -m trading_system @common ticket-cancel 'TICKET_ID'
& $py -m trading_system @common status
& $py -m trading_system @common pause              # stop new orders; cancels nothing. Armed stops do NOT fire while paused
& $py -m trading_system @common resume
```

A ticket is valid on the day it was created. A buy ticket is refused for a symbol the strategy manages (`--symbols`); a sell ticket for such a symbol is allowed, which is how you put a stop on shares the strategy bought.

### The local panel

The same journal-only actions are available in the browser, next to the command line:

```powershell
& $py -m trading_system @common ui
```

It opens `http://127.0.0.1:8766/` and shows the mode, whether the watch loop is running, tickets, strategy proposals, working orders, the limits in force, the daily report and recent events. You can record, confirm and withdraw tickets, hand a strategy proposal to the watch loop, and pause or resume. Anything that is not protecting or not being sent is shown as a warning at the top.

The panel is a second way to give the commands that already exist, not a second order path. It never holds a broker connection and never changes the mode, the environment or the account, whatever options it was started with; a confirmed ticket is sent by the running watch loop, as always. It listens on this computer only (`127.0.0.1`), refuses requests that name any other host, and accepts commands only from the page it served itself. Stop it with Ctrl+C.

### Research ideas

Research done elsewhere (a research tool, another project, your own reading) can leave a note here, so that it is in one place and dated. An idea is never an order: to act on one you record a ticket, which passes every usual check.

```powershell
& $py -m trading_system @common idea --symbol NVDA --direction LONG --thesis "Demand is ahead of supply." --source manual --valid-until 2026-12-15
& $py -m trading_system @common ideas
& $py -m trading_system @common idea-import C:\path\to\ideas.json
& $py -m trading_system @common idea-dismiss <idea id>
```

The panel has the same in its "Research ideas" section. The file format for a research tool is in [IDEAS.md](docs/IDEAS.md).

### Where the output goes

- Every command prints its result as JSON.
- The runtime folder holds `journal.sqlite3` (the ledger: signals, orders, fills, tickets, audit), `snapshots\` (market data) and `reports\close-DATE.txt` (the daily report).
- Orders the program sends also appear in the paper account in the moomoo app.

### Try it without a broker

```powershell
& $py -m trading_system.demo                               # full loop against a fake broker
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR shadow-replay --source synthetic   # separate replay, marked synthetic
```

## What is verified

Three kinds of evidence are kept apart. Details and dates are in the [validation record](docs/VALIDATION.md).

| | What |
| --- | --- |
| **Accepted on a real paper account** | Read-only reconciliation of the account. One 1-share limit buy accepted, read back and cancelled. Real 5-minute bars read for a past session. |
| **Offline tests only** (fake broker, fake quotes) | Fills and sells, order tickets, stops and trailing stops, limits from the limits file, the close-of-day job, restart and recovery. 1571 tests. |
| **Not verified anywhere yet** | Behaviour during a live session: how a forming bar is labelled, whether quotes are fresh enough to act on, a full day in any mode. |

Passing offline tests does not mean the real service behaves the same way. Treat every "offline only" item as unproven until you have accepted it on your own paper account.

## What stays on your machine

Never commit or upload: the runtime folder, the ledger, market data, your limits file, real configuration files, credentials or tokens. The `.gitignore` excludes the usual locations, but keep these outside the repository in the first place. Only the code, tests and documentation are public.

## Documentation

- [Specification](SPEC.md): what is implemented, what is not, and the rules the code follows.
- [The first live session](docs/FIRST_SESSION.md): a checklist for taking the whole path through the paper account in one trading day.
- [Roadmap](docs/ROADMAP.md): goals, native and synthetic order types, the step-by-step plan.
- [Validation record](docs/VALIDATION.md): every test run and every check against the real service.
- [Authentication notes](docs/AUTH_RESEARCH.md) and [moomoo API notes](docs/MOOMOO_REST_API.md): working notes, not a contract; the official moomoo documentation is the authority.
- [Options design](docs/OPTIONS_DESIGN.md): how options (long and short) are being added, what was measured on the real service and what is not known yet. Only the first, pure-logic step is implemented.
- [Research ideas](docs/IDEAS.md): the format a research tool writes, and why an idea can never become an order by itself.
- [Signal schema](specs/signal.schema.json): the fields and units of a signal message.

Every document has an English and a Chinese version; the link at the top of each switches between them.

## Related projects

- [Lévy Quant hub](https://levyquant.ai/): all the projects in one place, including its [Investment Research](https://levyquant.ai/#invest) section.
- [Research Desk](https://research.levyquant.ai/) and [Earnings and Sector Research](https://github.com/Rexmiao/equity-research): research notes for reading only. They do not feed this system and place no orders.
- [Alpha Trading Lab](https://github.com/Rexmiao/alpha-trading-lab): quantitative research and its [research index](https://github.com/Rexmiao/alpha-trading-lab/blob/main/docs/research/README.md).
- [Lévy Quant Daily Briefing](https://daily.levyquant.ai/): a bilingual morning briefing.

## License

[MIT](LICENSE). Parts of the execution core were extracted from the same author's Alpha Trading Lab project; the source commit and file hashes are recorded in [docs/REFERENCE_BASELINE.json](docs/REFERENCE_BASELINE.json). Third-party packages keep their own licenses.
