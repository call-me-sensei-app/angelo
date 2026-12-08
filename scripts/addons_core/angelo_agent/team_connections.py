# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Team connections: AI Providers connections derived from the signed-in team account.

A team connection is virtual. It exists while the account is signed in and
the organization has an active key for its provider (``providers/available``),
and it is NEVER written to connections.json (``connections.ConnectionStore``
refuses method TEAM). Its record has the stored records' fields, so chat,
collaborator, Media Studio and Flows code reads it like any other.

Its id is a UUID derived from the console, organization, person and mode, so a
chat bound to it finds it again after signing out and in, and a different
person or organization on the same computer gets different connections (and
native contexts).

Usability: signed in, a seat, the ``generate`` scope, the provider offered by
the organization and, for coding agents, a current grant key. Health for Media
Studio is the provider's availability plus the registry's pinned models;
balance and catalog probes are refused by the gateway and never sent.

Standard library only; no bpy.
"""

import uuid

from .api_connections import CheckResult
from .display_text import Text
from .provider_registry import CODING, SPECS, TEAM
from .team_endpoints import PROVIDER_NAMES
from .team_errors import NO_SEAT, OTHER_ACCOUNT, missing_key_message
from .team_view import AGENT_ORG_FALLBACK, OTHER_ACCOUNT_ENDS
from .ui_text import iface_, n_

SIGN_IN = n_("Sign in to your Angelo team")
NO_SEAT_IN = n_("You don't have a seat in {org}. Contact your admin for access.")
NO_MODEL_USE = n_("This sign-in doesn't allow model use; sign out and sign in again.")
PREPARING = n_("Preparing coding-agent access…")
AVAILABLE = n_("Available in chat")
TEAM_KEY = n_("Team key available")
HEALTH = n_("Team key available · model access is checked when you generate")

_NAMESPACE = uuid.UUID("0c3e2b5e-8d0a-4d4f-a7f1-7a8e5c2b9d64")  # Angelo team connections.
TEAM_MODES_IN_ORDER = tuple(mode for mode, spec in SPECS.items() if spec["method"] == TEAM)

# The sign-in controls' labels (controls in Title Case, like Blender's): the operator's own wherever a line has room,
# the short one on AI Providers' button beside the section's title, and another account wherever the same one can't
# come back (team_view.OTHER_ACCOUNT_ENDS: audit TS-3).
SIGN_IN_TEAM = n_("Sign In to Angelo Team")
SIGN_IN_SHORT = n_("Sign In")
SIGN_IN_OTHER = n_("Sign In with Another Account")


# Each helper returns one of these constants by name, so a source reader (string extraction, a label-case check)
# sees every label it draws: a choice passed in as a parameter would leave every caller's label unread.
def other_account(view):
    """Whether ``view`` (an ``AccountView`` or None) ended where the same account can't come back."""
    return view is not None and view.ended in OTHER_ACCOUNT_ENDS


def current_view():
    """The team account's ``AccountView``, or None outside Blender or before the account exists."""
    try:
        from .team_account_ui import account
    except ImportError:
        return None
    found = account()
    return found.view() if found is not None else None


def sign_in_label(view):
    """The sign-in control's label for ``view``: the operator's own, or SIGN_IN_OTHER."""
    return SIGN_IN_OTHER if other_account(view) else SIGN_IN_TEAM


def sign_in_short(view):
    """The short sign-in button's label (AI Providers, beside the section's title): SIGN_IN_SHORT, or SIGN_IN_OTHER."""
    return SIGN_IN_OTHER if other_account(view) else SIGN_IN_SHORT


def sign_in_text(view):
    """``sign_in_label`` translated, for a control drawn with ``translate=False`` (its text is chosen at draw time)."""
    return iface_(SIGN_IN_OTHER if other_account(view) else SIGN_IN_TEAM)


def connection_id(console_url, org_id, user_id, mode):
    return str(uuid.uuid5(_NAMESPACE, "|".join((console_url, org_id, user_id, mode))))


def bound_scope(view, console_url, record):
    """The scope a binding of ``record`` bills (console, organization, person), read from the same ``view`` as its
    readiness. A record made for another account (shown before the pump refreshed the records) binds nothing."""
    if record["id"] != connection_id(console_url, view.org_id, view.user_id, record["mode"]):
        raise ValueError(Text(OTHER_ACCOUNT))
    return "|".join((console_url, view.org_id, view.user_id))


def records(view, console_url):
    """``{id: record}`` for every team mode whose provider the organization offers; empty when signed out."""
    if not view.signed_in or not view.providers:
        return {}
    output = {}
    for mode in TEAM_MODES_IN_ORDER:
        spec = SPECS[mode]
        if spec["team_provider"] not in view.providers:
            continue
        identity = connection_id(console_url, view.org_id, view.user_id, mode)
        # A connection's stored name, read by choice lists beside personal ones: an unnamed organization keeps 2.2.0's
        # "Angelo team" so "Claude · Angelo team" never reads as a personal "Claude" (review of 5c2faa9c03e).
        org = view.org_name or AGENT_ORG_FALLBACK
        output[identity] = {"id": identity, "name": " · ".join(filter(None, (spec["name"], org)))[:64],
                            "provider": spec["provider"], "method": TEAM, "mode": mode, "model": "",
                            "reuse_native": False, "group": spec["group"], "native_profile": None}
    return output


def missing_providers(view):
    """Display names of team services the organization doesn't offer, for one short line."""
    if not view.signed_in or view.providers is None:
        return []
    names = []
    for mode in TEAM_MODES_IN_ORDER:
        provider = SPECS[mode]["team_provider"]
        if provider not in view.providers and PROVIDER_NAMES[provider] not in names:
            names.append(PROVIDER_NAMES[provider])
    return names


def unavailable_reason(view, record, has_grant_key):
    """Why this team connection can't be used now, or ""."""
    spec = SPECS[record["mode"]]
    if not view.signed_in:
        return Text(SIGN_IN)
    if not view.seat:
        return Text(NO_SEAT_IN, org=view.org_name) if view.org_name else Text(NO_SEAT)
    if "generate" not in view.scopes:
        return Text(NO_MODEL_USE)
    if spec["team_provider"] not in (view.providers or ()):
        return missing_key_message(spec["team_provider"])
    if spec["group"] == CODING and not has_grant_key:
        return view.grant_error or Text(PREPARING)
    return ""


def status(view, record, has_grant_key):
    reason = unavailable_reason(view, record, has_grant_key)
    if reason:
        return reason
    return Text(AVAILABLE) if SPECS[record["mode"]]["group"] == CODING else Text(TEAM_KEY)


def health(view, record):
    """Media Studio health of a usable team generation connection, or None."""
    spec = SPECS[record["mode"]]
    if spec["group"] == CODING or unavailable_reason(view, record, False):
        return None
    return CheckResult("configured", Text(HEALTH), False,
                       [dict(m, access="team") for m in spec["models"]])
