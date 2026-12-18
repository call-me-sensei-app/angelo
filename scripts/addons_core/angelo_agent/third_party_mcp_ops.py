# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Consent-guarded operators and post-scope disable queue for third-party Blender MCP add-ons."""

import secrets, time

import bpy
from bpy.props import StringProperty
from bpy.types import Operator

from . import edit_tool_hold, grant_guard, third_party_mcp_preflight as _preflight  # noqa: E402  (only the person grants: grant_guard.grant)
from .external_clients import APP_NAMES
from .ui_text import iface_, n_, rpt_

ADDON_DISABLE_FAILED = n_("Angelo could not disable {addon}. Turn it off in Preferences > Add-ons.")
ADDON_UNREGISTER_FAILED = n_("{addon} was turned off, but its cleanup failed. Restart Angelo before connecting.")
ADDON_DISABLED = n_("Disabled {addon}. You can turn it back on in Preferences > Add-ons.")
ADDON_ALREADY_DISABLED = n_("That add-on is already disabled.")
ADDON_SWITCHED_CONNECT = n_("Disabled {addon} and connecting {app} to Angelo MCP.")
ADDON_SWITCHED_ENABLE = n_("Disabled {addon} and turned on Angelo MCP. Use Connect or Copy Setup below for your AI app.")
EDIT_TOOL_BUSY = n_("Finish the tool you are using, then try again.")
ACTION_CANCELLED = n_("Cancelled before {addon} was changed. Click again to retry.")
SWITCH_INCOMPLETE = n_("Disabled {addon}, but Angelo MCP was not turned on. Turn it on or click Connect below to finish switching.")
CONNECT_INCOMPLETE = n_("Disabled {addon}, but {app} was not connected. Click Connect {app} below to finish switching.")
SWITCH_ENABLE_FAILED = n_("Disabled {addon}, but turning on Angelo MCP failed. Retry below, or re-enable {addon} in Preferences > Add-ons.")
SWITCH_CONNECT_FAILED = n_("Disabled {addon}, but connecting {app} to Angelo MCP failed. Click Connect {app} below to retry, or re-enable {addon} in Preferences > Add-ons.")
APP_NOT_READY = n_("{app} can't be configured automatically right now. Disable the add-on or use Copy Setup below.")

addon_errors, _pending_disable, _job_meta = {}, [], {}   # module -> error; at most 1 C-token job; nonce -> meta.
_auto_connect_cache, _codex_toml_cache = _preflight._auto_connect_cache, _preflight._codex_toml_cache
# Non-granting ticket namespaces (C's Authority::take_grant refuses "prop.*" and "deferred.*" for Scope::PERSON).
_DEFERRED_ACTION, _DEFERRED_CONNECT, _PROP_ACCESS = "deferred.external_addon", "deferred.external_addon_connect", "prop.allow_local_cli"
_MAX_CODEX_TOML, _SYNC_TOML_LIMIT, _PREFLIGHT_WAIT_SECONDS = _preflight._MAX_CODEX_TOML, _preflight._SYNC_TOML_LIMIT, 5.0
can_auto_connect, consume_preflight_redraw = _preflight.can_auto_connect, _preflight.consume_preflight_redraw


def addon_error(module):
    """Translated failure line for a third-party MCP add-on disable attempt, or ``""``."""
    entry = addon_errors.get(module)
    return iface_(entry[0], **entry[1]) if entry else ""


def _connect_tag(app, kind="connect"):
    from . import external_ui
    prev = getattr(external_ui, "results", {}).get(app)
    return (kind, app, prev, _preflight.done_seq()) if kind == "preflight" else (kind, app, prev)

def _error_recovery(entry):
    return (entry[2] if len(entry) > 2 else ("access" if entry[0] in (SWITCH_INCOMPLETE, SWITCH_ENABLE_FAILED) else None)) if isinstance(entry, tuple) and len(entry) >= 2 else None


def _preflight_recovered(rec):
    return _preflight.is_ready_since(rec[1], rec[3] if len(rec) > 3 else None)


def is_error_recovered(entry, prefs, connected_apps=None, *, active=True):
    """Whether an error has been resolved (disable/cancel/preflight notices retire on removal or readiness recovery)."""
    rec = _error_recovery(entry)
    access_on = bool(getattr(prefs, "allow_local_cli", False))
    if rec == "active": return not active
    if rec == "access": return access_on
    if isinstance(rec, tuple) and len(rec) >= 2 and rec[0] in ("connect", "both", "preflight"):
        if rec[0] == "preflight" and (not active or _preflight_recovered(rec)): return True
        app_ok = connected_apps is not None and rec[1] in connected_apps
        return (access_on and app_ok) if rec[0] == "both" else app_ok
    return False


def effective_error(entry, prefs, connected_apps=None, *, active=True):
    """Translated orphan error line for ``section()``, upgrading ``both`` to ``CONNECT_INCOMPLETE`` once access turns on."""
    if not isinstance(entry, tuple) or len(entry) < 2 or is_error_recovered(entry, prefs, connected_apps, active=active): return ""
    rec = _error_recovery(entry)
    if isinstance(rec, tuple) and len(rec) >= 2 and rec[0] == "both" and getattr(prefs, "allow_local_cli", False) and rec[1] in APP_NAMES:
        return iface_(CONNECT_INCOMPLETE, addon=entry[1].get("addon", ""), app=APP_NAMES[rec[1]])
    return iface_(entry[0], **entry[1])


def clear_app_error(app):
    """Clear incomplete-switch/setup notices for ``app`` only after a confirmed successful setup/copy."""
    for mod, entry in list(addon_errors.items()):
        rec = _error_recovery(entry)
        if rec == "access" or (isinstance(rec, tuple) and len(rec) >= 2 and rec[0] in ("connect", "both", "preflight") and app and rec[1] == app):
            addon_errors.pop(mod, None)


def clear_recovered_errors():
    """Drop recovered orphan notices on the main thread (upgrades ``both`` to ``CONNECT_INCOMPLETE`` when access turns on)."""
    if not addon_errors: return False
    from . import external_ui, third_party_mcp, ui
    prefs, results = ui.preferences(), getattr(external_ui, "results", {})
    access_on = bool(getattr(prefs, "allow_local_cli", False))
    active_mods = {item.module for item in third_party_mcp.cached_detected()}
    ok_tpls = {getattr(external_ui, k, None) for k in ("ADDED_SESSION", "ADDED_RESTART", "UPDATED_SESSION", "UPDATED_RESTART")} - {None}
    changed = False
    for mod, entry in list(addon_errors.items()):
        rec = _error_recovery(entry)
        if (rec == "active" and mod not in active_mods) or (rec == "access" and access_on):
            addon_errors.pop(mod, None); changed = True
        elif isinstance(rec, tuple) and len(rec) >= 2 and rec[0] in ("connect", "both", "preflight"):
            if rec[0] == "preflight" and (mod not in active_mods or _preflight_recovered(rec)):
                addon_errors.pop(mod, None); changed = True; continue
            cur, prev = results.get(rec[1]), (rec[2] if len(rec) > 2 else None)
            newly_connected = cur is not prev and isinstance(cur, tuple) and len(cur) >= 2 and cur[0] is True and cur[1] in ok_tpls
            if newly_connected and (rec[0] != "both" or access_on):
                addon_errors.pop(mod, None); changed = True
            elif rec[0] == "both" and access_on and rec[1] in APP_NAMES:
                addon_errors[mod] = (CONNECT_INCOMPLETE, {"addon": entry[1].get("addon", ""), "app": APP_NAMES[rec[1]]}, ("connect", rec[1], prev))
                changed = True
    return changed


def pending_modules():
    """In-memory set of add-on modules currently queued for disable/switch (safe in ``draw()``)."""
    return frozenset(job[1] for job in _pending_disable if isinstance(job, tuple) and len(job) == 7)


def _sync_state_dir():
    from . import third_party_mcp_notice
    try: _preflight.set_state_directory(third_party_mcp_notice._resolve_state_directory(create=False) or None)
    except Exception: pass  # noqa: BLE001

def refresh_auto_connect(): return _preflight.refresh_auto_connect()
def refresh_auto_connect_later(): _sync_state_dir(); return _preflight.refresh_auto_connect_later(refresh_fn=refresh_auto_connect)
def refresh_auto_connect_if_stale(): _sync_state_dir(); return _preflight.refresh_if_stale(refresh_fn=refresh_auto_connect)
def cached_auto_connect(app): return bool(_auto_connect_cache.get(app, False))


def _refused_access(operator):
    from . import app_policy, managed_policy
    from .display_text import shown
    policy = managed_policy.current()
    checks = ((not policy.allow_local_cli_access, managed_policy.off_reason(policy, "allow_local_cli_access", managed_policy.CLI_OFF)),
              (not policy.allow_external_apps, managed_policy.off_reason(policy, "allow_external_apps", app_policy.APPS_OFF)),
              (policy.external_app_kinds is not None and not policy.external_app_kinds, app_policy.refusal(policy, "other")))
    for blocked, reason in checks:
        if blocked: operator.report({'ERROR'}, shown(reason)); return True
    return False


def _refused_switch(operator, app):
    """Pure in-memory switch eligibility guard (zero filesystem, PATH, or TOML I/O on the UI thread)."""
    from . import external_host, external_ui
    from .display_text import shown
    if (kill := external_host.kill_switch_reason()) is not None:
        operator.report({'ERROR'}, shown(kill)); return True
    if not app: return _refused_access(operator)
    return app not in external_ui.OFFERED or app in external_ui._busy or external_ui._refused(operator)


def _switch_blocked_before_disable(app, preflight_ok=None):
    """In-memory pre-disable gate reusing worker preflight ``preflight_ok`` (zero UI-thread CLI/TOML scans)."""
    from . import app_policy, external_host, external_ui, managed_policy
    if external_host.kill_switch_reason() is not None: return True
    policy = managed_policy.current()
    if not policy.allow_local_cli_access: return True
    if app:
        return (app not in external_ui.OFFERED or app in external_ui._busy
                or app_policy.refusal(policy, app) is not None or preflight_ok is False)
    return not policy.allow_external_apps or (policy.external_app_kinds is not None and not policy.external_app_kinds)


def _deferred_digest(role, kind, module, app, was_on, fingerprint, nonce):
    return grant_guard.value_digest((role, kind, module, app, bool(was_on), fingerprint, nonce))
def _job_tokens(job):
    kind, module, _name, app, was_on, fingerprint, nonce = job
    return (_deferred_digest("disable", kind, module, app, was_on, fingerprint, nonce),
            _deferred_digest("connect", kind, module, app, was_on, fingerprint, nonce) if kind == "switch_connect" else None,
            _deferred_digest("prop", kind, module, app, was_on, fingerprint, nonce) if kind != "disable" and not was_on else None)
def _drop_tokens(disable_d=None, connect_d=None, prop_d=None):
    from . import grant_authority
    if grant_authority.available():
        for idname, digest in ((_DEFERRED_ACTION, disable_d), (_DEFERRED_CONNECT, connect_d), (_PROP_ACCESS, prop_d)):
            if digest: grant_authority.GUARD.take(idname, digest)
def _access_revoked(saw_on):
    if not saw_on: return False
    from . import ui
    return (prefs := ui.preferences()) is not None and not getattr(prefs, "allow_local_cli", False)


def _prune_jobs(drop_fn):
    kept, cancelled = [], False
    for job in _pending_disable:
        if isinstance(job, tuple) and len(job) == 7 and drop_fn(job):
            _drop_tokens(*_job_tokens(job)); _job_meta.pop(job[6], None); cancelled = True
        else: kept.append(job)
    _pending_disable[:] = kept
    if cancelled:
        from . import external_ui; external_ui._redraw()
    return cancelled

def _prune_switches(drop_fn): return _prune_jobs(lambda job: job[0] != "disable" and drop_fn(job))


def cancel_pending_switches(app=None):
    """Cancel queued switches (all on access revocation, or for ``app`` on Disconnect); plain disables stay."""
    return _prune_switches(lambda job: app is None or job[3] == app)


def sync_pending_access():
    """Cancel waiting jobs if their add-on leaves the active set, or switches on ``allow_local_cli`` ON->OFF."""
    if not _pending_disable: return False
    from . import third_party_mcp, ui
    now_on = bool(getattr(ui.preferences(), "allow_local_cli", False))
    def drop(job):
        if not third_party_mcp.is_loaded(job[1]): return True
        if job[0] == "disable": return False
        meta = _job_meta.setdefault(job[6], {"preflight": None, "saw_on": bool(job[4]), "wait_since": 0.0})
        if now_on: meta["saw_on"] = True; return False
        return bool(meta["saw_on"])
    return _prune_jobs(drop)


def _is_non_mcp_enabled(module):
    from . import third_party_mcp
    return (module == third_party_mcp.OWN or module.startswith(third_party_mcp.OWN + ".")
            or module in third_party_mcp.enabled_modules() or third_party_mcp.is_loaded(module))


def _mark_dirty():
    if (prefs := getattr(getattr(bpy, "context", None), "preferences", None)) is not None: prefs.is_dirty = True


def _disable_for_job(kind, module, name, app, was_on=False, fingerprint=None, preflight_ok=None, saw_on=None):
    """Revalidate instance + disable ``module`` outside C's grant scope with ``allow_local_cli`` untouched."""
    from . import external_ui, third_party_mcp, third_party_mcp_notice
    if kind != "disable":
        if _access_revoked(was_on if saw_on is None else saw_on):
            external_ui._redraw(); return False
        if _switch_blocked_before_disable(app, preflight_ok=preflight_ok):
            if app and app in APP_NAMES and preflight_ok is False:
                addon_errors[module] = (APP_NOT_READY, {"app": APP_NAMES[app]}, _connect_tag(app, "preflight"))
            external_ui._redraw(); return False
    detected = {item.module: item for item in third_party_mcp.refresh(force=True)}
    found = detected.get(module)
    if found is None:
        if _is_non_mcp_enabled(module): external_ui._redraw(); return False
        addon_errors.pop(module, None); third_party_mcp_notice.sync_after_disable()
        return True
    if fingerprint is not None and third_party_mcp.module_fingerprint(module) != fingerprint:
        addon_errors[module] = (ACTION_CANCELLED, {"addon": found.name or name}, "active")
        external_ui._redraw(); return False
    try: res = third_party_mcp.disable_addon(module, save=False)
    except Exception as error:  # noqa: BLE001 - reported on the card and in the console.
        print("Angelo: could not disable add-on %s: %s" % (module, error))
        res = third_party_mcp.DisableResult(ok=False, error=str(error), still_active=True)
    if not res.ok:
        addon_errors[module] = ((ADDON_DISABLE_FAILED, {"addon": found.name or name}, "active")
                                if res.still_active else (ADDON_UNREGISTER_FAILED, {"addon": found.name or name}))
        external_ui._redraw(); return False
    addon_errors.pop(module, None); third_party_mcp_notice.sync_after_disable()
    return True


def _record_incomplete(module, name, app, now_on):
    if now_on and app in APP_NAMES: addon_errors[module] = (CONNECT_INCOMPLETE, {"addon": name, "app": APP_NAMES[app]}, _connect_tag(app))
    elif app and app in APP_NAMES: addon_errors[module] = (SWITCH_INCOMPLETE, {"addon": name}, _connect_tag(app, "both"))
    else: addon_errors[module] = (SWITCH_INCOMPLETE, {"addon": name}, "access")
def _record_switch_failed(module, name, app, now_on):
    if app and app in APP_NAMES:
        addon_errors[module] = (SWITCH_CONNECT_FAILED, {"addon": name, "app": APP_NAMES[app]}, _connect_tag(app, "connect" if now_on else "both"))
    else: addon_errors[module] = (SWITCH_ENABLE_FAILED, {"addon": name}, "access")


def _finish_switch(kind, module, name, app, was_on, connect_d, prop_d, preflight_ok=None, saw_on=None):
    """Complete switch after disable using surviving non-granting C consent tickets (invalidated by agent/outside work)."""
    from . import external_ui, grant_authority, ui
    auth, revoked_watch = grant_authority.available(), (was_on if saw_on is None else saw_on)
    now_on = bool(getattr(ui.preferences(), "allow_local_cli", False))
    if kind == "switch_connect":
        if _access_revoked(revoked_watch): return False
        if _switch_blocked_before_disable(app, preflight_ok=preflight_ok):
            _record_incomplete(module, name, app, now_on); return False
        if auth and (not grant_authority.GUARD.take(_DEFERRED_CONNECT, connect_d)
                     or (not was_on and not grant_authority.GUARD.peek(_PROP_ACCESS, prop_d))):
            _record_incomplete(module, name, app, now_on); return False
        if not external_ui._connect_app(None, None, app):
            if app in APP_NAMES: _record_switch_failed(module, name, app, now_on)
            return False
    elif kind == "switch_enable":
        if _access_revoked(revoked_watch): return False
        if _switch_blocked_before_disable(""): _record_switch_failed(module, name, "", now_on); return False
    if not was_on:
        if auth:
            if not grant_guard.commit_setting(ui.preferences(), "allow_local_cli", True, prop_d):
                addon_errors[module] = (SWITCH_INCOMPLETE, {"addon": name}, "access"); return False
        elif (prefs := ui.preferences()) is not None: prefs.allow_local_cli = True
    return True


def _run_guarded_job(kind, module, name, app, was_on=False, fingerprint=None, connect_d=None, prop_d=None, preflight_ok=None, saw_on=None):
    """Run disable + switch inside an exception boundary; drop remaining tokens and leave ``allow_local_cli`` safe."""
    from . import external_ui, third_party_mcp, ui
    disabled = False
    try:
        disabled = _disable_for_job(kind, module, name, app, was_on=was_on, fingerprint=fingerprint, preflight_ok=preflight_ok, saw_on=saw_on)
        if not disabled: return False
        return _finish_switch(kind, module, name, app, was_on, connect_d, prop_d, preflight_ok=preflight_ok, saw_on=saw_on) if kind != "disable" else True
    except Exception as error:  # noqa: BLE001 - report actionable failure on card; allow_local_cli stays untouched.
        print("Angelo: could not finish third-party MCP action for %s: %s" % (module, error))
        still_active = third_party_mcp.is_loaded(module) or module in third_party_mcp.enabled_modules()
        if still_active or not disabled or kind == "disable":
            addon_errors[module] = (ADDON_DISABLE_FAILED, {"addon": name}, "active") if still_active else (ADDON_UNREGISTER_FAILED, {"addon": name})
        else:
            if kind == "switch_connect" and app in APP_NAMES:
                external_ui.results[app] = (False, external_ui.NOT_SAVED, {"app": APP_NAMES[app]})
            _record_switch_failed(module, name, app if kind == "switch_connect" else "", bool(getattr(ui.preferences(), "allow_local_cli", False)))
        return False
    finally:
        _drop_tokens(None, connect_d, prop_d)
        if disabled: _mark_dirty(); third_party_mcp.save_preferences_if_auto()
        external_ui._redraw()


@edit_tool_hold.guarded(waiting=lambda: bool(_pending_disable))
def finish_pending_disable():
    """Run queued post-scope add-on disable after consuming its non-granting C disable ticket."""
    sync_pending_access()
    if not _pending_disable: return None
    from . import external_ui, grant_authority
    if grant_guard.script_running() or grant_guard.inside_agent_code() \
            or (grant_authority.available() and grant_authority.GUARD.granting()):
        return 0.05   # Retry once script/scope ends; C invalidates dialog tokens on agent run so stale work cancels.
    ready_by_nonce = {}
    for job in _pending_disable:
        if isinstance(job, tuple) and len(job) == 7 and job[0] == "switch_connect" and job[3]:
            if _switch_blocked_before_disable(job[3]) or (grant_authority.available() and not grant_authority.GUARD.peek(_DEFERRED_ACTION, _job_tokens(job)[0])): continue
            meta = _job_meta.get(job[6])
            if meta and (token := meta.get("preflight")) is not None:
                ready = _preflight.check_result(job[3], token, max_age=_preflight._REFRESH_INTERVAL)
                if ready == "stale":
                    _sync_state_dir()
                    if (fresh := _preflight.start_check(refresh_fn=refresh_auto_connect)) is None: ready = False
                    else: meta["preflight"], meta["wait_since"] = fresh, time.monotonic(); return 0.05
                if ready is None:
                    now = time.monotonic()
                    meta["wait_since"] = meta["wait_since"] or now
                    if now - meta["wait_since"] < _PREFLIGHT_WAIT_SECONDS: return 0.05
                    ready = False
                ready_by_nonce[job[6]] = ready
    jobs, authorized = list(_pending_disable), []
    _pending_disable.clear()
    for job in jobs:
        if not isinstance(job, tuple) or len(job) != 7: continue
        kind, module, name, app, was_on, fingerprint, nonce = job
        meta = _job_meta.pop(nonce, None) or {}
        saw_on, preflight_ok = bool(was_on or meta.get("saw_on")), ready_by_nonce.get(nonce)
        disable_d, connect_d, prop_d = _job_tokens(job)
        if grant_authority.available() and not grant_authority.GUARD.take(_DEFERRED_ACTION, disable_d):
            _drop_tokens(None, connect_d, prop_d); addon_errors[module] = (ACTION_CANCELLED, {"addon": name}, "active"); external_ui._redraw()
            continue
        authorized.append((kind, module, name, app, was_on, fingerprint, connect_d, prop_d, preflight_ok, saw_on))
    for kind, module, name, app, was_on, fingerprint, connect_d, prop_d, preflight_ok, saw_on in authorized:
        _run_guarded_job(kind, module, name, app, was_on=was_on, fingerprint=fingerprint, connect_d=connect_d, prop_d=prop_d, preflight_ok=preflight_ok, saw_on=saw_on)
    return None


def cancel_pending_disable():
    """Cancel any queued deferred disables on shutdown and discard all held C tokens."""
    jobs = list(_pending_disable); _pending_disable.clear(); _job_meta.clear()
    if (timers := getattr(getattr(bpy, "app", None), "timers", None)) is not None and timers.is_registered(finish_pending_disable):
        timers.unregister(finish_pending_disable)
    for job in jobs:
        if isinstance(job, tuple) and len(job) == 7: _drop_tokens(*_job_tokens(job))

def reset():
    """Clear error banners, setup cache, and queued post-scope work on add-on shutdown."""
    addon_errors.clear(); _preflight.reset(); cancel_pending_disable()

def on_prefs_reload():
    """Cancel any queued deferred actions when Blender reloads or resets preferences."""
    cancel_pending_disable()
    from . import external_ui, third_party_mcp
    third_party_mcp.reset_cache(); external_ui._redraw()


def _queue_disable(kind, module, name, app="", was_on=False, fingerprint=None, preflight_token=None):
    sync_pending_access()
    from . import grant_authority
    auth = grant_authority.available()
    while _pending_disable:
        job = _pending_disable[0]
        if isinstance(job, tuple) and len(job) == 7:
            disable_d, connect_d, prop_d = _job_tokens(job)
            if auth and not grant_authority.GUARD.peek(_DEFERRED_ACTION, disable_d):
                _pending_disable.pop(0); _job_meta.pop(job[6], None); _drop_tokens(disable_d, connect_d, prop_d); continue
            if job[:2] == (kind, module) and job[3:6] == (app, bool(was_on), fingerprint): return True
        return False   # At most one live deferred disable/switch pending at a time.
    nonce = secrets.token_hex(16)
    job = (kind, module, name, app, bool(was_on), fingerprint, nonce)
    disable_d, connect_d, prop_d = _job_tokens(job)
    if auth:
        held = []
        for idname, digest in ((_DEFERRED_ACTION, disable_d), (_DEFERRED_CONNECT, connect_d), (_PROP_ACCESS, prop_d)):
            if not digest: continue
            if not grant_authority.GUARD.hold_dialog(idname, digest, False):
                for prev_id, prev_d in held: grant_authority.GUARD.take(prev_id, prev_d)
                return False
            held.append((idname, digest))
    _pending_disable.append(job)
    _job_meta[nonce] = {"preflight": preflight_token, "saw_on": bool(was_on), "wait_since": 0.0}
    timers = getattr(getattr(bpy, "app", None), "timers", None)
    if timers is not None and not timers.is_registered(finish_pending_disable):
        timers.register(finish_pending_disable, first_interval=0.0, persistent=True)
    from . import external_ui
    external_ui._redraw()
    return True


def _bound_fingerprint(operator, module, name, in_scope):
    """Verify any press-bound ``fingerprint`` still matches the cached/live instance (refuses press->release swaps)."""
    from . import external_ui, third_party_mcp
    raw_bound = getattr(operator, "fingerprint", "")
    bound = raw_bound if type(raw_bound) is str else ""
    current = third_party_mcp.cached_fingerprint(module) if in_scope else third_party_mcp.module_fingerprint(module)
    if bound and current != bound:
        addon_errors[module] = (ACTION_CANCELLED, {"addon": name}, "active")
        external_ui._redraw(); operator.report({'ERROR'}, rpt_(ACTION_CANCELLED, addon=name))
        return False
    return bound or current


class ANGELO_OT_external_addon_disable(Operator):
    bl_idname = "angelo.external_addon_disable"
    bl_label = "Disable Third-Party MCP Add-on"
    bl_description = "Turn off a detected third-party Blender MCP add-on without deleting its files"  # app-name: names third-party Blender MCP add-ons (a product category), not the running app
    bl_options = {'INTERNAL'}
    module: StringProperty(options={'SKIP_SAVE'})
    fingerprint: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        from . import external_ui, grant_authority, third_party_mcp, third_party_mcp_notice
        if not self.module: return {'CANCELLED'}
        if edit_tool_hold.running(): self.report({'ERROR'}, rpt_(EDIT_TOOL_BUSY)); return {'CANCELLED'}
        in_scope = grant_authority.available() and grant_authority.GUARD.granting()
        items = third_party_mcp.cached_detected() if in_scope else third_party_mcp.refresh(force=True)
        found = next((item for item in items if item.module == self.module), None)
        if found is None:
            third_party_mcp_notice.sync_after_disable(); external_ui._redraw()
            if _is_non_mcp_enabled(self.module): return {'CANCELLED'}
            addon_errors.pop(self.module, None)
            self.report({'INFO'}, rpt_(ADDON_ALREADY_DISABLED))
            return {'FINISHED'}
        if (fp := _bound_fingerprint(self, self.module, found.name, in_scope)) is False: return {'CANCELLED'}
        if in_scope:
            _prune_switches(lambda job: job[1] == self.module)   # Narrower Disable supersedes a waiting switch on this add-on.
            if not _queue_disable("disable", self.module, found.name, fingerprint=fp):
                self.report({'WARNING'}, rpt_(ACTION_CANCELLED, addon=found.name)); return {'CANCELLED'}
            return {'FINISHED'}
        if not _run_guarded_job("disable", self.module, found.name, "", fingerprint=fp):
            self.report({'ERROR'}, addon_error(self.module) or rpt_(ADDON_DISABLE_FAILED, addon=found.name))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_(ADDON_DISABLED, addon=found.name))
        return {'FINISHED'}


class ANGELO_OT_external_addon_switch(Operator):
    bl_idname = "angelo.external_addon_switch"
    bl_label = "Switch to Angelo MCP"
    bl_description = "Disable a third-party Blender MCP add-on and switch to Angelo's built-in MCP server"  # app-name: names third-party Blender MCP add-ons (a product category), not the running app
    bl_options = {'INTERNAL'}
    module: StringProperty(options={'SKIP_SAVE'})
    app: StringProperty(options={'SKIP_SAVE'})
    fingerprint: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        from . import external_ui, grant_authority, third_party_mcp, third_party_mcp_notice, ui
        if not self.module or _refused_switch(self, self.app): return {'CANCELLED'}
        if edit_tool_hold.running(): self.report({'ERROR'}, rpt_(EDIT_TOOL_BUSY)); return {'CANCELLED'}
        was_on = bool(getattr(ui.preferences(), "allow_local_cli", False))
        kind = "switch_connect" if self.app else "switch_enable"
        in_scope = grant_authority.available() and grant_authority.GUARD.granting()
        items = third_party_mcp.cached_detected() if in_scope else third_party_mcp.refresh(force=True)
        found = next((item for item in items if item.module == self.module), None)
        if found is None:
            third_party_mcp_notice.sync_after_disable(); external_ui._redraw()
            if not _is_non_mcp_enabled(self.module):
                addon_errors.pop(self.module, None)
                self.report({'INFO'}, rpt_(ADDON_ALREADY_DISABLED))
            return {'CANCELLED'}
        if (fp := _bound_fingerprint(self, self.module, found.name, in_scope)) is False: return {'CANCELLED'}
        if self.app: _sync_state_dir()
        if in_scope:
            token = _preflight.start_check(refresh_fn=refresh_auto_connect) if self.app else None
            if self.app and token is None: self.report({'ERROR'}, rpt_(APP_NOT_READY, app=APP_NAMES[self.app])); return {'CANCELLED'}
            if not _queue_disable(kind, self.module, found.name, self.app, was_on, fingerprint=fp, preflight_token=token):
                self.report({'WARNING'}, rpt_(ACTION_CANCELLED, addon=found.name)); return {'CANCELLED'}
            return {'FINISHED'}
        preflight_ok = can_auto_connect(self.app) if self.app else None
        if self.app and not preflight_ok: self.report({'ERROR'}, rpt_(APP_NOT_READY, app=APP_NAMES[self.app])); return {'CANCELLED'}
        if not _run_guarded_job(kind, self.module, found.name, self.app, was_on=was_on, fingerprint=fp, preflight_ok=preflight_ok):
            if self.module in addon_errors: self.report({'ERROR'}, addon_error(self.module))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_(ADDON_SWITCHED_CONNECT, addon=found.name, app=APP_NAMES[self.app])
                    if self.app else rpt_(ADDON_SWITCHED_ENABLE, addon=found.name))
        return {'FINISHED'}


CLASSES = (ANGELO_OT_external_addon_disable, ANGELO_OT_external_addon_switch)

grant_guard.guard(ANGELO_OT_external_addon_disable, ANGELO_OT_external_addon_switch)
