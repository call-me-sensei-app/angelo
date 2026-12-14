# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Connection lookups across the stored connections and the signed-in team, and Media Studio bindings.

Split from ``ui`` (which re-exports every name here, so ``ui.find_connection``
and the others keep working). Stored connections come from ``ui.connections()``
and their keys from ``ui._memory_keys``; team connections are virtual and come
from ``team_account_ui`` (never stored). ``_ui`` and ``_team`` resolve those
modules at call time, which keeps this module importable without Blender.

The managed policy is applied here, where chats, collaborators, Media Studio
and Flows look connections up: while it refuses personal connections
(``managed_policy.personal_refusal``) they are not found at all, so nothing
can route to them; they stay stored and come back when the policy allows.
A mode's own legacy key (a chat with no connection record, ``mode_key_usable``)
is a personal API key too, refused by the same rule, in the window and for
worker chats alike (enterprise_policy.rst: no own API keys while personal
connections are off, no AI connection before a required team sign-in). A
policy known to forbid them also ends what already runs on them
(``end_refused``), as a removal does; an account that is only offline,
restoring or signing in refuses launches and consent but ends nothing, as a key
Angelo does not hold this moment reads as unknown, never as a mismatch.
"""

from . import managed_policy
from .provider_registry import GENAI, is_mcp, is_team, spec_for


def _ui():
    from . import ui
    return ui


def _team():
    from . import team_account_ui
    return team_account_ui


def _endpoints():
    from . import endpoint_ui
    return endpoint_ui


def personal_refusal_now(group=None):
    """Why the managed policy refuses stored (personal) connections now (a ``Text``), or None: THE eligibility rule.
    Every surface that offers, shows, explains or runs a personal connection asks this (or ``personal_allowed``),
    never ``Policy.team_only``, which stays true after a required team sign-in has succeeded (2.2.0 final audit:
    RequireTeamSignIn with AllowPersonalConnections kept the welcome on the team alone while signed in)."""
    policy = managed_policy.current()   # The team is asked only when the policy requires its sign-in.
    return managed_policy.personal_refusal(policy, policy.require_team_sign_in and _team().signed_in(), group=group)


def report_refusal(operator, group=None):
    """At a personal connection's sign-in, key or save, before anything changes: the one rule's refusal reported as a
    WARNING with ``{'CANCELLED'}``, or None. Never an ERROR: ``bpy.ops`` raises on one, and a modal that called the
    operator (AI Providers' page and sheet, the chat) loses its handler (2.2.0 final audit, review r4)."""
    if group is None:
        cid = getattr(operator, "connection_id", "")
        rec = _ui().connections().records.get(cid) if cid else None
        group = spec_for(rec["mode"])["group"] if rec else getattr(operator, "group", None)
    refusal = personal_refusal_now(group)
    if refusal is None:
        return None
    from .display_text import shown
    operator.report({'WARNING'}, shown(refusal))
    return {'CANCELLED'}


def personal_allowed(group=None):
    """Whether the managed policy lets stored (personal) connections be used now (``personal_refusal_now``)."""
    return personal_refusal_now(group) is None


def personal_media_allowed():
    """Whether personal Media Studio / Generation Flows keys are allowed by the effective policy."""
    return personal_refusal_now(GENAI) is None


def personal_forbidden():
    """Whether the policy is known to forbid personal connections now: turned off, or a required team sign-in while
    the person is signed out (no account to sign in with counts so). Offline, restoring or signing in is not known
    to be signed out: ``personal_allowed`` refuses launches and consent then, but nothing running ends for it."""
    policy = managed_policy.current()
    # Off only until a required team sign-in (managed_policy.until_signed_in: the organization's policy not known yet)
    # is not known to forbid: the sign-in rule below decides, so a signed-in person's running work outlives the fetch.
    if not policy.allow_personal_connections and "allow_personal_connections" not in getattr(
            policy, "awaiting_sign_in", ()):
        return True
    if not policy.require_team_sign_in:
        return False
    from .team_view import SIGNED_OUT
    account = _team().account()
    return account is None or account.view().status == SIGNED_OUT


def mode_key_usable(mode, keys=None):
    """Whether a chat with no connection record may run on ``mode``'s own legacy key (``keys``: the window's
    ``_memory_keys``): a personal API key, so only while the policy allows personal connections."""
    from .native_suggestions import LEGACY_KEY_MODES
    keys = _ui()._memory_keys if keys is None else keys
    return mode in LEGACY_KEY_MODES and bool(keys.get(mode)) and personal_allowed()


def personal_media_forbidden():
    """Whether the policy is known to forbid personal Media Studio / Flows connections now."""
    if personal_forbidden():
        return True
    policy = managed_policy.current()
    return (not policy.allow_personal_media_connections
            and "allow_personal_media_connections" not in getattr(policy, "awaiting_sign_in", ()))


def end_refused(ui):
    """While the policy is known to forbid personal connections (``personal_forbidden``), what runs on them ends, as
    a removed connection's does: every worker's personal children end now, a closed chat's and a mode's own key's
    included (``runtime_bindings.end_personal``, which needs no record), and the window's shared app-servers of each
    stored one and of the legacy key modes retire (``codex_runtime``). Idempotent; how many children ended. Called
    wherever the effective policy can change (``team_account_ui._pump``: an organization's policy arriving or
    changing, a sign-in, a sign-out); a launch or a consent is already refused (``find_connection``,
    ``mode_key_usable``)."""
    from . import antigravity_provider   # Individuals only (gemini_subscription): a team sign-in or policy ends it.
    antigravity_provider.end_ineligible()
    if personal_media_forbidden():
        from . import mcp_sessions
        mcp_sessions.end_all(clear_sessions=True)
    if not personal_forbidden():
        return 0
    from . import codex_runtime, runtime_bindings
    from .native_suggestions import LEGACY_KEY_MODES
    ended = runtime_bindings.end_personal()
    for identity in list(ui.connections().records):
        codex_runtime.retire_connection(identity)
    for mode in sorted(LEGACY_KEY_MODES):
        codex_runtime.retire_mode(mode)
    return ended


def collaborators_allowed():
    return managed_policy.current().allow_collaborators


def _admitted_stored():
    if not personal_allowed():
        return {}
    records = _ui().connections().records
    if personal_media_allowed():
        return records
    return {identity: rec for identity, rec in records.items() if rec.get("group") != GENAI}


def connection_records():
    """Stored connections the policy allows, plus the signed-in organization's virtual ones (team connections and
    its custom endpoints, ``endpoint_ui``), which the policy never refuses as personal, and the person's own model
    servers (``personal_endpoint_ui``), which it does."""
    personal = personal_allowed()
    return {**_admitted_stored(), **_team().records(), **_endpoints().records(),
            **(_personal_endpoints().records() if personal else {})}


def find_connection(identity):
    personal = personal_allowed()
    record = _admitted_stored().get(identity) if personal else None
    record = record or _team().find(identity) or _endpoints().find(identity)
    return record or (_personal_endpoints().find(identity) if personal else None)


def scope_digest(connection_id):
    """The billing identity a generation on this connection would use now (``GenerationBinding.scope_digest``: its key,
    or its team owner), whether or not its key's check has finished, or None (removed, no key, no usable team owner).
    An unchanged key being checked again keeps its digest; a replaced one does not."""
    import hashlib
    from .api_connections import clean_key
    record = find_connection(connection_id)
    if not record:
        return None
    if is_team(record["mode"]):
        try:
            return _team().binding(record).scope_digest()
        except (ValueError, RuntimeError):
            return None
    try:
        mcp = is_mcp(record["mode"])
    except ValueError:
        mcp = False
    if mcp:
        from . import mcp_sessions
        handle = mcp_sessions.token_handle(connection_id)
        return handle.scope_digest() if handle is not None else None
    try:   # A stored key no request could send (empty, spaces, control characters, wrong issuer) binds nothing.
        key = clean_key(_ui()._memory_keys.get(connection_id, ""), mode=record.get("mode"))
    except ValueError:
        return None
    return hashlib.sha256(key.encode()).hexdigest()


def _personal_endpoints():
    from . import personal_endpoint_ui
    return personal_endpoint_ui


def generation_health():
    """Connection health for Media Studio, by id: API-key checks, MCP sessions, and usable team connections."""
    from . import mcp_sessions
    return {**_ui()._api_connections.results, **mcp_sessions.health_results(), **_team().health_results()}


def generation_binding(connection_id):
    from .generative import bind_generation, bind_mcp_generation
    record = find_connection(connection_id)
    if not record:
        raise ValueError("The generation connection is unavailable; open AI Providers")
    if is_team(record["mode"]):
        return _team().binding(record)
    if is_mcp(record["mode"]):
        from . import mcp_sessions
        from .ui_text import n_
        handle = mcp_sessions.token_handle(connection_id)
        health = mcp_sessions.health_results().get(connection_id)
        if handle is None:
            raise ValueError(n_("Sign in to this MCP connection in AI Providers before using it"))
        return bind_mcp_generation(record, health, handle, handle.scope)
    ui = _ui()
    return bind_generation(record, ui._memory_keys.get(connection_id, ""), ui._api_connections.results.get(connection_id))


def scope_of(model, bind=None):
    """The credential scope of ``model``'s account now (``bind``: the binding resolver, this module's by default),
    kept by each paid media surface when it shows its action, or None with no usable binding (studio_ops.start_job
    sends only on it). No Blender: a card can take it as it opens."""
    try:
        return (bind or generation_binding)(model["connection"]).scope_digest()
    except (ValueError, RuntimeError, OSError, KeyError, TypeError):
        return None


def gemini_text_ready(record):
    """Whether AI Enhance can use this Gemini connection (a personal key, or a usable team one)."""
    if record["mode"] == "gemini_images_api":
        return bool(_ui()._memory_keys.get(record["id"]))
    return record["mode"] == "gemini_images_team" and _team().ready(record)


def gemini_text_binding(record):
    from .generative import gemini_text_binding as personal
    if is_team(record["mode"]):
        return _team().binding(record)
    return personal(record, _ui()._memory_keys.get(record["id"], ""))


def remember_preferred_mode(mode):
    """The legacy default mode for unbound chats; only a mode the preference enum lists."""
    ui = _ui()
    prefs = ui.preferences()
    if prefs and any(mode == item[0] for item in ui.PROVIDERS):
        prefs.provider = mode
