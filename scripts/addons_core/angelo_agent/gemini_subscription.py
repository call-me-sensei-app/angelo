# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Gemini through the person's own Google plan, with Google's Antigravity CLI: who may use it, and what it says.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". Google's Antigravity terms allow a third-party client
to run the official, unmodified agent for one person's own interactive use (the terms check of 2026-11-29 recorded
there). The maintainer's ruling: Angelo offers it only in the open-source build and only to individuals.

``eligibility`` is the one gate, read by AI Providers and again at every launch and sign-in (``require_eligible``),
on any thread (no bpy): the connection is refused, and a running one ends (``antigravity_provider.end_ineligible``),
while any of these holds:

* the signed update feed turned the switch off (``remote_features``);
* the machine is under a managed policy (any managed key, an organization's app policy, team-only, a named
  organization), the same signals that gate other providers;
* the person is signed in to an Angelo Team account, holds a seat, has an organization or policy from it, or a team
  sign-in is saved or unreadable, or the startup check for a saved one could not finish (not known to be signed out).

Text here is English marked for translation (``n_``); the UI translates where it shows it.
"""

import hashlib
import threading

from .display_text import Text
from .team_view import SIGNED_OUT
from .ui_text import n_, notice

MODE = "gemini_subscription"
NAME = n_("Gemini subscription")
TERMS = "https://antigravity.google/terms"
INDIVIDUAL_ONLY = n_("Google allows this for individual accounts only: not under an Angelo Team seat or workspace, "
                     "or an organization-managed setup.")
MACHINE_POLICY = n_("An organization policy is installed on this computer. Google allows a Gemini subscription for "
                    "individual accounts only, so it can't be used here.")
INSTALL = n_("This connection requires the official Google Antigravity CLI.")
MODEL = n_("The personal Google plan and Antigravity must both offer Gemini 4 Carbon or Gemini 4 Neon.")
FEED_OFF = n_("Gemini subscriptions are turned off for now. Use a Gemini API key instead.")
PROTOCOL = n_("The Antigravity CLI answered in a way Angelo doesn't support, so Angelo won't use it.")
NO_HTTP_TOOLS = n_("This Antigravity CLI says it can't connect to tools over HTTP, which Angelo's tools need, so Angelo "
                   "won't use it.")
NO_TOOLS = n_("Antigravity started a session but didn't connect to Angelo's tools, so Angelo closed it and sent nothing. "
              "This version of the Antigravity CLI may not work with Angelo yet.")
NO_PERSONAL = n_("This Antigravity CLI doesn't offer the personal Google sign-in, so Angelo won't use it.")
SIGN_IN = n_("Sign in to Gemini with your personal Google account in Preferences > AI Providers to continue.")
NO_CARBON = n_("Your Google plan doesn't offer Gemini 4 Carbon in Antigravity, so this connection can't run.")
NO_MODEL = n_("Your Google plan doesn't offer {model} in Antigravity, so this connection can't run.")
NOT_KEPT = n_("Antigravity didn't keep the selected Gemini 4 model or its default mode as Angelo set them, so the turn stopped.")
NO_DEFAULT_MODE = n_("Antigravity didn't offer its default mode, which asks before acting, so Angelo won't run it.")
NATIVE_TOOL_RAN = n_("Antigravity ran its own tool ({tool}) instead of using Angelo's, so Angelo stopped the turn and "
                     "closed Antigravity.")
ISOLATION = n_("Antigravity used a Google sign-in that wasn't made in Angelo. Angelo uses only the personal sign-in "
               "you make here, so it won't connect.")
DISCONNECTED = n_("Antigravity stopped responding. Nothing more of this turn ran; send your message again to continue.")
MALFORMED = n_("Antigravity sent something Angelo couldn't read, so Angelo closed it. Nothing more of this turn ran.")
REFUSAL = n_("Gemini declined this request.")
LIMIT = n_("Gemini reached its limit for this turn before finishing.")
SIGN_IN_FAILED = n_("The Google sign-in didn't finish. Click Connect Gemini to try again.")
PROFILE_PERMISSIONS = n_("Angelo couldn't secure its private Gemini profile folder on this computer. "
                         "Check folder permissions in your user profile, or use a Gemini API key instead.")
REVOKE_NOT_SAVED = n_("Angelo stopped trusting this Gemini sign-in but couldn't record that on disk. Close any other "
                      "Angelo window that uses it, then sign in again in Preferences > AI Providers.")
EFFORT_UNAVAILABLE = n_("Antigravity doesn't offer the thinking level you chose for the selected Gemini 4 model. Choose "
                        "another one in the model picker.")
PERSON_ONLY = n_("A Gemini subscription answers only the messages you send in its chat, so it can't run this. Choose "
                 "another connection for it.")
UNTRUSTED_FILE = n_("Angelo won't run the Antigravity CLI at {path}: another account on this computer could change "
                    "it. Reinstall it with Google's installer for your user only.")
UNSIGNED = n_("Angelo won't run {path}: it isn't the Antigravity CLI as Google signs it. Reinstall it with Google's "
              "installer.")
# The ready status: shown translated, and read by ui.connection_ready ("Connected to ..."), as the other sign-ins'.
CONNECTED = n_("Connected to Gemini (personal Google account)")


def own_refusal(text):
    """``text`` when it is one of this module's own sentences with no fields (a refusal the person must read whole,
    such as ``REVOKE_NOT_SAVED``), else None: the Connect card shows it in full, translated, never cut."""
    text = getattr(text, "template", text)
    own = {value for name, value in globals().items() if name.isupper() and isinstance(value, str) and "{" not in value}
    return text if isinstance(text, str) and text in own and text not in (CONNECTED, NOT_CONNECTED) else None


_NON_REFUSALS = frozenset({"MODE", "TERMS", "NAME", "CONNECTED", "NOT_CONNECTED", "SIGNED_OUT"})


def own_refusal_parts(text):
    """``(template, fields)`` for any of this module's own refusal sentences (including ones with fields such as
    ``UNSIGNED`` and ``UNTRUSTED_FILE``), else ``(None, {})``."""
    template = getattr(text, "template", text)
    fields = getattr(text, "fields", None) if hasattr(text, "fields") else {}
    own = {value for name, value in globals().items()
           if name.isupper() and name not in _NON_REFUSALS and isinstance(value, str)}
    if isinstance(template, str) and template in own:
        return template, dict(fields) if isinstance(fields, dict) else {}
    return None, {}


def refusal_code(template):
    """Safe constant name for ``template`` (e.g. ``ISOLATION``, ``PROTOCOL``) for non-secret console logs, or None."""
    template = getattr(template, "template", template)
    if not isinstance(template, str):
        return None
    for name, value in globals().items():
        if name.isupper() and name not in _NON_REFUSALS and isinstance(value, str) and value == template:
            return name
    return None


NOT_CONNECTED = "Not connected"                                # i18n: protocol status value (shared with the others)
MESSAGES = (NAME, INDIVIDUAL_ONLY, INSTALL, MODEL, FEED_OFF, PROTOCOL, NO_PERSONAL, SIGN_IN, NO_CARBON, NO_MODEL,
            NOT_KEPT, NO_DEFAULT_MODE, NATIVE_TOOL_RAN, ISOLATION, DISCONNECTED, MALFORMED, REFUSAL, LIMIT,
            SIGN_IN_FAILED, PROFILE_PERMISSIONS, PERSON_ONLY, UNTRUSTED_FILE, UNSIGNED, CONNECTED, EFFORT_UNAVAILABLE,
            MACHINE_POLICY, NO_HTTP_TOOLS, NO_TOOLS)


def failure(template, error_type=None, *, not_sent=False, **fields):
    """An exception the chat shows translated (``i18n``, as ``codex_login.LoginUnreadable``). ``not_sent``: the
    message goes back to the composer and the chat says why (``Controller._run``)."""
    from .protocol import RpcError
    message = notice(template, **fields)
    error = (error_type or RpcError)(message["text"])
    error.i18n = message.get("i18n")
    if not_sent:
        error.message_not_sent = True
        error.show_reason = True
    return error


def team_ineligible(team):
    """Whether the team account's non-secret view rules a personal subscription out (module docstring)."""
    from .team_token_store import STORE_UNREAD
    return (team is None or team.status != SIGNED_OUT or bool(team.seat) or bool(team.org_id)
            or team.org_policy is not None or team.stored in {"saved", "unreadable"}
            or getattr(team.message, "template", None) == STORE_UNREAD)


def machine_policy_present(platform=None, registry=None):
    """Whether this computer has an organization policy source for Angelo, whatever it holds (coordinator ruling,
    2026-12-01: a deployed policy, even ``{}``, is an organization-managed setup): an entry at a machine policy path
    (``lstat``: a link counts, even one pointing nowhere), a path that can't be checked (a folder above it that can't
    be searched), or the Windows policy key existing or refusing to open, at either level. It never follows a link or
    reads a file, so no file's contents or link target can hide one (one installed after the final check applies at
    the next: Known limits); the person's own ``ANGELO_POLICY_FILE`` is not a machine source (it only narrows, read by
    ``_checked_read``, which also refuses with this reason when one of its reads meets a machine source)."""
    import os
    import sys
    from . import managed_policy
    platform = platform or sys.platform
    if platform.startswith("win"):
        return _registry_key_present(managed_policy.WINDOWS_KEY, registry)
    paths = _machine_paths(platform)
    if paths is None:
        return True
    for path in paths:
        try:
            os.lstat(path)
        except FileNotFoundError:
            continue   # Confirmed absent (this entry, or a folder above it).
        except (OSError, ValueError):
            return True   # Can't tell: it may be there.
        return True
    return False


def _machine_paths(platform, user=False):
    """This computer's machine policy file paths on macOS or Linux, or None when they can't be told: on macOS the
    per-user plist needs the account's name, and an account whose name can't be looked up can't be checked (r19)."""
    import os
    from . import managed_policy
    if platform != "darwin":
        return [managed_policy.LINUX_FILE]
    user = _mac_user() if user is False else user   # ``user``: a lookup already made (one per read, r22).
    if user is None:
        return None
    return [os.path.join(managed_policy.MAC_DIRECTORY, managed_policy.DOMAIN + ".plist"),
            os.path.join(managed_policy.MAC_DIRECTORY, user, managed_policy.DOMAIN + ".plist")]


def _mac_user():
    """This account's name for its macOS per-user policy plist, or None when it can't be told (looked up once and
    handed to every reader that needs it, so no reader can look it up again and skip that plist: r22)."""
    import os
    try:
        import pwd
        user = pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, OSError, AttributeError):
        return None
    return None if not user or "/" in user or user in {".", ".."} else user


def _registry_key_present(key_path, registry=None):
    """Whether the policy key exists at either level, or refuses to open other than as missing."""
    try:
        registry = registry or __import__("winreg")
    except ImportError:
        return True   # A Windows build that can't read its registry can't tell.
    for hive in (registry.HKEY_LOCAL_MACHINE, registry.HKEY_CURRENT_USER):
        try:
            registry.CloseKey(registry.OpenKey(hive, key_path, 0,
                                               registry.KEY_READ | getattr(registry, "KEY_WOW64_64KEY", 0)))
        except FileNotFoundError:
            continue
        except OSError:
            return True
        return True
    return False


def policy_ineligible(policy):
    return bool(policy.managed or policy.team_only or policy.organization)


def eligibility(policy=None, team=None, *, feed=None, directory=None, fresh_policy=False):
    """The first reason this person may not use the connection now, or None (module docstring). ``policy``, ``team``
    and ``feed`` default to the live ones (``managed_policy.current``, the team account's view, the feed switch);
    ``fresh_policy`` reads this computer's policy sources again first (``managed_policy.reload``: an administrator's
    policy added while Angelo runs), as a launch and each prompt do. Whatever is passed, a machine policy source that is
    present refuses first (``machine_policy_present``)."""
    if machine_policy_present():
        return MACHINE_POLICY
    if policy is None:   # This computer's policy with its read's own verdict: fresh (a launch, a prompt) or cached.
        from . import managed_policy
        policy, unreadable = (managed_policy.reload_checked(_checked_read) if fresh_policy
                              else managed_policy.machine_checked())
        if unreadable or policy is None:   # Present but unreadable: "managed (unverified)" until a clean read.
            return unreadable if isinstance(unreadable, str) else INDIVIDUAL_ONLY   # Its reason when it has one.
        policy = policy if fresh_policy else managed_policy.current(policy)
    if feed is None:
        from . import remote_features
        directory = directory or _state_directory
        if directory is None and threading.current_thread() is not threading.main_thread():
            feed = False   # Off the main thread with no folder known: the switch can't be read, so it is off.
        else:
            feed = remote_features.enabled(MODE, directory)
    if not feed:
        return FEED_OFF
    if policy_ineligible(policy):   # A machine source present now says so, before the generic reason (r20).
        return MACHINE_POLICY if machine_policy_present() else INDIVIDUAL_ONLY
    if team is None:
        team = _live_team()
    if team_ineligible(team):
        return INDIVIDUAL_ONLY
    if machine_policy_present():   # Again after the reads: a source installed while they ran refuses too (r19).
        return MACHINE_POLICY
    return None




LOADS = 3   # Whole loads one checked read makes (``_checked_read``).


def _checked_read():
    """One read of this computer's policy, for ``managed_policy`` (``check_reads_with``): ``(policy, unverified)``.

    It loads the whole policy ``LOADS`` times; it is verified only when no load found a source present but unreadable
    (a file that won't open, whose folder can't be searched, that won't parse or isn't a dictionary, a link pointing
    nowhere, a registry key that won't open or list to its end; each decided by that load's own open,
    ``managed_policy._read`` and ``policy_windows.sources``) and every load produced the same policy, sources and their
    roles included, and every file it opened was the same each time it was opened (a digest of the bytes each open
    read, bounded by ``managed_policy.MAX_FILE``, keyed both by the path as configured and by the file that open held,
    whatever spelling, link or role it was read under; an open whose file can't be told is unverified: a personal
    policy file that is the machine's own file, by any path to it, can't mask a machine read that missed it,
    r15-r17).
    A source that changed, vanished or appeared while it read (a file replaced, a link briefly dangling, a registry
    value added) shows as a difference: unverified, so Gemini refuses until a read in which nothing moved (coordinator
    ruling: such timing cases fail closed, r14). ``managed_policy`` reads such a source as no
    policy for every other feature; for a Gemini subscription it is a policy that may forbid it. Never raises: a read
    that fails is ``(the last finished load or None, True)``. A read that meets a machine policy source at all (a
    machine file with an entry, or a Windows key that opens, even empty) is ``MACHINE_POLICY`` as its verdict, which
    ``policy_cache`` keeps with its snapshot (r20)."""
    import sys
    from . import managed_policy
    failed, loads, seen, machine = [], [], {}, []
    platform = sys.platform
    user = _mac_user() if platform == "darwin" else None   # One lookup: every macOS load reads with it (r22).
    paths = [] if platform.startswith("win") else _machine_paths(platform, user)
    paths_unknown = paths is None
    if paths_unknown:   # An account that can't be looked up: its per-user plist can't be checked (r21).
        machine.append("account")
        paths = []
    # Every load of this read reads with one account name: this read's lookup, else the ordinary loader's fallback
    # resolved once, so no two loads can see different per-user plists (r22, r24).
    shared_user = user if user is not None or platform != "darwin" else managed_policy._user_name()
    machine_files = {str(path) for path in paths} | {_file_key(path) for path in paths} - {None}

    def fail(path, role=False):
        failed.append(path)
        if role or str(path) in machine_files:   # Present but unreadable, or a link pointing nowhere: a source.
            machine.append(path)

    def watched(read, role=False):   # The read's own open decides present-but-unreadable (``_read``, r12).
        # ``role``: every file this reader reads is a machine source (``mac_sources`` reads nothing else, whatever
        # account it finds), decided by the reader that does the read, never a list made before it (r21).
        return lambda path: read(path, failed=lambda failing: fail(failing, role),
                                 observe=lambda *seen_args: observe(*seen_args, role=role))

    def observe(path, data, identity, role=False):
        if data is not None and (role or str(path) in machine_files or identity in machine_files):
            machine.append(path)   # A machine file read, whatever role read it.
        digest = None if data is None else hashlib.sha256(data).digest()
        if identity is None:
            failed.append(path)   # Which file supplied these bytes can't be told: unverified.
        for key in (("path", str(path)), ("file", identity)):   # The path as configured, and the file it opened.
            if key[1] is not None:
                seen.setdefault(key, set()).add(digest)

    def key_failed(label):   # Every registry source is a machine one: a key that won't open or list is present.
        failed.append(label)
        machine.append(label)

    def windows():
        try:
            return managed_policy.windows_sources(failed=key_failed, opened=machine.append)   # Opened: present.
        except OSError:   # ``load`` reads this as no policy: here it is an unreadable one.
            key_failed(managed_policy.WINDOWS_KEY)
            raise
    try:
        for _ in range(LOADS):
            loads.append(managed_policy.load(read_json=watched(managed_policy._read_json), windows=windows,
                                             mac=lambda: managed_policy.mac_sources(
                                                 read=watched(managed_policy._read_plist, role=True),
                                                 user=shared_user)))
        from . import policy_cache
        moved = any(load != loads[0] for load in loads) or any(len(outcomes) > 1 for outcomes in seen.values())
        policy_cache.note_unreadable(bool(failed or moved or paths_unknown))
        return loads[-1], MACHINE_POLICY if machine else bool(failed or moved)
    except Exception:  # noqa: BLE001 - a policy that can't be read now can't be known to allow this.
        from . import policy_cache
        policy_cache.note_unreadable(True)
        return (loads[-1] if loads else None), MACHINE_POLICY if machine else True   # Snapshot kept (r10).


def _file_key(path):
    """``policy_files``' comparison key for ``path`` (the file it resolves to), or None when that can't be told."""
    from . import policy_files
    resolved = policy_files._resolved(path)
    return policy_files._key(resolved) if resolved is not None else None


def _live_team():
    """The team account's view, or a signed-out view when no account object exists (never signed in this run)."""
    from .team_view import AccountView
    try:
        from . import team_account_ui
        account = team_account_ui.account()
    except ImportError:   # Outside Blender (host tests import no bpy).
        account = None
    return account.view() if account is not None else AccountView()


def require_eligible(**kwargs):
    """Raise the refusal (shown translated, the message kept in the composer) unless the person is eligible now."""
    reason = eligibility(**kwargs)
    if reason is not None:
        raise failure(reason, not_sent=True)


_installed = None   # The last ``refresh_installed`` answer: read where drawing happens, refreshed outside it.
# The agent state folder whose update feed holds the switch, taken on the main thread at start-up: a launch or sign-in
# thread reads the switch from there, never through bpy (``remote_features`` asks ``ui`` when given no folder).
_state_directory = None
_account_directory = None   # The connection store, where the connections' homes and retry notes live (sweep).


_refresh_lock = threading.Lock()


def refresh_installed(state_directory=None, account_directory=None):
    """Look for the CLI again (``installation_present``), outside any draw callback; returns the answer. One search
    at a time, so an older answer never replaces a newer one. ``account_directory`` is the connection store, whose
    homes an earlier removal couldn't remove are retried now (``antigravity_signin.sweep``)."""
    global _installed, _state_directory, _account_directory
    _state_directory = state_directory or _state_directory
    _account_directory = account_directory or _account_directory
    with _refresh_lock:
        _installed = installation_present()
        if _account_directory:
            from .antigravity_signin import sweep
            sweep(_account_directory)
        answer = _installed
    import sys
    qc = sys.modules.get(__package__ + ".quick_connect")
    if qc is not None and hasattr(qc, "_redraw_preferences"):
        try:
            qc._redraw_preferences()
        except Exception:  # noqa: BLE001
            pass
    return answer


def refresh_installed_later(state_directory=None, account_directory=None):
    """``refresh_installed`` off the main thread: the search may ask a login shell (``cli_runtime``). The main
    thread's ``state_directory`` is kept for the switch (``_state_directory``), and the connection store for the
    sweep."""
    global _state_directory, _account_directory
    _state_directory = state_directory or _state_directory
    _account_directory = account_directory or _account_directory
    from .thread_start import started
    started(threading.Thread(target=refresh_installed, daemon=True, name="AngeloAntigravityFind"))


def gated(mode, status):
    """A connection's status as AI Providers and the picker read it: for this mode, the refusal while the person is
    not eligible (the feed, a team account, a managed policy), so it is never ready then; else ``status``."""
    if mode != MODE:
        return status
    reason = eligibility()
    return Text(reason) if reason is not None else status


def usable(mode):
    """Whether a chat on ``mode`` may use what it already holds (cached models, a provider): for this mode only while
    the person is eligible (``eligibility``)."""
    return mode != MODE or eligibility() is None


def installed():
    """The last ``refresh_installed`` answer (None before the first)."""
    return _installed


def offerable():
    """Whether Connect Gemini may be offered now: the CLI was last found and the person is eligible."""
    return _installed is True and eligibility() is None


def installation_present():
    """Whether the official CLI is found by Angelo's fixed rules (display only: a launch checks it again)."""
    from . import antigravity_cli
    try:
        antigravity_cli.find()
    except Exception:   # noqa: BLE001 - absent, refused or unreadable all read as "not installed" here.
        return False
    return True


def notice_reasons(policy, team, installed, feed=True):
    """What AI Providers says on the Gemini row when it can't be connected: the first closed gate, then what the
    connection needs (``installed`` False: the CLI too). An eligible person with the CLI gets () (a Connect row)."""
    reason = eligibility(policy, team if team is not None else _signed_out(), feed=feed)
    if reason is not None:
        return (reason,)
    return (INSTALL, MODEL) if installed is False else ()


def _signed_out():
    from .team_view import AccountView
    return AccountView()


def reason_text(reason, **fields):
    return Text(reason, **fields)


def _check_policy_reads():
    """Every read of this computer's policy in this process says whether each source present could be read
    (``_checked_read``), published with it in read order (``policy_cache``), for ``eligibility`` to read together."""
    from . import managed_policy
    managed_policy.check_reads_with(_checked_read)


_check_policy_reads()
