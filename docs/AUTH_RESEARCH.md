# moomoo paper authentication check

**English** · [简体中文](AUTH_RESEARCH.zh-CN.md)

Date of the first-round check: 2026-11-27 (America/New_York). The first round covered anonymous public official documents and a read-only inspection of the Alpha Trading Lab source code. It was about the REST/OAuth route. The first round did not log in, register a client, create an AppKey, read credentials, query a broker account or submit an order. The dated sections further down record what was done later through the official CLI: a real login, read-only queries and a probe with one paper order. Each section is governed by its own date and notes.

## Recommended practice: use the paper account without granting any live permission

Anyone who uses a moomoo paper account can follow these steps directly. The whole paper path of this project is built on them:

1. Log in yourself with the official moomoo command-line tool (`moomoo auth login`).
2. On the authorization page, **untick the two permissions "trade query" and "trade execution"**. Keep only the quote permissions.
3. **Do not select any account.**
4. After you submit, check with `moomoo auth status`: trade permission is no, and no account is bound.

A login obtained this way has no ability to read or operate a live account. Reading the paper account, placing limit orders and cancelling orders all work (measured in 2026-11 with the official CLI v0.6.0; this is measured behaviour, there is no official written commitment, and it may change later). This project checks the login status before every command and stops as soon as it finds a trade permission or a bound account.

## Conclusion (first round, 2026-11-27, REST/OAuth route)

This section is only about the first round and this project's own REST/OAuth route. For the later measured results on the official CLI route, see "Recommended practice" above and the dated records below.

**Authentication on the REST/OAuth route is still NOT_CONFIGURED.** It is confirmed that the new REST API offers a US paper service. But public material has not yet shown that the user can complete the authentication this route needs with zero live-account authorization. None of the following can stand in for proof of authorization on the broker's server side: the program only requesting `/sim-trade`, an account name containing paper, an AppKey name, or a local `authorization_confirmed=true`.

The original project recorded that the authorization form did not list a paper account and that the desktop Host returned only REAL metadata. These are historical observations from 2026-11-26. The first round did not enter a logged-in session to check them again. They cannot be used to claim that no user has a separate paper authentication, and a live account cannot be used to fill in for a paper account.

## Public evidence from the first round

The column "Still cannot be inferred" in the table below means conclusions that the first round could not infer from public documents alone. Some of them were later supplemented by measurement; see the later sections.

| Item | Verified | Still cannot be inferred |
| --- | --- | --- |
| [REST paper account list](https://open.moomoo.com/zh-cn/api/sim-trade/account-list) | Accounts come from the currently logged-in user; `account_id` is a string. US stocks, ETFs and options use `market_id=100`, the personal training account is `account_type=1`, and currently `broker_id=0`. | That the live ID on the authorization form, the old SDK integer ID and this business ID are interchangeable; that it can be called without trade permission. |
| [REST authentication](https://open.moomoo.com/zh-cn/api/overview/getting-started) | The `scope` in the actual OAuth token response shows the granted permissions; queries use `trade:read`, trade writes use `trade:write`. Public examples also contain `accid:*` or a specific account scope. | That registration metadata equals the actual grant; that a usable minimal scope can be obtained without selecting a live account; that the general trade scope is paper-only. |
| [Changelog](https://open.moomoo.com/zh-cn/changelog) | 2026-10-27: paper trading was brought under the trade read/write permissions; 2026-11-09: markets, fields and enums were aligned. | That quote credentials can access paper trading; that the November parameter alignment solved separate authentication binding. |
| [MCP authentication](https://open.moomoo.com/zh-cn/mcp-docs/authentication) | OAuth 2.1; lists four general scopes: quote read/write and trade read/write. | That MCP has a separate sim scope, or that its issuer can be plugged directly into the experimental client with a fixed REST issuer. |
| [Old API trading QA](https://openapi.moomoo.com/moomoo-api-doc/en/qa/trade.html) | Q1: paper needs no trade unlock, and has no per-fill query/push and no fee query; Q16: the old US paper service is being phased out, and the new API is recommended. | That installing OpenD, changing the SDK brand or having TCP connectivity on the port is enough to obtain the user's US paper account. |
| [REST place order](https://open.moomoo.com/zh-cn/api/sim-trade/input-order) | Placing an order is not idempotent; 1=limit is supported, and `order_trade_time_type=1` means regular session only. The parameter table has no `time_in_force`. | That a local DAY intent is a guarantee that DAY was sent on the wire; that a POST can simply be retried after a timeout. |
| [REST today's orders](https://open.moomoo.com/zh-cn/api/sim-trade/order-list) | `cum_qty`, `avg_fill_price` and the status form the cumulative report; `time_in_force` may be empty, 0=day, 1=GTC. | That an acceptance ID equals a fill; that a cancel ACK equals the final cancelled state; that a missing time-in-force field can be treated as DAY. |

The web tool used in the first round could not read the official `openapi.yaml`, and an anonymous download on this machine was also refused by the network sandbox. The old schema audit was not counted as a successful fresh download in the first round. The table above is based on the official HTML pages that were actually read and on historical evidence clearly marked as such in the original project.

## 2026-11-27 takeover re-check

Four public pages were read again (not logged in): getting started/authentication, paper account list, today's orders and the changelog. `/api/overview/authorization` and `/api/faq` returned 404. New or confirmed facts:

- The parameter table of the authorization endpoint `GET https://webapi.moomoo.com/oauth2/authorize/confirm` has only `client_id`, `code_challenge`, `code_challenge_method`, `redirect_uri`, `response_type` and `state`. `scope` is not in the published authorization parameter table; the permissions are ticked by the person logging in on the authorization page. This project attaching `scope=trade:read` to the authorization URL and the registration body is still an unverified experiment.
- The registration and token examples contain `accid:*` or `accid:123456`, and the page does not explain what they mean. This project continues to reject any actual grant that contains `accid`, because it may cover a live account.
- The page does not say how an account is selected during authorization or whether a paper account can be selected, and it does not say whether an AppKey is bound to an account.
- The paper account list `GET /api/v1.0/sim-trade/accounts` has no `trd_env` field, and the page does not state the required scope; paper identity can only be judged from `market_id`/`account_type`/`broker_id`.
- Today's orders `GET /api/v1.0/sim-trade/{acc_id}/orders?market=100`: `time_in_force` is int or null (0 = day, 1 = GTC), and `order_trade_time_type` 1 = regular session only. Errors also return HTTP 200 with a non-zero `ret_code`.
- The access token lasts 2 hours; the refresh token lasts 14 days by default and is not rotated on refresh; the authorization code lasts 5 minutes and is single-use.
- The latest changelog entry is 2026-11-18, and there is no entry about separate paper authorization or a paper-only scope.

The conclusion does not change: the official side has given none of the five pieces of evidence (see `trading_system/auth_contract.py` and `auth-status`), and the authentication gate and the DAY gate of the REST/OAuth route stay closed.

Code added at that time (historical note): the read-only core gained the today's orders GET; an evidence checklist, a read-only discovery entry point behind two gates, and the `auth-status` command were added. These have offline tests only, and no request was sent to the broker.

## 2026-11-27 comparison of access routes

Four read-only researchers each looked at the public documents, `openapi.yaml`, the official GitHub repositories and the community. When this comparison table was made, nothing was logged in, installed, registered or run. The content was read through summarising fetches, and the exact wording needs a manual re-check in a browser. The "Is zero live authorization feasible" column in the table is the judgement at that time; the official CLI row has been supplemented with the later measurements.

| Route | How | Is zero live authorization feasible | Live exposure |
| --- | --- | --- | --- |
| New REST + OAuth/AppKey | This project's read-only core talks directly to `/api/v1.0/sim-trade/*`. | Unknown. | Authorization requires logging in with the real moomoo identity. If the authorization includes a live account, the same token can read that account; with `trade:write` it can place orders on it. |
| Official `moomoo` CLI and Skill | After `moomoo auth login`, use `moomoo sim ...`, which calls the same set of `/sim-trade` endpoints. Not yet installed when the table was made; v0.6.0 was installed and measured later, see the two sections below. | Unknown when the table was made; it shares the same authorization page as the row above. Later measured as feasible: after logging in with the two trade permissions unticked and no account selected, paper reads, limit orders and cancels all succeeded (2026-11, CLI v0.6.0; a measured observation, not an official commitment, and it may change). | Same as above; the same program contains live commands. Every API call is reported, together with the token, to `ai-report.moomoo.com`, and this cannot be turned off. |
| Official MCP | `https://mcp.moomoo.com/mcp`; the authorization, token and registration endpoints are all the same group on `webapi.moomoo.com`. | Unknown, same authorization page. | Same as above; live and paper tools sit side by side. |
| Old OpenD + SDK | Log in to a standalone OpenD, then use `TrdEnv.SIMULATE`; this project already has `FutuPaperAdapter`. | Not zero exposure, but paper orders need no trade unlock. | An OpenD login is the whole moomoo identity; `get_acc_list` also returns live rows; without entering the trade password, live orders are rejected, and live queries very likely still work (the documents do not say so explicitly). |

Newly confirmed facts:

- `openapi.yaml` marks a permission on every paper endpoint: read-only GETs are `trade:read`, and placing, modifying and cancelling orders are `trade:write`. There is no separate paper scope.
- `openapi.yaml` describes `accid:*` as access to all authorized account IDs; the live account list `GET /api/v1.0/accounts/authorized_trd_accs` is filtered by OAuth scope.
- Paper and live are two sets of paths and two sets of account IDs. Building only `/sim-trade/` requests is a local safeguard, not a server-side permission boundary.
- The official CLI's `auth logout` only deletes the local token; server-side revocation has to be done in the console. The CLI documentation has no parameter to narrow the scope or restrict the account. The `sim` commands have no `time_in_force` parameter, and when `--account` is omitted they default to the first paper account.
- OpenD changelog: from 2026-03-26 (10.2.6208), `TrdEnv.SIMULATE` can place orders on the US margin paper account; from 10.3.6308, login works even without a brokerage account. Trading QA Q16 says the old interface will gradually retire US paper trading, with no date. The original project's "returns only REAL" result came from the desktop App's Host (ports 11111/22222), not from a standalone OpenD.
- One unofficial repository claims that paper read-only access can be done with a read-only authorization. This is not verified and is not used as evidence.

When this table was made, the following facts could still be seen only by the account holder in person on the real authorization page: whether the authorization page lists a paper account; whether trade permission can be granted without selecting any live account; and whether the `scope` of the actual token carries `accid`.

### The account holder's observations on the authorization page (2026-11-27, not submitted)

The account holder logged in personally and looked at the OAuth authorization page ("Moomoo Web API requests access to your Moomoo account"), without clicking confirm:

- The "authorized account" drop-down contains no paper account. This matches the historical observation of November 26.
- The four permissions quote query, watchlist, trade query and trade execution are all ticked by default, and "select all" is ticked too.
- The checkboxes for the non-commercial licence agreement and the US broker disclaimer are ticked by default.

Not yet observed: whether the form can be submitted with no account selected after unticking the trade permissions; whether the page refuses when only trade query is ticked and no account is selected; the explanatory text shown when each permission is expanded; and which client started this authorization. Identifiers such as the last digits of the account number are not recorded in this file.

### Zero-exposure probe against the real service (2026-11-27, official CLI, read-only)

With the account holder's consent, the official `moomoo` CLI v0.6.0 was installed (the install script was read first, and the release package signature and SHA-256 check passed). The login and the actions on the authorization page were done by the account holder in person; account numbers, amounts and tokens were not recorded in this file. **This is a result from the real service obtained through the official CLI. It is not an acceptance of this project's code.**

- The authorization URL started by the CLI actually carries `scope=quote:read quote:write trade:read trade:write accid:*`. The CLI requests the widest permissions by default; what is actually granted is decided by what the person logging in ticks on the authorization page.
- During login, trade query and trade execution were unticked and no account was selected. `auth status` showed: quote permission yes, trade permission no, actual scope `quote:read`, `quote:write`, and no account.
- With the token from this login, `sim account list` succeeded. The paper accounts returned are separated by market: the US margin paper account is `market_id=100`, `account_type=1`; the Hong Kong paper account is `market_id=1`; the US futures paper account is `market_id=11`. `account_id` is a string of digits only. The CLI output has no `broker_id` field.
- For the US personal paper account, the three read-only queries for funds, positions and today's orders also all succeeded.

Observations that need follow-up:

- After logging in this way, the paper read-only endpoints work (2026-11, CLI v0.6.0; a measured observation, not an official commitment, and it may change). For paper orders, see the next section.
- The fields of a position row are `buy_avg_price`, `cost_price`, `cur_price`, `market` (value 100), `mv`, `profit`, `profit_ratio`, `pstn_id`, `qty`, `qty_avbl`, `stock_name`, `symbol` and `today_turnover`. The row has no `pstn_type`, and the value of `market` is 100. At that time, neither of the two position parsers already in this project's read-only core matched this structure; later, `trading_system/cli_paper_read.py` was made to parse this structure (whether the CLI rewrites the fields still needs to be confirmed against the raw response).
- Today's orders carry `time_in_force` and `order_trade_time_type`. The observed values are `time_in_force=1` (GTC), `order_trade_time_type=2` (including pre-market and after-hours), `market=2` and `status=4`. These are orders that already existed in the account, not orders submitted by this system. They cannot prove the default time in force of a REST order, but they show that this field has a value for the US paper account.
- The paper account may already hold positions and same-day orders left by manual or App operations. By the specification, this system does not take over these positions.

After that, this project's own `paper-discover` (`trading_system/cli_paper_read.py`) ran against the real service and passed; for the result see the [validation record](VALIDATION.md). One new observation: one row in today's orders had an empty `time_in_force`. This confirms the documentation's statement that it is "null in some cases", and it also shows that an empty value cannot be treated as a day order (valid for the day only).

### Paper order permission probe (2026-11-28, official CLI, one order)

With the account holder's consent, a one-off probe was made with the token from the same login (quote permission only, no account bound). The script was first reviewed by two independent checkers, allowed only `auth status` and `sim` commands, and carried an anti-repeat marker. **This is a one-off probe of the official CLI. It is not an order acceptance of this system's adapter, and the order did not enter this system's ledger.**

- Place order: US paper account, buy 1 share, limit 1 US dollar (far below the market price, cannot fill), `--session RTH`, with the probe marker as the remark. The CLI returned success and an order number.
- Read back: today's orders gained one row, `status=2` (submitted), `side=1`, `order_type=1`, `qty=1`, `cum_qty=0`, `order_trade_time_type=1` (regular session only), and the remark field was returned unchanged. That day was a Saturday, and the order was still accepted as submitted.
- Cancel: returned success; a later read-back showed `status=5` (cancelled), and the cumulative filled quantity was still 0.

Conclusions and new questions:

- After logging in with the two trade permissions unticked and no account selected, both the paper order and the cancel succeeded. The whole paper chain of this probe used no live authorization at all (2026-11, CLI v0.6.0; a measured observation, not an official commitment, and it may change).
- The `time_in_force` of this order was null both after placing and after cancelling, so the report cannot prove that it was a day order (valid for the day only); `openapi.yaml` says the default value is 0 (day), and the report did not give this value. By the specification, a report without a time in force cannot be treated as DAY, and the production DAY gate stays closed.
- The remark `text` can be read back unchanged in today's orders, so it can serve as the correlation marker for this system's client_id.

To verify the actual time in force, besides asking the official side, an empirical check is also possible: during the regular session of a trading day, place a regular-session-only limit order that cannot fill, do not cancel it, and before the next day's open look at whether the system has cancelled it or it is still valid. This must be decided by the account holder in person.

Effect on the five pieces of evidence (as recorded on 2026-11-28): the zero-live path and the server-side boundary already have measured support at the read-only level (the token has no trade permission and no account at all); but this is measurement and not an official written contract, and at that time this system's own write path was not verified, so the five statuses in `auth_contract` and both gates all stayed unchanged.

Status since then: the five pieces of evidence and the two gates of the REST route have still not changed to this day. The order path of the official CLI backend has been wired separately into the command line and the gateway. It does not go through the REST factory; it is guarded by a local acceptance record instead: the `paper-accept` command writes the record file (on Windows, `%LOCALAPPDATA%\TradingSystem\paper-acceptance.json`) after all checks pass and the test order is confirmed cancelled. A newly cloned repository is closed by default, and every user must run `paper-accept` once on their own paper account. For the result see the [validation record](VALIDATION.md).

Optional next steps (for the REST/OAuth route). All of them require the account holder to log in and decide in person, and this project has not carried out any of them:

1. Look without approving: open the authorization page (or the console AppKey form), note the permissions and account options listed, then cancel.
2. Ask the official side: confirm with moomoo customer service.
3. Conditional fallback: if a live account must be bound, first make clear which account and whether read-only or read/write, then decide whether to accept. This makes the token technically able to read that live account.

## Gaps in the original implementation

1. `build_rest_paper_adapter` can become READY after the boolean confirmation and account discovery pass, while its `auth_policy.upstream_paper_only_scope_verified` is still false. The standalone system must first pass a traceable authorization gate and only then connect read-only discovery; the local allowlist is only an additional program restriction.
2. `paper_oauth_read` already has PKCE, state, TTL, single-use exchange and token scope rejection, but it is not activated, and it is not connected to a browser/callback service/private token lifecycle. It supports only the REST issuer and is not an MCP implementation; whether the official side accepts its minimal scope request is still not measured.
3. The execution factory depends on the quote provider, which couples authentication discovery to quote readiness. Prefer keeping a separate read-only authentication path; authentication discovery should not depend on real-time quotes or on starting the run ledger.
4. Before a REST send there is no proof from the official side of a DAY default; the original `order_row` also drops the returned `time_in_force` and `order_trade_time_type`, so the standalone system needs to keep these fields and check the real report. When a query returns null, a local constant cannot make up for it. This is a separate acceptance item before the first real paper submission.
5. The signature, gateway and fake-response tests of the original source only prove program behaviour; recovery of unknown submissions across days, real account permissions, real-time quotes and broker fills still need separate acceptance.

## Order of continuation

This section is about the REST/OAuth route. The standalone system now has a hard gate in the factory of `trading_system/rest_transport.py`, `SERVER_PAPER_ONLY_SCOPE_VERIFIED=False`, which is closed by default. The factory returns NOT_CONFIGURED before it reads configuration, keys or tokens or makes any network request; the CLI, configuration booleans, environment variables and the local path allowlist cannot lift it. Offline tests replace this constant temporarily only inside an explicit future-contract fixture, and adapter tests that inject a fake broker directly continue to run. This does not change the fact that the actual authentication is not accepted.

1. Obtain the official formal procedure or a written statement for zero live authorization. First check whether read-only `trade:read` can be had without linking a live account; if it can only be linked to live, make clear which real read and write permissions the link grants, and stay not configured.
2. Run explicit read-only account discovery only under an approved paper authentication. The actual token must clearly contain only `trade:read` (at most plus `quote:read`); reject write permission and any account scope. This still needs official proof that the identity binding grants no live permission; checking the token string alone is not enough.
3. From the response, bind exactly the US personal paper account, isolate the namespace, then verify funds, positions and today's orders. REAL metadata is dropped before output or writing to disk, and its assets, positions or orders are not read.
4. Only after authentication is accepted, handle separately fresh quotes, DAY/RTH, the overnight exit policy and the limits for a single one-share limit order; then real paper order placement, cancellation, cumulative fills and reconciliation after restart.

There are still open questions that need an official answer, including the meaning of the `accid` scope, the scope the paper endpoints require, and the default time in force when `time_in_force` is not sent; they correspond to the five items in `trading_system/auth_contract.py` that still lack official evidence.
