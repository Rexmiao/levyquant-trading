# The first live session: a checklist to follow

[中文](FIRST_SESSION.zh-CN.md)

This page takes you through the whole trading path on the **paper account** in one US trading day. You run every step yourself; each step says what happens, what counts as passed, and what means stop.

Until this has been done, the following are verified in offline tests only: a real fill, a fill reaching the position book and the result, the watch loop running in session with the broker, a stop firing, the daily loss stop. The purpose of this page is to turn them into things seen on the real paper account.

## Before you start

- Time: inside the regular US session (9:30 to 16:00 New York time). From step 5 on, quotes must be moving.
- Sign-in: as in "Sign in without granting anything live" in the [README](../README.md): with the official tool, both trading permissions unticked, no account selected.
- Two PowerShell windows. Paste this into each new window first:

```powershell
cd "C:\\path\\to\\trading-system"
$py = ".\.venv\Scripts\python.exe"
$cli = "$env:LOCALAPPDATA\MoomooCLI\bin\moomoo.exe"
$run = "$env:LOCALAPPDATA\TradingSystem\runtime"
$limits = "$env:LOCALAPPDATA\TradingSystem\limits.json"
$common = @('--runtime-dir', $run, '--paper-cli', $cli, '--policy', $limits, '--symbols', 'NVDA', '--benchmark', 'SPY', '--environment', 'BROKER_PAPER', '--backend', 'CLI_sim_trade')
```

## Step 0: write your limits (once)

Without a limits file the system takes no tickets. This is a cautious start: 1 share per order, at most 1000 USD per order, one working buy order at a time, no new buys once the day's loss reaches 50 USD. The numbers are yours to decide; change them.

```json
{"strategy_id": "rth_momentum6", "max_quantity_per_order": 1, "max_notional_per_order": "1000",
 "max_working_orders": 1, "flatten_before_close": false, "order_quantity": 1, "max_daily_loss": "50"}
```

Save it as `%LOCALAPPDATA%\TradingSystem\limits.json`. Option tickets also need an `options` part in it; leave option tickets out of the first session.

## Step 1: read-only checks (no order)

```powershell
& $py -m trading_system doctor
& $py -m trading_system --paper-cli $cli auth-status
& $py -m trading_system --paper-cli $cli paper-discover
& $py -m trading_system --runtime-dir $run --paper-cli $cli --symbols NVDA --benchmark SPY market-check
& $py -m trading_system --paper-cli $cli option-check --underlying SPY
```

- Passed: the sign-in shows no trading permission and no bound account; you see a summary of the paper account (no account number, no amounts); `market-check` reads the current five-minute bars; `option-check` gives the bid and ask of one option.
- Stop: the sign-in shows a trading permission or a bound account. Sign in again without them, then come back.

## Step 2: accept the stock order path (one order that cannot fill)

```powershell
& $py -m trading_system --paper-cli $cli paper-accept
```

It buys 1 share at 1.00 USD on the paper account, a price that cannot fill; then it reads the order back and cancels it. When every check passes it writes an acceptance record on this computer, and only then will the system create an order path.

- Passed: every check in the output passed, and it says the record was saved.
- Stop: any check failed. Keep the output, do not run it again, and find the cause first.

## Step 3: accept the option order path (can wait)

```powershell
& $py -m trading_system --paper-cli $cli paper-accept-option
```

It buys 1 SPY call at 0.05 USD in a contract whose bid is at least 1.00 USD, so it cannot fill; then reads it back and cancels it. If it filled anyway, the cost would be 5 USD of paper money and one contract to close by hand in the app. With a stale quote or too low a bid it sends nothing.

## Step 4: watch first, send nothing

In the first window, start the watch loop in alert-only mode:

```powershell
& $py -m trading_system @common --mode ALERT_ONLY watch
```

Let it run for ten minutes or more. In the second window look at the state, or double-click `scripts\start-panel.bat` for the panel:

```powershell
& $py -m trading_system @common status
```

- Passed: the state shows the watch loop running and no order with an unknown outcome; new bars are captured every five minutes; no order was sent.
- Then stop it with Ctrl+C in the first window.

## Step 5: one buy order that really fills

Restart it in the first window in confirm-before-send mode:

```powershell
& $py -m trading_system @common --mode CONFIRM_BEFORE_SEND watch
```

In the second window record a limit buy of 1 share. Choose a stock the strategy does not manage and whose price is inside your limits (AMD below is an example); set the limit at the current ask or a little above, so that it fills; set `--max-notional` to the most you accept to pay for this order.

```powershell
& $py -m trading_system @common ticket --symbol AMD --side BUY --quantity 1 --type LIMIT --limit-price THE_CURRENT_ASK --max-notional YOUR_CAP
```

The answer carries the full text of the order and a `ticket_id`. Read the text, and if it is right:

```powershell
& $py -m trading_system @common ticket-confirm 'TICKET_ID'
& $py -m trading_system @common tickets
& $py -m trading_system @common positions
```

- Passed: the ticket goes from awaiting confirmation to sent, then shows the fill; `positions` lists the 1 share and its cost; with phone notices set up, two silent notices arrive, "order sent" and "fill".
- Stop: the ticket says the outcome is unknown (`SUBMISSION_UNKNOWN`). The system then stops all new orders. Place nothing more, run `reconcile`, and check the order in the broker's app.

## Step 6: a trailing stop on that share

```powershell
& $py -m trading_system @common ticket --symbol AMD --side SELL --quantity 1 --type TRAILING_STOP --trail-type AMOUNT --trail-value 2 --max-notional YOUR_CAP
& $py -m trading_system @common ticket-confirm 'TICKET_ID'
```

The stop is watched by the system itself (the paper account takes no stop orders) and works only while the watch loop and its quotes run.

- Passed: the ticket is watching (`ARMED`), and the panel shows no warning that a stop is not protecting.
- It may not fire today. To see a sale the same day, withdraw the stop (`ticket-cancel`) and record a limit sell at the current bid instead.

## Step 7: around the close

- Before the close the system cancels its own working orders and writes the daily report.
- After the close, look at the result:

```powershell
& $py -m trading_system @common positions
Get-ChildItem "$run\reports" | Sort-Object LastWriteTime | Select-Object -Last 3
```

- Passed: the report lists what was cancelled; the day's result agrees with these trades as the broker's app shows them.
- Then stop the watch loop with Ctrl+C in the first window.

## Afterwards

Tell the maintainer, or write into the [validation record](VALIDATION.md), what each step actually showed: which passed and which differed from this page. Only then does "passes offline tests" become "seen on the real paper account".

The fully automatic mode (`AUTO_EXECUTE`) and orders from the strategy come after this run has gone through.
