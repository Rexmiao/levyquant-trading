# Quick start

[中文](QUICKSTART.zh-CN.md)

This page is only about everyday use. Why each step is the way it is: see the [specification](../SPEC.md). Which code means what on which venue: see the [reference of codes](EXTERNAL_MARKETS.md).

The system connects to a paper account only. Live trading is not supported.

## 1. Two windows are all you need

In the `scripts` folder of the project, double-click these two files:

| Double-click | What it does | When to keep it open |
| --- | --- | --- |
| `start-collector.bat` | Reads the other markets every five minutes, alerts you at your thresholds, and listens to what you send on Telegram | Whenever you want alerts, weekends included |
| `start-panel.bat` | Opens the panel in your browser | When you want to look or change a setting |
| `start-watch.bat` | Starts the watch loop on the paper account: it sends the tickets you confirmed and watches your stops. Nothing is sent before you confirm it. The first time on a computer it offers the order-path check (one buy of 1 share at 1 USD on the paper account, cancelled at once) | During regular trading hours, when you want orders sent and stops watched |

Closing a window stops it. They also pause while the computer sleeps.

## 2. What the panel is for

| Section | You can see | You can change |
| --- | --- | --- |
| Top | The mode, whether it is paused, whether the watch loop runs | Pause, resume |
| Tickets | The orders you recorded and their state | Record, confirm, withdraw (stocks and options) |
| Positions and result | What the system holds, today's and the total result | — |
| Research ideas | Notes left by research done elsewhere | Record one, set it aside, mark it taken up, copy it into the ticket form |
| Price alerts | Your alerts and whether they are being watched | Set or remove one; the switch for confirming from the phone |
| Other markets | Each group's move since the last US close, and every venue on its own | Thresholds, when alerts apply, on or off, groups, which codes are read |
| Daily report | What was cancelled before the close, the day's result | — |

## 3. From your phone (Telegram)

Send your bot one of these and it answers within seconds. The collector window must be open.

| Send | What happens |
| --- | --- |
| `status` | The alert settings and the latest reading of each group |
| `set NVDA 1.5` | Nvidia's alert threshold becomes 1.5% |
| `alerts off` / `alerts on` | Alerts off or on |
| `when closed` / `when weekend` | Alerts whenever the US market is closed, or on weekends and holidays only |
| `positions` | What the system holds and its result (from the ledger, no live prices) |
| `tickets` · `ideas` · `system` | The latest tickets, the open research ideas, whether the watch loop runs |
| `prices` · `price NVDA above 200` | Your price alerts; set one |
| `stops` · `overnight` | Shares without a stop today; the latest overnight-session prices |
| `confirm` | Only if you turned it on at the computer: say yes to an order that is waiting, with a one-time code |
| `help` | This list |

From the phone you can read, and change reminders. You cannot place an order or pause trading. Confirming is off until you run `phone-confirm on` at the computer.

## 4. Which notices you get

- **With sound**: an order with an unknown outcome, the daily loss limit reached, a stop that is not protecting, the watch loop stopping (also when it was killed or the computer froze: the collector notices within a few minutes), a group moving past your threshold at the weekend.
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
| Send a test message to the phone | `& $py -m trading_system notify-test` |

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
| "A collector is already running" or "A panel is already running" | One is open already, perhaps in another window or terminal tab. Use that one, or close it first |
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

None of these needs editing by hand: the panel and the command line change them.
