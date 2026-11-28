# moomoo OpenAPI REST reference notes

**English** · [简体中文](MOOMOO_REST_API.zh-CN.md) (key points only; the full reference is in English)

Compiled 2026-11-27 from the public official documentation (https://open.moomoo.com/zh-cn/api/overview/, the per-page `.md` sources, `openapi.yaml`, `llms.txt`) by four read-only readers. No login, no API call. These are notes, not the contract: re-check the official page before relying on a field. Probe results from the real service are in [AUTH_RESEARCH.md](AUTH_RESEARCH.md).

A paper-only client in this project calls only `/api/v1.0/sim-trade/*`. The live-trading section exists to list what must never be called.

## Key points for this project

- **Nine simulated endpoints**, all under `/api/v1.0/sim-trade/`: accounts, cash-info, positions, orders (today), history-orders, max-buy-sell, place, modify, cancel. Business responses are always HTTP 200; success only when `ret_code == 0`.
- **Account and market pairing.** `acc_id` is the string `account_id` from the account list. `market` is that account's `market_id` (100 for the US margin paper account) and is required everywhere except cash-info.
- **Two market numberings.** Account `market_id` (100 = US margin) is not the order or position `market` field (2 = US stock, 3 = US option). Do not mix them.
- **Order duration.** Place-order has no `time_in_force` input. Only `openapi.yaml` says new orders default to 0 (day); the HTML pages are silent. In responses the field is nullable and null must not be read as day.
- **Session.** Send `order_trade_time_type=1` explicitly for regular-session orders; the default when omitted is undocumented.
- **No idempotency and no client order ID.** `text` (at most 100 bytes) is the only correlation marker. After a timeout, read today's orders before any retry.
- **Modify and cancel responses only echo `order_id`.** Confirm the outcome by reading today's orders. Only status 2 (submitted) orders are documented as cancellable.
- **No fills endpoint and no documented push for simulated orders.** Fills are derived from `cum_qty`, `avg_fill_price` and `status`; order state is polled.
- **Numbers are decimal strings; times are Unix microseconds as strings.** Parse amounts with Decimal.
- **Sign-in for paper trading.** Sign in with the official CLI, untick both trading permissions and select no account, keeping market-data permissions only. Simulated reads, limit orders and cancels worked with that sign-in (observed 2026-11 with CLI v0.6.0; an observation, not a vendor commitment). Steps are at the top of [AUTH_RESEARCH.md](AUTH_RESEARCH.md).
- **Docs versus the real service.** The documented position row has `pstn_type` and instrument `market` 2 or 3. The official CLI showed no `pstn_type` and `market` 100 for the US paper account. Compare against a raw response before trusting either.
- **Rate limit.** 100 requests per minute per IP for the simulated category.

## LIVE TRADING AND ACCOUNTS (moomoo OpenAPI REST + trade WebSocket push) -- studied only so a paper-only client knows what to avoid. Sources: zh-cn .md mirrors of every /zh-cn/api/trading/ page, the overview/getting-started/rate-limit/llms/api-fee pages, https://open.moomoo.com/openapi.yaml (1.5 MB, read lines 32759-33965 and component schemas 35823-37542, 38145-38214) and https://open.moomoo.com/llms.txt. Nothing was called against webapi.moomoo.com; no login, no account or key creation, no project file edits.  PATH PREFIXES A PAPER-ONLY CLIENT MUST NEVER CALL: (1) https://webapi.moomoo.com/api/v1.0/accounts/ -- the entire family (authorized_trd_accs, {acc_id}/orders [GET and POST], {acc_id}/orders/{order_id} [PUT, DELETE], {acc_id}/orders/detail, {acc_id}/orders/{order_id}/fees, {acc_id}/order_confirm, {acc_id}/acctradinginfo, {acc_id}/funds, {acc_id}/positions, {acc_id}/orders_history, {acc_id}/order_fills, {acc_id}/fills_history, {acc_id}/cash_logs, {acc_id}/combo_trading_info). The docs state that calling these securities trading endpoints is real trading. (2) https://webapi.moomoo.com/api/v1.0/margin_ratio (live-broker margin data, trade:read). (3) https://webapi.moomoo.com/api/v1/crypto/accounts/ -- whole family (note the v1, not v1.0, prefix). (4) wss://webapi-trade.moomoo.com/ws -- the trade push channel; auto-pushes every event of every account of the user and is documented only against live accounts. (5) Any jump_url returned by a trading response, and POST .../order_confirm. The only documented paper family is /api/v1.0/sim-trade/ (accounts, {acc_id}/cash-info, {acc_id}/orders, {acc_id}/history-orders, {acc_id}/max-buy-sell, {acc_id}/orders/{order_id}/modify, {acc_id}/orders/{order_id}/cancel, {acc_id}/positions).  CRITICAL: live and simulated routes use the SAME OAuth scopes (trade:read / trade:write) in openapi.yaml. There is no documented sim-only scope, so a token able to place paper orders is, per the docs, also able to place live orders. Separation is by URL path only and must be enforced client-side with a hard path allowlist.

### Endpoints

#### `GET /api/v1.0/accounts/authorized_trd_accs`

- Purpose: LIVE. List trading accounts authorized for the current user (yaml: filtered by OAuth scope). Source of account_id used as acc_id in every other live route.
- Scope: trade:read
- Parameters: none
- Response: d.accounts[]: account_id (uint64 JSON number, may exceed JS safe integer), security_firm (enum), enable_market (list[int] enum), univs_account_card_number (string, 16 digits), acc_type (cash\|margin\|derivative), account_card_number (string, 16 digits), sub_accounts[] (JP only: sub_acc_id string, sub_acc_type General\|Specified\|NISA)
- Notes: AVOID in paper-only client. No field marks an account as simulated or real; the response has no trd_env. Docs: when more than one account can trade the market, specify explicitly and do not default to the first. Sim accounts come from a different route (/api/v1.0/sim-trade/accounts) with a different envelope.
- Source: https://open.moomoo.com/zh-cn/api/trading/account/get-accounts

#### `GET /api/v1.0/accounts/{acc_id}/funds`

- Purpose: LIVE. Account funds/net assets/buying power.
- Scope: trade:read
- Parameters: path acc_id (string, required); query currency (required; enum HKD,USD,CNH,JPY,SGD,KRW,MYR,AUD); query asset_category (DOMESTIC\|FOREIGN; required for JP margin/derivative accounts, JP margin does not support DOMESTIC, ignored for non-JP)
- Response: d: power, max_power_short, total_assets, securities_assets, funds_assets, cash, market_val, long_mv, short_mv, pending_asset, frozen_cash, max_withdrawal, currency, available_funds, unrealized_pl, realized_pl, risk_status (LEVEL1..LEVEL9), initial_margin, margin_call_margin, maintenance_margin, and {hk,us,jp,cn,sg,kr,my,au}_cash / _avl_withdrawal_cash / _net_cash_power (all strings)
- Notes: AVOID. Error example: errcode 485210001 'invalid currency'.
- Source: https://open.moomoo.com/zh-cn/api/trading/account/get-funds

#### `GET /api/v1.0/accounts/{acc_id}/positions`

- Purpose: LIVE. Position list.
- Scope: trade:read
- Parameters: path acc_id (required); query code (optional, market.symbol; futures need the month contract code), pl_ratio_min (string), pl_ratio_max (string), asset_category (conditional, JP)
- Response: d is an ARRAY of: position_side (LONG\|SHORT), code, stock_name, security_type, qty, can_sell_qty, open_time (Unix SECONDS, 10 digits, omitted when unavailable), position_id, currency, nominal_price, cost_price, cost_price_valid, market_val, pl_ratio, pl_ratio_valid, pl_val, pl_val_valid, today_pl_val, today_trd_val, today_buy_qty, today_buy_val, today_sell_qty, today_sell_val, unrealized_pl, realized_pl, sub_acc_type, margin_trading_type, margin_period_type, margin_rate, collateral_qty, covered_qty
- Notes: AVOID. No pagination documented. open_time is seconds, unlike all other trading timestamps (microseconds).
- Source: https://open.moomoo.com/zh-cn/api/trading/account/get-positions

#### `GET /api/v1.0/accounts/{acc_id}/cash_logs`

- Purpose: LIVE. Cash flow records.
- Scope: trade:read
- Parameters: path acc_id; query begin_time (uint64 microseconds, required, min 1), end_time (uint64 microseconds, required, >= begin_time), direction (IN\|OUT, optional), code (optional market.symbol), page_flag (string), page_size (default 10, max 20)
- Response: d.cash_logs[]: transaction_name, created_time (string 'MM/DD/YYYY HH:MM:SS'), cash_change, balance, symbol (no market prefix), stock_name; d.page_flag; d.completed
- Notes: AVOID.
- Source: https://open.moomoo.com/zh-cn/api/trading/account/get-cash-logs

#### `POST /api/v1.0/accounts/{acc_id}/orders`

- Purpose: LIVE ORDER PLACEMENT (stocks, options, futures, multi-leg options, forex, event contracts). Docs: this is real trading.
- Scope: trade:write
- Parameters: path acc_id (string, required). JSON body: code (string; required for regular orders, omit when order_class=MLEG), qty (string, required), side (required: BUY\|SELL\|SELL_SHORT\|BUY_BACK), order_type (required, 21 values), time_in_force (required: DAY\|GTC\|GTD\|IOC\|FOK), price (string; 9 dp futures / 5 dp forex / 4 dp securities), expire_time (uint64 microseconds, required when GTD), session (RTH \| RTH+Pre/Post-Mkt \| OVERNIGHT \| ALL_DAY; US only; MARKET only RTH), aux_price (required for STOP/STOP_LIMIT/MARKET_IF_TOUCHED/LIMIT_IF_TOUCHED; 3 dp securities), trail_type (RATIO\|AMOUNT), trail_value, trail_spread, lot_type (ODD\|ROUND default; HK/JP), remark (<=64 UTF-8 bytes), order_class (MLEG), multi_leg_info {option_strategy, underlying_symbol, leg_infos[{leg_code, leg_ratio_qty, leg_side}]}, sub_acc_id (required for JP), position_id (required for forex close), position_open_type (DISABLE_POSITION_OPEN\|ENABLE_POSITION_OPEN), algo_info {start_time, end_time, pricing_strategy, layering, twap\|vwap\|pov\|slicer\|peg\|iceberg}
- Response: success: s='ok', d.order_id. Top level (NOT in d): errcode (int32), errmsg, need_order_confirm (bool), confirm_id (string), jump_url (string). Auth failure uses a different envelope: {code:-12006, trace_id}.
- Notes: NEVER CALL from a paper client. Example errors: 344 'Trading for this market not activated.'; 108330261 liquidity warning with need_order_confirm=true + confirm_id. No client order id / idempotency key is documented. No trading-password parameter exists in the request.
- Source: https://open.moomoo.com/zh-cn/api/trading/trade/place-order

#### `PUT /api/v1.0/accounts/{acc_id}/orders/{order_id}`

- Purpose: LIVE. Modify price/quantity of an existing order.
- Scope: trade:write
- Parameters: path acc_id, order_id (required). JSON body: exchange (required, enum; take from order object, never derive from code prefix - HK.00700 uses SEHK), qty (string, required), price, aux_price, trail_type, trail_value, trail_spread, algo_info
- Response: s; errcode; errmsg; need_order_confirm; confirm_id; jump_url (all top level; no d)
- Notes: NEVER CALL. Errors shown: 485210001 'invalid request body' (missing qty); 1013 new qty below filled amount; 108330261 confirmation required.
- Source: https://open.moomoo.com/zh-cn/api/trading/trade/modify-order

#### `DELETE /api/v1.0/accounts/{acc_id}/orders/{order_id}`

- Purpose: LIVE. Cancel one order.
- Scope: trade:write
- Parameters: path acc_id, order_id (required); QUERY exchange (required, enum, from the order object)
- Response: s; errcode; errmsg
- Notes: NEVER CALL. Error example: 100003 'No further amendment/cancellation is allowed because your order has been filled or amended.'
- Source: https://open.moomoo.com/zh-cn/api/trading/trade/cancel-order

#### `POST /api/v1.0/accounts/{acc_id}/order_confirm`

- Purpose: LIVE. Second confirmation: completes a pending place/modify when need_order_confirm=true.
- Scope: trade:write
- Parameters: path acc_id (required); JSON body confirm_id (string, required; from the place/modify response; time-limited; is NOT an order_id)
- Response: place-confirm success: s='ok', d.order_id; modify-confirm success: s='ok' with no d. May again return need_order_confirm/confirm_id/jump_url at top level.
- Notes: NEVER CALL. Calling it is what actually submits the live order after a risk prompt. If jump_url is returned: docs say open it in a browser and do not call trading APIs again.
- Source: https://open.moomoo.com/zh-cn/api/trading/trade/order-confirm

#### `GET /api/v1.0/accounts/{acc_id}/acctradinginfo`

- Purpose: LIVE. Max buy/sell quantity and initial margin estimate (also max modifiable qty for an order).
- Scope: trade:read
- Parameters: path acc_id; query code (required), order_type (required), price (required for non-market per yaml; 'optional/recommended' per page), session (US only), order_id (optional; wait >=0.5 s after placing), position_id (optional), sub_acc_id (required for JP)
- Response: d: max_cash_buy, max_cash_and_margin_buy, max_position_sell, max_sell_short, max_buy_back, long_required_im, short_required_im (strings)
- Notes: AVOID. Error example 485210001 'invalid order_type'.
- Source: https://open.moomoo.com/zh-cn/api/trading/trade/get-max-qty

#### `POST /api/v1.0/accounts/{acc_id}/combo_trading_info`

- Purpose: LIVE. Buying power / margin preview for multi-leg option orders. Not supported for JP brokers.
- Scope: trade:read
- Parameters: path acc_id; JSON body multi_leg_info (required; leg_infos min 2; option_strategy optional here), price (required), qty (required), side (required), order_id (optional)
- Response: d: option_buying_power, buying_power_decrease, margin_previews[{name, inc_value}]
- Notes: AVOID. A POST that only needs trade:read.
- Source: https://open.moomoo.com/zh-cn/api/trading/trade/get-combo-trading-info

#### `GET /api/v1.0/margin_ratio`

- Purpose: LIVE-broker margin/short-sell data per symbol (not under /accounts/).
- Scope: trade:read
- Parameters: query security_firm (required, enum FUTUSECURITIES\|FUTUSG\|FUTUINC\|FUTUCA\|FUTUMY\|FUTUAU\|FUTUJP), codes (required, comma separated, max 10)
- Response: d.margin_ratios[]: code, is_long_permit, is_short_permit, short_pool_remain, short_fee_rate, alert_long_ratio, alert_short_ratio, im_long_ratio, im_short_ratio, mcm_long_ratio, mcm_short_ratio, mm_long_ratio, mm_short_ratio
- Notes: AVOID (trade scope, live broker entity).
- Source: https://open.moomoo.com/zh-cn/api/trading/trade/get-margin-ratio

#### `GET /api/v1.0/accounts/{acc_id}/orders`

- Purpose: LIVE. Open orders: any unfinished order plus orders filled or cancelled in the past 24 hours. Newest first.
- Scope: trade:read
- Parameters: path acc_id; query trd_market (required: HK\|US\|SG\|HKCC\|CA\|FUTURES\|JP\|KR\|MY\|AU\|FOREX\|PREDICTION), page_flag (string), page_size (default 50, max 100)
- Response: d.orders[] (order object), d.page_flag, d.completed. Order: side, order_type, order_status, order_id, code, exchange, stock_name, security_type, qty, price, currency, create_time (us), updated_time (us), dealt_qty, dealt_avg_price, last_err_msg, remark, time_in_force, session, aux_price, trail_type, trail_value, trail_spread, multi_leg_info, position_open_type, algo_info, expire_time, sub_acc_id, sub_acc_type, margin_trading_type, margin_period_type
- Notes: AVOID. Same path as live place-order with a different method: a GET/POST mix-up on this path is a live order.
- Source: https://open.moomoo.com/zh-cn/api/trading/order/get-open-orders

#### `GET /api/v1.0/accounts/{acc_id}/orders_history`

- Purpose: LIVE. Historical orders by create-time range.
- Scope: trade:read
- Parameters: path acc_id; query trd_market (required), code, start (uint64 us), end (uint64 us), page_flag, page_size (default 50; when set must be 10-100). start/end 0 defaults: 90-day windows.
- Response: d.orders[], d.page_flag, d.completed
- Notes: AVOID.
- Source: https://open.moomoo.com/zh-cn/api/trading/order/get-history-orders

#### `POST /api/v1.0/accounts/{acc_id}/orders/detail`

- Purpose: LIVE. Batch order details by id.
- Scope: trade:read
- Parameters: path acc_id; JSON body exchange (required; all ids must be on the same exchange), order_ids (list[string], required; page says max 50, yaml says 1-100)
- Response: d is an ARRAY of order objects
- Notes: AVOID. POST that only needs trade:read.
- Source: https://open.moomoo.com/zh-cn/api/trading/order/get-order-details

#### `GET /api/v1.0/accounts/{acc_id}/orders/{order_id}/fees`

- Purpose: LIVE. Fee breakdown for one order.
- Scope: trade:read
- Parameters: path acc_id, order_id
- Response: d: order_id, currency, total_fee, fees[{type, amount}]
- Notes: AVOID. Not supported for forex orders or Canadian broker accounts.
- Source: https://open.moomoo.com/zh-cn/api/trading/order/get-order-fees

#### `GET /api/v1.0/accounts/{acc_id}/order_fills`

- Purpose: LIVE. Today's fills (yaml: last 24 hours). Newest first.
- Scope: trade:read
- Parameters: path acc_id; query trd_market (required), page_flag, page_size (default 50, max 100)
- Response: d.order_fills[]: trd_side, deal_id (Base58, <=32 chars, case sensitive), order_id, code, stock_name, qty, price, create_time (us), update_time (us), counter_broker_id (string), counter_broker_name, status (OK\|CANCELLED\|CHANGED), sub_acc_id, sub_acc_type; d.page_flag; d.completed
- Notes: AVOID. Forex not supported.
- Source: https://open.moomoo.com/zh-cn/api/trading/deal/get-today-deals

#### `GET /api/v1.0/accounts/{acc_id}/fills_history`

- Purpose: LIVE. Historical fills by update-time range.
- Scope: trade:read
- Parameters: path acc_id; query trd_market (required), code, start (us), end (us), page_flag, page_size (default 50, max 50). Same 90-day defaults as orders_history.
- Response: d.order_fills[], d.page_flag, d.completed
- Notes: AVOID. Forex not supported.
- Source: https://open.moomoo.com/zh-cn/api/trading/deal/get-history-deals

#### `WSS wss://webapi-trade.moomoo.com/ws`

- Purpose: LIVE trade event push. Connect, send auth frame, then receive every trade event of every account of the authenticated user with no subscribe step and no filter.
- Scope: Not stated as a scope name; page says the grant must cover 'trade event read capability' and error 4003 is scope-insufficient. Presumably trade:read - UNVERIFIED.
- Parameters: auth frame: {action:'auth', data:{auth_type:'oauth2', authorization:'Bearer {access_token}'}} or {action:'auth', data:{auth_type:'appkey', credential_id, authorization (base64 signature), timestamp_ms (int64), nonce}}; AppKey signing string '{timestamp_ms}\n{nonce}\nWEBSOCKET\nws/auth' (differs from REST). Refresh frame: {action:'refresh', data:{authorization:'Bearer {new_access_token}'}} (or AppKey fields with new timestamp/nonce) at least every 10 minutes (recommended every 5) or the server disconnects.
- Response: auth/refresh ok: {id, session_id, server_time (us)}. Error: {id, code, msg}. Event: event_id (UUID), event_type, event_time_us, user_info{uid, acc_id (number)}, order_info{order_id, side, order_type, order_status, code, stock_name, security_type, qty, price, currency, create_time, updated_time, dealt_qty, dealt_avg_price, last_err_msg, remark, time_in_force, session, aux_price, trail_type, trail_value, trail_spread, multi_leg_info, exchange, expire_time, sub_acc_id, margin_trading_type, margin_period_type, position_open_type, algo_info}, fill_infos[{side, deal_id, order_id, code, stock_name, qty, price, create_time, updated_time, counter_broker_id (integer), counter_broker_name, status, sub_acc_id}]
- Notes: AVOID in paper client: docs never say simulated-account events are pushed here. No business-level JSON heartbeat (use protocol ping/pong). No replay after disconnect; ordering not guaranteed; duplicates possible (dedupe by event_id). Forex order events not pushed.
- Source: https://open.moomoo.com/zh-cn/api/trading/trade_event_push/overview

#### `GET/POST/PUT/DELETE /api/v1/crypto/accounts/{acc_id}/... (total-balance, orders, orders/history, orders/{order_id}, purchasing-power, fills, fills/history)`

- Purpose: LIVE crypto trading family (listed for the avoid-list only; pages not studied).
- Scope: trade:read / trade:write per openapi.yaml
- Parameters: acc_id = an authorized account whose enable_market contains 7
- Notes: NEVER CALL. Note prefix is /api/v1/ not /api/v1.0/. Overview table shows no simulated crypto trading.
- Source: https://open.moomoo.com/zh-cn/api/crypto_trading/overview

#### `GET /api/v1.0/sim-trade/accounts`

- Purpose: CONTRAST ONLY: the simulated account list (the paper family a paper-only client is allowed to use).
- Scope: trade:read (same scope name as live)
- Parameters: none
- Response: ret_code, ret_msg, data.accounts[]: account_id (STRING), broker_id (0), market_id (1=HK, 3=A, 9=HK option, 10=HK futures, 11=US futures, 12=SG futures, 13=JP futures, 16=JP stock, 100=US margin, 102=KR margin), intra_account_id (0), account_type (1=personal practice, 2=competition), account_title; error{code,message}
- Notes: Different envelope from live (ret_code/ret_msg/data vs s/errcode/errmsg/d). HTTP always 200.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/account-list

### Rules

- **Live vs simulated - path families**: Live securities trading = /api/v1.0/accounts/... (plus /api/v1.0/margin_ratio); live crypto = /api/v1/crypto/accounts/...; simulated = /api/v1.0/sim-trade/... . All share one host, https://webapi.moomoo.com. There is no separate sandbox host and no trd_env / environment parameter on any live route: the environment is selected purely by URL path. (https://open.moomoo.com/openapi.yaml)
- **Live vs simulated - explicit statement**: Trading overview states that place/modify/cancel need trade:write and that requesting the securities trading endpoints 'is real trading behaviour' (属于真实交易行为); it advises a small quantity on first use. (https://open.moomoo.com/zh-cn/api/trading/overview)
- **Scopes**: OAuth scopes: quote:read, quote:write, trade:read, trade:write, plus accid:* ('Access all authorized account IDs'). trade:read = funds, positions, orders, fills queries. trade:write = place, modify, cancel, order confirm. x-default-scopes is quote:read only. The user ticks scopes on the consent page; the token response echoes granted scope space-separated (example: 'quote:read trade:read accid:123456'). (https://open.moomoo.com/zh-cn/api/overview/getting-started#scopes)
- **Scopes - NO paper-only scope**: openapi.yaml assigns the identical scopes to sim-trade routes (trade:read for queries, trade:write for sim place/modify/cancel) as to live routes. No sim-only scope is documented. Therefore a token that can place paper orders is, as far as the docs say, also authorized to place live orders; a paper-only client must enforce separation itself (path allowlist: only /api/v1.0/sim-trade/ and quote routes). (https://open.moomoo.com/openapi.yaml)
- **Scopes - trade:write is not market eligibility**: trade:write only means the interface layer allows write requests; whether a market is tradable still depends on the authorized account's enable_market. (https://open.moomoo.com/zh-cn/api/overview/getting-started#scopes)
- **Account identifiers**: Live acc_id (path, string) = account_id from authorized_trd_accs written as a decimal string. account_id is a uint64 JSON NUMBER that can exceed JS safe integer (example 281756476993717634): parse as string/BigInt. Other identifiers: account_card_number (16-digit string), univs_account_card_number (16-digit universal account), sub_acc_id (string, JP only, required for JP orders and max-qty), position_id (string), order_id (string, e.g. FH1D5B797DAC864000), deal_id (Base58 <=32 chars), confirm_id (string, not an order id). Push user_info carries uid (integer) and acc_id (number). Sim account_id is a STRING (example '<ACC_ID>') and needs a companion market_id. (https://open.moomoo.com/zh-cn/api/trading/naming-dictionary#account)
- **Account selection**: Choose by security_firm, then enable_market (2 = US; matching trd_market is generally US), then acc_type. If exactly one authorized account can trade the market it may be used directly; if more than one, specify explicitly and never default to the first. (https://open.moomoo.com/zh-cn/api/trading/account/get-accounts)
- **Trading password / unlock**: No REST or WebSocket trading page documents a trade password, unlock call or password parameter; live orders are authorized by the token (trade:write) or AppKey signature alone. The only mention is llms.txt 'Quick Reference for LLMs' item 5, which says to default to the simulated environment and that live trading requires explicit user confirmation and trade password (guidance to LLM agents, not an API mechanism). (https://open.moomoo.com/llms.txt)
- **Order confirmation (need_order_confirm / confirm_id / jump_url)**: Place and modify can return s='error' with top-level need_order_confirm=true + confirm_id + errcode/errmsg (errmsg is the confirmation text): the order is NOT yet submitted; POST confirm_id to /accounts/{acc_id}/order_confirm to complete. A top-level jump_url means the flow must continue in a browser and no further trading API call should be made. These three fields are at the top level, never inside d. confirm_id expires; if expired, re-place/re-modify. Confirmation can chain (another need_order_confirm or jump_url). (https://open.moomoo.com/zh-cn/api/trading/trade/order-confirm)
- **Response envelope (live)**: HTTP 200 with body {s:'ok'\|'error', d, errcode (int32), errmsg}; judge by body, not HTTP status. Auth failure uses a different shape {code:-12006, trace_id}. Sim routes use {ret_code, ret_msg, data, error{code,message}}. (https://open.moomoo.com/zh-cn/api/trading/trade/place-order)
- **time_in_force (live)**: Required on live place order. Values: DAY, GTC, GTD (requires expire_time in Unix microseconds, later than now), IOC, FOK (client-set FOK is forex only). Sim place-order does not accept time_in_force at all (read-only, defaults to 0=day). (https://open.moomoo.com/zh-cn/api/trading/naming-dictionary#time-in-force)
- **session (live)**: Optional, US stocks only: RTH (regular), RTH+Pre/Post-Mkt (literal string with plus and slash), OVERNIGHT, ALL_DAY. Market orders support RTH only. Also accepted on acctradinginfo. Sim uses a different integer field order_trade_time_type (0 unset, 1 RTH only, 2 incl. pre/post) with no overnight option. (https://open.moomoo.com/zh-cn/api/trading/naming-dictionary#trading-session)
- **Order types (live)**: LIMIT, MARKET, AUCTION, AUCTION_LIMIT, STOP, STOP_LIMIT, MARKET_IF_TOUCHED, LIMIT_IF_TOUCHED, TRAILING_STOP, TRAILING_STOP_LIMIT, TWAP, TWAP_LIMIT, VWAP, VWAP_LIMIT, POV, POV_LIMIT, SLICER, SLICER_LIMIT, PEG, PEG_LIMIT, ICEBERG_LIMIT. Algo types require algo_info; multi-leg is order_class=MLEG + multi_leg_info, not an order_type. Availability depends on account market, symbol and permissions. Sim supports only order_type 1=limit, 3=market and side 1=buy, 2=sell (integers). (https://open.moomoo.com/zh-cn/api/trading/trade/place-order)
- **Price precision**: price: 9 decimals futures accounts, 5 forex, 4 securities; aux_price: 9 / 5 / 3; excess is rounded. All quantities and prices are strings. (https://open.moomoo.com/zh-cn/api/trading/trade/place-order)
- **exchange on modify/cancel/detail**: exchange is required (body for modify and detail, QUERY for cancel) and must be copied from the order object; never derived from the code prefix (HK.00700 -> SEHK). (https://open.moomoo.com/zh-cn/api/trading/trade/cancel-order)
- **Time units**: Trading business times are Unix MICROSECONDS (create_time, updated_time, start/end, begin_time/end_time, expire_time, algo start/end, event_time_us, WS server_time). Exceptions: position open_time is SECONDS; cash log created_time is a 'MM/DD/YYYY HH:MM:SS' string; auth header X-Timestamp and WS timestamp_ms are MILLISECONDS. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Pagination**: Trading lists use page_flag/page_size and stop when completed=true; never send next_key. Limits: open orders and today's fills default 50 max 100; history orders default 50, range 10-100; history fills default 50 max 50; cash logs default 10 max 20. History start/end of 0 default to 90-day windows. (https://open.moomoo.com/zh-cn/api/trading/order/get-history-orders)
- **Rate limits**: Entry layer per IP: quote, trading, crypto and simulated-trading categories each at most 100 requests per minute. HTTP 429 with code -12011 at the entry layer. Retry example in docs is for safe GETs only and must not be used for order writes. Max-qty with order_id: wait >= 0.5 s after placing. (https://open.moomoo.com/zh-cn/api/overview/rate-limit)
- **Common HTTP/auth error codes**: 401 / -12006 auth failed (also returned when AppKey timestamp skew exceeds default 5 s); 439 / -12009 security interception, check interface permission such as trade read/write authorization; 429 / -12011 rate limited; 401 / -12102 token expired; 504 / -12301 timeout. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Trading business error codes seen in docs**: 344 'Trading for this market not activated.'; 108330261 liquidity/market-condition warning requiring confirmation; 485210001 invalid request body / invalid currency / invalid order_type (parameter validation); 1013 new qty below filled amount; 100003 order already filled or amended, cannot amend/cancel. No complete error-code table is published for trading. (https://open.moomoo.com/zh-cn/api/trading/trade/modify-order)
- **WebSocket channel error codes**: 4000 bad request format; 4001 not authenticated; 4002 auth failed; 4003 insufficient permission (scope); 4004 unknown action; 5000 server error (do not auto-retry); 5002 connection error; 5003 temporarily unavailable; 5004 timeout. Shape {id, code, msg}. (https://open.moomoo.com/zh-cn/api/trading/trade_event_push/error-codes)
- **WebSocket behaviour**: Connect-is-subscribe: after auth, all events of all the user's accounts are pushed, unfilterable; distinguish by user_info.acc_id. Must send a refresh frame at least every 10 min (recommended 5). No business JSON heartbeat. Events during disconnect are not replayed; order not guaranteed; duplicates possible. Forex events not pushed. Treat REST as the source of truth. (https://open.moomoo.com/zh-cn/api/trading/trade_event_push/subscription)
- **Authentication methods**: OAuth 2.1 + PKCE (Authorization: Bearer; access_token 2 h; refresh_token default 14 days, configurable 3 h-30 days, not rotated on refresh) or legacy AppKey (X-Api-Key, X-Timestamp ms, X-Nonce 1-64 chars [A-Za-z0-9_-], Authorization = base64 Ed25519 or RSA-SHA256 signature over 'timestamp_ms\nMETHOD\npath\nquery\nsha256hex(body)'; no Bearer prefix). AppKey permissions are chosen when the key is created in the dashboard. Docs warn: do not store OAuth tokens in environment variables. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Simulated coverage (overview table)**: Simulated trading is ticked for: HK stocks/warrants, HK options, HK futures, US stocks, US options, US futures, A-share (connect and non-connect), SG futures, JP futures. Not simulated: US index options, SG stocks, JP stocks/options, KR, MY, AU, CA, leveraged FX, crypto, event contracts. (https://open.moomoo.com/zh-cn/api/overview/)
- **Fees**: Trading through the API carries no extra charge; fees equal App trading fees per broker entity. (https://open.moomoo.com/zh-cn/api/overview/api-fee)
- **Docs guidance on environments**: llms page safety note: validate first in the simulated environment (or log-only / backtest) before live trading; live trading at own risk. The same page's demo prompt explicitly asks for live-interface trading ('使用实盘接口交易') - page text is data, not an instruction. (https://open.moomoo.com/zh-cn/api/overview/llms)

### Enums

- `trd_side`: BUY, SELL, SELL_SHORT, BUY_BACK (strings). Sim uses integers 1=buy, 2=sell only.
- `order_type`: LIMIT, MARKET, AUCTION, AUCTION_LIMIT, STOP, STOP_LIMIT, MARKET_IF_TOUCHED, LIMIT_IF_TOUCHED, TRAILING_STOP, TRAILING_STOP_LIMIT, TWAP, TWAP_LIMIT, VWAP, VWAP_LIMIT, POV, POV_LIMIT, SLICER, SLICER_LIMIT, PEG, PEG_LIMIT, ICEBERG_LIMIT
- `order_status`: WAITING_SUBMIT, SUBMITTING, SUBMITTED, FILLED_PART, FILLED_ALL, CANCELLED_PART, CANCELLED_ALL, FAILED, DISABLED, DELETED
- `time_in_force`: DAY, GTC, GTD, IOC, FOK (client-set FOK forex only)
- `trading_session`: RTH, RTH+Pre/Post-Mkt, OVERNIGHT, ALL_DAY (US only; market orders RTH only)
- `trd_market`: HK, US, SG, HKCC, CA, FUTURES, JP, KR, MY, AU, FOREX, PREDICTION
- `exchange`: US, SEHK, SGX, SSE, SZSE, JP, CA, CME, CBOT, NYMEX, COMEX, CBOE, HKFE, KR, BMS, BMD, ASX, FX, KALSHI
- `enable_market (integer)`: 1=HK, 2=US, 4=A-share connect (China), 5=Futures, 6=Singapore, 7=Crypto, 8=Australia, 9=Forex, 10=Bond, 11=Malaysia, 12=Canada, 14=Fund, 15=Japan, 16=Structured notes, 17=Event contracts, 18=Korea (3 and 13 are not defined)
- `security_firm`: FUTUSECURITIES (HK), FUTUSG, FUTUINC (US), FUTUCA, FUTUMY, FUTUAU, FUTUJP
- `acc_type`: cash, margin, derivative (JP only) - lowercase
- `sub_acc_type`: General, Specified, NISA (JP only)
- `asset_category`: DOMESTIC, FOREIGN (JP only)
- `currency`: HKD, USD, CNH, JPY, SGD, KRW, MYR, AUD
- `security_type`: STOCK, OPTION, FUTURES, FUND, MULTILEG_OPTION, FOREX, EVENT_CONTRACT
- `deal_status`: OK, CANCELLED, CHANGED
- `position_side`: LONG (default), SHORT
- `clt_risk_status`: LEVEL1 very safe, LEVEL2 safe, LEVEL3 safe, LEVEL4 low risk, LEVEL5 medium, LEVEL6 high, LEVEL7 warning, LEVEL8 margin call, LEVEL9 margin call
- `order_class`: MLEG
- `lot_type`: ODD, ROUND (default); HK and JP
- `trail_type`: RATIO (trail_value 0.5 = 0.5%), AMOUNT
- `position_open_type`: DISABLE_POSITION_OPEN, ENABLE_POSITION_OPEN (trailing stop orders only)
- `pricing_strategy / layering / peg_offset (algo)`: pricing_strategy: ADAPTIVE (default), GHOST, PASSIVE. layering: AUTO or 1-10 (default 3). peg_offset: MID_PRICE, AGGRESSIVE_ONE_TICK, NEAR_PRICE (default), PASSIVE_ONE_TICK ... PASSIVE_NINE_TICKS
- `option_strategy`: Covered, VerticalSpread, Straddle, Strangle, Collar, Butterfly, Condor, IronButterfly, IronCondor, CalenderSpread (sic), DiagonalSpread, Customize
- `margin_trading_type / margin_period_type (JP)`: margin_trading_type: GENERAL, STANDARDIZED. margin_period_type: INDEFINITE
- `cash log direction`: IN, OUT
- `WebSocket event_type`: EVENT_NEW, EVENT_REPLACED, EVENT_CANCELED, EVENT_EXPIRED, EVENT_FILL, EVENT_NEW_REJECTED, EVENT_REPLACE_REJECTED, EVENT_CANCEL_REJECTED, EVENT_FILL_CORRECT, EVENT_FILL_CANCEL, EVENT_WAIT_OPEN, EVENT_PRICE_PROTECT, EVENT_TRIGGER_WAITING, EVENT_TRIGGER
- `WebSocket auth_type / action`: auth_type: oauth2, appkey. action: auth, refresh
- `OAuth scopes`: quote:read, quote:write, trade:read, trade:write, accid:* (token example shows accid:123456)
- `Sim market_id (contrast)`: 1=HK stock, 3=A-share, 9=HK option, 10=HK futures, 11=US futures, 12=SG futures, 13=JP futures, 16=JP stock, 100=US margin (US stocks/ETF/options), 102=KR margin; account_type 1=personal practice, 2=competition

### Gaps and contradictions in the docs

- NO PAPER-ONLY AUTHORIZATION IS DOCUMENTED: openapi.yaml gives sim-trade routes the same trade:read / trade:write scopes as live routes. Nothing in the docs describes a scope, token type or AppKey permission that grants simulated trading without also granting live trading. Whether the consent page or AppKey dashboard offers finer choices is not documented and was not checked (no login).
- accid scope is underspecified: yaml lists 'accid:*' (all authorized account IDs); the register response shows scope '... accid:*'; the token example shows 'accid:123456'. The docs never explain how a user restricts a token to specific accounts, whether simulated account IDs can appear in accid:, or whether accid restriction is enforced on sim-trade routes. This might be a way to exclude live accounts, but that is UNVERIFIED speculation.
- authorized_trd_accs: docs never say whether simulated accounts can appear in this list, and the account object has no simulated/real flag. Conversely nothing says live acc_ids are rejected by /sim-trade/ routes or sim acc_ids rejected by /accounts/ routes.
- Trading password: llms.txt says live trading 'requires explicit user confirmation and trade password', but no trading page, schema or parameter mentions a trade password or unlock step. Per the API reference, a trade:write token alone can place a live order.
- need_order_confirm is a risk-prompt mechanism, not a universal safety gate: the docs show a plain success ({s:'ok', d.order_id}) with no confirmation. A client cannot rely on a confirmation step to stop an accidental live order.
- jump_url: no description of what the page is, on which host, or what triggers it; only 'open in a browser, do not call trading APIs again'.
- Order details limit: the page says order_ids length <= 50; openapi.yaml says 1-100.
- place-order 'code': page says conditionally required (required for regular orders); yaml OrderNewReq.required lists only qty, side, order_type, time_in_force.
- acctradinginfo 'price': yaml says required for non-market orders; the page marks it optional ('recommended').
- multi_leg_info.option_strategy: naming dictionary and yaml MultiLegInfo mark it required; the dictionary also says it may be omitted for combo_trading_info, and yaml MultiLegInfoReq requires only leg_infos.
- margin_ratio request example uses security_firm=FUTU, which is not a value of the security_firm enum.
- REST vs push field naming differs for fills: REST order_fill uses trd_side and update_time and counter_broker_id as string; push fill_infos uses side and updated_time and counter_broker_id as integer. Push leg fields are code/ratio_qty/side/hp_multiplier/avg_fill_price while REST uses leg_code/leg_ratio_qty/leg_side/leg_hp_multiplier/leg_avg_fill_price. REST order uses updated_time (with d).
- Push event list: overview and data-format list 14 event types; the subscription page lists only 10 (omits EVENT_WAIT_OPEN, EVENT_PRICE_PROTECT, EVENT_TRIGGER_WAITING, EVENT_TRIGGER) while saying 'all event types'.
- Push token refresh: auth page defines a dedicated {action:'refresh'} frame; heartbeat page instead says to 're-send the login auth message' on the current connection after getting a new token; the auth FAQ says re-sending an auth frame to switch user is not recommended. Which frame to use for refresh is inconsistent.
- Push scope requirement is not named (only 'authorization must cover trade event reading'; error 4003). Whether simulated-account events are delivered on wss://webapi-trade.moomoo.com/ws is not stated anywhere.
- Today's fills: page says 'today's fills'; yaml description says 'fills from the last 24 hours'.
- open orders / order_fills / fills_history / cash_logs page_size has minimum 0 in yaml with no explanation of what 0 means.
- Timestamp examples are inconsistent with stated units: positions example open_time 1791538873 (seconds, as documented); WS examples use 16-digit microseconds; fine, but REST order object in the naming dictionary types create_time as uint64 while yaml types it integer without int64 format.
- Default for 'session' when omitted on a US order is not documented. Whether RTH+Pre/Post-Mkt etc. are permitted with each time_in_force/order_type is not documented beyond 'market orders RTH only'.
- No idempotency key / client order id on live place order (only remark <= 64 bytes). Docs for sim explicitly say placing is not idempotent; the live page is silent on retry semantics.
- No published per-endpoint trading rate limit beyond the entry-layer 100 requests/min per IP per category; the rate-limit page's ret_code -11 envelope describes the quote gateway, and how trading routes signal business rate limiting is not stated.
- No complete trading error-code table; only scattered examples (344, 1013, 100003, 108330261, 485210001).
- Error envelopes differ three ways (live {s,errcode,errmsg}; auth failure {code,trace_id}; sim {ret_code,ret_msg,error}) and the docs do not give a unified rule.
- llms.txt 'Trading Capabilities' table (US: stocks and options only, no futures; no Korea; HK futures) disagrees with the overview page table (US futures ticked for HK/SG/MY brokers; Korea stocks; leveraged FX; crypto) and with the trading overview text listing forex and prediction markets. The overview table also shows event contracts as unsupported for every live broker while trd_market=PREDICTION, exchange=KALSHI and enable_market=17 exist.
- llms.md tells Cursor users to add https://webapi.moomoo.com/llms.txt while the published file is https://open.moomoo.com/llms.txt; AppKey dashboard URL is given as open.moomoo.com/dashboard in getting-started but webapi.moomoo.com/dashboard in llms.txt.
- openapi.yaml info.title is 'Futu OpenAPI' and is marked auto-generated; the sim-trade response schemas use additionalProperties:true, so field lists there are not closed.
- enable_market value 4 is 'China Stock Market' in yaml but 'A股通市场' (connect) in the zh page; trd_market HKCC is 'China stock market' in yaml vs 'A股通市场' in the page.
- COMEX is described as 'Commodity Exchange' in yaml and '纽约商品交易所（贵金属）' in the page (same label as NYMEX) - cosmetic.
- Scope of this read: the English .md pages and the rendered HTML were not compared line by line against the zh-cn .md mirrors, so any EN-only statements are not captured.

### Pages not read

- https://open.moomoo.com/llms-full.txt (HTTP 404 - does not exist)
- English-language .md mirrors (https://open.moomoo.com/api/trading/...) were downloaded but NOT read line by line; only zh-cn versions were studied. File sizes differ slightly (e.g. trade_event_push/auth 10653 vs 9313 bytes, heartbeat 7990 vs 6297), so EN/zh wording differences are unverified.
- Rendered HTML of the individual /zh-cn/api/trading/* pages was not fetched; the official .md mirror of each page was used instead (the docs state every page is available by appending .md).
- Crypto trading pages (/zh-cn/api/crypto_trading/*) not read - outside this area; only their path list and scopes were taken from openapi.yaml.
- https://open.moomoo.com/zh-cn/api/overview/api-authority and /zh-cn/api/overview/api-reference not read (outside this area).
- Remaining sim-trade pages (cash-info, position-list, order-list, history-order-list, max-buy-sell, modify-order, cancel-order) not read - belong to the paper-trading area.

## OVERVIEW AND PLATFORM RULES (moomoo OpenAPI REST docs under /zh-cn/api/overview/, plus changelog, llms.txt, openapi.yaml; read-only, docs host only, no call to webapi.moomoo.com)

### Endpoints

#### `POST /oauth2/register`

- Purpose: Dynamic OAuth client registration; returns client_id (no login shown in the doc example, no auth header in the curl)
- Scope: none documented
- Parameters: Header Content-Type: application/json. JSON body (as in example; required flags not tabulated by docs): redirect_uris (string[] e.g. ["http://localhost:60355/callback"]), token_endpoint_auth_method ("none" for public client; "client_secret_post" mentioned for confidential client), grant_types (["authorization_code","refresh_token"]), response_types (["code"]), client_name (string). Docs say refresh_token lifetime 'can be set to 3 hours-30 days when creating the Client' but name no request field for it.
- Response: client_id (uuid string), client_id_issued_at (unix seconds, e.g. 1782357937), client_name, redirect_uris, grant_types, token_endpoint_auth_method, response_types, registration_access_token (hex string), registration_client_uri (https://webapi.moomoo.com/oauth2/register/{client_id}), scope ("quote:read quote:write trade:read trade:write accid:*"), pkce_required (true)
- Notes: Host https://webapi.moomoo.com. Not present in openapi.yaml paths. registration_client_uri implies a client-management endpoint /oauth2/register/{client_id} but its methods are undocumented.
- Source: https://open.moomoo.com/zh-cn/api/overview/getting-started

#### `GET /oauth2/authorize/confirm`

- Purpose: Browser authorization page: user logs in, ticks scopes, approves; redirects to redirect_uri with code and state
- Scope: n/a
- Parameters: Query, all required: client_id; code_challenge = BASE64URL-ENCODE(SHA256(code_verifier)); code_challenge_method = S256 (fixed); redirect_uri (must exactly equal one registered redirect_uris entry, URL-encoded); response_type = code (fixed); state (random, CSRF). No scope query parameter is documented: scopes are selected by the user on the consent page.
- Response: Redirect: {redirect_uri}?code={authorization_code}&state={state}. Authorization code valid 5 minutes, single successful use.
- Notes: Same URL is authorizationUrl of securityScheme OAuthPKCE in openapi.yaml (x-usePkce: SHA-256, x-default-scopes: [quote:read]). Error redirect parameters are undocumented.
- Source: https://open.moomoo.com/zh-cn/api/overview/getting-started

#### `POST /oauth2/token`

- Purpose: Exchange authorization code for tokens (grant_type=authorization_code)
- Scope: n/a
- Parameters: Header Content-Type: application/x-www-form-urlencoded. Body, all required: grant_type=authorization_code; code; client_id; redirect_uri (identical to the one in the authorize URL); code_verifier (original random string).
- Response: access_token; token_type (always "Bearer"); expires_in (seconds, typically 7200); refresh_token; scope (space-separated granted scopes, example "quote:read trade:read accid:123456")
- Notes: openapi.yaml BearerAuth says bearerFormat JWT. Error response body/format undocumented.
- Source: https://open.moomoo.com/zh-cn/api/overview/getting-started

#### `POST /oauth2/token`

- Purpose: Refresh access token (grant_type=refresh_token)
- Scope: n/a
- Parameters: Header Content-Type: application/x-www-form-urlencoded. Body required: grant_type=refresh_token; refresh_token; client_id. Confidential client (token_endpoint_auth_method=client_secret_post) must additionally send client_secret.
- Response: access_token; token_type "Bearer"; expires_in 7200; scope. NO refresh_token in the response: refresh tokens are not rotated, keep the original.
- Notes: Refresh works until refresh_token itself expires (default 14 days from issue per getting-started; 3 hours-30 days configurable at client creation). Then a new browser authorization is needed.
- Source: https://open.moomoo.com/zh-cn/api/overview/getting-started

#### `GET /api/v1.0/server-time`

- Purpose: Get server timestamp to correct client clock skew for AppKey signing
- Scope: none shown
- Parameters: none; doc curl shows no auth headers
- Response: server_time_ms (STRING of milliseconds, e.g. "1782971427455"); note: bare object, no ret_code/ret_msg/data envelope
- Notes: Not in openapi.yaml. Only documented under AppKey section.
- Source: https://open.moomoo.com/zh-cn/api/overview/getting-started

#### `GET /api/v1.0/quote/trading-days`

- Purpose: Trading calendar; used by the docs as the first-request and signing example
- Scope: quote:read
- Parameters: Query: market (prefix e.g. HK), start (yyyy-MM-dd), end (yyyy-MM-dd). Example: ?market=HK&start=2025-12-22&end=2025-12-26
- Response: not shown on overview page (see quote area)
- Notes: OAuth: header Authorization: Bearer {access_token}. AppKey: X-Api-Key, X-Timestamp, X-Nonce, Authorization: {signature_base64}.
- Source: https://open.moomoo.com/zh-cn/api/overview/getting-started

### Rules

- **Hosts**: HTTP API https://webapi.moomoo.com ; WebSocket quote wss://webapi-quote.moomoo.com/ws ; WebSocket trade wss://webapi-trade.moomoo.com/ws ; MCP https://mcp.moomoo.com/mcp ; console https://open.moomoo.com/dashboard (llms.txt also lists https://webapi.moomoo.com/dashboard). Plain REST/HTTP, no SDK needed. llms.txt: use webapi.moomoo.com only, never mix with the other product line. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Path versioning**: No versioning policy page. Observed prefixes in openapi.yaml: /api/v1.0/quote/... (221 paths), /api/v1.0/accounts/... (14), /api/v1.0/margin_ratio, /api/v1.0/sim-trade/... (8), and crypto uses /api/v1/crypto/... (7; note v1 not v1.0). OAuth endpoints are unversioned under /oauth2/. openapi.yaml info.version 1.0.0. (https://open.moomoo.com/openapi.yaml)
- **Auth methods**: Two methods. (1) OAuth 2.1 + PKCE, recommended: header 'Authorization: Bearer {access_token}', no signing, no client_id on REST calls. (2) Legacy API Key (compatible): 'X-Api-Key' + 'Authorization: {signature_base64}' (NO 'Bearer ' prefix) + X-Timestamp + X-Nonce. Every operation in openapi.yaml lists three alternatives: OAuthPKCE[scope], BearerAuth, or ApiKey+ApiNonce+ApiSignature+ApiTimestamp. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **OAuth step 1: register client**: POST https://webapi.moomoo.com/oauth2/register with JSON {redirect_uris, token_endpoint_auth_method:"none", grant_types:["authorization_code","refresh_token"], response_types:["code"], client_name}. Save client_id. Response includes pkce_required:true and scope "quote:read quote:write trade:read trade:write accid:*". Public client needs no client secret. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **OAuth step 2: authorize (PKCE)**: Generate and temporarily store state and a high-entropy code_verifier. code_challenge = BASE64URL-ENCODE(SHA256(code_verifier)), method fixed S256. Open in browser GET https://webapi.moomoo.com/oauth2/authorize/confirm?client_id=..&code_challenge=..&code_challenge_method=S256&redirect_uri=(url-encoded, exact match to registered)&response_type=code&state=.. . User logs in and selects scopes on the consent page. Browser then GETs redirect_uri?code=..&state=.. ; app must verify state equals the saved value. Authorization code: valid 5 minutes, usable once; expired/reused requires a new authorization. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **OAuth step 3: token exchange**: POST https://webapi.moomoo.com/oauth2/token, Content-Type application/x-www-form-urlencoded, body grant_type=authorization_code, code, client_id, redirect_uri (identical), code_verifier. Response: access_token, token_type=Bearer, expires_in=7200, refresh_token, scope (space separated; example 'quote:read trade:read accid:123456'). (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **OAuth step 4: refresh and token lifetimes**: access_token lifetime 2 hours (expires_in typically 7200 s). refresh_token default lifetime 14 days; can be set between 3 hours and 30 days when creating the Client. Refresh: POST /oauth2/token with grant_type=refresh_token, refresh_token, client_id (+client_secret for client_secret_post confidential clients). Refresh does NOT rotate refresh_token (response has no refresh_token). Backend maintenance does not invalidate valid refresh tokens. After refresh_token expiry a new browser authorization is required. Tokens (MCP docs: 'Access Token') can be manually invalidated from the console/Dashboard. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **OAuth step 5: calling REST**: Send only 'Authorization: Bearer {access_token}'. Server derives user, OAuth client and granted scopes from the token and checks the scope required by the endpoint. On expiry/invalid token: refresh then retry. On insufficient permission: check token scope; to widen permissions the user must re-authorize. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Scopes**: quote:read = real-time quotes, historical K-line and other market data. quote:write = manage watchlist (only POST /api/v1.0/quote/modify-user-security in yaml). trade:read = query assets, positions, orders, fills. trade:write = place/modify/cancel order and order_confirm. Query-only needs trade:read. trade:write only permits write requests at interface level; whether a market is tradable still depends on the account's enable_market from the authorized-accounts endpoint. openapi.yaml adds scope 'accid:*' = 'Access all authorized account IDs'; token responses show a narrowed form 'accid:123456'. openapi.yaml x-default-scopes: [quote:read]. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Scopes for simulated and crypto trading**: Simulated trading uses the SAME trade scopes as live trading (changelog 2026-10-27: 'sim trade changed to trade read/write permission'; openapi.yaml: GET sim-trade endpoints need trade:read, POST sim-trade orders/modify/cancel need trade:write). Crypto endpoints also use trade:read/trade:write. There is no separate paper-only scope in the docs. (https://open.moomoo.com/zh-cn/changelog)
- **Token storage**: Store OAuth tokens securely in the application (encrypted file, secure keychain); docs explicitly say NOT in environment variables. AppKey private key stays only in the developer's environment; never upload, commit, or log it. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **AppKey creation**: Log in to https://open.moomoo.com/dashboard -> console -> AppKey management: create AppKey, grant specific permissions, choose signature algorithm, upload the PUBLIC key; keep the private key locally. Asymmetric signing only. Algorithms: Ed25519 (sign the canonical string directly) or RSA-SHA256 (SHA256 of canonical string, then RSA PKCS#1 v1.5). (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **AppKey REST canonical string to sign (exact)**: Five fields joined by '\n': {timestamp_ms} + "\n" + {http_method} + "\n" + {request_path} + "\n" + {query_string} + "\n" + {body_part}. timestamp_ms = same ms value as header X-Timestamp. http_method uppercase (GET, POST). request_path = URL path without host and query (e.g. /api/v1.0/quote/trading-days). query_string = raw query exactly as sent, without leading '?', same parameter order and URL encoding; empty string if none. body_part = lowercase hex SHA256 of the raw request body bytes (do not re-serialize JSON); empty string if no body. Never drop a newline even when query_string or body_part is empty. Documented example (GET, no body): '1782357937000\nGET\n/api/v1.0/quote/trading-days\nmarket=HK&start=2025-12-22&end=2025-12-26\n' (trailing \n joins the empty body_part). Signature bytes are Base64-encoded into the Authorization header. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **AppKey request headers**: All required: X-Api-Key = AppKey ID; Authorization = Base64 signature with no 'Bearer ' prefix; X-Timestamp = client current millisecond timestamp, identical to timestamp_ms in the signed string; X-Nonce = random string for replay protection, only letters/digits/underscore/hyphen, length 1-64. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Timestamp skew**: If client timestamp differs from server time by more than the threshold (default 5 seconds) the API returns error -12006. Fetch server time via GET https://webapi.moomoo.com/api/v1.0/server-time -> {"server_time_ms":"1782971427455"}. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **WebSocket auth differs from REST (cross-reference)**: WebSocket AppKey signing string is different: '{timestamp_ms}\n{nonce}\nWEBSOCKET\nws/auth'; do not reuse the REST canonical string. WS auth frame: {action:'auth', data:{auth_type:'oauth2'\|'appkey', authorization:'Bearer {access_token}' or signature, credential_id, timestamp_ms, nonce}}. A refresh frame must be sent at most every 10 minutes (5 recommended) or the server disconnects. (https://open.moomoo.com/zh-cn/api/quote/push/auth)
- **Common error codes (gateway level)**: HTTP 401 / -12006 WebAPI auth failure (incl. timestamp skew); HTTP 439 / -12009 blocked by WebAPI security protection (check interface permission, e.g. trade read/write authorization); HTTP 429 / -12011 request rate limited; HTTP 401 / -12102 token expired (refresh it); HTTP 504 / -12301 request timeout (retry later). HTTP status column added 2026-11-06. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Business error codes (quote / sim-trade envelope)**: Business failures normally still return HTTP 200; read the body. ret_code: 0 success; -3 invalid parameter / invalid page token (error.code invalid_parameter, invalid_page_token); -5 backend_biz_error (e.g. sim order not created); -7 invalid symbol; -8 unsupported; -9 permission denied; -11 rate limited (error.code rate_limited) or history target pending (history_quota_busy, retry after 1 s); -12 history_quota_exceeded; -13 quota_unavailable (dependency unavailable, not zero usage). error.code string set per yaml: invalid_parameter / invalid_symbol / unsupported / permission_denied / no_data / rate_limited / backend_biz_error / internal_error (+ history_quota_busy, history_quota_exceeded, quota_unavailable, invalid_page_token). All 257 response entries in openapi.yaml declare only HTTP '200'. (https://open.moomoo.com/openapi.yaml)
- **Response envelopes (three families)**: (a) Quote and sim-trade: {ret_code:int, ret_msg:string, data:{...}, error:{code:string,message:string}} with pagination at TOP level ('pagination', not inside data); some published quote endpoints use the newer {code, message, data}. (b) Live trading /api/v1.0/accounts/...: {s:string (required, 'ok' on success), d:{...}, errcode:int32, errmsg:string}. (c) Crypto /api/v1/crypto/...: {code:int32 (0 success), msg:string, data:{...}}. /api/v1.0/server-time and /oauth2/* return bare objects. null means value not obtained and is distinct from omitted, empty array, and 0 (nullable: true in yaml). (https://open.moomoo.com/zh-cn/api/quote/overview)
- **Rate limits**: Entry layer per IP: each class (quote, trading, crypto, sim-trade) at most 100 requests per minute per IP. Quote gateway additionally applies dynamic business limits (per user, user+endpoint, user+endpoint-group, single endpoint, or global); multiple connections/app instances may share a counter; thresholds/windows are set by current policy and are not published. Any one rule can reject. Frequency limits are separate from history/subscription quotas. Quote business throttling usually returns HTTP 200 with ret_code=-11 and error.code=rate_limited (new envelope: code=-11 + message); entry throttling returns HTTP 429 (-12011). Retry-After header = suggested seconds (integer, min 1). Example body: {ret_code:-11, ret_msg:'rate limit exceeded', error:{code:'rate_limited', message:'too many requests, retry after 2s'}}. Retry only safe GETs with backoff (Retry-After else 2^attempt, on 429 or ret_code/code in (-11,-13)); do not apply to order writes. (https://open.moomoo.com/zh-cn/api/overview/rate-limit)
- **History K-line throttling and token**: For history K-line only a valid page_token exempts rules flagged as 'first request'; global/endpoint/other user rules still apply; next_time alone counts as a first request. page_token = pagination.next_page_token (48 lowercase hex chars), valid 15 minutes, bound to user and to symbol/start/ktype/autype/num/extended_time/pred_side which must stay unchanged. If quota protection is disabled no token is returned and sending page_token yields -8 unsupported. (https://open.moomoo.com/zh-cn/api/quote/pagination)
- **Quotas (subscription and history K-line)**: History K-line quota = number of distinct symbols whose history can be pulled per 7 days. Tiers (subscription / history K-line / option subscription / option history K-line): total assets < HKD 10k incl. no account: 100/100/20/20; assets >= HKD 10k: 300/300/60/60; any of assets >= HKD 500k, monthly trades > 200, monthly turnover > HKD 2M: 1000/1000/200/200; any of assets >= HKD 5M, monthly trades > 2000, monthly turnover > HKD 20M: 2000/2000/400/400. One symbol x one subscription type = 1 unit, released on unsubscribe. Option quota: one option chain (same expiry, incl. combos) x one type = 1 unit; option quota is independent of other quota. Monthly figures = max(previous calendar month, current month); futures turnover multiplied by adjustment factor (default 0.1). Auto-assigned; new deposits take effect within 2 hours; in-transit assets excluded. History normal pool, option-chain pool and subscription pool are metered separately. (https://open.moomoo.com/zh-cn/api/overview/api-authority)
- **Market data permissions (US relevant)**: API quote permission is not identical to the app's. US stocks/ETFs (NYSE, AMEX, Nasdaq) and US sectors: LV3 free during promotion (Nasdaq Basic + TotalView + NYSE ArcaBook; ArcaBook depth needs the non-professional questionnaire). US OTC: not available. US options (incl. index options): LV1 free if total assets > HKD 20000, otherwise buy the OPRA LV1 card. US futures: need futures account plus CME Group/CME/CBOT/NYMEX/COMEX LV2 card. US indices: not available. HK: mainland-verified clients free LV2, international free LV1 (cards for LV2/SF). A-shares: mainland-verified free LV1, international not supported. SG, MY, JP, event contracts: not available. Crypto: free during promotion. (https://open.moomoo.com/zh-cn/api/overview/api-authority)
- **Trading coverage and simulation**: Simulated trading column in the overview table: HK stocks/warrants yes, HK options yes, HK futures yes; US stocks yes, US options yes, US index options no, US futures yes; A-shares yes; SG futures yes; JP futures yes; SG/JP/KR/MY/AU/CA stocks, forex, crypto, event contracts no. Live trading by broker (moomoo HK, US, SG, AU, MY, CA, JP) per table; US stocks and options are supported by all seven. HK options footnote: includes index options and needs a futures account. Crypto needs crypto permission. Before trading a market confirm the corresponding business account is opened. llms.txt guidance: default to simulated environment; live trading requires explicit user confirmation and trade password. (https://open.moomoo.com/zh-cn/api/overview/)
- **Symbol format**: {market}.{code}, e.g. HK.00700, US.AAPL, SH.600519. Prefixes: HK, US, SH, SZ, SG, JP, AU, CA, BMS (Malaysia), KR (quote overview only). yaml path-param pattern: ^[A-Z0-9_]+\.[A-Za-z0-9_.\-]+$ , maxLength 64. (https://open.moomoo.com/zh-cn/api/quote/overview)
- **Time formats and time zones**: Quote APIs: mostly Unix milliseconds (e.g. listing_date), some fields seconds (e.g. wrt_maturity_date). Trading and crypto business times: Unix MICROseconds, 16 digits (order create_time, history query start/end, cash-log begin_time). Auth header X-Timestamp: milliseconds. Date fields: YYYY-MM-DD in the security's market time zone. K-line items carry time_key (ms), date (YYYYMMDD int) and time_zone (minutes offset from UTC, e.g. 480 HK, -300 US). Ratios are percentages: 1.23 means 1.23%. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Pagination conventions**: Not uniform; follow each endpoint. (1) Legacy cursor (plate stocks, screeners): request next_key + limit; continue with pagination.next_key; stop at pagination.has_more=false. (2) List endpoints (ARK, industry chain, combinable events) and trading/crypto/cash-log: page_flag + page_size; continue with returned page_flag; stop at completed=true. (3) History K-line: first end or next_time; continue with page_token = pagination.next_page_token, else data.next_time; stop at has_more=false. (4) Date-range endpoints: adjust the date range. First-page cursor omitted or empty string; cursors are opaque; do not infer the end from a short or empty page; totals only on some endpoints. Never send next_key to trading or crypto APIs. (https://open.moomoo.com/zh-cn/api/quote/pagination)
- **Account identifier**: acc_id in trading paths = account_id from GET /api/v1.0/accounts/authorized_trd_accs, passed as a decimal string; account_id is uint64 and may exceed JS safe integer (parse as string/BigInt). Choose by security_firm, then enable_market, then acc_type; do not default to the first account when several match. (https://open.moomoo.com/zh-cn/api/trading/overview)
- **Fees**: No extra API fee for trading or crypto trading; commissions equal the app's (per-broker fee pages linked). Some market data requires buying quote cards. Platform reserves the right to change API quote subscription, authorization scope and pricing. (https://open.moomoo.com/zh-cn/api/overview/api-fee)
- **Machine-readable docs**: llms.txt at https://open.moomoo.com/llms.txt; every doc page available as Markdown by appending .md to the URL; OpenAPI 3.0 spec at https://open.moomoo.com/openapi.yaml. No llms-full.txt. (https://open.moomoo.com/zh-cn/api/overview/llms)
- **Changelog 2026 (all entries present; earliest is 2026-10-10)**: 11-18 BREAKING quote: unusual technical/capital/derivatives summaries switched POST->GET with repeated query params. 11-12 LLMs page adds grid-strategy demo. 11-09 sim-trade aligned: market = account's market_id (US stock/ETF/option use 100 US margin account); positions market required; modify needs both new_qty and new_price; order_side only 1/2, order_type only 1/3; -5 backend_biz_error when order not created; string types for id/qty/price/time. 11-06 snapshot adds multi-period historical closes; common error codes gain HTTP statuses. 11-03 quote docs aligned (history K-line token paging, dynamic rate limits); order/modify result handling (need confirm, jump url); order_type classes documented, multi-leg via order_class=MLEG; order fees unsupported for CA accounts. 10-29 unusual summaries added (POST). 10-28 api-authority and api-fee pages added. 10-27 max qty gets optional session (US only); sim-trade moved to trade read/write permission and order query requires market; new event-contract milestones, influencer holdings, historical top brokers. 10-26 many new quote endpoints; news endpoints removed from docs; trading enums moved to naming dictionary. 10-23 trailing stop (TRAILING_STOP, TRAILING_STOP_LIMIT, PositionOpenType) and algo orders (TWAP/VWAP/POV/SLICER/PEG + _LIMIT, ICEBERG_LIMIT, algo_info). 10-20 BREAKING news/search changes (community-search, search-quote page_size, data.items), gamma exposure and OI distribution added, six endpoints removed. 10-19 cash_logs, combo_trading_info, order fees, margin_ratio added; forex and event-contract trading, IOC. 10-10 Japan broker support. (https://open.moomoo.com/zh-cn/changelog)

### Enums

- `OAuth scopes`: quote:read \| quote:write \| trade:read \| trade:write \| accid:* (all authorized account IDs; narrowed form accid:{account_id} seen in token response examples)
- `token_endpoint_auth_method`: none (public client + PKCE, the documented main flow) \| client_secret_post (confidential client; client_secret in body)
- `grant_types / response_types / code_challenge_method`: grant_types: authorization_code, refresh_token; response_types: code; code_challenge_method: S256 only
- `AppKey signature algorithms`: Ed25519 \| RSA-SHA256 (PKCS#1 v1.5 + SHA256)
- `Gateway error codes (HTTP status / code)`: 401/-12006 auth failed (also timestamp skew > 5 s); 439/-12009 security protection block (permission/scope); 429/-12011 rate limited; 401/-12102 token expired; 504/-12301 timeout
- `Business ret_code (quote / sim-trade)`: 0 success; -3 invalid parameter or invalid page token; -5 backend_biz_error; -7 invalid symbol; -8 unsupported; -9 permission denied; -11 rate limited or history target pending; -12 history quota exceeded; -13 quota/rate service unavailable
- `error.code strings`: invalid_parameter, invalid_symbol, unsupported, permission_denied, no_data, rate_limited, backend_biz_error, internal_error, history_quota_busy, history_quota_exceeded, quota_unavailable, invalid_page_token
- `Market prefixes`: HK, US, SH, SZ, SG, JP, AU, CA, BMS (Malaysia), KR (listed in quote overview only)
- `language_id (seen on quote endpoints in yaml)`: 0 Simplified Chinese (default), 1 Traditional Chinese, 2 English, 4 Thai, 5 Japanese
- `Sim-trade account market_id (from sim account-list page)`: 1 HK stocks; 3 A-shares; 9 HK options; 10 HK futures; 11 US futures; 12 SG futures; 13 JP futures; 16 JP stocks; 100 US margin (US stocks/ETF/options); 102 KR margin; actual return prevails
- `Quota tiers (subscription/history K-line/option sub/option history)`: 100/100/20/20; 300/300/60/60; 1000/1000/200/200; 2000/2000/400/400

### Gaps and contradictions in the docs

- No paper-only authorization exists in the docs: simulated trading uses the same OAuth scopes trade:read / trade:write as live trading (changelog 2026-10-27 + openapi.yaml). A token able to place sim orders is, at scope level, also able to place live orders on any account covered by its accid scope. Whether the consent page lets the user restrict accid to chosen accounts, and whether sim accounts appear there, is NOT documented.
- accid scope is undocumented in prose: it appears only in the register response ('accid:*'), token response examples ('accid:123456') and the yaml scheme description. How it is selected (consent page vs request), whether it lists sim account ids, and what error is returned for an out-of-scope acc_id are all unstated. The authorize URL has no documented 'scope' query parameter at all.
- AppKey permissions: docs only say to 'authorize specified permissions' when creating an AppKey in the dashboard; the available permission set, whether it maps to the four scopes, whether it can be limited to sim accounts or read-only, and IP allow-listing are not described on public pages (dashboard requires login, not opened).
- Whether creating an OAuth client or AppKey requires an opened (funded/real) brokerage account: llms.txt says 'Log in to the moomoo App and complete account opening' first; quota table has a tier 'including accounts not yet opened'. Docs do not state whether a sim-only user can authorize.
- Refresh token lifetime: getting-started says default 14 days, configurable 3 hours-30 days 'when creating the Client', but the /oauth2/register example has no such field and no field name is given. English MCP page says tokens expire 'after 14 days of inactivity' while zh-cn MCP page and getting-started imply a fixed 14 days from issue; sliding vs absolute expiry is ambiguous. Since refresh does not rotate the refresh token, a hard re-authorization every <=30 days appears unavoidable.
- X-Nonce: format given (1-64 chars, [A-Za-z0-9_-]) but uniqueness window / replay cache duration is not documented. Timestamp skew threshold is 'default 5 seconds' (very tight) with no statement whether it is configurable; error for skew shares -12006 with all other auth failures.
- Signing details left unstated: whether request_path must be percent-encoded as sent, treatment of a trailing slash, and whether POST bodies with empty JSON count as body. Only a GET example is given; no POST signing example and no test vector with a signature.
- Envelope inconsistency: quote/sim-trade use ret_code/ret_msg/data(+error, top-level pagination); some quote endpoints use code/message/data; live trading uses s/d/errcode/errmsg; crypto uses code/msg/data; server-time and oauth2 return bare objects. The task's assumed single ret_code/ret_msg/data envelope is not universal. The value of 's' on failure and the live-trading errcode list are not documented in the overview.
- HTTP status inconsistency: openapi.yaml declares only '200' for every operation, sim-trade page says HTTP status is always 200, yet getting-started lists 401, 439 (non-standard), 429 and 504 for gateway errors. The body shape accompanying 401/439/429/504 (which envelope carries -12006 etc.) is not shown.
- Rate-limit numbers: only the per-IP entry limit (100/min per interface class) is published; per-user/per-endpoint business thresholds are explicitly unpublished and dynamic. No rate-limit headers other than Retry-After. No stated limits for trading order frequency in the overview.
- OAuth endpoints (/oauth2/register, /oauth2/authorize/confirm, /oauth2/token) and /api/v1.0/server-time are absent from openapi.yaml paths (only authorizationUrl/tokenUrl in the security scheme). No revocation, introspection, or discovery (.well-known) endpoint is documented; OAuth error response format is undocumented. registration_access_token / registration_client_uri are returned but their use is not explained. Rate limits or abuse controls for anonymous /oauth2/register are not stated.
- openapi.yaml says BearerAuth bearerFormat JWT; prose docs never state the token is a JWT or which claims it carries.
- Versioning: no versioning or deprecation policy page; crypto uses /api/v1/ while everything else uses /api/v1.0/. Changelog shows breaking changes shipped without version bumps (e.g. 2026-11-18 POST->GET, 2026-10-20 removals). Changelog starts at 2026-10-10; no earlier 2026 entries exist.
- Branding/host inconsistencies: openapi.yaml title is 'Futu OpenAPI' and api-reference description says 富途 OpenAPI; LLMs page gives https://webapi.moomoo.com/llms.txt for Cursor while the canonical file is https://open.moomoo.com/llms.txt; llms.txt lists Dashboard at https://webapi.moomoo.com/dashboard while getting-started uses https://open.moomoo.com/dashboard; some quote-card links point to futufin.com domains.
- Market coverage inconsistencies: overview quote table marks SG, MY, JP, AU quotes as not available for moomoo users and api-authority says 'not supported', while llms.txt market coverage and quote overview list those markets as covered. Overview says US index quotes are unavailable but US index options are tradable on some brokers. llms.txt trading table says US futures '—' while the overview table marks US futures as supported for sim and several brokers. Overview lists KR trading; llms.txt has no KR.
- Pagination: llms.txt says quote APIs use next_key/limit and trading/crypto use page_flag/page_size, but quote pagination page says some quote list endpoints also use page_flag/page_size and history K-line uses page_token/next_time; per-endpoint docs must be followed. Default and maximum page sizes are not given at platform level.
- Time-zone handling for intraday timestamps beyond 'market time zone for dates' is not specified at platform level; yaml history-kline example puts placeholder ms values in date and time_zone fields (example data is illustrative, not real), and the description gives '-300 (US DST)' which is unusual (US EDT is -240), so the time_zone field semantics need empirical confirmation.
- Verification limits of this read: only published .md sources and the yaml were read verbatim; the rendered HTML pages were not compared line by line against the .md, and the yaml (35k+ lines) was scanned by pattern rather than read in full, so per-endpoint details belong to the other areas.

### Pages not read

- https://open.moomoo.com/llms-full.txt -> HTTP 404 (does not exist)
- https://open.moomoo.com/zh-cn/api/overview/authentication.md and /api/overview/authentication.md -> HTTP 404 (no dedicated authentication page; auth lives in getting-started)
- https://open.moomoo.com/zh-cn/api/overview/error-codes.md and /api/overview/error-codes.md -> HTTP 404 (no dedicated REST error-code page)
- https://open.moomoo.com/zh-cn/api-reference (interactive Scalar page) -> only the markdown stub is readable; rendered content comes from openapi.yaml
- https://open.moomoo.com/dashboard (console: AppKey management, OAuth client settings, token revocation) -> requires login, NOT opened by design
- OAuth discovery metadata on webapi.moomoo.com (/.well-known/...) -> NOT fetched (API host, outside docs; not referenced by docs)
- Rendered HTML of the overview pages was not read verbatim; the .md sources the site publishes for each page were used instead

## SIMULATED TRADING (moomoo OpenAPI REST, /api/v1.0/sim-trade/*) — read 2026-11-27 via public docs only. Host https://webapi.moomoo.com. Method caveat: all pages were read through a summarising fetcher, so values are extracted/paraphrased rather than raw-copied; the openapi.yaml sim-trade block (approx. chars 1,383,000-1,500,000 of 1,507,879) was read in four overlapping windows that agreed with each other.

### Endpoints

#### `GET /api/v1.0/sim-trade/accounts`

- Purpose: List the logged-in user's simulated accounts (source of acc_id and account market_id).
- Scope: openapi.yaml security alternatives: OAuthPKCE [trade:read] \| BearerAuth [] \| ApiKey+ApiNonce+ApiSignature+ApiTimestamp. operationId simTradeAccountList, tag 'SimTradeAccount & Positions', x-api-id sim_trade.account_list.
- Parameters: None. User identity comes from the auth header. Example: curl -s "https://webapi.moomoo.com/api/v1.0/sim-trade/accounts" -H "Authorization: Bearer <AccessToken>". yaml notes account_title is localised by the request language header (header name not captured).
- Response: Envelope: ret_code (int, required), ret_msg (string, required), data (object), pagination (nullable), error (SimTradeErrorBlock). data.accounts[]: account_id (string; full 64-bit ID, use as acc_id), broker_id (int64; currently always 0), market_id (int64; pass as `market` to all other sim endpoints), intra_account_id (int64; short display number, currently always 0), account_type (int; 1=personal practice, 2=competition), account_title (string). Example: {account_id:"<ACC_ID>", broker_id:0, market_id:100, intra_account_id:0, account_type:1, account_title:"US Margin Account [Paper Trading]"}. Nullability not stated on HTML page; yaml marks none nullable.
- Notes: HTTP status always 200; check ret_code. Only documented error example on page: -3 invalid_parameter. market_id list is annotated 'actual response prevails'.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/account-list

#### `GET /api/v1.0/sim-trade/{acc_id}/cash-info`

- Purpose: Simulated account cash/assets.
- Scope: OAuthPKCE [trade:read] \| BearerAuth \| ApiKey set. operationId simTradeCashInfo, x-api-id sim_trade.cash_info.
- Parameters: acc_id (path, string, required). NO market parameter (unlike every other per-account sim endpoint). Example: /api/v1.0/sim-trade/<ACC_ID>/cash-info
- Response: data: balance (string; cash balance), hold (string; frozen), max_power_long (string; max buying power), total_asset (string; net asset value), mv (string; position market value), long_mv (string), short_mv (string), unrealized_profit (string\|null), realized_profit (string\|null). Example: balance "1000000", hold "0", max_power_long "2000000", total_asset "1000000", mv/long_mv/short_mv "0", unrealized_profit null, realized_profit null. No currency field.
- Notes: yaml (not HTML) says currency must be inferred from account market: 1=HKD, 3=CNH, 16=JPY, 100=USD, 102=KRW. Decimal precision/sign conventions not documented. All amounts are decimal strings.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/cash-info

#### `GET /api/v1.0/sim-trade/{acc_id}/positions`

- Purpose: Position list of a simulated account.
- Scope: OAuthPKCE [trade:read] \| BearerAuth \| ApiKey set. operationId simTradePositionList, x-api-id sim_trade.position_list.
- Parameters: acc_id (path, string, required); market (query, integer int64, required) = the account's market_id (e.g. 1 HK, 100 US margin); mismatch returns an error (code not specified for this endpoint). Example: /api/v1.0/sim-trade/<ACC_ID>/positions?market=1
- Response: data.positions[]: pstn_id (string), pstn_type (int; 0=long, 1=short), market (int; INSTRUMENT market 1=HK, 2=US, 3=US options, 4=HK Connect — not account market_id), symbol (string), stock_name (string), qty (string; yaml: negative for shorts), qty_avbl (string), cost_price (string), buy_avg_price (string), cur_price (string), mv (string), profit (string), profit_ratio (string; already a percentage: "-0.08" means -0.08%), unrealized_profit (string\|null), realized_profit (string\|null), today_turnover (string), today_buy_qty (string\|null), today_sell_qty (string\|null), today_buy_turnover (string\|null), today_buy_avg_price (string\|null), today_sell_turnover (string\|null), today_sell_avg_price (string\|null), today_profit (string\|null). Example: pstn_id "141990", pstn_type 0, market 1, symbol "02800", qty "500", qty_avbl "500", cost_price "24.64", cur_price "24.62", mv "12310", profit "-10", profit_ratio "-0.08116883116883117", today_turnover "-10", other today_* null.
- Notes: No pagination documented. Symbol returned without market prefix in example. Unbounded-precision decimal strings (17 significant digits in profit_ratio example) — parse as Decimal.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/position-list

#### `GET /api/v1.0/sim-trade/{acc_id}/orders`

- Purpose: Today's orders for a simulated account (the only documented way to confirm place/modify/cancel outcomes).
- Scope: OAuthPKCE [trade:read] \| BearerAuth \| ApiKey set. operationId simTradeOrderList, tag SimTradeOrders, x-api-id sim_trade.order_list.
- Parameters: acc_id (path, string, required); market (query, integer int64, required) = account market_id. No filters (no status/symbol/order_id filter), no pagination params. Example: /api/v1.0/sim-trade/<ACC_ID>/orders?market=100
- Response: data.orders[]: order_id (string), side (int; 1=buy, 2=sell, 3=sell short, 4=buy back — 'as recorded by server'), market (int\|null; instrument market 1=HK, 2=US, 3=US options, 4=HK Connect; US-margin stock AND option orders both return 2; null for some accounts), symbol (string; no market prefix, e.g. AAPL, AAPL261120C275000, 00700), stock_name (string), order_type (int; 1=limit, 3=market), status (int; 1=pending new/待提交, 2=submitted, 3=partially filled, 4=filled, 5=cancelled, 6=rejected, 7=partially filled then cancelled), qty (string), cum_qty (string; filled qty), price (string), avg_fill_price (string), aux_price (string\|null; stop trigger price), time_in_force (int\|null; 0=day, 1=GTC; null when not returned for some accounts), order_trade_time_type (int\|null; 0=unset, 1=regular session only, 2=include pre/post; null when not returned), create_time (string; Unix MICROseconds), update_time (string; Unix microseconds), text (string; remark). Example: order_id "1294505", side 1, market 2, symbol "AAPL", stock_name "Apple", order_type 1, status 5, qty "1", cum_qty "0", price "1", avg_fill_price "0", aux_price null, time_in_force 0, order_trade_time_type 1, create_time "1794192328000000", update_time "1794192328000000", text "".
- Notes: yaml says sorted newest first (HTML silent). No pagination documented for today's orders. No fills/deals endpoint exists for sim-trade: fills must be derived from cum_qty/avg_fill_price/status. 'Today' boundary (timezone/trading day) not defined.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/order-list

#### `GET /api/v1.0/sim-trade/{acc_id}/history-orders`

- Purpose: Historical orders with optional time range and cursor pagination.
- Scope: OAuthPKCE [trade:read] \| BearerAuth \| ApiKey set. operationId simTradeHistoryOrderList, tag SimTradeOrders, x-api-id sim_trade.history_order_list.
- Parameters: acc_id (path, string, required); market (query, integer int64, required) = account market_id; time_begin (query, int64, optional; Unix microseconds; yaml: must be < time_end); time_end (query, int64, optional; Unix microseconds); page_size (query, integer int64, optional, default 50; max not documented); next_key (query, string, optional; omit on first request, then pass previous pagination.next_key). Example: /api/v1.0/sim-trade/<ACC_ID>/history-orders?market=100&page_size=10
- Response: data.orders[]: identical item schema and enums to today's orders (order_id, side, market, symbol, stock_name, order_type, status, qty, cum_qty, price, avg_fill_price, aux_price, time_in_force, order_trade_time_type, create_time, update_time, text). pagination is a TOP-LEVEL sibling of ret_code/data (not inside data): pagination.next_key (string, example "0"), pagination.has_more (boolean, example false).
- Notes: Loop until has_more=false. Undocumented: max page_size, default/max time range when time_begin/time_end omitted, inclusivity of bounds, sort order, meaning of next_key "0", whether today's orders are included. Sim uses next_key+page_size here, which differs from the overview convention that trading APIs use page_flag/page_size.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/history-order-list

#### `GET /api/v1.0/sim-trade/{acc_id}/max-buy-sell`

- Purpose: Max buy/sell quantity for a symbol in a simulated account.
- Scope: OAuthPKCE [trade:read] \| BearerAuth \| ApiKey set. operationId simTradeMaxBuySell, tag SimTradeTrading, x-api-id sim_trade.max_buy_sell.
- Parameters: acc_id (path, string, required); market (query, integer int64, required) = account market_id; symbol (query, string, required; MARKET.CODE e.g. US.AAPL, US.AAPL261120C275000, or bare code); order_type (query, integer int64, required, enum [1,3]: 1=limit, 3=market); price (query, string, optional; required for limit, may be omitted for market); order_id (query, string, optional; original order ID when sizing a modification). Example: /api/v1.0/sim-trade/<ACC_ID>/max-buy-sell?market=100&symbol=US.AAPL&order_type=1&price=1
- Response: data: max_cash_buy_qty_round_lot (string), max_margin_buy_qty_round_lot (string\|null; null for non-margin accounts), max_sell_qty_round_lot (string), max_sell_short_qty (string), max_buy_back_qty (string), required_im_long (string\|null; futures only), required_im_short (string\|null; futures only). Example: "999999", "1999999", "0", "4868", "0", null, null.
- Notes: Returns max_sell_short_qty/max_buy_back_qty although place-order only accepts side 1/2. No order_trade_time_type or side parameter.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/max-buy-sell

#### `POST /api/v1.0/sim-trade/{acc_id}/orders`

- Purpose: Place a simulated order.
- Scope: OAuthPKCE [trade:write] \| BearerAuth \| ApiKey set. operationId simTradeInputOrder, tag SimTradeTrading, x-api-id sim_trade.input_order.
- Parameters: Path: acc_id (string, required). JSON body (Content-Type: application/json), required [market, symbol, order_type, order_side, qty]: market (integer; account market_id, must match acc_id); symbol (string; MARKET.CODE e.g. US.AAPL / US.AAPL261120C275000, or bare code); order_type (integer, enum [1,3]: 1=limit, 3=market); order_side (integer int64, enum [1,2]: 1=buy, 2=sell — only these two supported in sim); qty (string); price (string, optional; required for limit, may be omitted for market); text (string, optional, max 100 bytes / yaml maxLength 100; stored only); order_trade_time_type (integer, optional, enum [0,1,2]: 0=unset, 1=regular session only, 2=include pre/post-market — US margin accounts only; default not documented). There is NO time_in_force request field. Example body: {"market":100,"symbol":"US.AAPL","order_type":1,"order_side":1,"qty":"1","price":"1","order_trade_time_type":1}
- Response: data.order_id (string; server-generated, yaml says it does not change over the order lifecycle). Example success: {ret_code:0, ret_msg:"success", data:{order_id:"1294505"}}. Failure examples: {ret_code:-3, ret_msg:"invalid request", error:{code:"invalid_parameter", message:"invalid request"}}; {ret_code:-5, ret_msg:"backend business error", error:{code:"backend_biz_error", message:"backend business error"}} (server did not create the order, e.g. market does not match account).
- Notes: NOT idempotent; no client order id / idempotency key. On timeout or unknown result, query today's orders before retrying. yaml: time_in_force is read-only, not accepted; new orders default to 0 (day) — GTC cannot be set. No stop/aux_price input despite aux_price in responses. ret_code 0 means order accepted/created, not filled; no trade-password/unlock step documented for sim.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/input-order

#### `POST /api/v1.0/sim-trade/{acc_id}/orders/{order_id}/modify`

- Purpose: Modify quantity and/or price of a simulated order.
- Scope: OAuthPKCE [trade:write] \| BearerAuth \| ApiKey set. operationId simTradeModifyOrder, x-api-id sim_trade.modify_order.
- Parameters: Path: acc_id (string, required), order_id (string, required; original order ID). JSON body required [market, new_qty, new_price]: market (integer; account market_id); new_qty (string; send original value if unchanged); new_price (string; send original value if unchanged; for market orders send the order's current price and the server reprices). Example: POST .../sim-trade/<ACC_ID>/orders/1294505/modify body {"market":100,"new_qty":"2","new_price":"1.01"}
- Response: data.order_id (string; echo of path order_id). Example: {ret_code:0, ret_msg:"success", data:{order_id:"1294505"}}.
- Notes: Only orders with status=2 (submitted) can be modified. Order ID is unchanged by modify. Docs do NOT say whether ret_code 0 means the change is applied or merely accepted, and give no idempotency/retry guidance; the response carries no new qty/price/status, so the result must be confirmed by re-reading GET orders (qty, price, update_time, status). Cannot change order_type, session or TIF.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/modify-order

#### `POST /api/v1.0/sim-trade/{acc_id}/orders/{order_id}/cancel`

- Purpose: Cancel an unfilled simulated order.
- Scope: OAuthPKCE [trade:write] \| BearerAuth \| ApiKey set. operationId simTradeCancelOrder, x-api-id sim_trade.cancel_order.
- Parameters: Path: acc_id (string, required), order_id (string, required). JSON body required [market]: market (integer; account market_id). Example: POST .../sim-trade/<ACC_ID>/orders/1294505/cancel body {"market":100}
- Response: data.order_id (string; echo). Example: {ret_code:0, ret_msg:"success", data:{order_id:"1294505"}}.
- Notes: HTML page: only status=2 (submitted) orders can be cancelled (yaml operation description omits this). Docs silent on whether success means cancelled vs. cancel-requested, on idempotency, and on the error returned for already-final orders; confirm by polling GET orders until status is 5 (cancelled) or 7 (partially filled then cancelled) — or 4 if it filled first. Whether status=3 (partially filled) can be cancelled is contradictory/unclear given status 7 exists.
- Source: https://open.moomoo.com/zh-cn/api/sim-trade/cancel-order

### Rules

- **Scope / paper-only isolation**: Sim-trade endpoints use the SAME scopes as live trading: reads need trade:read, place/modify/cancel need trade:write (or BearerAuth, or the AppKey signature header set). The spec defines no simulated-only scope, so a token able to place sim orders also carries live trade:write scope; isolation to paper must be enforced client-side by only ever calling /api/v1.0/sim-trade/* paths. The docs do not describe any server-side way to restrict a token/AppKey to simulated accounts (the accid:* scope exists but its semantics were not read in this area). (https://open.moomoo.com/openapi.yaml)
- **Auth headers**: OAuth: Authorization: Bearer {access_token} (access token valid 2 h; refresh token default 14 days, configurable 3 h-30 days). Legacy AppKey: X-Api-Key, Authorization = Base64 signature without Bearer prefix (Ed25519 or RSA-SHA256), X-Timestamp (ms, must match signed text), X-Nonce (1-64 chars, letters/digits/_/-). Clock skew > 5 s gives -12006; server time at GET /api/v1.0/server-time. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Envelope and error detection**: Sim-trade business responses are always HTTP 200; success iff ret_code == 0. Failure carries ret_code != 0, ret_msg, and error{code,message}. Envelope keys: ret_code, ret_msg, data, pagination (top-level, nullable), error. Gateway-level failures (auth, rate limit, timeout) can still be non-200 (401/429/439/504) with -12xxx codes. (https://open.moomoo.com/zh-cn/api/sim-trade/input-order)
- **acc_id / market pairing**: acc_id = accounts[].account_id (string, full 64-bit); `market` = that same account's market_id and is required on every per-account endpoint except cash-info (query param on GETs, JSON body field on POSTs). Mismatch fails; place-order documents this as ret_code -5 backend_biz_error. US stocks, ETFs and US options all trade in the market_id=100 account. (https://open.moomoo.com/zh-cn/api/sim-trade/account-list)
- **Two market numberings**: Account market_id (1,3,9,10,11,12,13,16,100,102) and the order/position `market` field (1 HK, 2 US, 3 US options, 4 HK Connect) are separate enumerations and must not be mixed. Order `market` may be null and US-margin option orders report 2, not 3. (https://open.moomoo.com/zh-cn/api/sim-trade/order-list)
- **Order duration / time_in_force**: Place-order accepts no time_in_force; per openapi.yaml it is read-only and new orders default to 0 (day). GTC (1) can appear in responses but cannot be requested. time_in_force in order responses is nullable — treat null as 'not returned', not as day or GTC. (https://open.moomoo.com/openapi.yaml)
- **Trading session**: order_trade_time_type is optional on place-order: 0 unset, 1 regular only, 2 include pre/post (US margin accounts only). Default when omitted is not documented; response value may be null. To be deterministic, send 1 or 2 explicitly for US orders. (https://open.moomoo.com/zh-cn/api/sim-trade/input-order)
- **Idempotency of place order**: Place order is explicitly non-idempotent and has no client order ID field. After a timeout/unknown result, query today's orders first and only retry if no matching order exists. The only client-controlled tag is `text` (<=100 bytes, stored and echoed in order lists), which can be used as a correlation marker. (https://open.moomoo.com/zh-cn/api/sim-trade/input-order)
- **Confirming modify / cancel**: Modify and cancel responses only echo order_id. Docs do not state whether ret_code 0 means completed or merely accepted, and say nothing about idempotency. Final state must be confirmed via GET /sim-trade/{acc_id}/orders (status 5 or 7 for cancel; qty/price/update_time for modify). Only status=2 orders may be modified or cancelled. (https://open.moomoo.com/zh-cn/api/sim-trade/cancel-order)
- **Modify semantics**: new_qty and new_price are both mandatory on every modify; send the original value for the unchanged one. For market orders send the current price as new_price and the server reprices. order_id stays the same after modification. (https://open.moomoo.com/zh-cn/api/sim-trade/modify-order)
- **History pagination**: Cursor pagination: page_size default 50; first call omits next_key; subsequent calls pass pagination.next_key; stop when pagination.has_more is false. pagination sits at the response top level beside data. time_begin/time_end are optional Unix-microsecond int64, time_begin < time_end. (https://open.moomoo.com/zh-cn/api/sim-trade/history-order-list)
- **Numeric and time formats**: All quantities, prices and amounts are JSON strings (qty, price, new_qty, new_price, cum_qty, avg_fill_price, balances, P&L), with unpadded decimals and possibly long binary-float expansions (e.g. "-0.08116883116883117"); parse with Decimal. IDs (account_id, order_id, pstn_id) are strings. create_time/update_time are strings of Unix MICROseconds; time_begin/time_end query values are int64 microseconds. profit_ratio is already in percent units. (https://open.moomoo.com/zh-cn/api/sim-trade/position-list)
- **Order sides in sim**: Requests accept only order_side 1 (buy) and 2 (sell). Responses may show side 3 (sell short) / 4 (buy back) 'as recorded by server', and positions have pstn_type 1 (short) with negative qty per yaml — implying a sell beyond the long position in a margin account may be recorded as a short sale. This is not explicitly documented. (https://open.moomoo.com/zh-cn/api/sim-trade/order-list)
- **Rate limits**: Only an entry-layer limit is documented for sim-trade: per IP, no more than 100 requests per minute per API category (sim-trade is one category). Entry-layer limiting can return HTTP 429 with Retry-After (-12011); the sim yaml also defines ret_code -11 rate_limited inside HTTP 200. No per-endpoint or per-account sim order-rate limits are published and the yaml has no rate-limit extension. (https://open.moomoo.com/zh-cn/api/overview/rate-limit)
- **Push / WebSocket**: No push or WebSocket is documented for simulated orders. The sim-trade sidebar group has only the 9 REST pages. The live trade push (wss://webapi-trade.moomoo.com/ws) auto-pushes events for 'all trading accounts of the user' after login, but none of the pages read mention simulated accounts either way. Treat sim order state as polling-only via GET orders unless verified otherwise. (https://open.moomoo.com/zh-cn/api/trading/trade_event_push/overview)
- **Simulated coverage (overview table)**: Sim supported: HK stocks/warrants/CBBC/inline warrants, HK options, HK futures, US stocks, US options, US futures, A-shares (Connect and non-Connect), SG futures, JP futures. Not supported in sim: US index options, SG stocks, JP stocks, JP options, KR stocks, MY stocks/futures, AU stocks, CA stocks, leveraged FX, crypto, prediction-market event contracts. Column mapping was inferred from flattened page text and should be visually re-checked. (https://open.moomoo.com/zh-cn/api/overview/)
- **Symbol format**: Requests accept MARKET.CODE (US.AAPL, option US.AAPL261120C275000) or the bare code; responses return the bare code without market prefix (AAPL, 00700, 02800). (https://open.moomoo.com/zh-cn/api/sim-trade/input-order)

### Enums

- `account market_id (accounts[].market_id; the `market` request parameter of every other sim endpoint)`: 1=HK stocks, 3=China A-shares, 9=HK options, 10=HK futures, 11=US futures, 12=SG futures, 13=JP futures, 16=JP stocks, 100=US margin (US stocks, ETFs, options), 102=KR margin. Page says actual response prevails. Not a formal yaml enum (listed in descriptions as 'common values').
- `instrument market (orders[].market, positions[].market) — different numbering from account market_id`: 1=HK stocks, 2=US stocks, 3=US options, 4=HK Connect. Nullable on orders (null for some accounts); US margin account stock AND option orders both return 2.
- `account_type`: 1=personal practice account (个人训练账户), 2=competition account (比赛账户)
- `order_type (request and response)`: 1=limit, 3=market. yaml enum [1,3]. No other types (no 2, no stop/stop-limit) documented for sim.
- `order_side (place-order request body field name)`: 1=buy, 2=sell. yaml enum [1,2], format int64; 'simulated trading supports only these'.
- `side (order response field name — note it is `side`, not `order_side`)`: 1=buy, 2=sell, 3=sell short, 4=buy back (returned as recorded by server)
- `status (order)`: 1=pending new (待提交), 2=submitted (已提交), 3=partially filled, 4=filled, 5=cancelled, 6=rejected, 7=partially filled then cancelled. Only status 2 is modifiable/cancellable per docs.
- `time_in_force (response only; nullable)`: 0=day, 1=GTC; null when not returned for some accounts. Not accepted on place/modify; new orders default to 0 (day) per openapi.yaml.
- `order_trade_time_type (request optional; response nullable)`: 0=unset, 1=regular session only (仅盘中), 2=include pre/post-market (US margin accounts only). yaml request enum [0,1,2]. No overnight/24h value documented.
- `pstn_type (position direction)`: 0=long, 1=short
- `ret_code / error.code (sim-trade envelope, from openapi.yaml response descriptions)`: 0=success; -3=invalid_parameter; -5=backend_biz_error; -7=invalid_symbol; -8=unsupported; -9=permission_denied; -10=no_data; -11=rate_limited. SimTradeErrorBlock.code description additionally lists internal_error with no mapped ret_code. HTML pages show only -3 (all pages) and -5 (place order).
- `gateway-level HTTP errors (getting-started, not sim-specific)`: HTTP 401 / -12006 auth failed (also when client-server clock skew > 5 s default); HTTP 439 / -12009 security block (check API permissions e.g. trade read/write authorisation); HTTP 429 / -12011 rate limited; HTTP 401 / -12102 token expired; HTTP 504 / -12301 request timeout.
- `OAuth scopes (securitySchemes.OAuthPKCE)`: accid:*, quote:read, quote:write, trade:read (assets, positions, orders), trade:write (place/modify/cancel, secondary confirmation). Default scope quote:read. authorizationUrl https://webapi.moomoo.com/oauth2/authorize/confirm, tokenUrl https://webapi.moomoo.com/oauth2/token, PKCE S256. No sim-only / paper-only scope exists.

### Gaps and contradictions in the docs

- time_in_force default: only openapi.yaml (simTradeInputOrder description) says TIF is read-only/not accepted and new orders default to 0=day; the HTML and .md place-order pages do not mention time_in_force or order duration at all.
- Coverage vs. account enum: the overview table marks JP stocks and KR stocks as NOT supported for simulated trading, yet the account market_id enum (HTML and yaml) lists 16=JP stocks and 102=KR margin, and the yaml cash-info currency note maps 16=JPY, 102=KRW.
- Pagination convention: overview/llms.txt say trading APIs paginate with page_flag/page_size, but sim history-orders uses next_key/page_size with a top-level pagination{next_key,has_more} object (the quote-style convention).
- pagination location: the history-orders HTML prose only says orders 'additionally include' pagination; the example and yaml place it at the top level beside data, not inside data.
- Cancel rule: the HTML/.md cancel page says only status=2 orders can be cancelled; the yaml cancel operation description omits any status rule. Status 7 (partially filled then cancelled) exists, which conflicts with a literal reading that status 3 orders cannot be cancelled.
- Short positions: yaml says position qty is negative for shorts; the HTML position page is silent on sign. Requests only allow order_side 1/2, yet responses document side 3/4, pstn_type=1, short_mv and max_sell_short_qty/max_buy_back_qty — how a short is opened in sim is not explained.
- Currency: HTML cash-info page gives no currency; only the yaml says to infer it from account market (1 HKD, 3 CNH, 16 JPY, 100 USD, 102 KRW). No mapping given for 9/10/11/12/13 futures/options accounts.
- Type inconsistencies: order_side and max-buy-sell order_type are int64 in yaml while place-order order_type and body market are plain integer; query market is int64. HTML just says int.
- Error catalogue: HTML pages show only -3 (and -5 on place order); the yaml lists -3,-5,-7,-8,-9,-10,-11 plus an unmapped internal_error. No documented codes for specific business rejections (insufficient buying power, market closed, order not found, order not in status 2, invalid price tick/lot) — presumably all surface as -5 with a generic message, or as an order with status 6 (rejected) with no reject-reason field in the order schema.
- Modify/cancel confirmation and idempotency are undocumented everywhere (sync vs async, repeat cancel behaviour, retry safety).
- order_trade_time_type default when omitted is undocumented (0 is labelled 'unset'); no overnight session value; behaviour of market orders outside regular hours unspecified.
- Undocumented limits: max page_size, history lookback/default time window, bound inclusivity, sort order of history, meaning of next_key "0", definition of 'today' (timezone/trading day) for today's orders, and whether today's orders appear in history.
- No sim endpoints for fills/executions, single-order lookup by order_id, order fees, account reset, or margin/risk detail; today's orders has no filters. Fill model, lot/tick rules, fractional share support and qty/price precision are not documented.
- No stop/trigger order input exists (order_type only 1/3) although aux_price (stop trigger price) is in the order response schema.
- Rate limit: only the per-IP 100 requests/minute per category entry-layer rule mentions sim-trade; no business-level sim limits. Two different rate-limit signals exist (HTTP 429/-12011 at the gateway vs ret_code -11 in HTTP 200) with no statement of which applies to sim-trade.
- Push: no page states whether simulated orders are or are not delivered on wss://webapi-trade.moomoo.com/ws; the push docs say 'all trading accounts' without distinguishing simulated ones.
- Scopes are documented only in openapi.yaml; HTML sim pages and getting-started do not state which scope sim endpoints need, nor whether a trade password/unlock is required (none is shown in examples). There is no paper-only scope, so sim write access implies a trade:write-scoped credential.
- Docs host oddity: sidebar links on the push error-codes page resolved to www.moomoo.com/zh-cn/api/... while content is served from open.moomoo.com; llms.txt lists .md pages under /api/sim-trade/ (no locale).
- Extraction caveat: content was obtained through a summarising reader with quoting limits, so exact wording of yaml descriptions is paraphrased; llms-full.txt was not checked.

### Pages not read

- https://open.moomoo.com/llms-full.txt (not attempted; existence unknown)
- https://open.moomoo.com/openapi.yaml chars 100000-500000, 600000-700000, 800000-900000, 1000000-1100000, 1200000-1300000 not read (quote paths only by position; outside this area). The last ~8k chars (1,500,000+) were covered only by windows whose summaries may have been truncated.
- No dedicated sim-trade overview/coverage page exists in the sidebar or llms.txt; only the 9 endpoint pages. Coverage table taken from /zh-cn/api/overview/.
- https://open.moomoo.com/zh-cn/api/trading/trade_event_push/auth, /heartbeat, /data-format not read (outside area; only checked overview/subscription/error-codes for sim mentions)

## MARKET DATA (moomoo OpenAPI REST quote endpoints + quote WebSocket), read 2026-11-27 from public docs only

### Endpoints

#### `GET /api/v1.0/quote/{symbol}/history-kline`

- Purpose: Historical K-lines paging backward in time; the endpoint for completed 5-minute bars (ktype=6) for a symbol and US.SPY
- Scope: quote:read (yaml: OAuthPKCE quote:read \| BearerAuth \| ApiKey+ApiNonce+ApiSignature+ApiTimestamp). HTML page silent on scope.
- Parameters: symbol (path, string, required, maxLength 128, ^[A-Z0-9_]+\.[A-Za-z0-9_.\-]+$, e.g. US.QQQ); start (query string yyyy-MM-dd, optional, inclusive; omitted => walk back num bars from end); end (query string YYYY-MM-DD in the symbol's market time zone; for minute bars cutoff is 00:00 of that date i.e. EXCLUDES that day's minute bars, so single-day minute query needs end = next day; daily+ includes end date; required unless next_time or valid page_token); next_time (query int64, default 0, cursor from data.next_time, overrides end); ktype (query int, default 2): 1=1m, 2=day, 3=week, 4=month, 5=year, 6=5m, 7=15m, 8=30m, 9=60m, 10=3m, 11=quarter, 14=120m, 15=240m, 26=10m, 29=180m, seconds 101/105/110/115/130/145 (options seconds only 110/115/130); autype (query int, default 1): 0=none, 1=forward, 2=backward (only 0-2 on this endpoint); num (query int, default 370, range 1-370); extended_time (query int, default 0): 0=exclude pre/post, 1=include pre/post (US intraday/minute K), 2=include US overnight; pred_side (int, default 0, event contracts only: 0/1 YES/2 NO); page_token (query string, ^$\|^[0-9a-f]{48}$, from pagination.next_page_token, valid 15 min, bound to user+symbol+start+ktype+autype+num+extended_time+pred_side)
- Response: ret_code, ret_msg; data.kline_list[]: time_key (int, ms timestamp; start-vs-end NOT stated), date (int YYYYMMDD; minute bars = owning trading day), time_zone (int, UTC offset in minutes, e.g. 480 HK, -300 US as documented), open, close, high, low, last_close, volume (int, shares, scaled by 10^volume_precision), turnover, pe_ratio, turnover_rate (%), change_rate (%), open_interest, settle_price, implied_volatility, name, sc_name, tc_name; data.next_time (ms cursor, only when has_more=true, half-open, excludes earliest bar of page); data.volume_precision; pagination.has_more (bool), pagination.next_page_token (48 hex, only when history quota protection is on)
- Notes: Max 370 rows/request. Example order ascending by time_key (not stated as contract). Whether the forming bar is returned is not stated. Errors: 0 ok (empty kline_list = no data); -3 invalid_parameter / invalid_page_token; -7 invalid_symbol; -8 unsupported (bad market prefix, or page_token sent when quota protection off); -9 permission_denied (yaml); -11 rate_limited (honour Retry-After seconds) or history_quota_busy (retry after 1 s); -12 history_quota_exceeded; -13 quota_unavailable. First successful non-empty result for a symbol consumes 1 history-quota slot, released after 7x24h by default; ktype/autype/pages of the same symbol share the slot; failed/empty results cost nothing. Doc example: curl https://webapi.moomoo.com/api/v1.0/quote/US.QQQ/history-kline?start=2026-11-09&end=2026-11-10&ktype=1&autype=1&num=370&extended_time=0. Unsupported categories (preferred, SPAC, convertibles, CBBC) return empty list.
- Source: https://open.moomoo.com/zh-cn/api/quote/basic-data/history-kline

#### `GET /api/v1.0/quote/{symbol}/cur-kline`

- Purpose: Latest N K-lines (no time range); includes the forming bar
- Scope: quote:read (yaml); page says account must have real-time quote permission for the market
- Parameters: symbol (path, required; yaml maxLength 160); num (query int, REQUIRED, 1-370); ktype (query int, default 2; same integers as history-kline: 6=5m; yaml also lists seconds 101-145); autype (query int, default 1): 0 none, 1 forward ex-div, 2 backward ex-div, 3 forward incl-div, 4 backward incl-div; extended_time (query int, default 0): 0 = no pre/post, 1 = include pre/post but ONLY effective for US 1-minute (ktype=1), ignored for other periods/markets, 2 = include overnight; pred_side (int, default 0)
- Response: ret_code, ret_msg; data.kline_list[]: code, name, sc_name, tc_name, time_key (int ms; start/end not stated), date (YYYYMMDD; minute bars = trading day), open_price, close_price (English page: latest bar uses the current price), high_price, low_price, last_close_price, volume (shares), turnover, pe, change_rate (%), turnover_rate (%)
- Notes: Field names differ from history-kline (open_price/close_price/pe vs open/close/pe_ratio) and there is no time_zone or volume_precision field. No completed/closed flag. Error codes differ between HTML (-3 invalid_parameter, -4 invalid symbol/assembly failure, -5 server call failed, >0 business error passthrough e.g. no permission/rate limit) and yaml (-3, -7, -8, -9, -10, -11). Rate limits not stated. Since extended_time only affects ktype=1, ktype=6 returns RTH-only 5m bars by default.
- Source: https://open.moomoo.com/zh-cn/api/quote/realtime/cur-kline

#### `POST /api/v1.0/quote/snapshot`

- Purpose: Batch market snapshot (full field set incl. one-level bid/ask, pre/after/overnight, fundamentals)
- Scope: quote:read (yaml: OAuthPKCE quote:read \| bearerAuth \| apiKey); page: Authorization: Bearer <AccessToken> + market quote permission
- Parameters: JSON body: code_list (string[], required, 1-400, '<MARKET>.<CODE>' e.g. US.AAPL). Header Content-Type: application/json
- Response: ret_code, ret_msg, data.snapshot_list[]: code, name, sc_name, tc_name, update_time (int64; unit not stated, example 1780382399000 = 13-digit ms), data_date (string YYYY-MM-DD), listing_date (int64), last_price, open_price, high_price, low_price, prev_close_price, avg_price, price_spread, volume, turnover, turnover_rate, amplitude, volume_ratio, bid_ask_ratio, bid_price, ask_price, bid_vol, ask_vol, lot_size, sec_status, dark_status, suspension, highest52weeks_price, lowest52weeks_price, highest_history_price, lowest_history_price, close_price_5min/15min/5day/10day/20day/60day/120day/250day/month/year/3year (0 or missing = no data, not a real close), flags equity_valid/index_valid/plate_valid/wrt_valid/trust_valid/option_valid/future_valid, equity fields (issued_shares, total_market_val, outstanding_shares, circular_market_val, pe_ratio, pe_ttm_ratio, pb_ratio, dividend_ttm, dividend_ratio_ttm, dividend_lfy, dividend_lfy_ratio, net_asset, net_asset_per_share, net_profit, ey_ratio, earning_per_share, beta), index_raise_count/fall/equal, option_* and greeks, future_*, trust_*, wrt_*, pre_price/pre_high_price/pre_low_price/pre_volume/pre_turnover/pre_change_val/pre_change_rate/pre_amplitude, after_* (same set), overnight_* (same set); yaml adds 'skipped' (symbols dropped for permissions)
- Notes: Partial invalid codes are silently dropped with ret_code 0: caller must diff code_list vs snapshot_list[].code (and yaml 'skipped'). All-invalid => -7. Errors: -3, -4/-6 internal_error, -7; yaml adds -8, -9, -10, -11. yaml says each symbol 'requires a subscription' (HTML silent). US prefix supports stocks/ETF/indices per page.
- Source: https://open.moomoo.com/zh-cn/api/quote/realtime/market-snapshot

#### `POST /api/v1.0/quote/stock-quote`

- Purpose: Batch lightweight real-time quote
- Scope: quote:read (yaml); page: Bearer token + market quote permission
- Parameters: JSON body: code_list (string[], required, 1-400)
- Response: ret_code, ret_msg, data.quote_list[]: code, name, sc_name, tc_name, data_time (int64, 'quote timestamp'; unit not stated, example 1780371968000 = ms), data_date (string YYYY-MM-DD), last_price, open_price, high_price, low_price, prev_close_price, volume, turnover, turnover_rate, amplitude, sec_status, suspension, dark_status, listing_date (string here), option_ex_data{...}, future_ex_data{last_settle_price, position, position_change}, event_contract_ex_data{...}, pre_market/after_market/overnight {price, high_price, low_price, volume, turnover, change_val, change_rate(%), amplitude(%)}; yaml adds 'skipped'
- Notes: No bid/ask in this endpoint. Partial-invalid behaviour same as snapshot. Errors -3, -4/-6, -7 (yaml adds -8,-9,-10,-11). yaml says subscription required.
- Source: https://open.moomoo.com/zh-cn/api/quote/realtime/stock-quote

#### `POST /api/v1.0/quote/order-book`

- Purpose: Order book depth for one symbol
- Scope: quote:read (yaml); page: Bearer token; yaml description says subscription required
- Parameters: JSON body: code (string, required, '<MARKET>.<SYMBOL>', max 128); num (int, optional, 1-60; omitted = max depth permission allows; returned depth = min(num, permission cap); insufficient permission degrades to 1 level)
- Response: ret_code, ret_msg, data[] (length 1): code, name, sc_name, tc_name, books[]: exchange (US LV3: NASDAQ / ARCA separate books; else empty), bid_flag, ask_flag (1/0), exchange_data_time_ms (int64, exchange data generation time, Unix ms), server_send_to_client_time_ms (int64, server send time, ms), order_volume_precision, difference, bid_list[] (price desc) / ask_list[] (price asc) each {price, volume, order_count}
- Notes: This is the only REST endpoint that explicitly labels a timestamp as exchange time and separately gives server send time. Per-level depth caps for LV1/LV2/LV3 not given. Errors -3, -4/-6, -7 (yaml adds -8,-9,-10,-11).
- Source: https://open.moomoo.com/zh-cn/api/quote/realtime/order-book

#### `GET /api/v1.0/quote/{symbol}/rt-ticker`

- Purpose: Latest N tick-by-tick trades (no time range)
- Scope: quote:read (yaml); Bearer token; yaml: subscription required
- Parameters: symbol (path, required, max 128); num (query int, default 500, 1-750); period (query string[], repeat key, max 4, enum NORMAL \| BEFORE \| AFTER \| OVERNIGHT)
- Response: data: code, name, sc_name, tc_name, last_close, volume_precision, ticker_list[]: sequence (int64, monotonic, dedup key), time (int, Unix ms), price, volume, turnover, ticker_direction (BUY\|SELL\|NEUTRAL), pred_side (NONE\|YES\|NO), tick_type (enum incl. UNKNOWN, AUTO_MATCH, LATE, ODD_LOT, AUCTION, ...), period_type (NORMAL\|BEFORE\|AFTER\|OVERNIGHT), trade_type (exchange code, US e.g. P, T, U)
- Notes: Example is newest-first (order not stated). Errors: -3, -7, -5 internal_error, positive code backend_biz_error (e.g. no permission); yaml lists -3,-7,-8,-9,-10,-11.
- Source: https://open.moomoo.com/zh-cn/api/quote/realtime/rt-ticker

#### `GET /api/v1.0/quote/{symbol}/rt-data`

- Purpose: Today's intraday 1-minute time-share points per trading section
- Scope: quote:read (yaml); Bearer token; yaml: subscription required
- Parameters: symbol (path, required); request_section (query string, default NORMAL): NORMAL \| FULL (US pre+post, no overnight) \| PREMARKET \| AFTERHOURS \| HK_DARK \| OVERNIGHT
- Response: data.section_list[]: code, name, sc_name, tc_name, trade_section (e.g. US_REGULAR, US_PREMARKET, US_AFTERHOURS, US_OVERNIGHT, MORNING, AFTERNOON ...), last_close, point_list[]: time (int, Unix ms), open, high, low, cur_price (minute close), volume, turnover; data.volume_precision
- Notes: Current day only. Non-trading day / unsubscribed / unsupported => empty section_list with ret_code 0. Errors -3, -4/-5/-6, >0 backend_biz_error; yaml -3,-7,-8,-9,-10,-11.
- Source: https://open.moomoo.com/zh-cn/api/quote/realtime/rt-data

#### `GET /api/v1.0/quote/trading-days`

- Purpose: Trading calendar for a market and date range (detect holidays and half days)
- Scope: quote:read (yaml)
- Parameters: market (query string, required): HK, US, SH, SZ, BJ, SG, JP, KR, CA, AU, JP_FUTURE, SG_FUTURE, BMD, FX; start (query string yyyy-MM-dd, required, inclusive); end (query string yyyy-MM-dd, required, inclusive, >= start)
- Response: data.trading_days[]: time (string yyyy-MM-dd), trade_date_type (WHOLE \| MORNING \| AFTERNOON), trade_second (int, total trading seconds that day; use to detect shortened sessions)
- Notes: Non-trading days are omitted. Max range not stated. Errors -3, -4/-6. The getting-started example calls this endpoint with both Bearer and API-key signing.
- Source: https://open.moomoo.com/zh-cn/api/quote/basic-data/trading-days

#### `POST /api/v1.0/quote/market-state`

- Purpose: Current market/trading-session state per symbol
- Scope: quote:read (yaml)
- Parameters: JSON body: code_list (string[], required, 1-400); is_contain_ba (bool, default false, US only: after pre/post session starts, trade_section switches to next trading day schedule); is_contain_overnight (bool, default false, US only); is_need_crypto_multi_broker (bool, default false, CC. only)
- Response: data.market_state_list[]: code, stock_name, sc_name, tc_name, market_state (STRING name in REST, e.g. AFTERNOON, AFTER_HOURS_END, NONE), time_date (int64, undocumented; 13-digit example), traded_seconds (string), total_seconds (string), trade_section (string), broker_id, broker_ids
- Notes: Supported prefixes: HK, US, SH, SZ, BJ, SG, JP, KR, CA, AU, SH_FX, CC. Unsupported prefix => that entry returns market_state NONE. Errors -3, -5 backend_biz_error, -2/-4/-6 internal_error (keep x-trace-id); yaml -3,-7,-8,-9,-10,-11. Most response fields have no description.
- Source: https://open.moomoo.com/zh-cn/api/quote/basic-data/market-state

#### `POST /api/v1.0/quote/stock-basicinfo`

- Purpose: Static security info
- Scope: quote:read (yaml)
- Parameters: JSON body: code_list (string[], required, 1-400)
- Response: data.basic_list[]: code, name, sc_name, tc_name, lot_size, stock_type (STOCK, ETF, WARRANT, DRVT, FUTURE, IDX, ...), exchange (SEHK, US, SSE, HKEX, ...), listing_date (int, ms timestamp), stock_id, suspension (bool), state (NORMAL, SUSPENDED, DELISTED, EXPIRED, CIRCUIT_BREAKER_RECOVERABLE, ...), contract_size, main_contract, stock_child_type, stock_owner
- Notes: Invalid codes silently skipped (ret_code 0); all-invalid => -7. Errors -3, -7, -2 internal_error.
- Source: https://open.moomoo.com/zh-cn/api/quote/basic-data/stock-basicinfo

#### `GET /api/v1.0/quote/{symbol}/corporate-actions/rehab`

- Purpose: Adjustment (rehab) factors per corporate action, for client-side adjustment of unadjusted bars
- Scope: quote:read (yaml chunk security pattern)
- Parameters: symbol (path, required; markets HK, US, SH, SZ, CA, AU, JP, SG, KR); divi_mode (query string, default include_divi): compat \| exclude_divi \| include_divi
- Response: data.rehabs[]: ex_div_date (yyyy-MM-dd market local), action_types[] (SPLIT, JOIN, BONUS_STK, INTOSHARES, ALLOT, ADD, DIVIDEND, SPECIALDIVIDEND, SPINOFF), desc_sc/desc_tc/desc_en, forward_adj_factorA/B, backward_adj_factorA/B, cum_forward_adj_factorA/B, cum_backward_adj_factorA/B, split_base/split_ert/split_ratio, join_*, bonus_*, transfer_*, allot_*, allotment_ratio, allotment_price, add_*, stk_spo_ratio, stk_spo_price, spin_off_*, per_cash_div, special_dividend
- Notes: ETFs/indices typically return empty rehabs per page. Formula for applying A/B not stated. Errors -3, -7.
- Source: https://open.moomoo.com/zh-cn/api/quote/basic-data/rehab

#### `GET /api/v1.0/server-time`

- Purpose: Server clock for API-key signing skew check
- Scope: not stated
- Parameters: none
- Response: server_time_ms (string)
- Notes: Mentioned in getting-started only; path not found in the scanned openapi.yaml chunks.
- Source: https://open.moomoo.com/zh-cn/api/overview/getting-started

#### `WSS wss://webapi-quote.moomoo.com/ws`

- Purpose: Quote push: QUOTE, ORDER_BOOK, TICKER, KLINE (+ server-derived BROKER_QUEUE, MARKET_STATE)
- Scope: Token must cover quote reading (scope name not stated on WS pages; quote:read by REST analogy). Channel error 4003 says check OAuth scope.
- Parameters: First frame must be auth: {"action":"auth","data":{"auth_type":"oauth2","authorization":"Bearer {access_token}"}} or auth_type "appkey" with authorization=<signature>, credential_id, timestamp_ms (int64 ms), nonce; appkey signing string = timestamp \n nonce \n WEBSOCKET \n ws/auth. Refresh: action "refresh" with new authorization, at least every 10 min (recommended 5) or server disconnects. Subscribe: {"id":"...","action":"subscribe"\|"unsubscribe","quote":[symbols],"order_book":[symbols],"ticker":[symbols],"kline":[{"symbol":"US.AAPL","period":"5m","adjust":"none"}]}; period enum 1m,3m,5m,10m,15m,30m,60m,120m,180m,240m,1D,1W,1M,1Q,1Y; adjust enum none \| forward_exclude_dividend \| forward_include_dividend \| forward (legacy alias)
- Response: Auth ok: session_id, server_time (microseconds), optional id. Sub ack: {id, code, message} (code 0 ok; 1 missing session, 2 unsupported op, 3 system error, 4 sub quota exceeded, 5 invalid kline period). Push envelope {type, symbol, data}. QUOTE.data: data_time_ms (Unix ms 'quote data time'), last_price, open_price, high_price, low_price, prev_close_price, volume, turnover, suspension, sec_status, option_data, pre_market, after_market, overnight, future_data. ORDER_BOOK.data: data_time_ms, ask_list[]/bid_list[] {price, volume, order_count, mpid?}. TICKER.data.ticker_list[]: time_ms, sequence, direction, price, volume, turnover, type. KLINE.data: period, adjust, kl_list[] {time_ms, open_price, high_price, low_price, close_price (or current last), volume, turnover, settle_price?}. MARKET_STATE.data: market, status (int enum per naming dictionary, e.g. 6 CLOSED), trade_date (YYYYMMDD); no symbol.
- Notes: JSON messages; permessage-deflate optional (client must request). No JSON heartbeat defined: use protocol-level ping/pong, do not send {action:heartbeat}. No intervals/timeouts published. Subscriptions are not restored after reconnect: reconnect, re-auth, re-subscribe, backfill via REST. Channel errors (field msg): 4000 malformed, 4001 not authenticated, 4002 auth failed, 4003 insufficient permission, 4004 unknown action, 5000 server error, 5002 connection error, 5003 unavailable, 5004 timeout. No close codes documented. KLINE push has no bar-closed flag and no session parameter.
- Source: https://open.moomoo.com/zh-cn/api/quote/push/overview

### Rules

- **Hosts**: REST https://webapi.moomoo.com ; quote WebSocket wss://webapi-quote.moomoo.com/ws ; trade WebSocket wss://webapi-trade.moomoo.com/ws ; MCP https://mcp.moomoo.com/mcp ; dashboard https://webapi.moomoo.com/dashboard. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Auth for quote REST**: Two methods. (1) OAuth 2.1 + PKCE (recommended): register client POST /oauth2/register, browser authorize GET /oauth2/authorize/confirm, token POST /oauth2/token; send Authorization: Bearer {access_token}; access token expires_in 7200 s; refresh token 14 days default (3 h - 30 d), not rotated; auth code valid 5 min single use. (2) API key: headers X-Api-Key, Authorization (Base64 signature, no Bearer prefix), X-Timestamp (ms), X-Nonce (1-64 chars [A-Za-z0-9_-]); signing string = timestamp_ms \n METHOD \n path \n raw query \n lowercase hex SHA-256 of body (empty if none); Ed25519 or RSA-SHA256 PKCS#1 v1.5; clock skew > 5 s => -12006. Quote endpoints need scope quote:read (yaml). (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Scope granularity**: quote:read is a separate scope from trade:read / trade:write, so a quote-only OAuth grant is expressible; granted scopes are returned space-separated in the token response 'scope' field. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **US quote entitlement**: US securities (NYSE, AMEX, Nasdaq stocks and ETFs): LV3 free during a promotion period (Nasdaq Basic + Nasdaq TotalView + NYSE ArcaBook), same for 'domestic certified' and 'international' clients; deep ArcaBook order book requires completing the non-professional user questionnaire. US OTC: not supported. US indices: not supported. US options: LV1 free if total assets > HKD 20,000, otherwise must buy OPRA LV1 card. US futures: need futures account + purchased CME-group LV2. The page never says 'real-time' vs 'delayed' explicitly, gives no promotion end date, and does not name moomoo US/SG/AU entities. (https://open.moomoo.com/zh-cn/api/overview/api-authority)
- **Subscription and history quotas**: Tiers (subscription quota / history K-line quota / option subscription / option history): total assets < HKD 10,000 (incl. no account): 100/100/20/20; assets HKD 10,000: 300/300/60/60; assets HKD 500,000 or >200 trades/month or >HKD 2M monthly turnover: 1000/1000/200/200; assets HKD 5M or >2000 trades/month or >HKD 20M turnover: 2000/2000/400/400. Each symbol x subscription type uses 1 subscription quota. History K-line quota limits distinct symbols pulled per 7 days. Assigned automatically; new funding reflected within 2 hours. (https://open.moomoo.com/zh-cn/api/overview/api-authority)
- **History K-line quota mechanics**: First successful non-empty history-kline result for a symbol consumes 1 slot, released after 7x24 h by default; re-reads do not extend; failed/empty results free; all ktype/autype/pages of one symbol share one slot; options counted per chain (market, underlying, expiry) in a separate pool. For a 2-symbol job (symbol + SPY) this costs 2 slots per 7 days. (https://open.moomoo.com/zh-cn/api/quote/basic-data/history-kline)
- **Rate limits**: IP layer: max 100 requests/minute per IP per category (market data, trading, crypto, sim trading counted separately). Gateway business limits (per user, user+endpoint, endpoint group, global) exist but thresholds/windows are NOT published. Business rate limiting usually returns HTTP 200 with ret_code -11 / error.code rate_limited (new envelope: code -11 + message); gateway may return HTTP 429 / -12011. Retry-After header gives seconds. Retry idempotent GETs on 429 or -11/-13 (sample: 3 attempts, Retry-After or 1 s, 2 s backoff). History-kline: only a valid page_token exempts continuation pages from 'first request' history rules; sending only next_time counts as a first request. (https://open.moomoo.com/zh-cn/api/overview/rate-limit)
- **Timestamps**: Most quote endpoints use Unix milliseconds (some seconds, e.g. wrt_maturity_date); trading uses microseconds; dates are YYYY-MM-DD in the instrument's market time zone. Explicitly documented as ms: history/cur-kline time_key, rt-ticker time, rt-data time, order-book exchange_data_time_ms and server_send_to_client_time_ms, stock-basicinfo listing_date, WS *_ms fields. Unit NOT stated (13-digit ms in examples): snapshot update_time, stock-quote data_time, market-state time_date. (https://open.moomoo.com/zh-cn/api/overview/getting-started)
- **Provider event time for a fresh quote**: Only order-book explicitly documents exchange time (books[].exchange_data_time_ms) plus server send time (server_send_to_client_time_ms). rt-ticker ticker_list[].time is trade time (ms) with sequence. snapshot.update_time and stock-quote.data_time are described only as update/quote time, without unit or exchange-vs-server semantics; WS QUOTE data_time_ms is 'quote data time' in ms, also without stating exchange vs server origin. A staleness check on last price should therefore prefer order-book exchange_data_time_ms or the newest ticker time, and treat snapshot.update_time as needing live verification. (https://open.moomoo.com/zh-cn/api/quote/realtime/order-book)
- **Completed 5-minute US RTH bars**: Use GET /quote/{symbol}/history-kline with ktype=6, extended_time=0 (default, excludes pre/post/overnight), autype explicit (0 for raw), start=YYYY-MM-DD, end = day AFTER the last wanted session (minute bars exclude the end date), num<=370 (one US RTH day = 78 five-minute bars, so 370 covers about 4.7 sessions per page); page backward with pagination.next_page_token (or data.next_time) until has_more=false, keeping symbol/start/ktype/autype/num/extended_time constant. cur-kline (num required, <=370, ktype=6) gives the latest N bars and its last bar is the forming bar (close_price = current price). Neither endpoint documents whether time_key is bar open or bar close and neither returns a completed flag, so bar-closure must be inferred by the client (e.g. drop the last bar unless now >= its interval end) and the open/close labelling must be verified empirically against a known session (first RTH bar 09:30 vs 09:35 ET) before use. (https://open.moomoo.com/zh-cn/api/quote/basic-data/history-kline)
- **Time zone of bars**: history-kline returns time_zone = UTC offset in minutes for converting time_key to market-local time; 'end'/'start' dates are in the symbol's market time zone; minute-bar 'date' is the owning trading day. cur-kline has no time_zone field. (https://open.moomoo.com/zh-cn/api/quote/basic-data/history-kline)
- **Partial failure in batch quote calls**: snapshot, stock-quote and stock-basicinfo return ret_code 0 and silently drop invalid or unpermitted codes; clients must diff the request list against returned codes (yaml also exposes a 'skipped' list). Business failures are generally HTTP 200, so always check ret_code. (https://open.moomoo.com/zh-cn/api/quote/realtime/market-snapshot)
- **Response envelope**: Most quote endpoints: {ret_code, ret_msg, data, pagination?}; some newer ones {code, message, data}; error block error.code strings (invalid_parameter, invalid_symbol, rate_limited ...). null, missing, empty array and 0 are distinct. Symbol format {MARKET}.{CODE} e.g. US.SPY. (https://open.moomoo.com/zh-cn/api/quote/overview)
- **WebSocket session rules**: Auth frame must be the first business message; one auth method per connection; refresh (action refresh) at least every 10 minutes else server disconnects (recommend 5 min); server also disconnects when token expires; no automatic subscription restore; subscriptions need no token; quote/order_book/ticker per symbol and kline per (symbol, period, adjust) are separate quota items; identical items de-duplicated across sessions; quota release after unsubscribe/abnormal disconnect not guaranteed immediate; exceeding quota => ack code 4 'sub quota exceeded, max=...'. No published limits on connections or message rate. (https://open.moomoo.com/zh-cn/api/quote/push/auth)
- **Market coverage for realtime REST endpoints**: snapshot/stock-quote/order-book/rt-data/rt-ticker/cur-kline list prefixes HK, US (stocks/ETF/indices), SH, SZ, BJ, KR (others 'may be supported'); trading-days and market-state additionally SG, JP, CA, AU etc. (https://open.moomoo.com/zh-cn/api/quote/realtime/market-snapshot)

### Enums

- `ktype (REST K-line period)`: 1=1min, 2=day (default), 3=week, 4=month, 5=year, 6=5min, 7=15min, 8=30min, 9=60min, 10=3min, 11=quarter, 14=120min, 15=240min, 26=10min, 29=180min; second bars 101=1s, 105=5s, 110=10s, 115=15s, 130=30s, 145=45s (option second bars only 110/115/130)
- `autype`: 0=no adjustment, 1=forward excl. dividends (default), 2=backward excl. dividends, 3=forward incl. dividends, 4=backward incl. dividends. history-kline page and yaml list only 0,1,2; cur-kline and dictionary list 0-4
- `extended_time`: 0=regular hours only (default), 1=include pre-market and after-hours, 2=include US overnight. Dictionary and cur-kline: only effective for US 1-minute K (ktype=1); history-kline: 'US minute K' without restricting to ktype=1
- `WebSocket kline period / adjust`: period: 1m, 3m, 5m, 10m, 15m, 30m, 60m, 120m, 180m, 240m, 1D, 1W, 1M, 1Q, 1Y. adjust: none, forward_exclude_dividend, forward_include_dividend, forward (legacy alias); omitted usually treated as none
- `market_state (integer in WS MARKET_STATE.status; string name in REST market-state)`: 0 NONE, 1 AUCTION, 2 WAITING_OPEN, 3 MORNING, 4 REST, 5 AFTERNOON, 6 CLOSED, 7 MAAUCTION, 8 PRE_MARKET_BEGIN, 9 PRE_MARKET_END, 10 AFTER_HOURS_BEGIN, 11 AFTER_HOURS_END, 12 FUTU_SWITCH_DATE, 13 NIGHT_OPEN, 14 NIGHT_END, 15 FUTURE_DAY_OPEN, 16 FUTURE_DAY_BREAK, 17 FUTURE_DAY_CLOSE, 18 FUTURE_DAY_WAIT_OPEN, 19 HK_CAS, 20 FUTURE_NIGHT_WAIT, 21 FUTURE_AFTERNOON (deprecated), 22 FUTURE_SWITCH_DATE, 23 FUTURE_OPEN, 24 FUTURE_BREAK, 25 FUTURE_BREAK_OVER, 26 FUTURE_CLOSE, 27 STIB_AFTER_HOURS_WAIT, 28 STIB_AFTER_HOURS_BEGIN, 29 STIB_AFTER_HOURS_END, 30 CLOSE_AUCTION, 31 AFTERNOON_END, 32 NIGHT, 33 OVERNIGHT_BEGIN, 34 OVERNIGHT_END, 35 TRADE_AT_LAST, 36 TRADE_AUCTION, 37 OVERNIGHT. Which value means US regular session is not explained (names are HK-centric; US RTH meaning of MORNING/AFTERNOON not documented)
- `trade_section (string) / trade_section_type (int, get_market_state)`: AUCTION, MORNING, AFTERNOON, NIGHT, US_PREMARKET (5), US_AFTERHOURS (6), US_OVERNIGHT (11), US_REGULAR (12), HK_DARK, FUT_PART1, FUT_PART2, STIB_AFTERHOURS, DEFAULT (20), REGULAR (21), US_INDEX_OPT_REGULAR (22), US_INDEX_OPT_GLOBAL (23), US_INDEX_OPT_CURB (24), JP_INDEX_OPT_NIGHT (25), JP_INDEX_OPT_REGULAR (26)
- `request_section (rt-data)`: NORMAL (default), FULL (US pre+post, no overnight), PREMARKET, AFTERHOURS, HK_DARK, OVERNIGHT
- `period / period_type (rt-ticker)`: NORMAL, BEFORE, AFTER, OVERNIGHT
- `ticker_direction`: BUY, SELL, NEUTRAL
- `trade_date_type`: WHOLE, MORNING, AFTERNOON
- `sec_status`: NORMAL, LISTING, PURCHASING, SUBSCRIBING, BEFORE_DARK_TRADE_OPEING, DARK_TRADING, DARK_TRAD_END, TO_BE_OPEN, SUSPENDED, CALLED, EXPIRED_LAST_TRADING_DATE, EXPIRED, DELISTED, CHANGE_TO_TEMPORARY_CODE, TEMPORARY_CODE_TRADE_END, CHANGED_PLATE_TRADE_END, CHANGED_CODE_TRAD_END, RECOVERABLE_CIRCUIT_BREAKER, UNRECOVERABLE_CIRCUIT_BREAKER, AFTER_COMBINATION, AFTER_TRANSACTION, DARK_TRADE_SUSPEND, EXPIRED_LAST_TRADING_TIME, N/A (typos are part of the contract)
- `stock_type`: STOCK, ETF, BOND, WEALTH_MANAGE, WARRANT, IDX, PLATE, PLATESET, DRVT, FUTURE, FOREX, CRYPTO, TOKENIZED_FUND, OTC_STRUCT_NOTES, OLD_OTC_STRUCT_NOTES, SECURITY_PORTFOLIO, OPPORTUNITY_PORTFOLIO, EC, PREDICTION
- `Quote REST ret_code (yaml common set)`: 0 success; -3 invalid_parameter (also invalid_page_token); -7 invalid_symbol; -8 unsupported; -9 permission_denied; -10 no_data; -11 rate_limited (also history_quota_busy); -12 history_quota_exceeded; -13 quota_unavailable. HTML pages additionally use -2/-4/-5/-6 internal_error or backend_biz_error and positive pass-through business codes
- `Gateway/auth error codes (HTTP status, code)`: 401 / -12006 authentication failed (incl. API-key clock skew > 5 s); 439 / -12009 security interception (check API permission/scopes); 429 / -12011 rate limited; 401 / -12102 token expired; 504 / -12301 request timeout
- `WebSocket codes`: Channel (field msg): 4000 malformed request, 4001 not authenticated, 4002 authentication failed, 4003 insufficient permission, 4004 endpoint/action not found, 5000 server error, 5002 connection error, 5003 temporarily unavailable, 5004 request timeout. Subscription ack (field code/message): 0 success, 1 missing session info, 2 unsupported operation, 3 system error, 4 subscription quota exceeded, 5 invalid K-line period
- `OAuth scopes`: quote:read (real-time quotes, historical K-lines), quote:write (watchlists), trade:read, trade:write

### Gaps and contradictions in the docs

- Bar time semantics: neither history-kline, cur-kline, the yaml, nor the WS KLINE format says whether time_key/time_ms is the bar START or END. The only examples are daily bars (history example 1779249600000 = 00:00 US Eastern), which do not settle it for 5-minute bars. Must be verified empirically.
- No completed/closed flag on any K-line (REST or WS). English cur-kline page says the latest bar's close_price uses the current price (forming bar included); history-kline is silent on whether the forming bar is returned.
- extended_time: cur-kline and the naming dictionary say value 1 is effective only for US 1-minute K (ktype=1); history-kline page and yaml say 'US minute/intraday K' without limiting to ktype=1. Whether 5-minute bars with extended_time=1 include pre/post on history-kline is undocumented; with extended_time=0 both give regular session only. How a half-day or the 16:00 closing-auction print is bucketed is not documented.
- autype: history-kline (HTML and yaml) allows only 0/1/2; cur-kline and naming dictionary allow 0-4. Forward-adjusted intraday bars change retroactively, and autype default is 1 (forward), so raw bars require explicit autype=0.
- history-kline next_time unit: parameter table says millisecond timestamp, the same description also says 'seconds, half-open'; data.next_time response is ms (example 1779163199999). Same inconsistency is in the yaml.
- history-kline field example mismatch: time_key 1779249600000 (2026-05-20) shown alongside date 20260523. time_zone example '-300 (US DST)' is itself odd (EDT is -240, EST is -300).
- Field naming differs between the two K-line endpoints: history-kline uses open/close/high/low/last_close/pe_ratio; cur-kline uses open_price/close_price/high_price/low_price/last_close_price/pe.
- Error codes differ between HTML and yaml: cur-kline HTML lists -3/-4/-5/>0 while yaml lists -3/-7/-8/-9/-10/-11; history-kline reuses -3 for invalid_page_token and -8 for both unsupported prefix and page_token-when-disabled; several pages say 'invalid_symbol' without a code. Permission denial is -9 in yaml but 'positive backend_biz_error' on rt-ticker/rt-data/cur-kline HTML pages.
- Scope: HTML endpoint pages never name the required scope; only the yaml (quote:read) and getting-started scope table do. WS auth page does not name a scope either.
- Subscription prerequisite: yaml descriptions for snapshot, stock-quote, order-book, rt-data, rt-ticker say 'subscription required' (rt-data HTML: unsubscribed => empty result), but HTML pages give no REST subscribe endpoint; the only documented subscribe mechanism is the WebSocket. Whether REST real-time calls need a prior WS subscription (as in legacy OpenD) is not resolved by the docs.
- Option subscription quota: api-authority says option subscriptions use an independent per-chain quota pool; push/rate-limit says options share the single pool with stocks and are not aggregated by chain.
- Real-time vs delayed: api-authority lists permission levels (US LV3 free 'during promotion') but never states latency, never says explicitly that API quotes are real-time, gives no promotion end date, and distinguishes only 'domestic certified' vs 'international' clients; nothing specific to a moomoo US (Moomoo Financial Inc.) user. Entitlement for a US-entity account must be checked on the live account.
- Quota tiers are expressed in HKD total assets across moomoo accounts; lowest tier (incl. no account) is 100 subscriptions / 100 history symbols per 7 days. No REST endpoint to query remaining subscription or history quota was found (no path containing quota/subscription in the yaml), although the history-kline error table says to 'query quota'.
- Rate limits: only the 100 req/min/IP/category entry limit is numeric; per-user/per-endpoint thresholds and windows, and all WebSocket connection/message limits, are unpublished.
- Timestamp gaps: snapshot.update_time and stock-quote.data_time have no stated unit, time zone or exchange-vs-server meaning (examples look like ms); market-state time_date, traded_seconds, total_seconds, trade_section are undescribed and the REST market_state string enum is not listed on the page (dictionary gives integer/name pairs without explaining which apply to US regular hours).
- snapshot inconsistencies: future fields flat (future_last_settle_price) vs nested future_ex_data; wrt_end_trade string vs int64; listing_date int64 in snapshot/basicinfo vs string in stock-quote; bid/ask depth and units unstated; yaml 'skipped' field absent from HTML.
- trading-days: yaml example for 'time' looks like a millisecond string while the description and HTML say yyyy-MM-dd; BMD and FX appear in the parameter enum but not the scope section; max date range unstated; the HTML example itself shows trade_second 14400 for WHOLE days.
- WebSocket: no heartbeat interval/timeout, no auth timeout, no auth-failure payload, no close codes, no session selector for kline (RTH vs extended) and no statement of whether WS kline for US includes pre/post; inner structure of pre_market/after_market/overnight objects in QUOTE push not given; text vs binary frames unstated.
- yaml security naming is inconsistent (OAuthPKCE/BearerAuth/ApiKey+ApiNonce+ApiSignature+ApiTimestamp on some operations, lowercase bearerAuth/apiKey on snapshot, stock-quote, order-book, rt-data, rt-ticker). /api/v1.0/server-time is documented in getting-started but was not found in the scanned yaml chunks.
- Method caveat: all pages (including the 1.5 MB yaml) were read through a summarising fetch tool, so wording is paraphrased and small details could have been dropped; critical items (time_key semantics, extended_time on 5m, forming-bar inclusion, update_time semantics) should be confirmed against raw page text or a live read-only call before being relied on.

### Pages not read

- https://open.moomoo.com/llms-full.txt (HTTP 404, does not exist)
- https://open.moomoo.com/zh-cn/api-reference.md (only an empty client-rendered ScalarApiReference wrapper; no endpoint text)
- https://open.moomoo.com/openapi.yaml components.securitySchemes / QuoteErrorBlock definitions and the last ~7.9k chars (offset 1500000+) not read; all reads of the yaml were via a summarising model, not raw text, so verbatim wording is not guaranteed
- Not read (outside time budget, lower relevance): /zh-cn/api/overview/api-fee, /zh-cn/api/overview/llms, /zh-cn/api/quote/basic-data/search-quote, quote-historical-info, owner-plate; all derivative/screening/research quote pages
