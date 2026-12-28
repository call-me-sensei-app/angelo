# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The machine-wide policy an IT department sets for Angelo, read once at startup.

Contract and the administrator's guide: doc/angelo/enterprise_policy.rst.

Sources, highest precedence first (a key set by an earlier source wins; a
switch or the app list several sources set takes the strictest of them):

* macOS: managed preferences for the domain ``studio.hyperbond.angelo``,
  delivered by an MDM configuration profile. The device-level file
  ``/Library/Managed Preferences/studio.hyperbond.angelo.plist`` wins over
  the user-level ``/Library/Managed Preferences/<user>/…``. Both are written
  by the system (root-owned); a person can't change them.
* Windows: Group Policy registry values under
  ``HKEY_LOCAL_MACHINE\\SOFTWARE\\Policies\\Hyperbond\\Angelo``, then the same key
  under ``HKEY_CURRENT_USER``.
* Linux: ``/etc/angelo/policy.json``.
* ``ANGELO_POLICY_FILE`` (a JSON file), lowest: for testing a policy without
  MDM. It can't override any key a managed source sets, and since whoever
  starts Angelo names it (a coding agent's shell included), it may only narrow
  access (``narrowing``): a switch applies unless set to its widening value;
  every other key is left out and listed in ``Policy.ignored``, and an unusable
  value in it applies restrictively and is listed in ``Policy.file_problems``
  (``with_person_file``), never in the organization's ``Policy.problems``.

Every key is optional; an unset key keeps Angelo's default. A value of the
wrong type or form is never ignored silently: it is reported in
``Policy.problems`` (``Policy.file_problems`` when the person's own file set
it) and applied in the restrictive direction (an ``Allow…``
switch reads as off, ``RequireTeamSignIn`` as on, an invalid URL or
organization stops team sign-in), so a typo can't widen access.

Standard library only; no bpy. ``current()`` caches the policy for the
session; nothing a person does in the app changes it.
"""

import os
import sys
from dataclasses import dataclass, replace

from . import policy_cache, product_env
from .policy_files import MAX_FILE, _read, _read_json, _read_plist  # noqa: F401  (their home)
from .policy_cache import begin_read, check_reads_with, machine, machine_checked, publish, reload_checked  # noqa: F401
from .display_text import Text
from .managed_organization import (ORG_FIELDS, ORG_LISTS, ORG_REQUIREMENTS, strictest as _strictest,  # noqa: F401
                                  until_signed_in, with_kept_organization, with_organization)
from .policy_values import _boolean, _denied_folders, _domains, _feed_url, _file, _organization, _text, _url
from .ui_text import n_

DOMAIN = "studio.hyperbond.angelo"  # The bundle identifier (doc/angelo/app_identity.rst).
MAC_DIRECTORY = "/Library/Managed Preferences"  # i18n: filesystem path
WINDOWS_KEY = r"SOFTWARE\Policies\Hyperbond\Angelo"  # i18n: registry key path
LINUX_FILE = "/etc/angelo/policy.json"
TEST_FILE_VARIABLE = "POLICY_FILE"  # ANGELO_POLICY_FILE

NARROW = {"allow": False, "require": True, "disable": True}   # The one value of a kind that only takes access away.
NARROWS = frozenset(NARROW) | {"apps", "denied_folders"}   # Kinds every source can only narrow (``combine``: the stricter value wins).
# Policy key -> (Policy field, kind).
KEYS = {
    "ConsoleURL": ("console_url", "url"),
    "GatewayURL": ("gateway_url", "url"),
    "RequireTeamSignIn": ("require_team_sign_in", "require"),
    "Organization": ("organization", "organization"),
    "EmailDomains": ("email_domains", "domains"),
    "AllowPersonalConnections": ("allow_personal_connections", "allow"),
    "AllowPersonalMediaConnections": ("allow_personal_media_connections", "allow"),
    "AllowLocalCLIAccess": ("allow_local_cli_access", "allow"),
    "AllowExternalApps": ("allow_external_apps", "allow"),
    "ExternalApps": ("external_app_kinds", "apps"),
    "PreapprovedExternalApps": ("preapproved_external_apps", "preapproved_apps"),
    "AllowExternalAppSteering": ("allow_external_app_steering", "allow"),
    "AllowAddOnServers": ("allow_add_on_servers", "allow"),
    "AllowVoice": ("allow_voice", "allow"),
    "AllowAutoApproval": ("allow_auto_approval", "allow"),
    "RequireAskForEdits": ("require_ask_for_edits", "require"),
    "AllowCollaborators": ("allow_collaborators", "allow"),
    "AdminContact": ("admin_contact", "text"),
    "ExtraCACertificates": ("extra_ca_certificates", "file"),
    "DisableUpdateCheck": ("disable_update_check", "disable"),
    "DisableCrashReporting": ("disable_crash_reporting", "disable"),
    "UpdateFeedURL": ("update_feed_url", "feed"),
    "CustomEndpoints": ("custom_endpoints", "endpoints"),
    "DeniedReadFolders": ("denied_read_folders", "denied_folders"),
}
# A key that applies only beside another: an organization's own model servers run on that organization's seats only.
REQUIRES = {"CustomEndpoints": ("Organization",)}
# Keys accepted ONLY from machine-wide OS admin policy (macOS device plist, Windows HKLM, Linux /etc/angelo/policy.json).
MACHINE_ONLY = frozenset({"PreapprovedExternalApps"})
INVALID = "invalid"  # console_url / gateway_url / organization when the managed value can't be used.


@dataclass(frozen=True)
class Policy:
    """The effective policy. Defaults are Angelo's unmanaged behavior."""

    console_url: str = ""
    gateway_url: str = ""
    require_team_sign_in: bool = False
    organization: str = ""
    email_domains: tuple = ()
    allow_personal_connections: bool = True
    allow_personal_media_connections: bool = True  # False: Media Studio & Flows use organization/team keys only.
    allow_local_cli_access: bool = True
    allow_external_apps: bool = True      # False: no app connected over Angelo's MCP may use it (app_policy).
    external_app_kinds: tuple | None = None    # The app kinds that may (app_policy.APPS); None: any.
    preapproved_external_apps: tuple = ()  # Machine-wide admin policy only: apps allowed unattended connect.
    allow_external_app_steering: bool = True   # False: apps may only look and stop.
    allow_add_on_servers: bool = True     # False: add-ons Angelo doesn't ship can't accept connections (addon_servers).
    allow_voice: bool = True
    allow_collaborators: bool = True
    allow_auto_approval: bool = True      # False: no script runs unreviewed (chat trust, Always allow scripts).
    require_ask_for_edits: bool = False   # True: every chat uses Ask before changes; Auto bounded edits is off.
    admin_contact: str = ""
    extra_ca_certificates: str = ""   # A PEM file of extra trusted roots (an organization's TLS inspection).
    disable_update_check: bool = False     # No update feed is fetched (updates_and_reports.rst).
    disable_crash_reporting: bool = False  # No crash report is offered or sent; the crash file stays local.
    update_feed_url: str = ""   # An https mirror of the signed update feed; INVALID stops the check.
    # The organization's own model servers (custom_endpoints.Endpoint, …), or None when the policy doesn't set them
    # (the console's then apply). Set, it wins over the console's, even when empty (endpoint_connections).
    custom_endpoints: tuple | None = None
    scenario_project_id: str = ""   # Optional org-assigned Scenario project ID (per-team project scoping).
    # Folders and globs AI tools and agent scripts may not read (DeniedReadFolders; unioned across sources).
    denied_read_folders: tuple = ()
    keys: frozenset = frozenset()   # Keys a source set.
    sources: tuple = ()             # Where they came from, for the About text.
    problems: tuple = ()            # Managed keys whose values were unusable and applied restrictively.
    ignored: tuple = ()             # Keys of the person's own file (ANGELO_POLICY_FILE) left out: they only narrow.
    file_problems: tuple = ()       # Keys of the person's own file whose values were unusable (applied restrictively).
    organization_keys: frozenset = frozenset()  # The organization's app-policy switches that restrict (off or required).
    # Fields the strictest turned off (or on) only because a required team sign-in has no organization policy known
    # yet (``until_signed_in``): what refuses them says to sign in, not that the organization refused (delta S3).
    awaiting_sign_in: frozenset = frozenset()

    @property
    def managed(self):
        return bool(self.keys or self.organization_keys)

    @property
    def team_only(self):
        """Only team connections may be used: personal ones are off, or a team sign-in is required first."""
        return not self.allow_personal_connections or self.require_team_sign_in

    @property
    def media_team_only(self):
        """Only organization/team keys may be used in Media Studio and Generation Flows."""
        return not self.allow_personal_connections or not self.allow_personal_media_connections or self.require_team_sign_in

    def locked(self, key):
        return key in self.keys


def parse(entries):
    """``(fields, problems)`` from one source's ``{key: value}``; unknown keys are ignored."""
    fields, problems = {}, []
    for key, value in entries.items():
        if key not in KEYS:
            continue
        name, kind = KEYS[key]
        if kind in {"allow", "require", "disable"}:
            parsed = _boolean(value)
            if parsed is None:
                parsed = kind != "allow"  # Restrictive: a typo can't switch a lock off.
                problems.append(key)
        elif kind == "url":
            parsed = _url(value)
            if parsed is None:
                parsed, problems = INVALID, problems + [key]
        elif kind == "feed":
            parsed = _feed_url(value)
            if parsed is None:   # Restrictive: no check at all rather than a silent fall back to the public feed.
                parsed, problems = INVALID, problems + [key]
        elif kind == "organization":
            parsed = _organization(value)
            if parsed is None:
                parsed, problems = INVALID, problems + [key]
        elif kind == "file":
            parsed = _file(value)
            if parsed is None:  # Unusable roots: nothing is added; the problem is shown to the person.
                problems.append(key)
                continue
        elif kind == "endpoints":
            from .custom_endpoints import endpoints
            parsed, left_out = endpoints(value, source="policy")   # A list (plist array), or its JSON text (a registry string).
            if left_out:   # Each unusable entry is off, never half-applied; the usable ones still apply.
                problems.append(key)
        elif kind == "apps":
            from .app_policy import parse_apps
            parsed, unusable = parse_apps(value)
            if unusable:   # An unknown id is left out (the others apply), never read as "any app".
                problems.append(key)
        elif kind == "preapproved_apps":
            from .app_policy import parse_preapproved_apps
            parsed, unusable = parse_preapproved_apps(value)
            if unusable:   # Fail closed: any unusable value admits NO pre-approved apps and is reported.
                parsed, problems = (), problems + [key]
        elif kind == "denied_folders":
            parsed, unusable = _denied_folders(value)
            if unusable:   # Every valid folder still applies; the problem is reported and fails closed at chat start.
                problems.append(key)
        elif kind == "domains":
            parsed = _domains(value)
            if parsed is None:  # Unusable domains admit no email: sign-in is refused, never widened.
                parsed, problems = (INVALID,), problems + [key]
        else:
            parsed = _text(value)
            if parsed is None:
                problems.append(key)
                continue
        fields[name] = parsed
    return fields, problems


def _stricter(kind, first, second):
    """The stricter of two values of a key that only narrows (a switch, the app list, denied folders)."""
    if kind == "apps":
        from .app_policy import narrowest
        return narrowest(first, second)
    if kind == "denied_folders":
        return tuple(dict.fromkeys((*first, *second)))
    return (first and second) if kind == "allow" else (first or second)


def _user_scoped_source(label):
    """Whether ``label`` names a per-user policy source (Windows HKCU or macOS per-user Managed Preferences)."""
    if not isinstance(label, str):
        return False
    if label.startswith("HKEY_CURRENT_USER\\"):
        return True
    prefix = MAC_DIRECTORY.rstrip("/\\") + os.sep
    if label.startswith(prefix):
        rest = label[len(prefix):]
        return os.sep in rest or "/" in rest
    return False


def combine(sources):
    """The effective policy from ``[(label, {key: value}), …]``, highest precedence first: a key an earlier source
    sets wins, except a switch or the app list, where a later source can still narrow (the stricter value wins,
    break-it review 1ba66edb0e0, N5)."""
    fields, keys, labels, problems = {}, set(), [], []
    for label, entries in sources:
        entries = {k: v for k, v in entries.items()
                   if k in KEYS and (k not in keys or KEYS[k][1] in NARROWS)
                   and not (k in MACHINE_ONLY and _user_scoped_source(label))}
        if not entries:
            continue
        parsed, invalid = parse(entries)
        labels.append(label)
        problems += [key for key in invalid if key not in problems]
        for key in entries:
            name, kind = KEYS[key]
            if name in parsed:
                fields[name] = _stricter(kind, fields[name], parsed[name]) if key in keys else parsed[name]
        keys.update(entries)
    for key, needed in REQUIRES.items():
        # An organization's own model servers run on that organization's seats only: without a usable Organization
        # they would run (and count usage) on whichever team signs in, so they are off and the problem is shown.
        name = KEYS[key][0]   # A needed key is met when a source set it with a usable value, whatever its kind.
        if fields.get(name) and any(n not in keys or n in problems for n in needed):
            fields[name] = ()
            problems += [] if key in problems else [key]
    return replace(Policy(), **fields, keys=frozenset(keys), sources=tuple(labels), problems=tuple(problems))


def _user_name():
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, OSError):
        return ""


def mac_sources(read=_read_plist, user=None):
    user = _user_name() if user is None else user
    paths = [os.path.join(MAC_DIRECTORY, DOMAIN + ".plist")]
    if user and "/" not in user and user not in {".", ".."}:
        paths.append(os.path.join(MAC_DIRECTORY, user, DOMAIN + ".plist"))
    return [(path, value) for path in paths for value in [read(path)] if value is not None]


def windows_sources(registry=None, failed=None, opened=None):
    """HKLM then HKCU policy values; ``registry`` is ``winreg`` (a fake in tests); ``failed``, ``opened``:
    ``policy_windows``."""
    from . import policy_windows
    return policy_windows.sources(WINDOWS_KEY, registry, failed, opened)


def load(platform=None, environ=None, *, mac=mac_sources, windows=windows_sources, read_json=_read_json):
    """The effective policy of this computer and user (``platform`` and readers are injectable)."""
    platform = sys.platform if platform is None else platform
    environ = os.environ if environ is None else environ
    if platform == "darwin":
        sources = mac()
    elif platform.startswith("win"):
        try:
            sources = windows()
        except (ImportError, OSError):
            sources = []
    else:
        value = read_json(LINUX_FILE)
        sources = [(LINUX_FILE, value)] if value is not None else []
    test_file, _variable = product_env.lookup(TEST_FILE_VARIABLE, environ)
    value = read_json(test_file) if test_file else None
    return with_person_file(sources, test_file, value)


def with_person_file(sources, label, value):
    """The policy of the managed ``sources`` and the person's own file (``value``, read from ``label``): the file
    only narrows (``narrowing``), what it couldn't set is ``ignored`` and what was unusable in it ``file_problems``,
    never the organization's ``problems``; keys a managed source sets are not judged from it at all."""
    managed = combine(sources)
    if value is None:
        return managed
    kept, ignored = narrowing({k: v for k, v in value.items() if k not in managed.keys})   # Managed keys win anyway.
    policy = combine(sources + [(label, kept)])
    file_problems = tuple(k for k in policy.problems if k in kept and k not in managed.problems)
    return replace(policy, problems=tuple(k for k in policy.problems if k not in file_problems), ignored=ignored,
                   file_problems=file_problems)





def narrowing(entries):
    """``(the entries that only narrow access, the keys left out)`` of a source the person controls
    (``ANGELO_POLICY_FILE``): a switch, unless set to its widening value (an unusable one is ``parse``'s to apply
    restrictively, as from any source); nothing that grants, adds, points elsewhere or names anything (apps, roots,
    servers, consoles, feeds, organizations, contacts), not even an empty list of servers."""
    kept, ignored = {}, []
    for key, value in (entries.items() if isinstance(entries, dict) else ()):
        if key not in KEYS:
            continue
        kind = KEYS[key][1]
        if kind in NARROW and _boolean(value) is not (not NARROW[kind]):
            kept[key] = value
        else:
            ignored.append(key)
    return kept, tuple(ignored)


_organization_source = None   # A callable returning the signed-in organization's app policy (team_view.org_policy).


def reload(**readers):
    """This computer's policy as its sources say now, cached for ``machine()``: a long-lived process that must follow
    an admin's change (the MCP launcher, at every headless call; break-it review FR-M3) reads it again. ``readers``
    go to ``load``. Reads are published in order with their verdicts (``policy_cache``)."""
    return reload_checked(**readers)[0]


# Fields that only say where values came from, or what was left out or unusable: they decide nothing a process may do.
DISPLAY_FIELDS = frozenset({"keys", "sources", "problems", "organization_keys", "admin_contact", "ignored",
                            "file_problems", "awaiting_sign_in"})


def effective(policy):
    """What decides what a process under ``policy`` may do: everything but ``DISPLAY_FIELDS``."""
    return replace(policy, **{name: getattr(Policy(), name) for name in DISPLAY_FIELDS})


_combined = (None, None, None)   # (machine policy, organization policy, their combination): ``current``'s last answer.
_organization_known = False      # Whether it included an organization's policy (``organization_known``).
UNKNOWN = "unknown"   # ``_combined``'s organization while a required team sign-in has none known.


def current(machine_policy=None):
    """``machine_policy``: the machine snapshot to combine (``machine_checked``'s), else ``machine()``. The effective policy: the machine policy, made stricter by the signed-in organization's app policy. Under a
    required team sign-in with no organization policy known (signed out, a deleted or overridden copy), the strictest
    one: what the organization allows is unknown, so nothing it could refuse is allowed (break-it delta review M2).
    Kept while neither changes (it is read for every external app command, ``ExternalHost.drain``)."""
    global _combined, _organization_known
    organization = _organization_source() if _organization_source is not None else None
    policy = machine_policy if machine_policy is not None else machine()
    _organization_known = organization is not None   # {}: signed in, and the organization narrows nothing.
    if organization is None and policy.team_only:
        if _combined[0] is not policy or _combined[1] != UNKNOWN:
            _combined = (policy, UNKNOWN, until_signed_in(policy))
        return _combined[2]
    if organization and (_combined[0] is not policy or _combined[1] != organization):
        _combined = (policy, dict(organization), with_organization(policy, organization))
    return _combined[2] if organization else policy


def off_reason(policy, name, template):
    """Why ``policy`` turns field ``name`` off: ``template`` (the organization or this computer refused it), or
    ``SIGN_IN_REQUIRED`` while that is only because a required team sign-in hasn't happened (delta review S3)."""
    return Text(SIGN_IN_REQUIRED) if name in getattr(policy, "awaiting_sign_in", ()) else Text(template)


def can_sign_in_now(policy, name):
    """Whether field ``name`` is off only until a required team sign-in, and signing in can start here (the team account
    is set up and this computer's policy leaves sign-in usable): its refusal offers the sign-in (UI/UX audit MP-11)."""
    if name not in getattr(policy, "awaiting_sign_in", ()) or sign_in_problem(policy) is not None:
        return False
    try:
        from . import team_account_ui
    except ImportError:   # No Blender (a host process): there is no team account to sign in with.
        return False
    return team_account_ui.account() is not None


def is_off_reason(reason, template):
    """Whether ``reason`` (a ``Text`` or text) is ``off_reason``'s for ``template``: the policy's own lock line."""
    return getattr(reason, "template", None) in {template, SIGN_IN_REQUIRED}


def organization_known():   # Signed in, or the copy kept offline: addon_servers' rule for a required team sign-in.
    return _organization_known


def set_organization_source(source):
    """``source()`` returns the signed-in organization's app policy or None (team_account_ui)."""
    global _organization_source
    _organization_source = source


def reset(policy=None):
    """Tests and add-on reload: forget (or replace) the cached machine policy and the organization's."""
    global _organization_source, _combined, _organization_known
    _organization_source, _combined, _organization_known = None, (None, None, None), False
    policy_cache.reset(policy)


# What the person sees. Templates (ui_text.n_) with named fields, translated where shown.
CONTACT_ADMIN = n_("Contact your admin for access.")
CONTACT_ADMIN_AT = n_("Contact your admin for access: {contact}")
PERSONAL_OFF = n_("Your organization allows only its Angelo team connections.")
PERSONAL_MEDIA_OFF = n_("Your organization allows only its Angelo team keys for Media Studio and Generation Flows.")
SIGN_IN_REQUIRED = n_("Your organization requires signing in to its Angelo team first.")
WRONG_ORGANIZATION = n_("Your organization requires a different Angelo team. Sign in again and choose it.")
WRONG_EMAIL = n_("Your organization requires signing in with your work account ({domains}).")
INVALID_POLICY = n_("Your organization's Angelo policy has an invalid {keys} setting, so team sign-in is off. "
                    "Contact your admin.")
CLI_OFF = n_("Turned off by your organization.")
# The same sentence as CLI_OFF, where AllowAutoApproval locks Always allow scripts and where RequireAskForEdits
# makes Auto · bounded edits unavailable.
AUTO_APPROVAL_OFF = CLI_OFF
ASK_REQUIRED = CLI_OFF
VOICE_OFF = n_("Voice is turned off by your organization.")
COLLABORATORS_OFF = n_("Collaborators are turned off by your organization.")


def contact(policy):
    """Asks the person to contact their administrator (with the administrator's contact when set)."""
    return Text(CONTACT_ADMIN_AT, contact=policy.admin_contact) if policy.admin_contact else Text(CONTACT_ADMIN)


def sign_in_problem(policy):
    """Why the policy itself stops team sign-in (an unusable managed value), or None."""
    invalid = [key for key, (name, kind) in KEYS.items()
               if kind in {"url", "organization"} and getattr(policy, name) == INVALID]
    if INVALID in policy.email_domains:
        invalid.append("EmailDomains")
    return Text(INVALID_POLICY, keys=", ".join(invalid)) if invalid else None


def admit(policy, org_id, email):
    """Why a completed sign-in is for an organization or account the policy refuses, or None."""
    problem = sign_in_problem(policy)
    if problem:
        return problem
    if policy.organization and org_id != policy.organization:
        return Text(WRONG_ORGANIZATION)
    if policy.email_domains:
        domain = email.rpartition("@")[2].lower() if "@" in email else ""
        if domain not in policy.email_domains:
            return Text(WRONG_EMAIL, domains=", ".join("@" + d for d in policy.email_domains))
    return None


def personal_refusal(policy, team_signed_in, *, group=None):
    """Why a personal connection (a subscription or an API key) may not be used now, or None."""
    if not policy.allow_personal_connections:
        return off_reason(policy, "allow_personal_connections", PERSONAL_OFF)
    if group == "GENAI" and not policy.allow_personal_media_connections:
        return off_reason(policy, "allow_personal_media_connections", PERSONAL_MEDIA_OFF)
    if policy.require_team_sign_in and not team_signed_in:
        return Text(SIGN_IN_REQUIRED)
    return None
