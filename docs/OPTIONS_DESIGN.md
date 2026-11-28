# Options: design

**English** · [简体中文](OPTIONS_DESIGN.zh-CN.md)

> **Status (2026-11-28): this is a DESIGN, not a description of working code.**
>
> - Implemented so far: increment 1 only, all of it pure logic with no broker call, no clock and no price. That is the option contract model in [`trading_system/options.py`](../trading_system/options.py), the instrument and open/close fields of `OrderSpec` in `orders.py`, and the user's option limits (`OptionPolicy`) in `policy.py`. Where the code differs from this design (for example a sell to close is checked against the contracts held, and a buy to close is refused until shorts exist), the code and [SPEC.md](../SPEC.md) are right.
> - No option order can reach a broker: no adapter, desk, runtime or command accepts one. No option order has been placed, on any account.
> - Everything in this document is for the paper (simulated) account only. Live trading is not implemented.
> - Every "will", "adds" and "becomes" below is a plan. What is implemented is governed by [SPEC.md](../SPEC.md) and the [validation record](VALIDATION.md). The wider plan is in [ROADMAP.md](ROADMAP.md).

This document describes how US equity and ETF options would be added to the Lévy Quant paper-trading system. It merges three earlier designs into one. The merged design came from a read-only review: no file was changed, no network was used, and the moomoo CLI was not run for it.

Background on the broker interface is in [MOOMOO_REST_API.md](MOOMOO_REST_API.md) and [AUTH_RESEARCH.md](AUTH_RESEARCH.md).

### Facts measured after this design was written (2026-11-28)

These items were "not measured" when the design was finished and have since been read, read-only (official CLI, nothing placed):

- **Position and order lists do not separate markets**: querying the paper account by the stock market and by the option market returns the same rows. An option position row has the same fields as a stock row, a positive quantity, and a code without the `US.` prefix. This answers M6: one read is enough, and the two can only be told apart by the shape of the code and by this system's own ledger. How a short position is shown is still not measured (M11).
- **Daily volatility history is available**: `option-underlying-his-volatility` gives daily implied volatility, historical volatility and the underlying price, at most 260 trading days per call, and pages backwards by date; it has been paged back two years. This gives historical data for research that compares an own volatility forecast with the market's implied volatility.
- **Implied-volatility skew and percentile are available**: `option-iv-smile` and `option-underlying-overview`. This answers part of M19; the greeks (delta and so on) are still not measured.
- The implemented `option_strategies.py` delivers the pure-logic part of increment 8 early (structure checks, worst-loss arithmetic, leg ordering), with more structures than the original design named (straddles, butterflies, iron condors); the execution of multi-leg structures itself is still not done.

## 1 What was measured on the real service

All of the facts below were read with the official CLI on 2026-11-28. Every read was read-only. Nothing was placed, changed or cancelled. The date was a Saturday, so the market was closed. The vendor behaviour was observed on CLI v0.6.0 and is not a promise.

| Question | Result | How it was read |
| --- | --- | --- |
| Do the simulated order commands know an option market? | Yes. The simulated order commands accept the market value `US_OPTION`. Whether an option order is actually accepted is not measured (M7). | Official CLI, read-only, no order placed. Recorded in [VALIDATION.md](VALIDATION.md). |
| What does an option contract code look like? | `US.SPY261130C475000` = `US.<underlying><YYMMDD><C\|P><strike x 1000>`. The strike part is not zero padded. | First row returned by `moomoo option chain US.SPY`. |
| Which fields does a chain row carry? | `code`, `expiration_cycle`, `lot_size`, `name`, `option_standard_type`, `option_type`, `stock_owner`, `strike_price`, `strike_time`. In the first row: `lot_size` 100, `option_standard_type` `STANDARD`, `option_type` `CALL`, `stock_owner` `US.SPY`, `strike_price` 475, `strike_time` `2026-11-30`. | Same chain read. The first row is kept as a test fixture in `tests/test_options.py`. |
| How many shares is one contract? | 100. Each chain row carries `lot_size` 100, and the snapshot carries `option_contract_multiplier`. A premium quoted at 2.50 costs 250 USD per contract. | Chain read and snapshot read. |
| How large is a chain? | 4394 rows for 30 days of SPY. This may approach the 2 MiB output cap (`MAX_OUTPUT_BYTES`, `cli_paper_read.py:30`). | Chain read. |
| Does an option snapshot carry bid and ask? | Yes. Fields seen in `snapshot_list[0]`: `bid_price`, `ask_price`, `bid_vol`, `ask_vol`, `last_price`, `update_time` (Unix ms), `option_contract_multiplier`, `option_strike_price`, `option_type`, `option_open_interest`. | `moomoo snapshot <option code>`, field shapes only, seen with the market closed. |
| Does quote or snapshot return greeks or implied volatility? | No. | Same snapshot read. |
| Is there a list of penny-increment underlyings in the data? | No such list exists in the measured data. | Chain and snapshot reads. |
| Does the order interface have an open/close flag? | No. On the wire an option order is only BUY or SELL. | Shape of the simulated order commands (`sim order buy` / `sim order sell`). |
| Does the simulated interface have a combination (multi-leg) order? | No. | Command surface of the simulated order interface. |
| What does `sim order max-qty` say for an option contract? | It reported a sell-short quantity above zero. The answer carries `max_cash_buy_qty_round_lot`, a margin buy field, `max_sell_qty_round_lot`, `max_sell_short_qty` and `max_buy_back_qty`. The paper account reports margin capacity. Units and the exact shape for options are not pinned (M5). | `sim order max-qty` on an option contract, read-only. |

## 2 What is not measured yet

The design does not depend on any of these answers and never infers one silently. Each item names the check that would measure it. "Supervised" means the account owner runs it; an assistant never does.

| No. | Kind | What is not known, and the check that would measure it |
| --- | --- | --- |
| M1 | Read-only, `option-check` | The exact argv accepted by the chain command: `moomoo option chain US.SPY --start <d> --end <d> --filter-standard --format json`, especially whether `--filter-standard` takes a value. This pins the allow-list shape. |
| M2 | Read-only, in a regular session | Whether `update_time` changes when bid/ask changes without a trade. Check: snapshot one liquid and one illiquid option contract every 2 s for 2 minutes. This decides whether the 5-second rule can ever pass for options. |
| M3 | Read-only, in session | Whether option quotes are real-time or delayed. Check: compare snapshot `update_time` with the local clock for SPY options. A constant lag of minutes means delayed quotes. |
| M4 | Read-only | Whether `moomoo snapshot <code1> <code2>` returns both rows, in what order, and how long one call takes including the grant check. |
| M5 | Read-only, bound paper account | The shape of `sim order max-qty <code> --market US_OPTION --type limit --price <p>`; whether `--account` is accepted; whether the unit is contracts. Check: compare `max_cash_buy_qty_round_lot` with cash / (p x 100). |
| M6 | Read-only, bound paper account | Whether one or two reads are needed, and whether option codes carry the `US.` prefix. Check: compare `sim position --market US` with `--market US_OPTION`, and `sim order list --market US` with `--market US_OPTION`; field kinds only. |
| M7 | Supervised, increment 4 (`paper-accept-option`) | Whether an option limit order is accepted at all. Check: BUY 1 contract at 0.05, read back, cancel. Records the order id kind, whether the remark is echoed exactly, the side / order_type / status codes, the time_in_force and session kinds, whether `--session RTH` is accepted for `US_OPTION`, and which `--market` value the list and the cancel need. |
| M8 | Supervised | Whether an option order is accepted while the market is closed. Check: one attempt of the same acceptance order outside regular hours. A rejection is the recorded answer. |
| M9 | Supervised, unfillable and cancelled orders | The tick grid the paper account enforces. Check: on a non-penny underlying, far-from-market limit buys at 0.03 and at 3.07; on SPY, 0.01 and a 0.01 step above 3.00. Record accept/reject kinds. This also shows whether far-from-market prices are band-rejected, and whether a reject arrives as a non-zero exit (which today's code classifies as outcome unknown). |
| M10 | Supervised, increment 5 | Fill reporting. Check: buy 1 cheap contract at the ask, sell it at the bid. Record the units of `cum_qty` and `avg_fill_price` (per share or per contract), the long option position row (market, `qty`, `qty_avbl`, `pstn_type`), the change of balance / hold / `total_asset`, and any fee. |
| M11 | Supervised, increment 7 | How a short option is represented. Check: after an unfillable sell-to-open is listed, record the side code (2 or 3). After one filled covered call, record whether the position row has negative `qty` or a `pstn_type`/side field, what `qty_avbl` shows, and how hold changes. |
| M12 | Supervised observation, increment 6 | Expiry and exercise in the paper account. Check: hold one cheap long contract through expiry, once out of the money and once in the money. Record positions, funds and order lists at the close, the next day and before the next open. |
| M13 | Cannot be forced | Early assignment of shorts in the paper account. Ask the vendor; meanwhile rely on drift detection and treat it as possible. |
| M14 | Read-only | Margin or cash hold for a short option. Check: `sim account funds` before and after a resting short order and after its fill; and the max-qty fields when a position is held (`max_sell_qty_round_lot` after +1, `max_buy_back_qty` after -1). |
| M15 | Read-only funds read while holding a known position | How `total_asset` marks long and short options, compared with mid x 100. Until measured, "equity" is labelled unverified for accounts holding options. |
| M16 | Read-only, next-morning list, both order lists | Whether an unfilled option order outlives its day. The system cancels before the close regardless. An order is not left overnight on purpose unless the account owner chooses to. |
| M17 | Read-only snapshots at 09:25, 09:31, 15:59 and 16:05 ET | Whether bid/ask are present outside the regular session and in the first and last minutes, and whether a zero bid is returned as 0 or null. |
| M18 | Read-only, `option-check` | Chain response byte size and time for a 7-day versus a 30-day window against the 2 MiB cap, and the distinct `option_standard_type` / `lot_size` values with and without `--filter-standard`. |
| M19 | Read-only, one call each | The shapes of `option-data`, `option-iv-smile`, `option-strategy-analysis` and `option-zero-dte-contract`. Needed before any of them is allow-listed for greeks or implied volatility. |
| M20 | Not needed | US index options (SPX, VIX), option market orders, the extended session, 16:00-16:15 ETF option trading and 0DTE are not needed by this design and stay refused. Measure only if the account owner later asks for them. |

## 3 Decisions

**Shape.** The design adds an instrument dimension to the existing order model, journal payload, adapter state machine and gateway. It does not build a second engine. Every standing rule is kept unchanged:

- the intent is in the journal before any broker call;
- nothing is sent twice;
- an unknown submission blocks all sending, stock and option;
- the remark is the proof of ownership;
- limits are written by the user and have no defaults;
- there are three modes;
- a supervised acceptance run by the account owner opens each gate;
- only allow-listed argv is ever built;
- LIVE is unimplemented.

**Most dangerous existing line.** `policy.py:127-128` (`if spec.side == "SELL": return spec`), together with `orders.py:153` and `veighna_bridge.py:658`. All three treat SELL as "only closes, never limited". They become position-effect based in increment 1, with tests, before any option path exists.

The three source designs disagreed on the points below. Each decision is given with its reason.

1. **The contract model lives in `trading_system/options.py`; `OptionPolicy` lives inside `policy.py`.** This is a change from the synthesized design, which put contract parsing inside `orders.py` because `tests/test_space_demo.py:33` pins the public demo manifest to exactly {`orders.py`, `triggers.py`, `policy.py`} and a new import would break the mirrored copy. Since then the contract model was written as a separate file, `options.py`, which imports only `OrderError` from `orders.py`. When `orders.py` starts using it, `options.py` is added to the demo's copied modules and its hash manifest (`scripts/build_space.py`, `tests/test_space_demo.py`, `hf_space/app.js`).
2. **Open/close is an explicit, user-stated field (`open_close`) that is then verified against the signed own ledger.** It is not silently derived, because the person must confirm "SELL TO OPEN" in words and the broker has no flag that would catch a mistake.
3. **Adapter state stays at schema 1 with optional keys; it is not bumped to 2.** `veighna_bridge.py:809` and `paper_gateway.py:193` both hard-refuse any schema other than 1, and absent keys already mean EQUITY.
4. **No column is added to the `intents` table.** `runtime.py:619` and `desk.py:468` insert positionally.
5. **Tick grid: a conservative code grid (0.05 below 3.00, 0.10 from 3.00) plus a user-written penny list.** "Only observed bid/ask" was rejected because resting limits away from the touch are needed (the acceptance order, passive entries).
6. **The first real option order is BUY 1 contract at limit 0.05, not 0.01.** 0.05 is valid on every US option tick grid, so a tick reject cannot be confused with "option orders are not accepted". The worst case if it filled is 5 USD of paper money.
7. **Expiry: alarm, block and an operator statement first.** Automatic close-before-expiry is not built until the account owner explicitly accepts an exception to "never flattens automatically". Two of the source designs assumed it; that is a change to a standing rule and only the account owner can make it. Consequence: short opens stay refused until that question is answered.
8. **Shorts are defined-risk only**: covered call, cash-secured put, and verticals with the long leg first. They are refused by default in code and by policy. Naked or undefined-risk shorts cannot be expressed in this version.
9. **One working order at a time is kept throughout.** It is what makes sequential legging safe. Relaxing it is a question for the account owner, not a default.
10. **Option strategies get a separate schema file and module.** Signal v1 (0/1 shares) is untouched.
11. **Quote freshness stays "under 5 seconds by the provider's own time", judged on the snapshot `update_time`.** If measurement shows that the field only moves on trades, options on quiet contracts are blocked. The rule is not weakened.

**Route.** (1) pure option model and option limits; (2) read-only chain and quote reader; (3) option account reads and the write shape, offline; (4) `paper-accept-option`, run by the account owner: the first real paper option order; (5) long-option tickets and a supervised fill; (6) expiry and assignment detection; (7) defined-risk short opens; (8) sequential multi-leg; (9) underlying-triggered option stops; (10) option strategy decisions. Every real order in every step is run by the account owner. Details are in section 12.

## 4 Data model

### 4.1 Contract identity

**As built** (the only implemented part): [`trading_system/options.py`](../trading_system/options.py), class `OptionContract` with `parse`, `code`, `from_chain_row`, `premium_value`, `intrinsic_value`, `days_to_expiry` and `describe`. It imports only `OrderError` from `orders.py`.

- Fields: `underlying`, `expiry` (a date), `right` (`CALL` or `PUT`), `strike` (a `Decimal`), `multiplier` = 100.
- `OptionContract.parse(code)` reads the broker's code including the `US.` prefix: underlying + YYMMDD + `C`|`P` + strike x 1000, not zero padded. `code` is the inverse. A YYMMDD that is not a real date is refused.
- Roots are letters only, 1 to 6 characters.
- `from_chain_row(row)` cross-checks one chain row against its own code: `stock_owner`, `strike_price`, `strike_time` and `option_type` must agree with the parse, `lot_size` must be 100 and `option_standard_type` must be `STANDARD`. A row that disagrees with itself is refused.
- A multiplier other than 100 is refused (`NON_STANDARD_CONTRACT`).

**Planned on top of it** (from the synthesized design):

- A hard-coded refusal list of index and cash-settled roots applies regardless of policy: SPX, SPXW, XSP, VIX, VIXW, NDX, NDXP, RUT, RUTW, DJX, OEX, XEO.
- A parsed code is only a candidate. It becomes tradable only when a validated chain read (increment 2) has stored a row with the same code whose `stock_owner`, `strike_price`, `strike_time` and `option_type` agree with the parse, with `lot_size == 100` and `option_standard_type == 'STANDARD'`. The parser was derived from one measured example, so the chain row is the authority.

**Differences between the file as built and the synthesized design.** The synthesized design named pure functions inside `orders.py`: `parse_option_symbol(text)` and its exact inverse `option_symbol(contract)`, a pattern `_OPTION_SYMBOL = ([A-Z]{1,6})([0-9]{6})([CP])([1-9][0-9]{2,7})\Z` on the code without the `US.` prefix, `right` as `'C'|'P'`, and the error code `INVALID_OPTION_SYMBOL` when the round trip is not byte-identical or the date is not real. The file as built uses `OptionContract.parse` and `OptionContract.code` on the code with the `US.` prefix, `right` as `CALL`/`PUT`, a strike part of `[1-9][0-9]{0,9}`, and the error code `INVALID_OPTION_CODE`. The index-root refusal list is not in `options.py` yet. Wherever later sections use the synthesized names, they refer to these functions. Reconciling the names, and the stored symbol form (with or without `US.`), is left to the increment that first uses them.

### 4.2 Order

`OrderSpec` gains two defaulted fields. Every existing constructor call, stored ticket and test is unaffected.

- `instrument_type: str = "EQUITY"`, with `INSTRUMENT_TYPES = ("EQUITY", "OPTION")`.
- `open_close: str | None = None`. Required (`OPEN` or `CLOSE`) for OPTION; must be `None` for EQUITY.
- Derived: `multiplier` (1 or 100), `contract` (`OptionContract` or `None`), `position_effect` (`open_close` if set, else the old BUY/SELL derivation).
- Four option actions: BUY+OPEN (long open), SELL+CLOSE (long close), SELL+OPEN (short open), BUY+CLOSE (short cover). On the wire each is only BUY or SELL. Open/close exists only locally and is enforced locally.
- Quantity means contracts, 1 to `MAX_CONTRACTS` = 100. Cash effect = price x quantity x 100.
- `max_notional` keeps its name. For OPTION it means the most this order may add in premium paid (BUY+OPEN) or in defined risk (SELL+OPEN).
- `economics()` and `spec_id()` omit the two new fields when they hold the equity defaults, so existing spec ids do not change. For OPTION they are included, so buy-to-open and buy-to-close are different orders.
- New static error codes: `INVALID_INSTRUMENT_TYPE`, `INVALID_OPTION_SYMBOL`, `OPEN_CLOSE_REQUIRED`, `OPEN_CLOSE_NOT_ALLOWED`, `OPTION_ORDER_TYPE_NOT_AVAILABLE`, `OPTION_SESSION_RTH_ONLY`, `OPTION_PRICE_OFF_TICK`, `OPTION_TRIGGERS_NOT_AVAILABLE_YET`, `INDEX_OPTIONS_NOT_SUPPORTED`.

### 4.3 Option limits

`OptionPolicy` is a frozen dataclass inside `policy.py`; its fields are in section 6. `StrategyPolicy` gains `options: OptionPolicy | None = None`. `to_dict()` omits it when it is `None`, so the `policy_id` of every existing policy file is unchanged.

### 4.4 Journal (SQLite)

No column is added to `intents` (positional inserts at `runtime.py:619` and `desk.py:468`). The instrument lives in JSON payloads.

- `intents.payload` for an option: `{symbol:"SPY261130C475000", side, quantity, price, quote_at, broker_namespace, origin, ticket_id, instrument:"OPTION", effect, multiplier:100, underlying, expiry, right, strike, market:"US_OPTION", bid, ask, own_position_before, account_position_before, combo_id?, leg_index?}`. An absent `instrument` means EQUITY, so there is no migration.
- Adapter state (`broker_states.payload`, schema stays 1): `intents[id].payload` gets `{instrument, effect, multiplier, market}`; `orders[id]` gets `instrument`, `effect`, `market`, `side_raw`; `executions[]` get `instrument`, `multiplier`, `effect`. All are optional.

New tables, each created with `CREATE TABLE IF NOT EXISTS` by the module that owns it (the same pattern as `desk.py:57`):

| Table | Columns | Meaning |
| --- | --- | --- |
| `option_contracts` | `symbol` PK, `underlying`, `expiry`, `right`, `strike`, `multiplier`, `standard_type`, `first_seen_at`, `chain_sha256` | Immutable facts from a validated chain read. A later disagreeing row blocks the contract. |
| `option_events` | `id` PK, `at`, `account`, `symbol`, `kind`, `quantity`, `status`, `payload` | `kind` is one of `EXPIRED_WORTHLESS`, `EXERCISED`, `ASSIGNED`, `POSITION_DRIFT`. `status` is `SUSPECTED` or `OPERATOR_CONFIRMED`. Append-only. Only `OPERATOR_CONFIRMED` rows adjust ownership. |
| `collateral` | `id` PK, `account`, `short_symbol`, `kind` [`CASH`\|`SHARES`\|`LONG_OPTION`], `amount_usd`, `cover_symbol`, `cover_quantity`, `intent_id`, `created_at`, `released_at` | Written in the same transaction as the short-open intent (increment 7). |
| `combos` | `id` PK, `created_at`, `updated_at`, `spec`, `spec_sha256`, `status`, `reason`, `confirmed_at`, `context` | Increment 8. |
| `combo_legs` | `combo_id`, `leg_index`, `client_id` UNIQUE, `spec`, `status`, PRIMARY KEY(`combo_id`, `leg_index`) | Increment 8. |

### 4.5 Ownership ("its own position")

- `owned(symbol)` = the signed sum of this system's own executions (BUY +, SELL -) plus `OPERATOR_CONFIRMED` `option_events`. It is an integer. It is negative only for an option contract.
- For an option contract the number is valid only while the account's quantity for that exact code equals it. Any difference (a hand trade, an unrecorded expiry or assignment) makes the contract `FOREIGN_MIXED`: no order of any kind in it, a plain status text, and the operator resolves it. This is stricter than for stocks on purpose. With no open/close flag at the broker, any difference makes the effect of a BUY or SELL ambiguous.
- Hand-held options are never touched, never counted as cover and never closed.
- Stock that arrives by exercise or assignment is not owned until the operator confirms the event.

## 5 Order flow

The sequence is exactly today's and nothing in it is relaxed:

1. ticket or decision;
2. checks;
3. the intent row is committed to the journal as `SUBMITTING`, with audit `INTENT_COMMITTED_BEFORE_RPC`;
4. the adapter saves its own intent through `persist_state`;
5. time, pause, mode and quote age are re-checked;
6. ONE CLI process, no shell, no retry;
7. a receipt; or `SUBMISSION_UNKNOWN` (the process started and the outcome is unclear: this blocks ALL sending, stock and option, until reconciled by remark); or `NOT_SENT` (the process provably never started).

### 5.1 Allow-list additions

Each variable is pattern-checked. No argument may start with a hyphen.

Market data (increment 2, quote-permission token only):

```text
("option","chain",<US.underlying>,"--start",<YYYY-MM-DD>,"--end",<YYYY-MM-DD>,"--filter-standard")
("snapshot",<US.option code>)
("quote",<US.underlying>)                      existing
```

The exact spelling of the chain shape is pinned from a recorded real call (M1). The snapshot takes one code per call until M4.

Account reads (increment 3, exec reader only; the five commands of `paper-discover` are unchanged):

```text
("sim","position","--account",<id>,"--market","US_OPTION")
("sim","order","list","--account",<id>,"--market","US_OPTION")
("sim","order","max-qty",<US.option code>,"--account",<id>,"--market","US_OPTION","--type","limit","--price",<p>)
```

Whether `--account` is accepted on max-qty is M5.

Writes (increment 3 offline, increment 4 real):

```text
17 args: ("sim","order","buy"|"sell",<US.option code>,<contracts 1..999>,"--account",<bound id>,"--market","US_OPTION","--type","limit","--price",<p, at most 2 decimals>,"--session","RTH","--text",<client_id>)
 8 args: ("sim","order","cancel",<order id>,"--account",<bound id>,"--market","US_OPTION")
```

Not buildable by design: `sim order place`, `sim order modify`, `--type market`, `--session EXTENDED`, `sim order history`, any analytics command, any other market value. If a measurement shows that option orders must be listed or cancelled with `--market US`, the fixed shape is changed to what was measured. It is never made a free parameter.

### 5.2 Adapter (`cli_paper_exec.py`)

**Step 0, no behaviour change.** `FutuPaperAdapter._commit_and_send(client_id, payload, place_kwargs)` is today's `veighna_bridge.py` lines 673-701. `submit_limit` calls it. Every existing adapter test must pass unchanged before anything else is built on it.

**New entry point.** `CliPaperAdapter.submit_option_limit(*, client_id, symbol, side, effect, quantity, price, bid, ask, quote_at, as_of)`.

Everything knowable is checked BEFORE the intent is saved, and a failure raises `NotSentError`:

- options are enabled and the option acceptance record exists for this account;
- `expiry_managed_by_system` is True;
- the `client_id` matches its pattern;
- the contract parses and is in `option_contracts`;
- the price is on the option tick grid and can be written exactly;
- the quote is fresh;
- the same `client_id` with a different payload is refused;
- no other own order is working (the existing rule at `veighna_bridge.py:660`);
- there is no unknown intent;
- the grant check passes.

Then, with p = `owned(symbol)`, and the account's quantity for that contract required to equal p (else `FOREIGN_MIXED`):

| Action | Condition |
| --- | --- |
| BUY + OPEN | p >= 0. Real cash (`max(0, balance - hold)`, never buying power) >= price x 100 x qty + fee reserve. |
| SELL + CLOSE | p > 0 and qty <= p. |
| SELL + OPEN | p <= 0. The short gate record is present. A collateral row covering qty exists (increment 7; before that: `NotSentError` "not available yet"). |
| BUY + CLOSE | p < 0 and qty <= -p. Cash covers it (increment 7). |

One order never crosses zero. The stated effect must agree with p. A disagreement is a refusal, not a silent reinterpretation.

**Advisory broker cross-check before any OPEN** (the read-only max-qty read). The broker's figure for that side must cover qty: `max_cash_buy_qty_round_lot` for BUY+OPEN (never the margin field), `max_sell_short_qty` for SELL+OPEN. A larger figure grants nothing. A local refusal is never overridden. This check is enabled only after M5 has pinned the shape and units.

**Remark.** The remark (`--text`) stays the client id and is the only way a row becomes this system's own. Foreign option orders and positions are counted and left alone, exactly like foreign stock rows.

**Reconcile.** It reads funds, stock positions, option positions, the US order list and (if M6 shows it is needed) the `US_OPTION` order list.

- `not_found_still_unknown` for an option intent requires that the option list read succeeded. A failed second read leaves the adapter untrusted.
- If one order appears in both lists it is de-duplicated only when every field is identical; otherwise it blocks.
- Own rows are checked against the intent on code, normalised side, quantity, price and type. A mismatch is today's "economics conflict" block.

**Cancel.** The state machine is unchanged (attempt numbers, `RETRY_ALLOWED` after two later sightings, at most five). The market is taken from the order record.

**Lifetime.** Unchanged. The close-of-day job cancels every working intent of this namespace regardless of instrument.

**Rebuild.** `runtime.reconcile` (line 762) copies the option keys when it rebuilds a lost adapter intent.

### 5.3 Gateway (`paper_gateway.py`)

The route is the same: runtime -> MainEngine -> BaseGateway -> the same adapter. The option request is `OrderRequest(symbol=contract symbol, exchange=SMART, direction LONG|SHORT for BUY|SELL, type LIMIT, offset OPEN|CLOSE, volume=contracts <= max_contracts, reference=client_id)` with extra exactly `{quote_at, as_of, limit_price, instrument:"OPTION", bid, ask}`. `Offset.NONE` keeps the stock route. The projection (line 250) becomes instrument-aware in the same change.

### 5.4 Desk (`desk.py`)

Option tickets reuse the whole ticket life cycle: `AWAITING_CONFIRMATION` -> `PENDING_SEND` -> `SENT`, the time limit after confirmation, the mode and account binding, same-day validity, the withdrawal race rule, and "this order already has an intent and is never sent twice". LIMIT only.

### 5.5 Modes

Unchanged.

- `ALERT_ONLY` records only.
- `CONFIRM_BEFORE_SEND` needs `ticket-confirm` on code-generated text. The text states the underlying, expiry, strike, right, contracts, x100, BUY TO OPEN / SELL TO CLOSE / SELL TO OPEN / BUY TO CLOSE, the limit, the premium in USD and the worst case.
- `AUTO_EXECUTE` runs the same checks with no person. Short opening in `AUTO_EXECUTE` additionally needs an explicit policy field.

### 5.6 Gates

No flag, environment variable or setting opens any of them.

- (a) The existing stock acceptance record.
- (b) `%LOCALAPPDATA%\TradingSystem\paper-acceptance-option.json`, written only by `paper-accept-option`, run by the account owner, for this account fingerprint.
- (c) A policy file with an options section.
- (d) For SELL+OPEN, a third record written only by the supervised short acceptance, and only after a fill, a sell-to-close and the short row shape have each been observed.

## 6 Risk rules

### 6.1 Policy file

`OptionPolicy` has NO defaults. Every field must be written by the user; otherwise the policy cannot be built and options are off. Any change alters `policy_id`.

| Field | Meaning |
| --- | --- |
| `allowed_underlyings` | Explicit list. Index roots are refused by code regardless. |
| `penny_increment_underlyings` | The subset the user states may be priced in 0.01 steps (set only after M9). Everything else uses 0.05 below 3.00 and 0.10 from 3.00. |
| `max_contracts_per_order` | At most the code ceiling of 100. |
| `max_open_contracts` | Limit on open contracts. |
| `max_working_orders` | Shared with stocks: every OPEN order occupies a slot. |
| `max_premium_per_order` | USD = price x 100 x contracts. |
| `max_total_premium_at_risk` | Total premium at risk. |
| `min_days_to_expiry`, `max_days_to_expiry` | The window for opening. |
| `no_open_within_days_of_expiry` | Must be >= 1 until expiry behaviour is measured: nothing is opened on expiry day. |
| `max_spread_fraction` | (ask - bid) / mid. |
| `min_bid` | Minimum bid to open. |
| `fee_reserve_per_contract` | The user's number, not a broker fee quote. |
| `short_modes` | A list drawn from `CASH_SECURED_PUT`, `COVERED_CALL`, `VERTICAL_SPREAD`. The user must write it. `[]` means no selling to open. |
| `max_short_contracts` | 0 is allowed. |
| `max_defined_risk_per_position`, `max_total_defined_risk` | Defined-risk limits. |
| `allowed_structures` | A list of multi-leg kinds. The user must write it. `[]` means no multi-leg. |
| `auto_short_open` | bool, read only in `AUTO_EXECUTE`. |

There is deliberately NO field that permits a naked short call, a short put that is not fully cash-secured or covered by a long put, a short straddle or strangle, or a net-short ratio spread. Even with `short_modes` written, SELL+OPEN stays refused in code until increment 7 and its supervised gate.

### 6.2 Rules applied before an intent is written

The desk branch AND the adapter must both pass.

1. **Effect-based limits.** Every OPEN is limited, whichever side. `policy.py:127` no longer returns early for SELL.
2. **Long options (BUY+OPEN).** Worst case = limit x 100 x qty + fee reserve. It must be <= `max_premium_per_order` and <= the ticket's own `max_notional`. Total premium at risk after it must be <= `max_total_premium_at_risk`. Real USD cash must cover it. Cash after it must be >= `cash_floor` x equity (the existing cash-floor rule, unchanged in meaning). The 20% single-name cap (`max_weight`) is not applied to option premium; the premium limits replace it. Stated honestly: "equity" is the broker's `total_asset`, and how the paper account marks options in it is unmeasured.
3. **Closing orders (SELL+CLOSE, BUY+CLOSE)** are never refused for size or value, only for ownership. This is the existing rule "a protective exit is never capped". A BUY+CLOSE still needs real cash.
4. **Selling to open** is allowed only as a locally proven defined-risk form, recorded in `collateral` in the same transaction as the intent:
   - `CASH_SECURED_PUT`: strike x 100 x qty is reserved from real cash, on top of the cash floor. Premium received is not counted toward the reserve. Reserved cash is invisible to every later check.
   - `COVERED_CALL`: this system itself owns, reconciled and unreserved, >= 100 x qty shares of the underlying. Those shares are then locked: no stock sell and no stock stop on them (`COVERING_A_SHORT_CALL`). Hand-held stock never counts. It is refused with `SHARES_MANAGED_BY_THE_STRATEGY` for symbols the momentum strategy manages, until the account owner decides otherwise.
   - `VERTICAL_SPREAD`: this system owns a filled, reconciled long contract of the same underlying, right and expiry for at least the same quantity. Max loss = strike width x 100 x qty, computed with credit = 0 until the short leg fills. It must be <= `max_defined_risk_per_position`.
   - The broker's max-qty answer is a second, advisory check only.
5. **Quote rules.** Bid and ask are both present and positive; ask >= bid; the spread is within `max_spread_fraction`; bid >= `min_bid` to open; the snapshot time is under 5 seconds old by the provider's own time, with the existing 1 second skew allowance. A BUY limit must be <= the ask rounded up one tick. A SELL limit must be >= the bid rounded down one tick. A bar close or a last-trade price is never the reference. Sanity band on every option quote: the underlying's own quote must be fresh, and the option mid must lie inside [max(0, S-K) - tolerance, S] for a call and [max(0, K-S) - tolerance, K] for a put. Outside the band is bad data and nothing is sent.
6. **Form.** Limit only; regular XNYS session only (also for ETF options that trade until 16:15); on the tick grid. Prices are never auto-adjusted.
7. **Expiry guard.** No OPEN inside `no_open_within_days_of_expiry` or outside the min/max window.
8. **Ownership.** The account quantity in the contract (and in anything used as cover) must equal what this system owns; else `FOREIGN_MIXED` and no order.
9. **Instrument filter.** An equity or ETF underlying on the allow-list; `STANDARD`; multiplier 100; present in a validated chain read of the same day; not an index root.
10. **Unchanged global rules.** One working order of this system at a time. An unknown submission blocks everything. Pause stops new orders only. Nothing is flattened automatically. Exposure totals are recomputed from the ledger at every send, never cached.

### 6.3 Warnings only

These are said in the confirm text, the status and the daily report. The system cannot enforce them.

- A closing order may not fill before expiry.
- Early assignment of a short American option can happen on any day (there is no dividend calendar).
- Pin risk and after-hours exercise.
- A half-built multi-leg.
- Whatever margin, liquidation, exercise or settlement the paper account simulates may differ from a real account.
- No greeks or implied volatility are used, so risk is worst-case by structure.

## 7 Expiry, exercise and assignment

Nothing about expiry, exercise or assignment in the paper account is measured. The design does not depend on any answer and never infers one silently.

1. **Avoidance.** Nothing is opened on or near expiry (`no_open_within_days_of_expiry` >= 1). The contract expiry comes from the chain row (`strike_time`) and must equal the code's YYMMDD; otherwise the contract is not tradable.
2. **Alarm, not action.** A held contract inside the guard window makes the status, the tickets and the daily close report each say in plain words: "<contract> expires in N trading days and is still held: close it with a ticket, or accept exercise/expiry". The system does NOT close it by itself. "Nothing is ever flattened automatically" stays, and `runtime.py:129-131` keeps refusing `flatten_before_close`. An automatic close-before-expiry (shorts bought back first, then longs sold, at marketable limits with a bounded reprice) is a NAMED FUTURE OPTION. It needs the account owner's explicit exception to that rule and is not in any increment below. Until the account owner answers, SELL+OPEN stays refused, because a short carried through expiry is the case the alarm cannot handle when the account owner is away.
3. **Detection.** Every reconcile compares, per contract and per underlying stock, the account's quantity with what this system owns. A system-owned short is checked on every monitor pass, not only at expiry (early assignment).
   - The option row is gone or reduced after its expiry date and the stock is unchanged -> candidate `EXPIRED_WORTHLESS`.
   - The option row is gone or reduced and the underlying stock changed by +/-100 x n in the matching direction -> candidate `EXERCISED` (long) or `ASSIGNED` (short).
   - Anything else -> `POSITION_DRIFT`.

   In every case an `option_events` row with status `SUSPECTED` is written first, and new option orders in that underlying are blocked. Other underlyings and stock closes are not blocked. Classification is pure code in `option_lifecycle.py`.
4. **Resolution** is an operator statement made after checking the app, modelled on the existing `resolve-missing`: `resolve-option-event <event_id> --as expired|exercised|assigned`. It sends nothing to the broker and is audited before and after. It sets the event to `OPERATOR_CONFIRMED`, adjusts `owned(contract)` and releases the collateral row. For `EXERCISED`/`ASSIGNED` it records a synthetic stock execution (source `option_exercise_or_assignment`, at the strike), so that delivered shares become system-owned, or delivered-away shares stop being owned. If the stock change does not match exactly (the account owner also traded the stock by hand), only the option leg can be confirmed and the stock stays foreign. A resulting NEGATIVE stock position is never adopted or traded: it blocks and alarms. Automatic classification is not implemented. It may be added per case only after a supervised observation shows that the paper account's behaviour is unambiguous.
5. **Zero bid.** A long option with zero bid near expiry cannot be sold. It is recorded as "left to expire, worth nothing at last quote". No 0.00 order is built.
6. **Shorts (from increment 7).** The cover (cash, shares or long leg) may not be released or sold while the short exists. A vertical whose short leg was assigned is no longer a vertical: the combo goes to `NEEDS_OPERATOR` with a plain description of what is now held.
7. **End of day, non-expiry.** The unchanged close job cancels own unfilled orders (stock and option), expires tickets and writes the report. Option positions are held overnight. The report gains a section listing open option positions with days to expiry, long/short and cover.
8. **Index options** (cash-settled, European) are out of scope and refused by the root list.

## 8 Multi-leg orders

**Refused by default.** No multi-leg can be recorded unless `OptionPolicy.allowed_structures` names the structure, and the code path does not exist before increment 8.

The simulated interface has no combo order. A structure is therefore a small state machine on top of ordinary single-leg limit intents. There is one invariant: at no moment may the account hold an uncovered short created by this system.

**Model.** A new pure module `trading_system/combos.py` (it imports `orders`): `ComboSpec(combo_id, structure, action OPEN|CLOSE, legs[{contract or stock, side, open_close, ratio}], quantity, net_limit, max_loss, on_leg_miss)`.

- Structures in v1: `VERTICAL_DEBIT`, `VERTICAL_CREDIT`, `STRADDLE_LONG`, `STRANGLE_LONG`, `IRON_CONDOR` (two credit verticals), `COVERED_CALL`, `PROTECTIVE_PUT`, `COLLAR`.
- Refused at construction: any ratio other than 1; more shorts than covering longs per right; mixed underlyings; calendars and diagonals (cover across expiries); short straddle or strangle.

**Leg order** is fixed by code, never by the user.

- OPEN: every long (protective) leg first. A short leg is sent only after its covering long leg is `FILLED_ALL` in a trusted reconcile, and the collateral row is written in the same transaction as the short leg's intent.
- CLOSE: every short leg is bought back first. Only when the short is confirmed zero (ledger and account) is the long sold. The cover is never sold "to get out".
- `IRON_CONDOR` = the put vertical, then the call vertical, each in that order.

**Each leg** is an ordinary intent. `client_id = 'L' + sha256(combo_id:leg_index:phase:attempt)[:40]`, so a restart can never produce a second order for a leg. Origin is `PLAN`. The payload carries `combo_id` and `leg_index`. It is journal-first, uses the same reconcile and the same close-of-day cancel. The existing one-working-order rule forces legs to be serial.

**Pricing without chasing.** Leg 1 is sent no worse than the touch. After it fills at p1, leg 2's limit is derived from `net_limit` and p1, rounded to the tick against the system. If the market does not give that price before the combo's time limit or the close window, leg 2 is NOT repriced. The combo becomes `INCOMPLETE_HOLDING` with a text that says, in substance: only the long leg(s) are now held; the maximum loss is the premium paid; the spread was not completed. Completing or unwinding is a new, separately confirmed ticket. Decision: there is no automatic UNWIND in v1, because selling the filled leg at a marketable limit is an automatic flatten of a kind the standing rules forbid. It is listed as a question for the account owner. The half-built combo is not resumed the next day.

**Partial fills.** Leg k+1 is sized to the filled quantity of leg k, after leg k is cancelled or complete. There are never more shorts than covering longs.

**Unknown outcome** on any leg -> combo `SUBMISSION_UNKNOWN`, a global block, and no further leg until reconciled.

**Confirmation.** One confirm for the whole combo (`combo-confirm <id>`). The text is deterministic and built only from fields. It is bound to `spec_sha256` and to mode/environment/account like a ticket, and is valid the same trading day. The text states every leg in order, the worst net price, the maximum loss (full width until the short fills), and in words that the structure is not atomic and may end half built. Each leg still passes every pre-send check at its own send time.

**States.** `AWAITING_CONFIRMATION` -> `WORKING_LEG_n` -> `COMPLETE`. Side exits: `ABORTED_NOTHING_FILLED`, `INCOMPLETE_HOLDING`, `SUBMISSION_UNKNOWN`, `NEEDS_OPERATOR`, `EXPIRED`, `SUPERSEDED`.

**Honest limit.** There is no atomic fill and no guaranteed net price. A four-leg condor needs four fill cycles and may end as one vertical. That outcome is defined-risk and is reported, not hidden.

## 9 Market data

### 9.1 Reader (increment 2)

A new class `_OptionQuoteReader` in `cli_marketdata.py`, with its own allow-list (section 5.1) and the same token rule as today: quote permission only. Any trade or account scope is refused before a process starts.

**`read_option_chain(underlying, start, end, runtime_dir)`** returns validated rows.

- Measured row fields: `code`, `expiration_cycle`, `lot_size`, `name`, `option_standard_type`, `option_type`, `stock_owner`, `strike_price`, `strike_time`.
- Every row must satisfy: the code parses with `parse_option_symbol` (as built: `OptionContract.parse` / `from_chain_row`) and agrees with `strike_price`, `strike_time`, `option_type` and `stock_owner`; `lot_size == 100`; `option_standard_type == 'STANDARD'`.
- A disagreeing row fails the WHOLE read. There is no partial chain.
- The result is stored as an immutable snapshot file with a sha256, like bars today. Accepted rows are inserted into `option_contracts`.
- Always request a narrow expiry window. 4394 rows for 30 days of SPY may approach `MAX_OUTPUT_BYTES` = 2 MiB (`cli_paper_read.py:30`). Narrow the window rather than raising the cap.

**`read_option_quotes(codes, as_of, runtime_dir)`** returns, per code, `{bid, ask, bid_size, ask_size, last, timestamp (update_time), multiplier, strike, right, observed_at, provenance}`.

- Measured `snapshot_list[0]` fields: `bid_price`, `ask_price`, `bid_vol`, `ask_vol`, `last_price`, `update_time` (Unix ms), `option_contract_multiplier`, `option_strike_price`, `option_type`, `option_open_interest`.
- Cross-checks on every read: `option_contract_multiplier == 100`; strike and type equal the parsed code.
- Refusals, each with its own static code: missing or non-positive bid/ask; ask < bid; `update_time` outside the regular session; age outside [-1 s, 5 s) at arrival; underlying quote not fresh; mid outside the sanity band.
- One code per call until M4.

`runtime.option_quote_provider(codes, as_of)` is the callable the desk uses. The stock `quote_provider` and `marketdata._symbols` are untouched.

**`option-check`** is a new read-only command, like `market-check`: `option-check --underlying SPY --start <date> --end <date> [--contract <code>]`. It prints counts, the expiries found, the rows that passed validation, the distinct `option_standard_type` / `lot_size` values, the response byte size, and for one contract the field KINDS of the snapshot plus the quote age. It has no account access, places no order and writes no journal intent. It is also the tool that records the unmeasured shapes.

### 9.2 Honest limits

- **Freshness.** The stock rule judges the last-trade time; most option contracts trade rarely. The design judges the snapshot's `update_time`. Whether that field moves when bid/ask moves or only on trades is NOT measured (the shapes were seen on a Saturday). If it only moves on trades, orders in quiet contracts are simply blocked; the rule is not weakened. Any alternative (a fresh underlying quote plus a bid/ask read within 5 s by arrival time) is a decision for the account owner.
- **Real-time or delayed option quotes** under this login: unmeasured. A delayed feed shows as constant staleness and blocks orders.
- **No greeks or implied volatility** in quote or snapshot. Contracts are selected by expiry window and strike distance from the underlying only. `option-data`, `option-iv-smile`, `option-strategy-analysis` and `option-zero-dte-contract` stay OFF the allow-list until their shapes are recorded. A delta rule is refused, not approximated.
- **Tick grid.** The paper account's enforced grid is unmeasured, and no penny-programme list exists in the measured data. Hence the conservative code grid plus a user-written penny list.
- **No option bars** are captured. The five-minute bar pipeline stays stock-only. There are no historical chains, so there is no option backtesting in this system.
- **Throughput.** Every quote is a separate CLI process plus a grant check. Snapshots per leg, two market lists and max-qty lengthen each pass. Expect more `NOT_SENT` outcomes near the close, by design.

## 10 Strategies

There are three layers, built in this order. Strategy logic never talks to the broker.

**A. Single-leg tickets (increments 5 and 7).** Long call and long put (BUY+OPEN, SELL+CLOSE). Covered call and cash-secured put (SELL+OPEN, BUY+CLOSE) once the short gate is open. Example:

```text
ticket --instrument OPTION --symbol SPY261130C475000 --side BUY --open-close OPEN --quantity 1 --type LIMIT --limit-price 2.35 --max-notional 300
```

**B. Structures (increment 8, `combos.py`).** Debit and credit verticals, long straddle and strangle, iron condor, protective put, collar, and covered call as a stock+option pair. Each has a code-computed max loss and a fixed leg order. Commands: `combo`, `combo-confirm`, `combo-cancel`, `combos`. Not offered: naked short calls or puts, short straddles or strangles, ratio and back spreads, calendars and diagonals, anything on index options, 0DTE.

**C. Rule strategies (increment 10).** Separate from Signal v1: `specs/option_signal.schema.json` (`'urn:trading-system:option-signal:1'`) and `option_signals.OptionDecision`.

- Fields: `strategy_id`, `strategy_version`, `decision_id` (a hash of stable content), `underlying`, `bar_end`, `available_at`, `decision_at`, `expires_at`, `data_sha256`, `chain_sha256`, `structure`, `action` `OPEN|CLOSE|NONE`, legs as selection RULES, units bounded by policy, and a claimed `max_loss_usd`. The executor recomputes the max loss; a mismatch refuses. The time rules are the same as Signal v1.
- Leg selection rules: the right; an expiry rule "first expiry >= N days"; a strike rule "nearest strike to spot x (1 +/- k)" or "n strikes out of the money".
- Contract: a pure function `decide(context) -> OptionDecision | None`. The context is the completed underlying bars, the validated chain, the current option quotes, this system's own option positions, and the `OptionPolicy`.
- A pure selector resolves rules to contracts from a stored chain snapshot, with deterministic tie-breaks. The result is frozen into the combo or ticket and is only re-validated, never re-selected, at send time.
- The runtime turns a decision into a combo or single ticket with origin `SIGNAL` and sends it through the SAME path under the same three modes. Risk is re-checked at send. A decision is a target, never an authorization. A decision made under an old `policy_id` is never sent under a new one.
- The strategy registry replaces the hard-coded `STRATEGY_ID` check (`runtime.py:127`) only here. `rth_momentum6` keeps its id, version hash and behaviour.
- Candidates, named only as examples of the contract and not as performance claims: a "momentum long call" or debit vertical driven by the existing `rth_momentum6` score; a covered-call overlay; a cash-secured put entry at a user-set discount; a protective put. Choosing the first strategy is the account owner's decision.

**D. Option stops (increment 9).** The trigger source is the UNDERLYING's last price ("close this call if SPY trades below 580"), reusing the proven stock trigger path. The child is an option LIMIT built from the option's bid/ask at fire time, never a market order. A trigger on the option's own bid/ask is enabled only after M2 supports a freshness rule.

**E. Not built.** Naked or undefined-risk shorts, 0DTE, index options, delta-hedging, anything that needs greeks, option backtesting, LIVE. The Alpha Lab options research (GEX, max pain) is marked `execution_eligible=false` in that project's own rules and is not wired to this executor.

## 11 Stock-only assumptions in today's code

The review read `orders.py`, `policy.py` and `cli_paper_exec.py` in full, and the cited ranges of `veighna_bridge.py`, `paper_gateway.py`, `desk.py`, `runtime.py`, `cli_marketdata.py`, `cli_paper_read.py`, `signals.py`, `triggers.py`, `cli.py`, `specs/signal.schema.json` and `tests/test_space_demo.py`. Line numbers are those of the code on 2026-11-28. Files under `trading_system/` are shown without the folder.

Rows marked † are adjusted for decision 1 (the contract model lives in `options.py`); this is a change from the synthesized design.

| File | Line | What it assumes | The change |
| --- | --- | --- | --- |
| `orders.py` | 13 | Module contract text: "Long only: BUY opens, SELL closes. Whole shares. DAY only". | Reword: equities unchanged; options carry an explicit `open_close` and quantity means contracts. |
| `orders.py` | 31 | `MAX_QUANTITY = 10_000` and `MAX_NOTIONAL = 1,000,000` (line 32) are share-scale ceilings; 10,000 contracts would be 1,000,000 shares of exposure. | Add `MAX_CONTRACTS = 100` as a separate hard code ceiling for OPTION specs, independent of policy. |
| `orders.py` † | 39 | `_SYMBOL = [A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?`: at most 10 characters before an optional suffix, so an option symbol (>= 11 characters, no dot) is refused only by length. The same regex is copied at `policy.py:32`, `veighna_bridge.py:32`, `signals.py:29`, `cli_paper_exec.py:62`, `cli_marketdata.py:43`, `cli_paper_read.py:32`. | Keep as the EQUITY pattern everywhere. The option pattern is chosen by `instrument_type`. The synthesized design added `_OPTION_SYMBOL = ([A-Z]{1,6})([0-9]{6})([CP])([1-9][0-9]{2,7})` to `orders.py`; the pattern now lives in `options.py` (`OptionContract.parse`). Test that the two patterns can never both match. |
| `orders.py` | 65 | `tick_size()`: US equity rule (0.01 at/above 1 USD, else 0.0001); `parse_price` (line 78) uses it for every price. | Keep for equities. Add `option_tick_size(price, penny)`: penny -> 0.01; else 0.05 below 3.00 and 0.10 from 3.00. `parse_price` takes the tick function. |
| `orders.py` | 111 | `quantity` is an int 1..`MAX_QUANTITY` with no unit (shares by convention). | For OPTION: contracts, 1..`MAX_CONTRACTS`; read-only property `multiplier` (1 or 100). |
| `orders.py` | 153 | Cap only for BUY: `if self.side == "BUY": ... known * self.quantity > cap` (lines 149-156, comment "A SELL only closes a position, so it is never capped"); no multiplier. | Cap every OPEN (either side) with price x quantity x multiplier; only CLOSE is uncapped. For SELL+OPEN the capped figure is the defined-risk amount checked in `OptionPolicy`. |
| `orders.py` | 157 | MARKET allowed in RTH; STOP/TRAILING_STOP imply a MARKET child (lines 157-162). | For OPTION: `order_type` must be LIMIT and session RTH in the first increments (`OPTION_ORDER_TYPE_NOT_AVAILABLE`, `OPTION_SESSION_RTH_ONLY`). |
| `orders.py` | 165 | `position_effect` property derives OPEN from BUY and CLOSE from SELL. | New field `open_close: str \| None = None`. The property returns it when set, else the old derivation. Required for OPTION, forbidden for EQUITY. |
| `orders.py` | 177 | `economics()`/`spec_id()` (lines 177-193) iterate over every dataclass field, so any new field changes every existing spec_id. | Skip `instrument_type` and `open_close` when they hold the equity defaults; golden test that existing equity spec_ids are byte-identical. |
| `orders.py` | 195 | `check_notional()`: worst * quantity, BUY only (lines 202-205). | worst * quantity * multiplier; applies when `position_effect` is OPEN and side is BUY; SELL+OPEN is checked by `OptionPolicy`. |
| `orders.py` | 207 | `describe()`: side, bare quantity, symbol; no unit, no contract terms, no open/close. | For OPTION append underlying, expiry, strike, right, "x100", "TO OPEN"/"TO CLOSE" and worst-case USD. Equity text stays byte-identical. |
| `triggers.py` | 59 | `_on_tick` rounds trigger levels on the equity tick; `evaluate()` (line 100) takes one last-trade price of the order's own symbol with `MAX_QUOTE_AGE_SECONDS = 5` (line 26). | Unchanged until increment 9; option tickets refuse trigger types with `OPTION_TRIGGERS_NOT_AVAILABLE_YET`. |
| `triggers.py` | 81 | `child_order()` copies symbol/side/quantity/max_notional only (line 86) and builds a MARKET child for STOP/TRAILING_STOP (line 89). | In increment 9: copy `instrument_type`, force `open_close=CLOSE` (a stop never opens), option child is always LIMIT. |
| `policy.py` | 32 | `_REPORT_SYMBOL` accepts stock symbols only (used at line 196); report text hard-codes '股' (line 209). | Accept either pattern; the row gains an optional unit ('股' default, '张合约') and a readable contract name. |
| `policy.py` | 55 | `order_quantity` = "How many shares the strategy holds when it is in"; `max_quantity_per_order` / `max_notional_per_order` are share limits. | Unchanged for stocks. Option limits live in a separate `OptionPolicy` block. |
| `policy.py` | 81 | `allow_short=True` raises `SHORT_SELLING_NOT_IMPLEMENTED` (lines 81-83). | Keep exactly: it is the STOCK short switch. Option short opening is governed only by `OptionPolicy.short_modes`. |
| `policy.py` | 127 | `check_order()`: `if spec.side == "SELL": return spec` - every SELL skips near-close, quantity, notional and working-order limits (lines 129-138). | MOST DANGEROUS LINE. Branch on `spec.position_effect`: CLOSE returns early, OPEN (either side) is limited. Equity behaviour is identical because an equity SELL is always CLOSE. Lands in increment 1 with its own test. |
| `policy.py` | 163 | `stop_child_order()` quantises with the equity tick and a bps band around the trigger level. | Unchanged until increment 9; then option children use the option tick and an absolute band (bps of a 0.30 premium is below one tick). |
| `veighna_bridge.py` | 55 | `_symbol()`: "Only uppercase US stock/ETF ticker symbols are accepted" (regex at line 32); shared by runtime, gateway and adapters. | Keep. Add `_instrument_symbol(value, instrument)` used only on option paths. |
| `veighna_bridge.py` | 608 | Unknown-intent matching requires row code == 'US.'+payload['symbol'], side, qty, price; `process_order_snapshot` repeats the code check at line 725. | Works unchanged if the option row code is 'US.'+contract symbol; whether option order rows carry that exact code is a measurement. An option intent may bind only to a row from the list that was measured to hold option orders. |
| `veighna_bridge.py` | 643 | `submit_limit`: stock symbol, integer quantity, price >= 0.01; "short selling is not supported" (645); payload is exactly {symbol, side, quantity, price} (646). | Stock path unchanged. Extract lines 673-701 (save intent, RPC, unknown handling, bind order) into `_commit_and_send(client_id, payload, place_kwargs)` with no behaviour change; the option entry point reuses it. |
| `veighna_bridge.py` | 658 | Budget check `side == "BUY" and quantity*price > max_order_notional`: BUY only, no multiplier; cash check quantity*price at 665. | Stock path unchanged; the option path uses quantity*price*100 and applies to every OPEN. |
| `veighna_bridge.py` | 660 | Any non-terminal own order blocks a new submission (single working order). | Keep. Sequential multi-leg is built on it. |
| `veighna_bridge.py` | 668 | A SELL requires exactly one position row 'US.'+symbol with `can_sell_qty` >= quantity ("no short sale is permitted", lines 668-672). | Stock path unchanged. Option path: four cases by side+effect (section 5.2). |
| `veighna_bridge.py` | 737 | notional = quantity*average with no multiplier; derived execution rows carry symbol/side/quantity/price only (747-751). | Copy instrument, multiplier and effect from the order record onto option executions; keep the per-unit price as reported; cash effect = quantity x price x multiplier (the units of `avg_fill_price` are unmeasured). |
| `veighna_bridge.py` | 809 | `restore_state` refuses any state whose schema != 1 (export at 803); `paper_gateway.py:193` does the same. | Keep schema 1; all option additions are optional keys. No state migration. |
| `cli_paper_exec.py` | 62 | `_CODE` allows only US.<stock ticker>; `_QUANTITY` up to 99,999 (63); `_PRICE` up to 4 decimals (64). | Add `_OPTION_CODE = US\.[A-Z]{1,6}[0-9]{6}[CP][1-9][0-9]{2,7}`, `_CONTRACTS = [1-9][0-9]{0,2}`, `_OPTION_PRICE = [0-9]{1,5}(\.[0-9]{1,2})?`. |
| `cli_paper_exec.py` | 86 | One acceptance record (`paper-acceptance.json`, schema 1, checked at 120-124) opens the whole factory; `ACCEPTANCE_SYMBOLS` and the acceptance order are a 1-share 1.00 USD stock buy (143, 771). | Unchanged. Options need a SEPARATE file `paper-acceptance-option.json` written only by `paper-accept-option`; a third record for short opening. The stock record never enables options. |
| `cli_paper_exec.py` | 164 | `wire_price()` validates with the stock price rule (`rest_paper._price`, minimum 0.0001), so sub-cent steps would pass for an option under 1 USD. | The option path validates with `option_tick_size` and `_OPTION_PRICE` before any intent is saved. |
| `cli_paper_exec.py` | 184 | `_ExecReader._permitted`: write shapes fixed to the tail ('--account', id, '--market', 'US'), 17 args for buy/sell and 8 for cancel, codes matched by `_CODE`. | Add exactly two more shapes with '--market','US_OPTION' and `_OPTION_CODE`/`_CONTRACTS`/`_OPTION_PRICE`. modify, place, --type market, EXTENDED, history stay unbuildable. |
| `cli_paper_exec.py` | 263 | `position_list_query` reads '--market US' only and drops every row that is not a plain long stock (qty >= 0, pstn_type in (None, 0), stock symbol), counting it in `ignored_positions` (lines 268-282). | UNCHANGED. Add a separate `option_position_list_query()`; an unparseable row for a contract this system has traded blocks instead of being ignored. |
| `cli_paper_exec.py` | 300 | `order_row`: symbol must pass the stock `_symbol()`; side int must be 1 or 2; order_type 1 or 3 (lines 300-305). | Symbol by instrument pattern. Side codes for sell-to-open / buy-to-close are unmeasured (`paper_oauth_read.py:53` knows 3=SELL_SHORT, 4=BUY_TO_COVER): until measured an unknown side on an own row keeps blocking as today; `side_raw` is kept. |
| `cli_paper_exec.py` | 328 | `order_list_query` reads only 'sim order list --market US'. | When options are enabled also read '--market US_OPTION', unless measurement shows the US list already holds option orders; "not found" may only be declared after every relevant list was read successfully. |
| `cli_paper_exec.py` | 363 | `place_order` builds 'sim order buy\|sell <code> <qty> ... --market US --type limit --price p --session RTH --text remark'. | The market is chosen from the instrument (US or US_OPTION); nothing else varies. |
| `cli_paper_exec.py` | 379 | Cancel is always sent with '--market US'. | Use the market recorded on the order record. Which value an option cancel needs is unmeasured; only the measured one is allow-listed. |
| `cli_paper_exec.py` | 439 | `owned_quantity()`: sum of own fills, BUY +, SELL -, per symbol, assumed >= 0; class docstring (410) "Whole shares, long only". | Formula unchanged plus `option_events` adjustments; for an option contract the result may be negative (a system-owned short). |
| `cli_paper_exec.py` | 461 | A SELL above `owned_quantity` is refused ("manual positions are never sold"). | Unchanged for stocks. Options: SELL+CLOSE <= owned; BUY+CLOSE <= -owned; any option order requires account quantity in that contract == owned. |
| `cli_paper_exec.py` | 567 | `process_order_snapshot` conflicts when the row's trd_side/qty/order_type/price differ from the intent (567-573). | Keep; compare normalised BUY/SELL so a SELL_SHORT row can match a SELL intent once that code is measured. |
| `cli_paper_read.py` | 63 | `_allowed()`: five read commands; positions and order list only with ('--market','US') (line 69). `MAX_OUTPUT_BYTES` = 2 MiB (line 30). | `paper-discover` unchanged. The exec reader's own `_permitted` additionally allows the same two reads with US_OPTION and the exact max-qty read shape. |
| `cli_paper_read.py` | 33 | `_OPTION = (?:US\.)?[A-Z][A-Z0-9.]{0,63}` is a loose placeholder pattern. | Replace its use with the strict option pattern; discovery output adds counts of option rows, short rows and unparseable rows. |
| `cli_marketdata.py` | 43 | `_CODE` stock only; `_QuoteReader._permitted` (52-59) allows only 'auth status', 5-minute kline and quote on stock codes. | New `_OptionQuoteReader` with its own allow-list: exact 'option chain' and 'snapshot' shapes on validated codes. |
| `cli_marketdata.py` | 265 | Quote = last trade: `data_time` must be inside RTH and < 5 s old (269, 276); buy_price = sell_price = last, bid/ask None (281-282). | Stock path unchanged. New `read_option_quotes()` returns bid, ask, sizes and the snapshot's `update_time`; the reference is the ask to buy and the bid to sell, never last. |
| `paper_gateway.py` | 44 | `max_shares` 1..10,000, "whole number of shares"; >1 only on the CLI backend (47-53). | Add `max_contracts=0` (0 = options off; >0 only for `CLI_sim_trade` and only when the option acceptance record exists). |
| `paper_gateway.py` | 136 | `send_order` accepts only SMART + LIMIT + `Offset.NONE` + volume <= max_shares, extra keys exactly {quote_at, as_of, limit_price}, then `adapter.submit_limit` with `_symbol` (136-151); `submit_limit` (201-212) has minimum price 0.01. | Second accepted shape: `Offset.OPEN` or `CLOSE` with extra keys exactly {quote_at, as_of, limit_price, instrument, bid, ask}, volume <= max_contracts, routed to `adapter.submit_option_limit`. `Offset.NONE` keeps today's route; mixed shapes are refused. |
| `paper_gateway.py` | 250 | `_projection_plan` normalises every durable intent with the stock `_symbol()` and raises otherwise, which sets `projection_failed` and blocks all orders. | Choose the symbol check from `payload.get('instrument','EQUITY')` and carry effect; must ship in the SAME change as the adapter write path or the first option intent freezes the system. |
| `desk.py` | 45 | `_SPEC_FIELDS`: ticket fields have no instrument or open/close. | Add `instrument_type` and `open_close` (optional; absent = equity, so stored tickets still load). |
| `desk.py` | 110 | Ticket quantity checked against `max_quantity_per_order` as shares; BUY on a strategy-managed symbol refused, SELL always allowed (113-116). | Option tickets use `OptionPolicy.max_contracts_per_order`; the managed-symbol rule keys on effect OPEN. |
| `desk.py` | 225 | `_working_buys` counts only side == BUY as new exposure (227-229, used again at 426). | Count by position effect OPEN so a sell-to-open occupies a working-order slot. |
| `desk.py` | 297 | `_quote()`: one last-trade price from `rt.quote_provider` for a stock symbol. | For option specs call `rt.option_quote_provider`; the reference is the ask for BUY and the bid for SELL. |
| `desk.py` | 446 | SELL limited to `adapter.owned_quantity(symbol)` (446-450); BUY cash check limit * quantity (452-455); limit below 0.01 refused (430). | Effect-based ownership check; cash and collateral checks with the multiplier; BUY+CLOSE also needs cash. |
| `desk.py` | 458 | Intent economics: symbol, side, quantity, price, quote_at, namespace, origin, ticket_id only; positional `INSERT INTO intents` at 468. | For options add instrument, effect, multiplier, underlying, expiry, right, strike, market, bid, ask to the JSON payload. No new column. |
| `runtime.py` | 80 | `max_weight` 0.2, `cash_floor` 0.2, `max_order_notional` <= 1000 validated as stock-portfolio numbers (80-82, 111-113); symbols are 1..12 stock tickers (104-107). | Unchanged for the stock strategy. Options never use `max_weight`; the cash floor is reused as-is after premium paid and collateral reserved. |
| `runtime.py` | 127 | Policy must be for `STRATEGY_ID` 'rth_momentum6' (line 33); `flatten_before_close` is refused (129-131); `order_quantity` is shares. | Unchanged until increment 10, which replaces the id check with a registry; the flatten refusal stays unless the account owner approves an expiry exception. |
| `runtime.py` | 524 | Signal check: `target_quantity` must equal `int(target_weight > 0)`. | Unchanged; option decisions never pass through `_dispatch`. |
| `runtime.py` | 542 | Ownership = net bought shares per configured symbol from executions (542-550); position lookup 'US.'+symbol and "only known whole-share long positions bought by this system" with owned == held (563-571). | Unchanged for stocks. The same "account position must equal what this system owns" rule is applied per option contract, signed. In increment 7 `_dispatch` must also respect shares reserved as covered-call collateral. |
| `runtime.py` | 586 | delta*price vs `max_order_notional`, BUY only; fee reserve max(1 USD, 1%) (591); 20% equity cap target*price > max_weight*equity and cash floor (594-595). | Unchanged. Option equivalents live in `OptionPolicy` and the desk option branch. |
| `runtime.py` | 762 | `reconcile()` rebuilds a lost adapter intent payload as exactly {symbol, side, quantity, price} (762-765). | Copy the option keys when `economics.get('instrument') == 'OPTION'`; otherwise an unknown option submission could never match its broker row and would block for ever. |
| `runtime.py` | 864 | Close report rows hard-code `STRATEGY_ID` and stock symbol/quantity. | The row carries the unit and a readable contract name; the strategy id comes from the intent payload origin. |
| `signals.py` | 105 | `target_quantity` must be 0 or 1; `target_unit` 'shares' (115, 135, 143); symbol a US equity (87); weights non-negative, unlevered (172-173). | UNCHANGED. New module `option_signals.py` with its own schema file. |
| `specs/signal.schema.json` | 26 | `target_quantity` enum [0,1], `target_unit` const 'shares' (27), stock symbol pattern (14). | Unchanged; `specs/option_signal.schema.json` is added beside it. |
| `cli.py` | 43 | ticket arguments are --symbol/--side/--quantity/--type (43-46); the gateway is built with `max_shares` from policy (196). | Add `--instrument EQUITY\|OPTION` (default EQUITY) and `--open-close`; new commands `option-check`, `paper-accept-option`, `resolve-option-event` and later the combo commands; pass `max_contracts`. |
| `tests/test_space_demo.py` † | 33 | The public demo manifest is exactly {`orders.py`, `triggers.py`, `policy.py`}; these files are mirrored into the public demo. | The synthesized design said `orders.py` and `policy.py` must not import a new module. Changed: when `orders.py` starts importing `options.py`, `options.py` is added to the copied modules and the hash manifest in `scripts/build_space.py`, `tests/test_space_demo.py` and `hf_space/app.js`. Regenerate the local copy after editing; republishing the Space is a separate decision of the account owner. |

## 12 Increments

Each increment is accepted in two parts: offline tests, and (where there is one) a supervised step on the real paper account. Every real order is run by the account owner, never by an assistant.

In every increment, the existing tests of the touched areas must pass unchanged. The test names quoted in the three source designs were not verified by the review and must be checked by the implementer.

Cells marked † are adjusted for decision 1; this is a change from the synthesized design. The file lists are quoted as the synthesized design gave them; since 2026-11-28 every public document exists in both languages (see [VALIDATION.md](VALIDATION.md)), so the specification and validation updates apply to both.

| Increment | Scope | Offline tests | Supervised real-paper step that accepts it |
| --- | --- | --- | --- |
| **1. Pure option model and the user's option limits (no broker call)** | † Contract model: `OptionContract` with parse and code in `options.py` (written), plus the index-root refusal. `orders.py`: `option_tick_size`, `OrderSpec.instrument_type` and `open_close` with validation, `MAX_CONTRACTS`, multiplier-aware cap and `check_notional`, LIMIT+RTH only for OPTION, `economics()` omitting equity defaults, option text in `describe()`. `policy.py`: `check_order` branches on `position_effect` instead of side (line 127); `OptionPolicy` dataclass with no defaults (`short_modes` and `allowed_structures` must be written, `[]` = refused); `StrategyPolicy.options` optional and omitted from `to_dict` when None; `OptionPolicy.check_order` refuses every SELL+OPEN and every structure in this increment; report rows with unit. No runtime, desk, adapter or CLI change: nothing can reach a broker. **Files:** † `trading_system/options.py`, `trading_system/orders.py`, `trading_system/policy.py`; new `tests/test_option_orders.py`, `tests/test_option_policy.py`; the local demo copies regenerated by the project's build script, with `options.py` added to the copied modules and hash manifest (`scripts/build_space.py`, `tests/test_space_demo.py`, `hf_space/app.js`) once `orders.py` imports it (publishing stays a separate decision of the account owner); `SPEC.zh-CN.md` new section '期权（模型已写，未接入券商）'. | Existing tests for orders, policy, desk, triggers and the space demo must pass unchanged († except the demo manifest test, which changes when `options.py` joins the copied modules). New: round trip of the measured code `SPY261130C475000` <-> (SPY, 2026-11-30, C, 475); non-padded strikes (0.5 -> 500, 475 -> 475000, 1234.5 -> 1234500); invalid date, 7-letter root, digit in root, leading-zero strike and index roots refused; generated samples show the stock and option patterns never both match; OPTION spec without `open_close` refused, EQUITY spec with `open_close` refused; golden spec_id values of equity specs computed BEFORE the change are unchanged; BUY+OPEN cap uses x100; SELL+OPEN is limited by `check_order` while SELL+CLOSE is not; equity SELL behaviour identical; `policy_id` of a policy without options unchanged; `OptionPolicy` missing any field cannot be built; off-grid prices refused (2.37 non-penny, 3.05 on the conservative grid) and 2.37 accepted for a penny underlying; MARKET or EXTENDED option spec refused. | None. Pure code. |
| **2. Read-only option chain and quote reader** | `cli_marketdata.py`: `_OptionQuoteReader` allow-list (option chain, snapshot, underlying quote), `read_option_chain` and `read_option_quotes` with every cross-check, `option_contracts` table, chain snapshot file with sha256. `cli.py`: read-only command `option-check`. runtime: `option_quote_provider` wiring only. No account command, no write shape. **Files:** `trading_system/cli_marketdata.py`, `trading_system/cli.py`, `trading_system/runtime.py` (provider attribute and `option_contracts` table only); new `tests/test_cli_option_marketdata.py`; `docs/VALIDATION.zh-CN.md`; `SPEC.zh-CN.md`. | Existing market-data, CLI-read and wiring tests unchanged. New, with a fake runner fed the measured JSON shapes: a chain row whose code disagrees with `strike_price` / `strike_time` / `option_type` / `stock_owner` fails the whole read; `lot_size` != 100 or non-STANDARD refused; a snapshot with missing bid, ask < bid, multiplier != 100, strike mismatch, stale, future or out-of-session `update_time` each refused with its own code; a stale underlying refuses the option quote; mid outside the sanity band refused; every argv outside the allow-list (option code on kline, extra flag, leading hyphen, chain without `--filter-standard`, two codes on snapshot) is `CLI_COMMAND_REFUSED` before a process starts; a token with trade scope reads nothing; oversized output refused; `option-check` output contains no account identifier. | No order. The account owner runs `option-check` once with the market closed and once during a regular session. It records field kinds and answers M1-M4 and M18. Nothing is gated on it except the assumptions of later increments. |
| **3. Option account reads and the option write shape, offline only** | `veighna_bridge.py`: extract `_commit_and_send` with no behaviour change (first, on its own). `cli_paper_exec.py`: US_OPTION position / order-list / max-qty reads in the exec reader, `option_position_list_query`, option-aware `order_row`, merged order lists, the two US_OPTION write shapes, `submit_option_limit` for BUY+OPEN and SELL+CLOSE only (SELL+OPEN and BUY+CLOSE raise `NotSentError` "not available yet"), market-aware cancel, signed `owned_quantity`, option acceptance record helpers. `paper_gateway.py`: `max_contracts`, `Offset.OPEN/CLOSE` route, instrument-aware projection. `runtime.py` line 762: carry option keys when rebuilding an unknown intent. The factory keeps options OFF unless the option acceptance record exists, so nothing here can reach the broker yet. **Files:** `trading_system/veighna_bridge.py`, `trading_system/cli_paper_exec.py`, `trading_system/cli_paper_read.py` (discovery counts, strict option pattern), `trading_system/paper_gateway.py`, `trading_system/runtime.py` (reconcile payload rebuild only); new `tests/test_cli_option_exec.py`, `tests/test_option_gateway.py`. | Every existing adapter, REST, gateway, cancel and runtime test passes unchanged after the pure extraction, before any option code is added. New with a fake runner: the exact argv of an option buy, sell and cancel, and fuzz showing no other argv is constructible (market type, other session, extra flag, stock code with US_OPTION, option code with US); the intent is persisted before the process starts (the runner asserts the saved state); timeout / non-zero exit / unreadable answer -> `SUBMISSION_UNKNOWN` and every later stock AND option order refused; never-started -> `NOT_SENT`; the same client_id never starts a second process; an unknown option intent binds only to a unique row with matching remark, code, quantity and price, and is not declared "not found" when the option list read failed; a foreign option order and a hand-held option position are counted and untouched; an unparseable row for a traded contract blocks; SELL+CLOSE above owned refused; BUY+OPEN refused when the account holds the contract but the system does not (`FOREIGN_MIXED`); SELL+OPEN refused before any intent; options refused without the option acceptance record even with the stock record present; the gateway refuses `Offset.OPEN` with stock extras and `Offset.NONE` with option extras; the OMS projection of an option intent round-trips; a journal and adapter state created by the current version still open. | No order. The account owner runs the extended read-only `paper-discover` once to answer M5 and M6 (where option rows are listed, the code prefix, the max-qty shape and units). The write shape is exercised only against a fake process. |
| **4. Supervised option acceptance: the first real paper option order** | New command `paper-accept-option --underlying SPY\|QQQ`, run by the account owner. It reads the chain 7-45 days out, picks the call nearest the money, reads its snapshot and requires bid >= 1.00 (so a 0.05 limit buy cannot be marketable), infers from max-qty that quantity 1 is one contract, then places ONE order: BUY 1 contract, limit 0.05, RTH, remark = client id; reads it back; cancels; waits for the final state. Worst case if it filled anyway: 5 USD of paper money. Output: yes/no checks and field kinds only, including which market value the list and the cancel needed and the raw side/type/session/duration kinds. On any failure: one cleanup cancel and a by-hand warning, as in `paper-accept`. Writes `paper-acceptance-option.json` only when every check passed and the order is confirmed cancelled. **Files:** `trading_system/cli_paper_exec.py` (`supervised_option_acceptance`, option record), `trading_system/cli.py`, `tests/test_cli_option_exec.py`, `docs/VALIDATION.zh-CN.md`, `SPEC.zh-CN.md`. | Fake-runner versions of every branch the stock acceptance already has: pass -> record written for that account fingerprint; any failed check -> no record; bid < 1.00 -> nothing sent; record folder not writable -> nothing sent; interrupted after send -> cleanup cancel attempted and warning present; unexpected fill -> warning and no record; a record for another account does not open the gate; the stock record alone does not enable options. Existing acceptance tests unchanged. | THE milestone. Run by the account owner (never by an assistant), during a regular session; a closed-market rejection is itself a recorded measurement (M8). Covers: option limit buy accepted, listed once with the remark echoed, quantity 1 = one contract, cancelled. Does NOT cover: fills, selling, position rows, shorts, expiry. |
| **5. Long-option tickets end to end** | `desk.py` option branch (new fields, option quote, multiplier cash check, effect-based ownership, LIMIT only), working-order count by effect, `OptionPolicy` enforcement, the expiry guard and its lines in status and the daily report, close-of-day cancel and report covering option intents ('张合约'), `ticket --instrument OPTION --open-close`. BUY+OPEN and SELL+CLOSE only. **Files:** `trading_system/desk.py`, `trading_system/runtime.py`, `trading_system/cli.py`, `trading_system/policy.py` (report); new `tests/test_option_desk.py`; new cases appended to the runtime integration tests. | Existing desk, runtime and integration tests unchanged. New: an option ticket without an options policy section refused; an `ALERT_ONLY` ticket never confirmable; the confirm text contains contract terms, "TO OPEN"/"TO CLOSE" and worst-case USD; premium over `max_premium_per_order`, spread too wide, stale snapshot, expiry inside the guard, underlying not allow-listed, `FOREIGN_MIXED` each refused with its own reason and no intent row; the intent row exists before the fake CLI is invoked; sell-to-close limited to system-owned contracts; an option ticket waits while a stock order of this system is working; unknown outcome shown as "may be at the broker" and blocks stock orders too; fill derived from cumulative quantity with x100 in cash and exposure; the close job cancels a working option order and reports it; a mode or account change supersedes a confirmed option ticket. | Supervised fill, run by the account owner through the normal ticket path in `CONFIRM_BEFORE_SEND`: buy 1 cheap liquid contract (premium under the account owner's cap) with a limit at the ask, then sell to close at the bid. Records M10: `cum_qty` and `avg_fill_price` units, the long option position row, the cash/hold/`total_asset` change, any fee. The account owner also places unfillable, cancelled orders for the tick measurement M9. |
| **6. Expiry, exercise and assignment detection** | `option_events` table, pure classification of observed differences, drift detection in reconcile (option row vs owned, underlying stock vs owned), blocking by underlying, `resolve-option-event`, synthetic stock execution for exercise/assignment, alarm lines in status and the daily report. No automatic close. **Files:** new `trading_system/option_lifecycle.py`; `trading_system/cli_paper_exec.py`, `trading_system/runtime.py`, `trading_system/cli.py`; new `tests/test_option_lifecycle.py`. | A vanished option row with unchanged stock -> `SUSPECTED` `EXPIRED_WORTHLESS`, new option orders in that underlying blocked, other underlyings not; a vanished row with +100 shares -> `SUSPECTED` `EXERCISED`; nothing is booked without the operator statement; resolution adjusts the owned quantity, is audited before and after, starts no process; a stock change that does not match exactly cannot be adopted; negative stock never adopted; a resolved contract that reappears blocks again; a hand stock change without any option event is still not owned. | Supervised observation only (M12): the account owner deliberately holds one cheap long contract through its expiry in the paper account, once out of the money and once in the money if affordable, and records what positions, funds and order lists show the next morning. Classification stays manual until then. |
| **7. Selling to open: covered call and cash-secured put** | PRECONDITION: the account owner has answered the expiry question. `collateral` table; SELL+OPEN and BUY+CLOSE in `submit_option_limit` and the desk; `CASH_SECURED_PUT` and `COVERED_CALL` proofs; cover lock enforced in desk stock tickets and in `runtime._dispatch`; advisory max-qty read; short gate record; short row handling exactly as measured. **Files:** `trading_system/cli_paper_exec.py`, `trading_system/desk.py`, `trading_system/runtime.py` (`_dispatch` reads collateral), `trading_system/policy.py`, `trading_system/cli.py` (`paper-accept-option-short`); new `tests/test_option_short.py`. | SELL+OPEN refused when: `short_modes` is `[]`; no short gate record; cash after the reserve is below the floor (with buying power present in the fixture and ignored); the system does not own 100 x qty unreserved shares; the shares are hand-held; the account owner holds the contract long by hand; the broker's `max_sell_short_qty` is 0. Naked call and uncovered put refused under every policy. Collateral row and intent commit in one transaction; reserved cash is invisible to later buys; reserved shares cannot be sold by a stock ticket, a stock stop or the stock strategy; cover cannot be used twice; BUY+CLOSE limited to the system's own short; collateral released only after the short is flat and reconciled; no order crosses zero; the existing `allow_short` stock test still passes unchanged. | `paper-accept-option-short`, run by the account owner: SELL 1 call at a limit several times its ask (cannot fill) with 100 system-owned shares held; read back (records the side code); cancel. Then one supervised filled covered call and one cash-secured put, each bought back through tickets, to record M11 and M14. Each is a separate step run by the account owner; the short gate record is written only after all of them. |
| **8. Sequential multi-leg combos** | `combos.py` (`ComboSpec`, structure validation, max-loss arithmetic, leg ordering), `combos` and `combo_legs` tables, a combo runner inside the watch loop next to `desk.run`, `VERTICAL_SPREAD` collateral proof, commands `combo` / `combo-confirm` / `combo-cancel` / `combos`. Refused unless the structure is in `OptionPolicy.allowed_structures`. **Files:** new `trading_system/combos.py`; `trading_system/runtime.py` (watch loop step), `trading_system/policy.py`, `trading_system/cli.py`; new `tests/test_combos.py`. | Scripted fake broker: a structure not in `allowed_structures` refused; a short leg is never sent before its long leg is `FILLED_ALL` in a trusted reconcile; closing buys the short back first and never sells cover while short > 0; leg client ids deterministic and a kill/restart between legs never resends a leg; leg 1 unfilled at the time limit -> cancelled, `ABORTED_NOTHING_FILLED`; leg 2 unfilled -> `INCOMPLETE_HOLDING` with the plain warning, no repricing, nothing sent next day; a partial fill of leg 1 sizes leg 2; unknown outcome on a leg blocks everything; ratio spreads, naked shorts, calendars and mixed underlyings refused at construction; max-loss arithmetic per structure; confirmation bound to the spec hash and to mode/account; at no step does the simulated account hold an uncovered short. | One supervised 1-lot debit vertical on a liquid ETF, opened and closed by the account owner; records the real time between leg fills and the realised net price against `net_limit`. A credit vertical only after increment 7's gate. |
| **9. Underlying-triggered option stops** | Trigger source UNDERLYING for option tickets; option LIMIT child built from the option bid/ask at fire time with `open_close=CLOSE`; hold states for wide or one-sided option quotes; a cap on armed option tickets. The option-quote trigger source stays off until M2 supports it. **Files:** `trading_system/triggers.py`, `trading_system/desk.py`, `trading_system/policy.py`; new `tests/test_option_triggers.py`. | Existing trigger and desk tests unchanged. New: never fires on the option's last or mid; the child is always LIMIT and always CLOSE; a wide or one-sided option quote at fire time holds the child and marks "NOT protecting" after 60 s; fired state durable before send; at most one child; a BUY+CLOSE child needs cash and is refused rather than using buying power. | The account owner runs `watch` in a regular session with one armed underlying-triggered stop on a 1-lot long option set close to the market; observes fire, child and fill. |
| **10. Option strategy decisions under the three modes** | `option_signals.py` and `specs/option_signal.schema.json`; pure selector; strategy registry replacing the hard-coded `STRATEGY_ID` check; capture step reading the chain and option quotes after the bar; decision -> combo/ticket with origin `SIGNAL`. **Files:** new `trading_system/option_signals.py`, new `specs/option_signal.schema.json`; `trading_system/runtime.py`; new `tests/test_option_signals.py`. | Existing signal tests unchanged and v1 messages validate byte-for-byte; `rth_momentum6` strategy_version hash unchanged; decision id independent of observation time; an expired or future decision never dispatched; selection deterministic from a stored chain snapshot including ties, missing strikes, wide markets and zero bid; a delta rule refused; the executor recomputes max loss and refuses a mismatch; `ALERT_ONLY` writes no intent; `AUTO_EXECUTE` re-runs every risk check at send; a decision made under an old `policy_id` is never sent under a new one. | Several full supervised sessions in `CONFIRM_BEFORE_SEND`, the account owner comparing the selected contract, the confirm text and the fills with the app. `AUTO_EXECUTE` for options is a separate, explicit decision of the account owner afterwards. |

## 13 Questions for the account owner

None of these is answered yet.

1. **Order of delivery.** Long options first (buy to open, sell to close), then expiry handling, then defined-risk shorts, then spreads, then stops and rule strategies. The first real paper option order arrives after four increments. Is that acceptable?
2. **Short options.** This design never allows a naked short call or an uncollateralised short put, even on paper. Is "defined risk only" (covered call, cash-secured put, spreads with the long leg bought first) what the account owner wants, or are naked shorts on paper needed for research?
3. **Positions near expiry.** Today's rule is that the system never closes a position by itself. For options, does the account owner want (a) an alarm only, with the account owner closing the position, or (b) a new explicit policy setting that buys back shorts and sells longs before expiry? (b) is an exception to a standing rule, and this design keeps selling-to-open switched off until this is answered.
4. **Resolving events by hand.** After an expiry or a suspected assignment the account owner would check the app and run `resolve-option-event`, at least until the paper account's behaviour is measured. Is that acceptable, including that the system stays blocked in that underlying while the account owner is away?
5. **Non-atomic spreads.** Multi-leg orders can only be sent one leg at a time on this interface, so a spread is not atomic and may end half built (long leg only, loss limited to its premium). Is that acceptable, including the rule that the second leg is never repriced and the first leg is never sold back automatically?
6. **Quote freshness.** The 5-second rule stays. If measurement shows that the option snapshot time only changes on trades, most contracts will be blocked. Would the account owner then accept a different, explicitly written rule for options (for example a fresh underlying quote plus a bid/ask read within 5 seconds by arrival time)?
7. **Which underlyings first?** Proposed: SPY and QQQ only, until the tick, fill and expiry measurements are done. Index options (SPX, VIX) are refused.
8. **Option limits have no defaults.** The account owner would need to write: allowed underlyings, contracts per order, premium per order, total premium at risk, open contracts, expiry window in days, widest acceptable bid-ask spread, minimum bid, fee reserve per contract, and the short and multi-leg lists (empty lists keep them off).
9. **Cash-secured puts** reserve strike x 100 in real cash (one SPY put at strike 475 reserves 47,500 USD of paper cash), and buying power is never used, even though the paper account reports margin capacity. Is that acceptable for the paper phase?
10. **Covered calls** need 100 shares owned by THIS system and lock them until the call is bought back or expires. The momentum strategy trades the same account in small share counts. Should covered calls use symbols the stock strategy does not manage (proposed)?
11. **Hand-held option positions.** If the account owner places an option position by hand in a contract, the system will refuse to trade that same contract at all. Is that acceptable?
12. **One working order at a time** is kept, so a resting option order delays a stock order and the reverse. Accept that for the first versions, or prioritise parallel working orders (more complex reconciliation) earlier?
13. **Contract selection in strategies.** Fixed rules (days to expiry and strike distance), or delta-based selection? Delta needs greeks, which quote and snapshot do not return; it would wait for a measured analytics command.
14. **First strategy.** Which rule-based option strategy should come first once the platform works: momentum long call or debit spread, covered-call overlay, cash-secured put entry, or protective put?
15. **Public demo.** The public demo page carries copies of `orders.py` and `policy.py` (and, under decision 1, `options.py` once `orders.py` imports it). After they change, should the public Space be republished with the option-aware files, or left as it is until options are accepted?
16. **First acceptance order.** The first option acceptance order (BUY 1 contract at 0.05 USD, unfillable, worst case 5 USD of paper money) has to be run by the account owner during a regular session. Is that acceptable?

## 14 Risks

1. **No open/close flag on the wire.** A SELL the system means as "open a short" closes a long if the account holds one. This is mitigated by refusing any option order unless the account's quantity in that contract equals what this system owns. But that is a read followed by a write; a hand trade in the same contract in between can still collide.
2. **SELL is unlimited today.** `policy.py:127-128` lets every SELL skip all limits, and `orders.py:153` and `veighna_bridge.py:658` cap only BUY. If any option path were reachable before these become effect-based, a sell-to-open would be unlimited. The change lands in increment 1 with its own tests.
3. **Unit error.** A quantity unit error (contracts vs shares) or a missed multiplier is a 100x mistake. It is mitigated by the read-only max-qty inference, the 1-contract unfillable acceptance order, `MAX_CONTRACTS` and golden tests. The units of `avg_fill_price` are unproven until M10.
4. **The extraction.** Extracting `FutuPaperAdapter.submit_limit` into a shared `_commit_and_send` touches the most safety-critical lines of the system, and they are shared by the REST and legacy backends. It must be a pure extraction verified by the unchanged existing tests before any option code uses it.
5. **Projection freeze.** The VeighNa projection raises on any intent it cannot validate and then blocks all orders (`projection_failed`). The option projection must ship in the same change as the adapter write path.
6. **Rejects classified as unknown.** A rejected option order (wrong tick, price band, market closed) that returns a non-zero exit after the process started is classified as `SUBMISSION_UNKNOWN` by today's rule. That freezes stock trading too until reconciled. The conservative tick grid and the 0.05 acceptance price reduce this; M9 measures it.
7. **Freshness may block most contracts.** The 5-second quote rule may make most option contracts untradeable if the snapshot time follows trades only. The design blocks rather than weakens, so the practical result could be "options work only on very liquid contracts" until the account owner decides otherwise.
8. **Events without orders.** Expiry, exercise and assignment change positions without any order of this system. They are handled by blocking plus an operator statement. A wrong statement corrupts the ownership ledger, and with the account owner away the system stays blocked in that underlying. A long option held into expiry is not closed automatically.
9. **Legging is not atomic.** Between legs the account holds a single long option and the second leg may never fill. The loss is bounded by the premium, but the intended structure and net price are not guaranteed.
10. **Slowness of one working order.** The single-working-order rule makes multi-leg slow. A resting option order delays a stock order and the reverse, including a fired stock stop child waiting behind an option leg.
11. **No protection while down.** No protection exists for an option position while the watch loop or quotes are down, overnight or across gaps. Option stops arrive only in increment 9 and are synthetic. A short option held overnight is bounded by its collateral rule, not prevented from losing.
12. **Unpredictable assignment.** Early assignment and after-hours exercise / pin risk cannot be predicted: there is no dividend calendar and there are no greeks.
13. **Cover sold by hand.** Shares locked under a covered call can still be sold by hand in the app. That leaves a naked short call this system did not create and will only notice at the next reconcile.
14. **Cash-secured accounting.** It relies on balance - hold, whose content for short options is unmeasured. The system's own collateral rows are the safeguard, and premium received must never be counted as free cash.
15. **Parser from one example.** The contract-code parser is derived from one measured example. Adjusted, non-standard or mini contracts could parse to wrong terms. This is mitigated by requiring every traded contract to match a validated chain row and by `--filter-standard`, whose completeness is itself unmeasured (M18).
16. **Longer cycles.** Two order-list reads widen the window in which a reconcile is half complete. More CLI processes per pass (two markets, a snapshot per leg, max-qty) lengthen each cycle. Expect more `NOT_SENT` outcomes near the close.
17. **Vendor changes.** Vendor behaviour was observed on CLI v0.6.0 with a quote-only login and is not a promise. A CLI update can change shapes or side codes. The strict parsers and allow-list will then refuse, which stops trading including exits, and the option gate must be re-accepted.
18. **Paper fills are not real fills.** Simulated matching against wide real spreads, margin, expiry and assignment may be unrealistic or absent. Nothing learned here is a statement about a real account. LIVE remains unimplemented.
19. **Stale public demo.** `orders.py` and `policy.py` are mirrored into the public demo (and `options.py` will be, under decision 1). Editing them makes the local copy stale until it is regenerated, and the published Space will differ from the repository until the account owner republishes.
20. **Three acceptance records.** The three separate acceptance records (stock, option long, option short) are interlocks against accidental use, not security boundaries. They add operator burden and the temptation to copy files.
21. **Verification limits of the review.** `SPEC.zh-CN.md` was not read in full. `rest_paper.py` and `marketdata.py` were not opened. No test body was read except one line of `tests/test_space_demo.py`. Test names and counts quoted in the three source designs are unverified and are deliberately not repeated here. When the review was written the English documents were being rewritten by another task, so it directed SPEC updates to the Chinese spec, to be reconciled with that work.
22. **Scope.** Ten increments. "A complete option system" depends on at least seven supervised steps only the account owner can run, several only during market hours or across an expiry date. Without greeks, historical chains or combo orders, the result is a careful execution platform for defined-risk option structures on a paper account. It is not a full options quant stack with backtesting and volatility strategies.
