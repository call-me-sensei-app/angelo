# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The team account in the chat: the welcome card's "Your team" row (``first_run.connect_options(team=…)``).

Part of the team account's main-thread glue (``team_account_ui``, which
re-exports these names). ``chat_welcome`` draws the row first, in the same
style as the other connect options, and routes its click (``welcome_team``) to
``welcome_action``. Label and note are message ids (``ui_text.n_``) that the
card translates where it draws them. A sign-in in progress adds ``busy`` (the
card shows the row as running) and ``cancel`` (the action of its Cancel
button, ``welcome_team_cancel``). Signed in, the row says which reason keeps
the team from the chat (``team_access``); its value is the console page that
fixes it for an admin. Once a team coding connection is usable there is no row:
the chat starts on that connection and says so (``ready_line``). When the managed policy allows only team
connections, ``chat_welcome`` keeps this row alone (``team_only_options``).
"""

import bpy

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard)
from . import managed_policy, team_access, team_account_ui
from .provider_registry import is_coding
from .display_text import Verbatim
from .team_view import (END_CONSOLE, END_EXPIRED, END_NONE, END_REFUSED, END_REMOVED, END_SIGNED_OUT,
                        END_UNFINISHED, LOST_ENDS, OFFLINE, RESTORING, SIGNED_OUT, SIGNING_IN)
from .ui_text import n_

CHAT_SIGNING_IN = n_("Finish signing in to your Angelo team in the browser.")
RECHECK_AFTER = 30.0  # Seconds: the shortest time between re-checks a focus change or a new chat asks for.
CODING_ORDER = ("claude_team", "codex_team")  # A chat starts on Claude Code when the team offers both.
_away = False        # A window lost focus; the next event in it re-checks the team's providers.
WELCOME_LABEL = n_("Angelo Team")   # The feature's one name (TS-2), in Title Case as a choice of the card's.
WELCOME_NOTES = {"signed_out": n_("Sign in with your organization account"),
                 "signing_in": n_("Finish signing in in your browser"),
                 "restoring": n_("Restoring your team sign-in…"),
                 "offline": n_("Couldn't reach Angelo · retrying every minute"),
                 "ended": n_("Signed out of your team · sign in again")}
# A signed-out row's note by why it is signed out (``AccountView.ended``): nothing to report (a first launch, a
# canceled sign-in) reads as the plain invitation; every other kind says what happened, in its own words.
ENDED_NOTES = {END_NONE: "signed_out", END_SIGNED_OUT: "ended", END_CONSOLE: "ended",
               END_EXPIRED: "expired", END_REMOVED: "removed", END_UNFINISHED: "unfinished", END_REFUSED: "refused"}
# A sign-in that was lost (``team_view.LOST_ENDS``) is titled with its team's name and flagged (``attention``).
WELCOME_NOTES.update(expired=n_("Sign-in expired · sign in again"),
                     removed=n_("No longer a member · ask your admin"),
                     unfinished=n_("Sign-in didn't finish · try again"),
                     refused=n_("This account isn't allowed on this computer · sign in with another"))


def coding_ready():
    return any(is_coding(r) and team_account_ui.ready(r) for r in team_account_ui._records.values())


def endpoint_ready():
    """None when the organization offers no custom endpoint connection, else whether one is usable now."""
    from . import endpoint_ui
    found = endpoint_ui.records()
    return any(endpoint_ui.ready(r) for r in found.values()) if found else None


def access():
    """``team_access.access`` for the current account, or None when not signed in."""
    account = team_account_ui._account
    view = account.view() if account is not None else None
    return team_access.access(view, coding_ready(), managed_policy.current().admin_contact,
                              endpoint_ready()) if view else None


def ready_line(record):
    """The chat's line for a chat on a usable team connection, or None for any other connection."""
    state = access() if record and record.get("method") == "TEAM" else None
    return state["note"] if state and state["state"] == team_access.READY else None


def welcome_row():
    """The row, or None when a team coding connection is usable (the chat starts on it) or there is no account."""
    account = team_account_ui._account
    if account is None:
        return None
    view = account.view()
    if view.signed_in:
        state = access()
        if state["state"] == team_access.READY:
            return None
        row = {"label": state["title"], "note": state["note"], "action": "welcome_team", "value": state["page"]}
        if state["busy"]:
            row.update(busy=True, cancel=None)
        return row
    if view.status == SIGNING_IN:
        note = "signing_in"
    elif view.status == RESTORING:
        note = "restoring"
    elif view.status == OFFLINE:
        note = "offline"
    else:
        note = ENDED_NOTES.get(view.ended, "signed_out")
    lost = view.status == SIGNED_OUT and view.ended in LOST_ENDS
    label = Verbatim(view.ended_org) if lost and view.ended_org else WELCOME_LABEL   # Which team, when known.
    row = {"label": label, "note": WELCOME_NOTES[note], "action": "welcome_team", "value": ""}
    if lost:
        row["attention"] = True   # The card draws its note in the attention colour: unlike the invitation.
    if note in {"signing_in", "restoring"}:  # In progress: the card shows a spinner, and Cancel while signing in.
        row.update(busy=True, cancel="welcome_team_cancel" if note == "signing_in" else None)
    return row


def team_only_options(rows):
    """The card's rows the managed policy allows now: only the team's while personal connections may not be used
    (``connection_access.personal_allowed``: off, or a required team sign-in not made yet)."""
    from . import connection_access
    return rows if connection_access.personal_allowed() else [row for row in rows if row.get("id") == "team"]


def welcome_action(page=""):
    """The row's click: sign in (the browser opens; the note says so); for an admin, the console page that fixes
    the reason shown (``page``: "people" or "keys"); else AI Providers, where the team's state is."""
    account = team_account_ui._account
    if account is not None and account.view().status == SIGNED_OUT:
        return grant_guard.clicked(bpy.ops.angelo).team_sign_in()   # The row's click (grant_guard).
    if account is not None and page in {"people", "keys"} and account.view().signed_in:
        return team_account_ui.open_in_browser("%s/orgs/%s/%s" % (account.console_url, account.view().org_id, page))
    return bpy.ops.angelo.settings()


def recheck():
    """Re-read the team's providers soon, at most every ``RECHECK_AFTER`` seconds: a seat or key change in the
    console shows without a restart (focus returning, a chat opening; each token refresh re-reads them too)."""
    account = team_account_ui._account
    return bool(account is not None and account.refresh_providers(older_than=RECHECK_AFTER))


def note_window_event(event_type):
    """Called by the chat's input handler for each window event: focus coming back re-checks the team."""
    global _away
    if event_type == 'WINDOW_DEACTIVATE':
        _away = True
    elif _away:
        _away = False
        recheck()


def bind_team_chats(ui):
    """A chat with no connection starts on the team's when one is usable (Claude Code first), so a signed-in
    person with keys sees a ready chat, not the personal Connect options. A chat on a
    personal connection is left alone; a chat on a team connection that stopped working or went away (the team
    dropped that provider) moves to another."""
    if not hasattr(ui, "choose_model_connection"):
        return
    records = team_account_ui._records
    ready = sorted((r for r in records.values() if is_coding(r) and ui.connection_ready(r)),
                   key=lambda r: CODING_ORDER.index(r["mode"]) if r["mode"] in CODING_ORDER else len(CODING_ORDER))
    from . import endpoint_ui   # Then the organization's own model servers, in the order it lists them.
    ready += [r for r in endpoint_ui.records().values() if ui.connection_ready(r)]
    if not ready:
        return
    for controller in ui._controllers.values():
        current = controller.selection_connection_id
        record = records.get(current) or (ui.find_connection(current) if current else None)
        # Kept: a busy chat, a personal connection (usable or not), or a team connection that still works.
        if controller.busy or (record and (record.get("method") != "TEAM" or ui.connection_ready(record))):
            continue
        try:
            ui.choose_model_connection(controller, ready[0]["id"])
        except RuntimeError:
            continue
