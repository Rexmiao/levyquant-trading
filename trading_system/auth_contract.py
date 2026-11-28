"""Paper-authorization evidence checklist and a gated read-only discovery entry.

Nothing here logs in, opens a callback server, reads a credential, file or
environment value, or touches a runtime journal or quote provider. The checklist
is a reviewed source constant; no CLI flag, environment variable or private
configuration can change it. ``auth_status`` performs no I/O.

``read_only_paper_discovery`` is the only business entry. It needs two keys that
are both closed today: the factory gate in ``rest_transport`` and a complete
evidence checklist below. With either closed it returns NOT_CONFIGURED before
the caller's token provider is invoked, so no request can be sent.

Official pages re-read 2026-11-27 (public HTML, no login):
https://open.moomoo.com/zh-cn/api/overview/getting-started
https://open.moomoo.com/zh-cn/api/sim-trade/account-list
https://open.moomoo.com/zh-cn/api/sim-trade/order-list
https://open.moomoo.com/zh-cn/changelog
"""
from __future__ import annotations

from copy import deepcopy


DOCS_CHECKED_ON = "2026-11-27"
VERIFIED = "VERIFIED"
MISSING = "OFFICIAL_EVIDENCE_MISSING"

# Each item must be VERIFIED by official evidence and a reviewed code change
# before any real paper request. Editing a status here without that evidence
# is a release decision, not a configuration step.
EVIDENCE = (
    {"id": "ZERO_LIVE_AUTHORIZATION_PATH", "status": MISSING,
     "requirement": "An official way to authorize US paper without selecting or associating a live account.",
     "documented": "OAuth authorize takes client_id, PKCE, redirect_uri, response_type and state; scopes are ticked "
                   "on the consent page. AppKeys are created in the dashboard with chosen permissions.",
     "not_documented": "How accounts are chosen on the consent page or for an AppKey, and whether a paper account "
                       "can be chosen at all."},
    {"id": "MINIMAL_READ_SCOPE_GRANT", "status": MISSING,
     "requirement": "A token whose actual scope is trade:read (optionally quote:read) with no account scope.",
     "documented": "trade:read covers assets, positions, orders and fills. openapi.yaml marks sim-trade GETs as "
                   "trade:read and sim order writes as trade:write, and describes accid:* as access to all "
                   "authorized account IDs. Token and registration examples carry accid:* or accid:<id>.",
     "not_documented": "Whether accid covers live accounts, whether a token without accid can be issued or can "
                       "call sim-trade, and whether scope is accepted as an authorize or registration parameter."},
    {"id": "SERVER_PAPER_ONLY_BOUNDARY", "status": MISSING,
     "requirement": "A server-side limit so that the credential cannot read or trade a live account.",
     "documented": "2026-10-27: simulated trading uses the general trade read/write permission. openapi.yaml "
                   "defines no simulated-only scope.",
     "not_documented": "Any paper-only account restriction, and whether a paper-purpose token is rejected by live "
                       "routes. A local /sim-trade route guard is not a server boundary."},
    {"id": "ACCOUNT_ID_RELATION", "status": MISSING,
     "requirement": "How the sim-trade account_id string relates to IDs shown during authorization.",
     "documented": "account_id is a string used as acc_id; US margin paper is market_id=100, account_type=1, "
                   "broker_id=0. The list has no trd_env field.",
     "not_documented": "Any mapping to authorization-page IDs, accid scopes or legacy SDK integer IDs."},
    {"id": "REST_DAY_DEFAULT", "status": MISSING,
     "requirement": "The duration applied to a REST paper limit order that sends no time_in_force.",
     "documented": "Order input has no time_in_force; the order list returns time_in_force int or null "
                   "(0=DAY, 1=GTC) and order_trade_time_type (1=RTH only). openapi.yaml alone says the field is "
                   "read-only and new orders default to 0 (day).",
     "not_documented": "The HTML pages do not state the default. Observed 2026-11-28: an order placed through the "
                       "official CLI with session RTH came back with time_in_force null, so the response cannot "
                       "prove DAY. Orders placed in the app were observed as GTC."},
)

# Engineering pieces; none is evidence of a working real authorization.
COMPONENTS = (
    {"id": "PKCE_STATE_SINGLE_USE_EXCHANGE", "status": "IMPLEMENTED_OFFLINE_NOT_ACTIVATED"},
    {"id": "ACTUAL_TOKEN_SCOPE_REJECTION", "status": "IMPLEMENTED_OFFLINE_NOT_ACTIVATED"},
    {"id": "READ_ONLY_ACCOUNT_CASH_POSITION_ORDER_GETS", "status": "IMPLEMENTED_OFFLINE_NOT_ACTIVATED"},
    {"id": "GATED_DISCOVERY_WITHOUT_QUOTES_OR_JOURNAL", "status": "IMPLEMENTED_OFFLINE_NOT_ACTIVATED"},
    # cli_paper_read: real-service read on 2026-11-27 with a quote-only token.
    {"id": "OFFICIAL_CLI_READ_ONLY_RECONCILIATION", "status": "REAL_SERVICE_READ_VERIFIED"},
    # 2026-11-28 one-off probe through the official CLI, not this system's
    # adapter: a quote-only token placed and cancelled one simulated order.
    {"id": "PAPER_ORDER_WRITE_PERMISSION", "status": "REAL_SERVICE_PROBE_VIA_OFFICIAL_CLI"},
    {"id": "PAPER_ORDER_WRITE_THROUGH_THIS_SYSTEM", "status": "CLI_PATH_GATED_BY_LOCAL_PAPER_ACCEPT_RECORD"},
    {"id": "LOOPBACK_CALLBACK_LISTENER", "status": "NOT_IMPLEMENTED"},
    {"id": "PRIVATE_TOKEN_STORE_AND_REFRESH", "status": "NOT_IMPLEMENTED"},
    {"id": "LOGIN_AND_DISCOVER_CLI", "status": "NOT_IMPLEMENTED"},
    {"id": "PRIVATE_EXECUTION_CONFIG_FROM_DISCOVERY", "status": "NOT_IMPLEMENTED"},
)


def evidence_complete():
    return all(item.get("status") == VERIFIED for item in EVIDENCE)


def _factory_gate():
    from . import rest_transport
    return rest_transport.SERVER_PAPER_ONLY_SCOPE_VERIFIED is True


def gate_open():
    """Both keys are required; one alone never opens the read entry."""
    return _factory_gate() and evidence_complete()


def auth_status():
    """Static, credential-free report of what blocks real paper authentication."""
    missing = [item["id"] for item in EVIDENCE if item.get("status") != VERIFIED]
    return {
        "schema_version": 1,
        "check_kind": "OFFLINE_STATIC_CHECKLIST",
        "status": "READY_FOR_READ_ONLY_DISCOVERY" if gate_open() else "NOT_CONFIGURED",
        "official_docs_checked_on": DOCS_CHECKED_ON,
        "factory_gate_open": _factory_gate(),
        "evidence_complete": evidence_complete(),
        "missing_evidence": missing,
        "evidence": deepcopy(list(EVIDENCE)),
        "components": deepcopy(list(COMPONENTS)),
        "operator_overrides_accepted": False,
        "live_account_selected": False,
        "credentials_read": False,
        "broker_requests": 0,
        "documentation": "docs/AUTH_RESEARCH.md",
    }


def read_only_paper_discovery(token_provider, *, opener=None, clock=None, timeout=15):
    """Discover the US paper account and read cash, positions and today's orders.

    Returns public summaries only. Account ID, amounts and raw rows stay inside
    this call. It never selects a default account, writes an order or persists.
    """
    if not gate_open():
        return {"status": "NOT_CONFIGURED", "broker_requests": 0, "token_provider_called": False,
                "missing_evidence": [item["id"] for item in EVIDENCE if item.get("status") != VERIFIED],
                "factory_gate_open": _factory_gate(),
                "reason": "The official zero-live paper authorization contract is unverified."}
    from .paper_oauth_read import OAuthReadError, PaperReadTransport
    try:
        transport = PaperReadTransport(token_provider, opener=opener, clock=clock, timeout=timeout)
        selection = transport.discover()
        account = transport.read_selected(selection)
        orders = transport.read_today_orders(selection)
    except OAuthReadError as error:
        return {"status": "FAILED", "code": error.code, "actual_order_submissions": 0}
    return {"status": "PAPER_READ_ONLY_RECONCILED", "selection": dict(selection.public_summary),
            "account": dict(account.public_summary), "orders": dict(orders.public_summary),
            "actual_order_submissions": 0, "persisted": False}
