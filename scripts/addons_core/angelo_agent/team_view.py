# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the team account shows, and the console's token answer, without any token in the view.

Standard library only; no bpy. ``team_account`` owns the state transitions.
"""

import base64
import json
import re
from dataclasses import dataclass

_PRINTABLE = re.compile(r"[\x21-\x7e]{16,4096}")

SIGNED_OUT, SIGNING_IN, RESTORING, SIGNED_IN, OFFLINE = "signed_out", "signing_in", "restoring", "signed_in", "offline"
# What an agent's tool result calls an organization the token response names no name for (as 2.2.0 and R2 did); the
# interface translates its own label for it instead (providers_page_team), so ``org_name`` itself stays "".
AGENT_ORG_FALLBACK = "Angelo team"

# Why a signed-out account isn't signed in (``AccountView.ended``), set with every change to SIGNED_OUT, so each
# surface words the state from its kind and never guesses it from whether ``message`` has text: a person who never
# signed in to a team is never told a sign-in ended. ``message`` stays the detail (AI Providers, the account menu).
END_NONE = ""                  # Nothing to report: never signed in here, or the person canceled a sign-in.
END_SIGNED_OUT = "signed_out"  # The person signed out (here, or in another Angelo window).
END_EXPIRED = "expired"        # The sign-in expired (unused too long, or the console's access refused as expired).
END_CONSOLE = "console"        # The console ended it (Your devices, an admin, reuse safety), or its renewal was lost.
END_REMOVED = "removed"        # The person is no longer a member of the organization.
END_UNFINISHED = "unfinished"  # A sign-in didn't complete (refused in the browser, not accepted, unreachable).
END_REFUSED = "refused"        # The managed policy refused the organization or account that signed in.
ENDS = (END_NONE, END_SIGNED_OUT, END_EXPIRED, END_CONSOLE, END_REMOVED, END_UNFINISHED, END_REFUSED)
# The kinds where a sign-in this person had is gone without their asking: the surfaces flag these.
LOST_ENDS = frozenset({END_EXPIRED, END_CONSOLE, END_REMOVED})
# The kinds where signing in again with the same account can't help (no longer a member; an account the managed
# policy refuses): every sign-in control offers another account (``team_connections.sign_in_label``), and the next
# allow screen gets no ``login_hint`` for this one (``TeamAccount._end``).
OTHER_ACCOUNT_ENDS = frozenset({END_REMOVED, END_REFUSED})


@dataclass(frozen=True)
class AccountView:
    """What the UI shows; never a token. ``stored`` says where the sign-in is kept."""

    status: str = SIGNED_OUT
    message: str = ""
    ended: str = END_NONE     # Why it is signed out (``ENDS``); END_NONE in every other status.
    ended_org: str = ""       # The organization's name of the sign-in that ended (``_end``), for saying which; "" else.
    org_id: str = ""
    org_name: str = ""
    user_id: str = ""
    email: str = ""
    seat: bool = False
    seat_confirmed_at: float | None = None   # Monotonic time of the last token that stated the seat.
    role: str = ""            # "owner", "admin" or "member" from the access token, for what to suggest; "" unknown.
    scopes: frozenset = frozenset()
    providers: tuple | None = None
    providers_error: str = ""
    # The organization's own model servers from the same answer (team_reads.custom_endpoints) and how many entries
    # were left out as unusable; () until read.
    custom_endpoints: tuple = ()
    endpoints_left_out: int = 0
    grant_key_expires: float | None = None
    grant_error: str = ""
    usage: dict | None = None  # The person's own usage numbers (team_reads.usage), for the account menu.
    org_policy: dict | None = None  # The organization's app policy from the token answer (org_policy), or None.
    stored: str = ""          # "saved", "unreadable" (saved; this build can't read it), "session" or "failed"
    save_problem: str = ""    # Why a rotated sign-in couldn't be saved while it is retried ("failed"), else "".
    sign_in_url: str = ""
    version: int = 0

    @property
    def signed_in(self):
        return self.status == SIGNED_IN

    @property
    def is_admin(self):
        return self.role in {"owner", "admin"}

    @property
    def can_generate(self):
        return self.signed_in and self.seat and "generate" in self.scopes


def parse_tokens(value):
    """The token response's fields, or None when it isn't the documented shape."""
    if not isinstance(value, dict):
        return None
    access, refresh, expires = value.get("access_token"), value.get("refresh_token"), value.get("expires_in")
    org, user = value.get("org") or {}, value.get("user") or {}
    if (not isinstance(access, str) or not _PRINTABLE.fullmatch(access) or not isinstance(refresh, str)
            or not _PRINTABLE.fullmatch(refresh) or isinstance(expires, bool) or not isinstance(expires, int)
            or not 1 <= expires <= 86400 or not isinstance(org, dict) or not isinstance(org.get("id"), str)
            or not org["id"]):
        return None
    text = lambda v: v[:200] if isinstance(v, str) else ""  # noqa: E731 - display fields only.
    return {"access": access, "refresh": refresh, "expires_in": expires, "seat": value.get("seat") is True,
            "org_policy": sent_policy(value), "role": token_role(access),
            "scopes": frozenset(str(value.get("scope", "")).split()), "org_id": org["id"][:200],
            "org_name": text(org.get("name")), "user_id": text(user.get("id")),
            "email": text(user.get("email"))}


# The organization's app policy (the console's ``orgs.app_policy``):
# the switches an owner or admin sets. The console always sends every field, filled with its defaults. A console
# without it sends no ``policy``; a missing switch keeps the default (on), one that isn't a boolean reads as off
# (the stricter value), and unknown fields are ignored. ``adminContact`` is one line of plain text or null.
ROLES = ("owner", "admin", "member")


def token_role(access):
    """The organization role an access token carries (claims ``role``), or "".

    Read without verification, only to choose what the app suggests (an admin is offered the console page that
    fixes a problem, a member is asked to contact their admin); the console enforces every permission itself.
    """
    try:
        payload = access.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError, TypeError):
        return ""
    role = claims.get("role") if isinstance(claims, dict) else None
    return role if role in ROLES else ""


ORG_SWITCHES = ("allowPersonalConnections", "allowLocalCliAccess", "allowVoice", "allowCollaborators",
                "allowExternalApps", "allowExternalAppSteering", "allowAddOnServers")
# The console's UNSAFE_TEXT: control characters, line and paragraph separators, bidirectional overrides.
UNSAFE_TEXT = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def admin_contact(value):
    """The console's ``adminContact`` as shown text: "" for none, or for one it would refuse (at most 200)."""
    contact = value.strip() if isinstance(value, str) else ""
    return "" if UNSAFE_TEXT.search(contact) else contact[:200]


# What an unusable policy counts as: every switch off, edits ask (fails closed; team_org_policy's saved copy too).
STRICTEST = {"allowPersonalConnections": False, "allowPersonalMediaConnections": False,
             "allowLocalCliAccess": False, "allowVoice": False,
             "allowCollaborators": False, "allowAutoApproval": False, "requireAskForEdits": True,
             "allowExternalApps": False, "externalApps": [], "allowExternalAppSteering": False,
             "allowAddOnServers": False}
_PROJECT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def sent_policy(answer):
    """A token answer's organization policy: None when it sends none (a console without app policies: it narrows
    nothing), the strictest when it sends one that isn't an object (a console bug must never lift a switch the
    organization may have turned off; delta review N1), else ``org_policy``'s."""
    if "policy" not in answer:
        return None
    policy = org_policy(answer["policy"])
    return org_policy(STRICTEST) if policy is None else policy


def org_policy(value):
    """The token answer's ``policy`` as ``{switch: bool, "adminContact": str}``, or None when there is none."""
    if not isinstance(value, dict):
        return None
    policy = {name: value.get(name, True) is True for name in ORG_SWITCHES}
    if "allowAutoApproval" in value:
        policy["allowAutoApproval"] = value["allowAutoApproval"] is True
    if "allowPersonalMediaConnections" in value:
        policy["allowPersonalMediaConnections"] = value["allowPersonalMediaConnections"] is True
    if isinstance(value.get("scenarioProjectId"), str):
        project = value["scenarioProjectId"].strip()
        if _PROJECT_ID.fullmatch(project):
            policy["scenarioProjectId"] = project
    if value.get("requireAskForEdits") is not None:
        policy["requireAskForEdits"] = value["requireAskForEdits"] is not False  # Restrictive: only false lifts it.
    if value.get("externalApps") is not None:   # The apps it allows; anything but a list of known ids narrows.
        from .app_policy import parse_apps
        policy["externalApps"] = parse_apps(value["externalApps"])[0]
    if value.get("deniedReadFolders") is not None:
        from .policy_values import _denied_folders
        folders, unusable = _denied_folders(value["deniedReadFolders"])
        policy["deniedReadFolders"] = folders
        if unusable or value.get("deniedReadFoldersInvalid") is True:
            policy["deniedReadFoldersInvalid"] = True
    elif value.get("deniedReadFoldersInvalid") is True:
        policy["deniedReadFolders"] = []
        policy["deniedReadFoldersInvalid"] = True
    policy["adminContact"] = admin_contact(value.get("adminContact"))
    return policy
