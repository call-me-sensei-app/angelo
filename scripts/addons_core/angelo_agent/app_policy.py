# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What an organization lets external AI apps do in Angelo (doc/angelo/enterprise_policy.rst, "External AI apps").

Three policy keys narrow what ``AllowLocalCLIAccess`` (the local connection itself) allows:

* ``AllowExternalApps`` false: no app connected over Angelo's MCP may use Angelo at all.
* ``ExternalApps``: only the listed app kinds may (``APPS``: the setup row the person connected it from, which
  ``external_clients.AppRegistry`` records). That row is attribution, not a verified program identity: the threat
  model is the CLI's (same user, local machine), so a person can paste one row's setup into another program.
* ``AllowExternalAppSteering`` false: apps may only look (their conversation, the scene, views, the window, state and
  usage), press Stop and decline a card a hidden Angelo relays (both only stop work); sending a task, changing the
  conversation's settings, starting a fresh conversation and opening a file without Angelo's window are refused.

Every refusal is a ``Text`` (English, the template kept), so the app's model reads English and the person reads it in
Angelo's interface language (``shown``). ``refusal`` is called for every app command (``ExternalHost.drain``): it
reads three fields of a frozen policy and nothing else. Standard library only; no ``bpy``.
"""

from .display_text import Text
from .external_settings import asks   # What a settings command changes: choose's own test (S1).
from .ui_text import n_

# The app kinds Angelo sets up (external_clients.APPS, which imports this): any other MCP client is "other".
APPS = ("claude_code", "codex", "claude_desktop", "cursor", "vscode",
        "deepseek_harness", "qwen_code", "minimax_code", "kimi_code", "other")
# What an app may do while only looking (external_agent.handle_agent's actions; external_visibility.READ_ONLY). A
# ``settings`` command that changes something counts as ``settings_change`` (``action_of``), never as looking.
LOOKING = frozenset({"read", "status", "stop", "settings", "image", "scene", "viewport", "look", "window", "state",
                     "usage"})
DIRECT_LOOKING = frozenset({"direct_read"})

APPS_OFF = n_("Your organization doesn't allow AI apps to connect to Angelo.")
APP_OFF = n_("Your organization doesn't allow {app} to connect to Angelo.")
MANAGED = n_("Managed")   # A locked row's chip, with the lock glyph; the row's own line says why (UI/UX audit MP-1).
OTHER_APPS_OFF = n_("Your organization doesn't allow other MCP apps to connect to Angelo.")   # Not "allow MCP app".
LOOK_ONLY = n_("Your organization lets AI apps only look in Angelo: they can't give its agent work or change its "
               "settings.")
LOOK_ONLY_SHORT = n_("Your organization lets apps only look: they can read and stop, not give Angelo's agent work.")
OTHER_APP = n_("MCP app")   # external_clients.APP_NAMES["other"], translated where shown (providers_page_external).
REFUSED = n_("{reason} {contact}")   # The reason, then whom to ask (managed_policy.contact).
# A refused row that still has Angelo's record of the app (so Disconnect): the policy stops its connection, the setup
# stays until removed. Without it the row read as connected beside Disconnect (UI/UX audit 2.2.0, MP-9).
SET_UP_BEFORE = n_("Still set up from before. Disconnect removes it from Angelo.")
REASON = "organization_policy"   # The code an app's tool result carries (external_mcp_agent._agent_failure).


def parse_apps(value):
    """``(apps, unusable)`` from a policy value: a list (a plist array, ``REG_MULTI_SZ``, a JSON array) or a text of
    ids separated by commas or spaces. Ids are matched without case. An unknown id is left out and makes the value
    ``unusable`` (reported); the known ones still apply, so a typo never admits more. A value that is no list at all
    admits none."""
    items = value.replace(",", " ").split() if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)):
        return (), True
    names = [str(item).strip().lower() for item in items if str(item).strip()]
    known = tuple(dict.fromkeys(name for name in names if name in APPS))
    return known, len(known) != len(dict.fromkeys(names))


def parse_preapproved_apps(value):
    """``(apps, unusable)`` for machine-wide ``PreapprovedExternalApps``. Fails closed: any non-list/string value,
    empty string, non-string element, or unknown app id reports ``unusable=True`` and admits NO apps (``()``)."""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return (), True
        items = text.replace(",", " ").split()
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        return (), True
    names = []
    for item in items:
        if not isinstance(item, str):
            return (), True
        clean = item.strip().lower()
        if not clean or clean not in APPS:
            return (), True
        names.append(clean)
    return tuple(dict.fromkeys(names)), False


def narrowest(first, second):
    """The apps both lists allow (``None``: any app)."""
    if first is None:
        return second
    if second is None:
        return first
    return tuple(app for app in first if app in second)


def app_allowed(policy, app):
    """Whether apps of kind ``app`` may use Angelo at all under ``policy`` (the local connection aside)."""
    return policy.allow_external_apps and (policy.external_app_kinds is None or app in policy.external_app_kinds)


def preapproved(policy, app):
    """Whether machine-wide admin policy pre-approves ``app`` for unattended connect AND policy permits ``app``."""
    if app not in APPS or not policy.allow_local_cli_access or not app_allowed(policy, app):
        return False
    if "PreapprovedExternalApps" in getattr(policy, "problems", ()):
        return False
    return app in (getattr(policy, "preapproved_external_apps", ()) or ())


def reason(policy, app, action=None):
    """Why ``policy`` refuses an app of kind ``app`` the ``agent`` action ``action`` (None: any use), as ``Text``; or
    None."""
    if not policy.allow_external_apps:
        from .managed_policy import off_reason   # Before a required team sign-in: say to sign in (delta review S3).
        return off_reason(policy, "allow_external_apps", APPS_OFF)
    if policy.external_app_kinds is not None and app not in policy.external_app_kinds:
        from .external_clients import APP_NAMES
        if app not in APP_NAMES or app == "other":   # Any other MCP client (or none recorded): said as a group.
            return Text(OTHER_APPS_OFF)
        return Text(APP_OFF, app=APP_NAMES[app])   # Product names as written.
    if action is not None and action not in LOOKING and action not in DIRECT_LOOKING and not policy.allow_external_app_steering:
        return Text(LOOK_ONLY)
    return None


def refusal(policy, app, action=None):
    """``reason`` followed by whom to ask, or None."""
    why = reason(policy, app, action)
    if why is None:
        return None
    from .managed_policy import SIGN_IN_REQUIRED, contact
    if why.template == SIGN_IN_REQUIRED:   # Signing in is the fix, not asking the administrator.
        return why
    return Text(REFUSED, reason=why, contact=contact(policy))


def settings_change(payload):
    """Whether an ``agent`` ``settings`` command changes anything (a read is looking): exactly what
    ``external_settings.choose`` acts on."""
    return any(asks(payload))


def action_of(payload):
    """The action a command counts as for ``AllowExternalAppSteering``: a settings change is steering."""
    action = payload.get("action") if isinstance(payload, dict) else None
    if action == "settings" and settings_change(payload):
        return "settings_change"
    return action


def call_action(payload):
    """The policy action a direct ``call`` command counts as: read-only tools and part listings are looking;
    mutating tools, scripts and part lifecycle changes require ``AllowExternalAppSteering``."""
    from .external_clients import DIRECT_READ_TOOLS
    tool = payload.get("tool") if isinstance(payload, dict) else None
    if isinstance(tool, str) and (tool in DIRECT_READ_TOOLS or tool == "angelo_part_list"):
        return "direct_read"
    return "direct_edit"


def state(policy):
    """What app access depends on, compared between pump ticks so a policy change revokes at once."""
    return (policy.allow_local_cli_access, policy.allow_external_apps, policy.external_app_kinds,
            policy.allow_external_app_steering)


def refuse_row(row, why=None):
    """An app row the policy refuses: the Managed chip, ``why`` (None where the card's lock line already says it), and
    only Disconnect, kept where Angelo still has the app's record, with a line saying that setup is still there. Never
    Connected or an action the policy refuses (UI/UX audit 2.2.0, MP-9)."""
    from .ui_text import iface_
    row["buttons"] = [button for button in row["buttons"] if button[1] == "mcp_disconnect"]
    row["chip"] = (iface_(MANAGED), "managed", False)
    row["lines"] = ([why] if why else []) + ([iface_(SET_UP_BEFORE)] if row["buttons"] else [])
    return row


def lock_rows(rows, policy):
    """The AI Providers card's rows (``providers_page_external``) with what ``policy`` locks said on them: an app row
    the policy refuses keeps only Disconnect and says why; while apps may only look, the access row says so. Every
    string is translated here."""
    from .display_text import shown
    from .ui_text import iface_
    for row in rows:
        app = row.get("app")
        if app is not None and policy.allow_external_apps and not app_allowed(policy, app):
            refuse_row(row, shown(reason(policy, app)))
        elif row.get("kind") == "switch" and policy.allow_external_apps and not policy.allow_external_app_steering:
            row.setdefault("facts", []).insert(0, ("lock", iface_(LOOK_ONLY_SHORT), "muted"))
    return rows
