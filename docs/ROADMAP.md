# Roadmap: from the paper account to an automated trading system

**English** · [简体中文](ROADMAP.zh-CN.md)

Written on 2026-11-28. Basis: the goals set on that day, four read-only studies (broker order capabilities, the existing execution code, the strategy list of the neighbouring research project, and the design for going from natural language to trading actions), and the earlier probes of the real service. This document is a plan; every "implemented" item is governed by [SPEC.md](../SPEC.md) and the [validation record](VALIDATION.md).

## Goals

A quantitative trading system for personal use. It runs on the moomoo paper account first, and does not touch live until it makes money:

- Describe a trading idea in natural language or a prompt. The system helps to make it clear, and in the end it becomes explicit trading actions.
- Have the order functions that normal trading needs: limit, market, stop, stop-limit, trailing stop and so on.
- Three run modes share the same strategies and risk controls: alert-only, confirm-before-send (a person confirms before the order is sent), and fully automatic.
- Connect the strategies from the existing research project.

## Five layers and current state

| Layer | Purpose | Current state |
| --- | --- | --- |
| 1. Broker connection | Read the account, place orders, cancel orders | The read-only path and the acceptance, read-back and cancellation of one limit buy order have passed against the real paper account; fills and sells have not gone through acceptance on the real paper account |
| 2. Order functions | The various order types | Limit tickets, stop, stop-limit, trailing stop and trailing stop-limit are connected to the runner (verified offline); a sell stop can carry a target and wait for its buy to fill; market, pre-market and after-hours orders, and bracket orders held at the broker, are not open |
| 3. Risk control and ledger | Pre-order checks, bookkeeping, reconciliation after restart | Limits are given by the user's limits file; without a file it is still 1 share and 1000 US dollars per order |
| 4. Strategies and signals | The machine produces signals | Only one five-minute momentum rule |
| 5. Natural language to actions | An idea becomes an executable plan | Not started |

## What the paper account can do

The moomoo paper account interface natively supports only two order types: **limit orders and market orders**. The sides are only buy and sell. The session is either regular hours only or including pre-market and after-hours. There is no overnight session, and a time in force cannot be specified. Stop, stop-limit, trailing stop, conditional and bracket order types exist only in the live interface, and this project does not call the live interface.

So on the paper account these types are implemented by this system itself, and are called **synthetic orders**: the system watches the market data and, when the condition is met, sends a native market order or limit order.

| Order type | Implementation on the paper account |
| --- | --- |
| Limit | Native |
| Market | Native (regular hours only) |
| Stop | Synthetic: sends a market order after the trigger |
| Stop-limit | Synthetic: sends a limit order after the trigger |
| Trailing stop (amount or percentage) | Synthetic: the system records the highest or lowest price and sends a market order after the trigger |
| Trailing stop-limit | Synthetic: sends a limit order after the trigger |

Synthetic orders have one limitation that must be clear: **they do not rest at the broker.** When the local program is not running, the market data is disconnected, or the quote is more than 5 seconds old, the stop does not trigger. The system states this in the confirmation text and raises an alarm when protection is lost.

A few more things are not clearly written in the documentation and need to be verified later, one by one, with small paper orders: whether an unfilled limit order is automatically voided at the close of the same day; whether selling more than the position becomes a short sale; whether fractional shares are supported; whether the remaining part of a partially filled order can be cancelled.

## Existing strategies and connection order

The neighbouring research project has 11 groups of strategies. All of them are long-only and unleveraged, the backtests fill at the open of the next bar, and none of them uses a stop or a trailing stop. In other words, the order types listed in the goals are functions of the new system, not requirements that come from the existing strategies; any strategy that starts to use a stop counts as a new version and needs a new backtest.

Suggested connection order:

1. Five-minute intraday momentum. Already in this system's signal engine.
2. Five-minute moving-average trend, opening range breakout. They share data and the order method with item 1.
3. Three five-minute support and resistance rules. The state machine is the most complete, but the real sample is only one stock for 9 days.
4. Four daily momentum and trend rules. They need a daily job and a cross-day ledger.
5. Beta portfolios. Monthly rebalancing.
6. Deep-learning daily-frequency portfolio. There is no usable model at present.

The pre-market event statistics have no trading rule, and the options structure research is explicitly marked as not executable. These two items are not connected.

## Natural language to trading actions

Principle: **the model does not place orders.** The model only helps to organise the idea into text and a structured plan; anything that can be executed must be a fixed structure that has been validated by code and carries a version and a content hash; all risk control is in code; what the person confirms is the deterministic text that the code generates from the plan, not the model's own words.

Four layers:

1. Plan document. The user states the idea, the model asks for what is missing (quantity, price, stop, time in force), and organises it into a readable plan. The model does not fill in default values for the user.
2. Order plan. A structured file; it counts only after the code has validated it.
3. Plan runtime. Import, confirmation, trigger: all code.
4. The existing risk control, journal-before-send, and reconciliation and recovery.

Confirmation rules in the three modes: in alert-only, only "would have triggered" is recorded; in confirm-before-send, the user confirms the whole plan, entry triggers must also be confirmed again on the spot, and protective closes that were authorised in advance can be executed directly; fully automatic executes only approved plans or approved strategy versions.

## Step-by-step implementation

Every step can be tested offline; the steps that place orders on the real paper account are listed separately, and all of them must be operated by the account holder, present in person.

| Step | Content | Status |
| --- | --- | --- |
| A | Order model (six types) and trigger evaluation | **Done, offline** |
| B | Connect the execution adapter to the zero-live path (buy, sell and cancel of the official CLI) | **Done and reviewed**; connected to the command line and the gateway (see B3) |
| B2 | Connect the pre-close cancel job and the daily report to the runner; the gateway accepts the new backend and multiple symbols | **Done and reviewed, offline** |
| B3 | Connect the adapter to the command line (the order gate was closed when this was completed; the gate is now the local acceptance record, see G0); manual disposal command for orders left over across days; queued confirmation; acceptance command | **Done and reviewed, offline** |
| G0 | The account holder runs `paper-accept` in person: one non-fillable 1-share limit order, read back and cancelled | **Passed on the real service** (2026-11-28, all 15 checks true; at that time the local record mechanism did not exist yet). After that the gate was changed to acceptance per computer and per account: when all checks pass and the cancellation of the test order is confirmed, `paper-accept` writes the local record (on Windows it is `%LOCALAPPDATA%\TradingSystem\paper-acceptance.json`); in a newly cloned repository the gate is closed by default, and each user must run it once on their own paper account. It has not been run again since the change |
| G1a | Market data is now read through the official CLI; a read-only check with the real bars of the previous trading day | **Passed on the real service** (2026-11-28) |
| G1b | During regular hours on a trading day: do one more read-only market data check, and let the "alert-only" mode run for a while (no orders) | To do, must be during trading hours |
| C | Remove the hard-coded "one limit buy order of one share at a time" restriction and replace it with configurable risk rules | **Done and reviewed, offline** (`--policy` limits file); the concrete values are given by the user in the limits file |
| D | Manual order ticket: submit one validated order directly, without going through a strategy | **Done and reviewed, offline** (limit tickets; market and pre-market and after-hours are not open) |
| E | Persistence and restart recovery of synthetic orders | **Done and reviewed, offline** (stop, stop-limit, trailing stop, trailing stop-limit; flatten before close is not done) |
| F | Structure, validation and confirmation text of the order plan | To do, offline |
| G | Real paper account: confirm one limit order in confirm-before-send mode, check acceptance and cancellation | To do, must be operated by the account holder, present in person |
| H | Real paper account: market orders, fill reports, partial fills, reconciliation after restart | To do, must be operated by the account holder, present in person |
| I | Synthetic stop and trailing stop under real market data | To do, must be operated by the account holder, present in person |
| J | Connect more strategies; fully automatic mode | After G to I pass |

## Design decisions (2026-11-28)

| Item | Design decision | How it appears in the program |
| --- | --- | --- |
| Per-order quantity and amount caps | Given by the user, set per strategy | `StrategyPolicy` has no default values; without them it cannot be constructed |
| Number of working orders at the same time | Set per strategy | `max_working_orders` |
| Whether intraday strategies flatten before the close | Depends on the strategy itself | `flatten_before_close` |
| Manual positions already in the paper account | Continue not to touch them | The system does not count them, does not sell them, and they do not appear in the daily report |
| Order time in force is managed by the system | Cancel unfilled orders before the close, **and give the user a reminder every day** | `cancel_unfilled_before_close` and `daily_cancel_report`; a report is produced also on days with no cancellation |
| After a stop triggers, send a market order or a protected limit | Set per strategy; **the default is a limit order with a protection band**, giving up 0.5%; very actively traded symbols can be set individually to a market order | `stop_child` defaults to `PROTECTED_LIMIT`, `stop_protection_bps` defaults to 50 |
| Pre-market and after-hours, short selling | Part of the strategy | `allow_extended_hours` exists; short selling is not implemented yet, and enabling it is rejected |
| Confirm-before-send confirmation time limit | Raised from 60 seconds to 120 seconds | `DISPATCH_WINDOW_SECONDS = 120`, in effect; fully automatic stays at 60 seconds |
| Where model assistance is placed | Undecided; compare the differences between the two approaches first, then decide | Not implemented |

These settings are read from `--policy <file>` on the command line. The runner already uses the quantity, the amount, the number of working orders, the stop child order method and the pre-close cancellation from it; `flatten_before_close=true` (flatten before close) is not implemented yet, and the runner refuses to start when it is enabled. The daily report is written under `reports\` in the runtime directory; reminder methods that push outside the local machine (pop-up, email or others) are not done yet.

## Where the output is

- **Terminal.** Every command prints its result as JSON.
- **Runtime directory** (`--runtime-dir`, which should be placed outside any cloud-synced folder, for example `%LOCALAPPDATA%\TradingSystem\runtime`): `journal.sqlite3` is the journal, which records signals, proposals, order intents, fills, tickets and audit; `snapshots\` holds market data snapshots; `reports\close-<date>.txt` is the daily pre-close cancel report.
- **Query commands.** `status` shows the mode, the account check and the working orders; `tickets` shows the order tickets.
- **moomoo client.** Orders sent through this system appear in the order list of the paper account.

## Open items as first listed (kept as a record)

The following are the original questions from when the plan was written on 2026-11-28. "Now" in them means the state at that time; for the conclusions see "Design decisions" above.

1. **Quantity and amount caps.** Now hard-coded to 1 share and 1000 US dollars per order. How far to raise them in the paper account stage, and how many working orders to allow at the same time.
2. **Whether intraday strategies flatten before the close.** The five-minute strategies in the research clear the position before the close; the existing system does not clear positions automatically and may hold a position overnight.
3. **Manual positions already in the paper account.** The system now does not touch them and does not count them, without exception. Continue this way, or reset the paper account in the App and start from a clean state.
4. **Order time in force.** This field is empty in the broker's reports. The suggestion is to let the system manage it itself: cancel its own unfilled orders before the close, and not depend on that broker field. This changes the convention in the existing specification of "no silent cancellation at the close", and it needs to be explicitly fixed as a design decision.
5. **The child order after a synthetic stop triggers.** By standard semantics it is a market order; the more conservative approach is a limit order with a protection band, where slippage is controlled but the order may not fill.
6. **Pre-market and after-hours, and short selling.** Whether they are needed already in the paper account stage.
7. **Confirmation time limit for confirm-before-send.** Now it is 60 seconds after the bar ends, which is too short for a person.
8. **Where model assistance is placed.** Draft the plan file outside the system, or build a command inside the system that calls a model interface. The latter involves keys and outbound content.

## Constraints that do not change

- Do not call the live interface, do not bind a live account; when the token in use carries trading permission, the system refuses directly.
- Write to the journal first, then place the order; when the result is unclear, reconcile first and do not resend automatically.
- Acceptance of a cancel request does not mean the cancellation is complete; a fill does not disappear because of a cancellation.
- Offline tests, probes of the official CLI, and this system's acceptance on the real paper account are recorded separately.
