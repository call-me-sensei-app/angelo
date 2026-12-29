# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write-roots collector and publisher for confined agent scripts (doc/angelo/write_roots.rst).

Computes each chat's allow-list of writable roots as ``(kind, path, recursive, identity)`` tuples from
CURRENT live sources (never trusting cached derived/Preferences snapshots or generation counters on the
main thread) and publishes them to ``_angelo_guard.set_write_roots(chat_id, roots)`` and the Python
stand-in hook.

Shared roots (``temp``, ``document``, ``library`` and Preferences File Paths defaults) publish under ``chat_id=""``.
Per-chat roots (``workspace``, ``grant``, ``named``, ``derived``) publish under each
chat's id. On the main thread, C++ ``write_allowed`` (and the Python stand-in verifier) also re-verify
``derived`` and ``library`` roots directly against live Blender data on every write decision.

No ``bpy`` at import: host-testable.
"""

import os
import sys
import threading

from . import script_confinement
from . import write_roots_derived as derived
from . import write_roots_hooks as _hooks
from . import write_roots_named as named_paths
from . import write_roots_policy as policy

ROOT_KINDS = policy.ROOT_KINDS
note_person_text = named_paths.note_person_text
named_folders = named_paths.named_folders
register = _hooks.register
unregister = _hooks.unregister
revoke_all = _hooks.revoke_all

_lock = threading.RLock()
_last_published = {}  # chat_id -> tuple of root 4-tuples last sent to guard (for deduping identical IPC)
_ensured_workspaces = {}  # chat_id -> workspace path recorded by ensure_chat_workspace (cleared on forget/reset)


def _bpy_or_none(bpy_module=None):
    if bpy_module is not None and not isinstance(bpy_module, str):
        return bpy_module
    return sys.modules.get("bpy")


def _raw_temp_sig(bpy_module=None):
    bpy = _bpy_or_none(bpy_module)
    app_temp = getattr(getattr(bpy, "app", None), "tempdir", "") if bpy is not None else ""
    return (policy._TEMP, app_temp if isinstance(app_temp, str) else "")


def _temp_dirs(bpy_module=None):
    """System temp dir and ``bpy.app.tempdir`` (deduplicated, absolute)."""
    found, seen = [], set()
    for raw in _raw_temp_sig(bpy_module):
        norm = os.path.normpath(str(raw)) if raw else ""
        if not norm or not os.path.isabs(norm):
            continue
        real = os.path.realpath(norm) if os.path.exists(norm) else norm
        key = policy._norm_key(real, sys.platform)
        if key not in seen:
            seen.add(key)
            found.append(real)
    return tuple(found)


def _make_root(kind, path, recursive, *, identity=None, home=None, environ=None, platform=None, temp_dirs=(),
               ctx=None, already_resolved=False):
    """Build one validated ``(kind, path, recursive, identity)`` tuple, or ``None`` if excluded."""
    if kind not in ROOT_KINDS or not path:
        return None
    plat = policy._platform(platform)
    raw = str(path)
    if not policy._pathmod(plat).isabs(raw):
        return None
    if not already_resolved and kind not in policy.EXEMPT_ROOT_KINDS:
        if policy.is_hidden_or_config_base(raw, home=home, environ=environ, platform=plat,
                                            temp_dirs=temp_dirs, ctx=ctx):
            return None
    resolved = raw if already_resolved else derived._resolve_longest_existing(raw, plat)
    if kind not in policy.EXEMPT_ROOT_KINDS:
        cls = policy.base_classification(resolved, home=home, environ=environ, platform=plat,
                                         temp_dirs=temp_dirs, ctx=ctx, already_real=True)
        if cls in ("hidden", "config"):
            return None
        if cls == "broad":
            recursive = False
    elif policy.is_broad_base(resolved, home=home, environ=environ, platform=plat,
                              temp_dirs=temp_dirs, ctx=ctx, already_real=True):
        # Own roots skip config/hidden exclusions, but TMPDIR=$HOME or a filesystem root stays non-recursive.
        recursive = False
    if identity is None and plat == sys.platform:
        identity = policy.stat_dir_identity(resolved)
    return (kind, resolved, bool(recursive), identity)


def _dedupe_roots(roots, platform=None):
    plat = policy._platform(platform)
    by_key, order = {}, []
    for root in roots:
        if root is None:
            continue
        kind, path, recursive, ident = root
        key = (policy._norm_key(path, plat), kind)
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = root
            order.append(key)
        elif recursive and not existing[2]:
            by_key[key] = (kind, path, True, ident if ident is not None else existing[3])
    return tuple(by_key[k] for k in order)


def collect_shared(*, bpy=None, home=None, environ=None, platform=None, policy_ctx=None):
    """Collect shared roots (``chat_id == ""``) directly from live temp, open person document, and Preferences."""
    plat = policy._platform(platform)
    bpy_mod = _bpy_or_none(bpy)
    temps = _temp_dirs(bpy_mod) if plat == sys.platform else (policy._TEMP,)
    kw = dict(home=home, environ=environ, platform=plat, temp_dirs=temps)
    pctx = policy_ctx if policy_ctx is not None else policy.make_policy_context(**kw)
    libraries, defaults = derived.STATE.collect_live_preferences(bpy_mod, **kw, policy_ctx=pctx)
    roots = [_make_root("temp", folder, True, **kw, ctx=pctx) for folder in temps]
    if doc := derived.STATE.person_document_folder():
        roots.append(_make_root("document", doc, True, **kw, ctx=pctx))
    roots += [_make_root("library", folder, True, **kw, ctx=pctx) for folder in libraries]
    roots += [_make_root("derived", folder, False, **kw, ctx=pctx) for folder in defaults]
    roots += [_make_root("grant", folder, True, **kw, ctx=pctx) for folder in _hooks.approved_place_roots()]
    return _dedupe_roots(roots, plat)


def _chat_workspace(controller, workspace=None, chat_id=None):
    if workspace is not None:
        return str(workspace)
    if controller is not None:
        ws = getattr(controller, "workspace", None)
        if ws:
            return str(ws)
        root = getattr(getattr(controller, "files", None), "root", None)
        if root:
            return str(root)
    if chat_id:
        with _lock:
            return _ensured_workspaces.get(chat_id)
    return None


def _chat_grant_roots(chat_id, controller, grants_store, *, home=None, environ=None, platform=None, temp_dirs=(),
                      ctx=None):
    """Collect a chat's working folder (never reference folders) and identity-verified write grants."""
    store = grants_store
    if store is None and controller is not None:
        from . import context_folder_host
        store = context_folder_host._store(controller, load=False)
    if store is None or not chat_id:
        return []
    kw = dict(home=home, environ=environ, platform=platform, temp_dirs=temp_dirs, ctx=ctx)
    found = []
    for record in store.records(chat_id):
        if record.get("working") and (folder := store.writable(chat_id, record["id"])) is not None:
            found.append(_make_root("grant", str(folder), True, identity=store.saved_identity(chat_id, record["id"]), **kw))
    if callable(reader := getattr(store, "write_grants", None)):
        for item in reader(chat_id):
            found.append(_make_root("grant", item["real"], bool(item["recursive"]), identity=item["identity"], **kw))
    return found


def collect_chat(chat_id, *, controller=None, workspace=None, grants_store=None, messages=None,
                 bpy=None, home=None, environ=None, platform=None, derived_folders=None):
    """Collect per-chat roots for ``chat_id`` from current live sources (workspace, grants, named, derived)."""
    if not chat_id:
        return collect_shared(bpy=bpy, home=home, environ=environ, platform=platform)
    plat = policy._platform(platform)
    bpy_mod = _bpy_or_none(bpy)
    temps = _temp_dirs(bpy_mod) if plat == sys.platform else (policy._TEMP,)
    kw = dict(home=home, environ=environ, platform=plat, temp_dirs=temps)
    pctx = policy.make_policy_context(**kw)
    roots = []
    if ws := _chat_workspace(controller, workspace, chat_id=chat_id):
        roots.append(_make_root("workspace", ws, True, **kw, ctx=pctx))
    roots.extend(_chat_grant_roots(chat_id, controller, grants_store, **kw, ctx=pctx))
    if messages is None and controller is not None and isinstance(getattr(controller, "state", None), dict):
        messages = controller.state.get("messages")
    named = (named_paths.scan_person_messages(chat_id, messages, **kw)
             if messages is not None else named_paths.named_folders(chat_id))
    roots += [_make_root("named", folder, False, **kw, ctx=pctx) for folder in named]
    live_derived = (derived.STATE.collect_live_derived(bpy_mod, **kw, policy_ctx=pctx)
                    if derived_folders is None else derived_folders)
    roots += [_make_root("derived", folder, False, **kw, ctx=pctx, already_resolved=(derived_folders is None))
              for folder in live_derived]
    return _dedupe_roots(roots, plat)


def _publish(chat_id, roots, *, force=False, _preserve_boundary_cache=False):
    """Publish ``roots`` for ``chat_id`` to native ``_angelo_guard`` (if supported) and Python stand-in."""
    if derived._agent_active():
        return 0
    snapshot = tuple(roots)
    with _lock:
        if not force and _last_published.get(chat_id) == snapshot:
            return 0
    if not _preserve_boundary_cache:
        _hooks.clear_boundary_sig()
    version = 0
    if callable(setter := getattr(script_confinement._guard, "set_write_roots", None)):
        version = int(setter(chat_id, snapshot) or 0)
    if (hook := script_confinement._hook) and callable(hook_setter := hook.get("set_write_roots")):
        hook_ver = int(hook_setter(chat_id, snapshot) or 0)
        version = version or hook_ver
    with _lock:
        _last_published[chat_id] = snapshot
    return version


def publish_shared(*, bpy=None, force=False, home=None, environ=None, platform=None, policy_ctx=None,
                   _preserve_boundary_cache=False):
    return _publish("", collect_shared(bpy=bpy, home=home, environ=environ, platform=platform, policy_ctx=policy_ctx),
                    force=force, _preserve_boundary_cache=_preserve_boundary_cache)


def publish_chat(chat_id, *, controller=None, workspace=None, grants_store=None, messages=None,
                 bpy=None, force=False, home=None, environ=None, platform=None, derived_folders=None):
    roots = collect_chat(chat_id, controller=controller, workspace=workspace, grants_store=grants_store,
                         messages=messages, bpy=bpy, home=home, environ=environ, platform=platform,
                         derived_folders=derived_folders)
    return _publish(chat_id, roots, force=force)


def _active_controllers():
    ui = sys.modules.get(f"{__package__}.ui")
    controllers = getattr(ui, "_controllers", None)
    return tuple(controllers.values()) if isinstance(controllers, dict) else ()


def _find_controller(chat_id):
    return next((c for c in _active_controllers()
                 if isinstance(getattr(c, "state", None), dict) and c.state.get("id") == chat_id), None)


def _in_snapshot_io():
    ui = sys.modules.get(f"{__package__}.ui")
    return bool(getattr(ui, "_restoring_snapshot", False) or getattr(ui, "_capturing_checkpoint", False))


def _in_state_dir(filepath):
    ui = sys.modules.get(f"{__package__}.ui") if filepath else None
    if not callable(getter := getattr(ui, "state_directory", None)): return False
    try:
        try: state_dir = getter(create=False)
        except TypeError: state_dir = getter()
        return bool(state_dir) and policy._within_key(
            policy._norm_key(os.path.realpath(str(filepath)), sys.platform),
            policy._norm_key(os.path.realpath(str(state_dir)), sys.platform), sys.platform)
    except (OSError, ValueError): return False


def _ensure_person_document_anchor(bpy_mod):
    """Initialize person document anchor once if unrestricted and not yet recorded (e.g. after RestrictBlend)."""
    if (bpy_mod is None or derived.is_restricted_data(bpy_mod) or _in_snapshot_io()
            or derived.STATE.anchor_initialized() or derived.STATE.agent_replaced_document()):
        return
    filepath = getattr(bpy_mod.data, "filepath", "") or ""
    if not (filepath and _in_state_dir(filepath)):
        derived.STATE.record_person_document(filepath, temp_dirs=_temp_dirs(bpy_mod))


def publish_all(*, bpy=None, force=False, shared=True, policy_ctx=None, _preserve_boundary_cache=False):
    if derived._agent_active():
        return False
    bpy_mod = _bpy_or_none(bpy)
    if shared:
        publish_shared(bpy=bpy_mod, force=force, policy_ctx=policy_ctx,
                       _preserve_boundary_cache=_preserve_boundary_cache)
    controllers = [
        (state["id"], controller) for controller in _active_controllers()
        if isinstance((state := getattr(controller, "state", None)), dict) and state.get("id")
    ]
    active_ids = {chat_id for chat_id, _ in controllers}
    with _lock:
        stale = [(cid, snap) for cid, snap in _last_published.items() if cid and cid not in active_ids]
    if controllers:
        live_derived = derived.STATE.collect_live_derived(bpy_mod, temp_dirs=_temp_dirs(bpy_mod))
        for chat_id, controller in controllers:
            publish_chat(chat_id, controller=controller, bpy=bpy_mod, force=force, derived_folders=live_derived)
    for stale_id, prev_snap in stale:
        kept = tuple(root for root in prev_snap if root[0] not in ("document", "derived"))
        if kept:
            if kept != prev_snap:
                _publish(stale_id, kept, force=True)
        else:
            _publish(stale_id, (), force=True)
            with _lock:
                _last_published.pop(stale_id, None)
    return True


def _known_chat_ids():
    with _lock:
        chat_ids = set(_last_published)
    chat_ids.add("")
    for ctrl in _active_controllers():
        state = getattr(ctrl, "state", None)
        if isinstance(state, dict) and (cid := state.get("id")):
            chat_ids.add(cid)
    return chat_ids


def _shared_only():
    with _lock:
        return set(_last_published) == {""}


def _clear_published_tracking():
    with _lock:
        _last_published.clear()
        _ensured_workspaces.clear()
    _hooks.clear_boundary_sig()


def invalidate_for_lifecycle():
    """Clear person document anchor and publish tracking across add-on registration lifetimes."""
    derived.STATE.invalidate_all()
    _clear_published_tracking()


def _on_document_boundary(bpy=None, *, is_load=False):
    if _in_snapshot_io():
        return False
    if derived._agent_active():
        if is_load:
            derived.STATE.note_agent_document_load()
        return False
    bpy_mod = _bpy_or_none(bpy)
    if derived.is_restricted_data(bpy_mod):
        return False
    filepath = getattr(bpy_mod.data, "filepath", "") or ""
    if filepath and _in_state_dir(filepath):
        return False
    if is_load:
        from . import write_refusal_notice
        write_refusal_notice.clear_unowned()
    hit, sig = _hooks.fast_boundary_check(bpy_mod, filepath, has_controllers=bool(_active_controllers()),
                                          raw_temp_sig=_raw_temp_sig(bpy_mod), shared_only=_shared_only())
    if hit is not None:
        derived.STATE.restore_person_document(filepath, hit[0])
        _publish("", hit[1], _preserve_boundary_cache=True)
        return True
    temps = _temp_dirs(bpy_mod)
    pctx = policy.make_policy_context(temp_dirs=temps)
    derived.STATE.record_person_document(filepath, temp_dirs=temps, policy_ctx=pctx)
    ok = publish_all(bpy=bpy_mod, policy_ctx=pctx, _preserve_boundary_cache=True)
    if ok and not _active_controllers():
        with _lock:
            snap = _last_published.get("")
        _hooks.remember_boundary_sig(sig, derived.STATE.person_document_folder(), snap,
                                     filepath=filepath, bpy_mod=bpy_mod, shared_only=_shared_only())
    return ok


def on_snapshot_restored(bpy=None):
    """Boundary event: Checkpoint Restore settled; publish live derived roots while keeping document anchor."""
    if derived._agent_active():
        return False
    bpy_mod = _bpy_or_none(bpy)
    if derived.is_restricted_data(bpy_mod):
        return False
    _hooks.clear_boundary_sig()
    return publish_all(bpy=bpy_mod, force=True, shared=False)


def on_undo_redo(bpy=None):
    """Boundary event: Undo/Redo completed; publish live derived roots while keeping document anchor."""
    return on_snapshot_restored(bpy)


def on_document_load(bpy=None, *_args):
    """Boundary event: person opened a document (never an agent open or snapshot restore)."""
    return _on_document_boundary(bpy, is_load=True)


def on_document_save(bpy=None, *_args):
    """Boundary event: person saved a document (never an agent save or checkpoint capture)."""
    return _on_document_boundary(bpy)


def on_preferences_change(bpy=None, *_args):
    """Boundary event: Preferences changed (asset libraries and File Paths defaults)."""
    if derived._agent_active():
        return False
    bpy_mod = _bpy_or_none(bpy)
    if derived.is_restricted_context(bpy_mod):
        return False
    publish_shared(bpy=bpy_mod, force=True)
    return True


def on_grant_change(chat_id=None, *, controller=None, grants_store=None, bpy=None):
    """Boundary event: a chat's working folder or write grant was added, switched or revoked."""
    if derived._agent_active():
        return False
    if chat_id is None and controller is not None and isinstance(getattr(controller, "state", None), dict):
        chat_id = controller.state.get("id")
    if chat_id:
        ctrl = controller if controller is not None else _find_controller(chat_id)
        publish_chat(chat_id, controller=ctrl, grants_store=grants_store, bpy=bpy, force=True)
        return True
    return publish_all(bpy=bpy, force=True)


def on_person_message(controller, text=None, *, bpy=None, host_request=None, host_kind=None,
                      from_plan=False, consumes_draft=True):
    """Boundary event: person sent a message or steer (filtered through ``request_rows.persons_text``)."""
    if derived._agent_active() or controller is None:
        return False
    state = getattr(controller, "state", None)
    chat_id = state.get("id") if isinstance(state, dict) else None
    if not chat_id:
        return False
    own = named_paths.person_send_text(controller, text, host_request=host_request,
                                       host_kind=host_kind, from_plan=from_plan,
                                       consumes_draft=consumes_draft)
    if own:
        named_paths.note_person_text(chat_id, own, temp_dirs=_temp_dirs(bpy))
    publish_chat(chat_id, controller=controller, bpy=bpy, force=True)
    return True


def ensure_chat_workspace(chat_id, workspace):
    """Ensure ``chat_id`` has its own workspace published (e.g. secondary/new controllers outside ``ui._controllers``)."""
    if not chat_id or not workspace or derived._agent_active():
        return 0
    with _lock:
        _ensured_workspaces[chat_id] = str(workspace)
    ctrl = _find_controller(chat_id)
    if ctrl is not None:
        return publish_chat(chat_id, controller=ctrl, workspace=workspace)
    with _lock:
        already = bool(_last_published.get(chat_id))
    if already:
        return 0
    return publish_chat(chat_id, workspace=workspace)


def forget_chat(chat_id):
    """Clear a deleted chat's named paths and publish empty roots synchronously."""
    if not chat_id:
        return
    named_paths.forget_chat(chat_id)
    _publish(chat_id, (), force=True)
    with _lock:
        _last_published.pop(chat_id, None)
        _ensured_workspaces.pop(chat_id, None)
    _hooks.clear_boundary_sig()


def refresh(bpy=None, chat_id=None, *, controller=None, allow_fast_path=False):
    """Rebuild and publish write roots directly from current live sources (no cached snapshot trusted)."""
    if derived._agent_active():
        return False
    bpy_mod = _bpy_or_none(bpy)
    fast_ok = allow_fast_path and chat_id is None and controller is None and not derived.is_restricted_data(bpy_mod)
    raw_temps = _raw_temp_sig(bpy_mod) if fast_ok else ()
    if fast_ok:
        with _lock:
            last_shared = _last_published.get("")
        if _hooks.try_refresh_fast_path(bpy_mod, has_controllers=bool(_active_controllers()),
                                        raw_temp_sig=raw_temps, shared_only=_shared_only(), last_shared=last_shared):
            return True
    _ensure_person_document_anchor(bpy_mod)
    post_sig = _hooks.boundary_sig(bpy_mod, derived.STATE.person_document_path(), raw_temps) if (
        fast_ok and derived.STATE.anchor_initialized() and not _active_controllers()) else None
    publish_shared(bpy=bpy_mod, _preserve_boundary_cache=fast_ok)
    targets = [(chat_id, controller if controller is not None else _find_controller(chat_id))] if chat_id else [
        (c.state["id"], c) for c in _active_controllers()
        if isinstance(getattr(c, "state", None), dict) and c.state.get("id")
    ]
    if not targets:
        with _lock:
            snap = _last_published.get("")
        _hooks.remember_refresh_sig(post_sig, bpy_mod, snap, shared_only=_shared_only())
        return True
    live_derived = derived.STATE.collect_live_derived(bpy_mod, temp_dirs=_temp_dirs(bpy_mod))
    for cid, ctrl in targets:
        publish_chat(cid, controller=ctrl, bpy=bpy_mod, derived_folders=live_derived)
    return True


def refresh_for_studio(bpy, studio_context):
    """Refresh write roots for the executing chat BEFORE entering ``grant_guard.agent_script()``."""
    state = getattr(studio_context, "state", None)
    chat_id = state.get("id") if isinstance(state, dict) else None
    return refresh(bpy, chat_id=chat_id, controller=studio_context)


refresh_before_script = refresh


def _reset_for_tests():
    _clear_published_tracking()
    named_paths.reset()
    derived.STATE.reset()
