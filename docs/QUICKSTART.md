# Quick start

[中文](QUICKSTART.zh-CN.md)

This page is only about everyday use. Why each step is the way it is: see the [specification](../SPEC.md). Which code means what on which venue: see the [reference of codes](EXTERNAL_MARKETS.md).

The system connects to a paper account only. Live trading is not supported.

## 1. One double-click starts everything

In the `scripts` folder of the project, double-click `start-all.bat`. It starts whichever of the four parts below is not running yet, each in its own window, and leaves the others alone. The panel opens in a window of its own. To have a shortcut named "Levy Quant" on your desktop, double-click `desktop-shortcut.bat` once.

Each part also has its own file:

| Double-click | What it does | When to keep it open |
| --- | --- | --- |
| `start-collector.bat` | Reads the other markets every five minutes, alerts you at your thresholds, and listens to what you send on Telegram | Whenever you want alerts, weekends included |
| `start-panel.bat` | Opens the panel in your browser | When you want to look or change a setting |
| `start-watch.bat` | Starts the watch loop on the paper account: it sends the tickets you confirmed and watches your stops. Nothing is sent before you confirm it. The first time on a computer it offers the order-path check (one buy of 1 share at 1 USD on the paper account, cancelled at once) | During regular trading hours, when you want orders sent and stops watched |
| `start-quotes.bat` | Records the quotes of the watched symbols about every five seconds into a file on this computer, for study later. Market data only | When you want the day recorded |

Closing a window stops it. They also pause while the computer sleeps.

## 2. What the panel is for

| Section | You can see | You can change |
| --- | --- | --- |
| Top | The mode, whether it is paused, whether the watch loop runs | Pause, resume |
| Tickets | The orders you recorded and their state | Record, confirm, withdraw (stocks and options). Withdrawing asks a second time |
| Positions and result | What the system holds, today's and the total result | Set a stop for shares you hold, by stop price or by the most they may lose; kept across days, or for today only |
| Research ideas | Notes left by research done elsewhere | Record one, set it aside, mark it taken up, copy it into the ticket form |
| Price alerts | Your alerts and whether they are being watched | Set or remove one; the switch for confirming from the phone |
| Other markets | Each group's move since the last US close, and every venue on its own | Thresholds, when alerts apply, on or off, groups, which codes are read |
| Daily report | What was cancelled before the close, the day's result, and the review of the day | — |
| Quote recording | Whether the recorder runs, the lines recorded today per symbol, where the file is | — |

## 3. From your phone (Telegram)

Send your bot one of these and it answers within seconds. The collector window must be open.

| Send | What happens |
| --- | --- |
| `status` | The alert settings and the latest reading of each group |
| `set NVDA 1.5` | Nvidia's alert threshold becomes 1.5% |
| `alerts off` / `alerts on` | Alerts off or on |
| `when closed` / `when weekend` | Alerts whenever the US market is closed, or on weekends and holidays only |
| `positions` | What the system holds and its result (the ledger, plus the last regular-session price from one quote) |
| `tickets` · `ideas` · `system` | The latest tickets, the open research ideas, whether the watch loop runs |
| `prices` · `price NVDA above 200` | Your price alerts; set one |
| `stops` · `overnight` | Shares without a stop today; the latest overnight-session prices |
| `review` | What the ledger recorded today and what needs a look |
| `tca` | Today's filled orders against the prices around them |
| `stop MU 673` · `stop MU loss 10000` | Record a sell stop for the MU shares the system holds: at that price, or so that they lose at most that many USD from their cost |
| the button under that answer, or just the four digits | The confirmation: only now does the stop start watching |
| `confirm` | Only if you turned it on at the computer: say yes to an order that is waiting, with a one-time code |
| `loss limit 15000` · `gap 5` | Change the daily loss limit, or the gap rule for fired stops; each takes effect after its button or four digits |
| `help` | This list |

From the phone you can read, change reminders, and set a stop for shares the system already holds. You can also change the daily loss limit and the gap rule. You cannot buy, withdraw an order, pause trading or change how much one order may buy. A stop set this way stays in force across trading days until it fires or you withdraw it at the computer. It is watched in regular hours only, while the watch loop runs: if the price opens under it, it fires at the open, and after a large gap its order may not fill. Confirming other orders is off until you run `phone-confirm on` at the computer.

## 4. Which notices you get

- **With sound**: an order with an unknown outcome, the daily loss limit reached, a stop that is not protecting, a watching stop that was withdrawn, an overnight price under the stop of the last trading day, the watch loop stopping (also when it was killed or the computer froze: the collector notices within a few minutes), a group moving past your threshold at the weekend.
- **Silent**: a brief in the hour before the open, an order sent, a fill, the day's result.

To have the collector start by itself when you sign in to Windows, double-click `scripts\autostart-on.bat` once; `autostart-off.bat` undoes it.

A muted phone shows a banner and makes no sound.

## 5. The command line (optional)

Whatever the panel does, the command line does too. Set two short names in PowerShell first:

```powershell
$py = "C:\path\to\trading-system\.venv\Scripts\python.exe"
$run = "$env:LOCALAPPDATA\TradingSystem\runtime"
```

| To do this | Run |
| --- | --- |
| See the alert settings and latest readings | `& $py -m trading_system --runtime-dir $run ext-alerts` |
| Change a threshold | `& $py -m trading_system --runtime-dir $run ext-alerts --set NVDA=1.5` |
| Take one reading | `& $py -m trading_system ext-quote --source hyperliquid --id xyz:NVDA` |
| Read one more code | `& $py -m trading_system --runtime-dir $run ext-watch --add xyz:AAPL` |
| See positions and result | `& $py -m trading_system --runtime-dir $run positions` |
| Record a research idea | `& $py -m trading_system --runtime-dir $run idea --symbol NVDA --direction LONG --thesis "..." --source manual --valid-until 2026-12-15` |
| List ideas, or read a file of them | `& $py -m trading_system --runtime-dir $run ideas` · `... idea-import C:\path\to\ideas.json` |
| See or change your limits | `& $py -m trading_system limits` · `... limits --set max_quantity_per_order=2` |
| Switch margin on or off (off unless you switch it on) | `& $py -m trading_system limits --set use_margin=on` |
| Set a stop for shares held | `& $py -m trading_system ... protect --symbol MU --max-loss 10000` (or `--stop-price 673`), then `ticket-confirm <id>` |
| Fill quality of a day | `& $py -m trading_system --runtime-dir $run tca` · `... tca --date 2026-11-30` |
| The review of a day | `& $py -m trading_system --runtime-dir $run review` · `... review --date 2026-11-30` |
| Send a test message to the phone | `& $py -m trading_system notify-test` |
| See which parts are running | `& $py -m trading_system --runtime-dir $run start-all --status` |
| See what was recorded today | `& $py -m trading_system --runtime-dir $run quote-record --status` |

## 6. Before paper trading starts

Three steps, done once, each run by you during a regular US session. The last two each place one order that cannot fill:

1. Read-only checks: `auth status`, `market-check`, `option-check --underlying SPY`.
2. Stock acceptance: `paper-accept`.
3. Option acceptance: `paper-accept-option`.

The [first live session](FIRST_SESSION.md) page takes you through these and the first real fill, step by step.

You also write a limits file: shares per order, dollars per order, the most you may lose in a day. Options need an `options` part in it. Without a limits file the system trades one share per order and takes no tickets. How to write it is in the [README](../README.md).

## 7. When something looks wrong

| What you see | Why |
| --- | --- |
| No alert on the phone | Most often the move has not reached the threshold. "Other markets" on the panel shows how far it is |
| No answer on Telegram | The collector window is not open, or the message did not come from your own private chat |
| The panel does not open | The `start-panel.bat` window was closed |
| "A collector is already running", "A panel is already running" or `WATCH_ALREADY_RUNNING` | One is open already, perhaps in another window or terminal tab. Use that one, or close it first |
| No answer on Telegram although the collector is open | Two collectors were running and took each other's messages. Close all of them and start one |
| A reading is marked "stale" | The collector window is not open; the panel shows the last saved reading |
| A venue is marked "too old, not used in a group" | Its last trade is more than five minutes old, so it was left out |

## 8. Where the files are

All on your own computer, outside the repository and outside any synced folder:

| File | Where |
| --- | --- |
| Phone notice settings (holds the bot token: keep it to yourself) | `%LOCALAPPDATA%\TradingSystem\notify.json` |
| Alert thresholds and groups | `%LOCALAPPDATA%\TradingSystem\runtime\external\alerts.json` |
| Which codes are read | `%LOCALAPPDATA%\TradingSystem\runtime\external\watchlist.json` |
| The readings, every five minutes | `%LOCALAPPDATA%\TradingSystem\runtime\external\snapshots\` |
| Daily reports and results | `%LOCALAPPDATA%\TradingSystem\runtime\reports\` |
| Recorded quotes, one file per day | `%LOCALAPPDATA%\TradingSystem\runtime\quotes\` |

None of these needs editing by hand: the panel and the command line change them.
