# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender document-anchor handlers, live-refresh hook and RestrictBlend deferred-init for ``write_roots``.

Main-thread write decisions validate directly against current live sources (no generation counters
and no ``bpy.msgbus`` subscriptions). Persistent ``load_post`` / ``save_post`` handlers maintain the
person's document anchor and publish live roots across document boundaries; ``undo_post`` / ``redo_post``
republish live roots while keeping the person's document anchor.

No ``bpy`` at import: host-testable.
"""

from collections import OrderedDict
import os
import sys
import threading

from . import write_roots_derived as derived

_registered_handlers = []  # (list_name, callback) registered on bpy.app.handlers
_init_timer_fn = [None]    # active one-shot RestrictBlend init timer callback
_live_bpy_ref = [None]     # explicit bpy module passed to register() (tests) or None for sys.modules["bpy"]
_cache_lock = threading.RLock()
_boundary_cache = OrderedDict()  # sig -> (resolved_doc_folder, shared_snapshot), bounded to 4 slots (never pre-script)
_MAX_BOUNDARY_SLOTS = 4


def clear_boundary_sig():
    with _cache_lock:
        _boundary_cache.clear()


def approved_place_roots():
    try:
        from . import places_store
        return tuple(places_store.approved_write_roots())
    except Exception:
        return ()


def _folder_sig(raw):
    from . import write_roots_policy as policy
    if not raw:
        return ("", "", None)
    text = str(raw)
    if not policy._pathmod(sys.platform).isabs(text):
        return (text, "", None)
    ident = policy.stat_dir_identity(text)
    real = os.path.realpath(text) if ident is not None else derived._resolve_longest_existing(text, sys.platform)
    return (text, real, ident)


def boundary_sig(bpy_mod, filepath, raw_temp_sig):
    from . import script_confinement, write_roots_policy as policy
    raw_parent = os.path.dirname(str(filepath)) if filepath else ""
    restricted_ctx = derived.is_restricted_context(bpy_mod)
    sig_cache = {}

    def _cached_sig(raw):
        key = str(raw) if raw else ""
        hit = sig_cache.get(key)
        if hit is None:
            hit = _folder_sig(key)
            sig_cache[key] = hit
        return hit

    if restricted_ctx:
        prefs_sig = ()
    else:
        prefs_items = []
        for kind, raw in derived.scan.iter_live_preferences(bpy_mod):
            cand = derived.scan._raw_to_folder_candidate(raw, base_filepath="", is_dir=True, platform=sys.platform)
            prefs_items.append((kind, str(raw), _cached_sig(cand)))
        prefs_sig = tuple(prefs_items)
    temps_sig = tuple(_cached_sig(raw) for raw in raw_temp_sig)
    places_sig = tuple(_cached_sig(root) for root in approved_place_roots())
    return (
        id(script_confinement._guard), id(script_confinement._hook),
        policy._HOME, policy._TEMP, sys.platform, tuple(sorted(policy._ENVIRON.items())),
        restricted_ctx, _cached_sig(raw_parent), temps_sig, prefs_sig, places_sig,
    )


def fast_boundary_check(bpy_mod, filepath, *, has_controllers, raw_temp_sig, shared_only):
    if has_controllers or derived._is_script_made_file(filepath) or derived.is_restricted_context(bpy_mod):
        return None, None
    sig = boundary_sig(bpy_mod, filepath, raw_temp_sig)
    if not shared_only or not derived.STATE.anchor_initialized() or derived.STATE.agent_replaced_document():
        return None, sig
    with _cache_lock:
        entry = _boundary_cache.get(sig)
        if type(entry) is tuple and len(entry) == 2 and type(entry[1]) is tuple:
            _boundary_cache.move_to_end(sig)
            return entry, sig
    return None, sig


def remember_boundary_sig(sig, resolved_folder, snapshot, *, filepath, bpy_mod, shared_only):
    if (type(sig) is not tuple or type(snapshot) is not tuple or not shared_only
            or derived._is_script_made_file(filepath) or derived.is_restricted_context(bpy_mod)):
        return
    if not derived.STATE.anchor_initialized() or derived.STATE.agent_replaced_document():
        return
    with _cache_lock:
        _boundary_cache[sig] = (resolved_folder, snapshot)
        _boundary_cache.move_to_end(sig)
        while len(_boundary_cache) > _MAX_BOUNDARY_SLOTS:
            _boundary_cache.popitem(last=False)


def try_refresh_fast_path(bpy_mod, *, has_controllers, raw_temp_sig, shared_only, last_shared):
    if not derived.STATE.anchor_initialized():
        return False
    anchored_path = derived.STATE.person_document_path()
    hit, _sig = fast_boundary_check(
        bpy_mod, anchored_path, has_controllers=has_controllers, raw_temp_sig=raw_temp_sig, shared_only=shared_only)
    if hit is None:
        return False
    resolved_folder, snapshot = hit
    return last_shared == snapshot and resolved_folder == derived.STATE.person_document_folder()


def remember_refresh_sig(sig, bpy_mod, snapshot, *, shared_only):
    if sig is None:
        return
    remember_boundary_sig(sig, derived.STATE.person_document_folder(), snapshot,
                          filepath=derived.STATE.person_document_path(), bpy_mod=bpy_mod, shared_only=shared_only)


def _handle_load_post(*_args):
    from . import write_roots
    write_roots.on_document_load(_live_bpy_ref[0])


def _handle_save_post(*_args):
    from . import write_roots
    write_roots.on_document_save(_live_bpy_ref[0])


def _handle_undo_redo_post(*_args):
    from . import write_roots
    write_roots.on_undo_redo(_live_bpy_ref[0])


_handle_load_post._bpy_persistent = True
_handle_save_post._bpy_persistent = True
_handle_undo_redo_post._bpy_persistent = True


def document_handlers_active(bpy_mod=None):
    """True only while live ``load_post`` and ``save_post`` handlers for ``bpy_mod`` are actively registered."""
    if not _registered_handlers:
        return False
    if bpy_mod is not None and _live_bpy_ref[0] is not None and _live_bpy_ref[0] is not bpy_mod:
        return False
    mod = bpy_mod if bpy_mod is not None else (_live_bpy_ref[0] or sys.modules.get("bpy"))
    handlers = getattr(getattr(mod, "app", None), "handlers", None) if mod is not None else None
    if handlers is None:
        return False
    load_list = getattr(handlers, "load_post", None)
    save_list = getattr(handlers, "save_post", None)
    if load_list is None or save_list is None:
        return False
    has_load = any(attr == "load_post" and cb in load_list for attr, cb in _registered_handlers)
    has_save = any(attr == "save_post" and cb in save_list for attr, cb in _registered_handlers)
    return has_load and has_save


def _live_refresh(_family="*"):
    """Unconfined main-thread boundary hook invoked by native C++ ``refresh_live_write_roots``."""
    from . import write_roots
    if derived._agent_active():
        return False
    return write_roots.refresh(_live_bpy_ref[0])


def _live_verify_standin(kind, folder):
    """Main-thread validate-on-use hook for the Python stand-in (mirrors C++ ``live_source_confirms_root``)."""
    from . import write_roots
    mod = write_roots._bpy_or_none(_live_bpy_ref[0])
    if mod is None:
        return True
    return derived.STATE.live_source_confirms_folder(mod, kind, folder, temp_dirs=write_roots._temp_dirs(mod))


def _set_native_observer(callback):
    from . import script_confinement
    guard = script_confinement._guard
    setter = getattr(guard, "set_write_roots_observer", None) if guard is not None else None
    if callable(setter):
        try:
            setter(callback)
        except (TypeError, ValueError, RuntimeError, PermissionError):
            pass


def _set_standin_verifier(callback):
    from . import script_confinement
    hook = script_confinement._hook
    setter = hook.get("set_live_verifier") if hook else None
    if callable(setter):
        try:
            setter(callback)
        except (TypeError, ValueError, RuntimeError, PermissionError):
            pass


def register(bpy=None):
    """Register document-anchor handlers and live-validation hooks; defer initial publish under RestrictBlend."""
    from . import write_roots
    write_roots.invalidate_for_lifecycle()
    _live_bpy_ref[0] = bpy
    _set_native_observer(_live_refresh)
    _set_standin_verifier(_live_verify_standin)
    bpy_mod = write_roots._bpy_or_none(bpy)
    if bpy_mod is None:
        write_roots.publish_shared()
        return
    handlers = getattr(getattr(bpy_mod, "app", None), "handlers", None)
    persistent = getattr(handlers, "persistent", None) if handlers is not None else None
    if handlers is not None:
        for attr, fn in (("load_post", _handle_load_post), ("save_post", _handle_save_post),
                         ("undo_post", _handle_undo_redo_post), ("redo_post", _handle_undo_redo_post)):
            lst = getattr(handlers, attr, None)
            if lst is not None:
                cb = persistent(fn) if callable(persistent) else fn
                if cb not in lst:
                    lst.append(cb)
                    _registered_handlers.append((attr, cb))
    if derived.is_restricted_data(bpy_mod) or derived.is_restricted_context(bpy_mod):
        write_roots.publish_shared(bpy=bpy_mod)
        timers = getattr(getattr(bpy_mod, "app", None), "timers", None)
        if timers is not None and hasattr(timers, "register"):
            tries = [0]
            done = [False, False]  # [prefs_done, data_done]

            def _deferred_init():
                tries[0] += 1
                mod = write_roots._bpy_or_none(_live_bpy_ref[0])
                if mod is None:
                    if tries[0] < 20:
                        return 0.05
                    _init_timer_fn[0] = None
                    return None
                if not done[0] and not derived.is_restricted_context(mod):
                    write_roots.on_preferences_change(mod)
                    done[0] = True
                if not done[1] and not derived.is_restricted_data(mod):
                    write_roots.on_document_load(mod)
                    done[1] = True
                if all(done) or tries[0] >= 20:
                    _init_timer_fn[0] = None
                    return None
                return 0.05

            _init_timer_fn[0] = _deferred_init
            timers.register(_deferred_init, first_interval=0.05)
        return
    write_roots.on_preferences_change(bpy_mod)
    write_roots.on_document_load(bpy_mod)


def revoke_all():
    """Unconditionally drop every published chat & shared write-root snapshot (add-on disable teardown)."""
    from . import script_confinement, write_roots
    if derived._agent_active():
        return False
    guard = script_confinement._guard
    clearer = getattr(guard, "clear_write_roots", None) if guard is not None else None
    cleared_guard = False
    if callable(clearer):
        clearer()
        cleared_guard = True
    hook = script_confinement._hook
    hook_clearer = hook.get("clear_write_roots") if hook else None
    cleared_hook = False
    if callable(hook_clearer):
        hook_clearer()
        cleared_hook = True
    if not cleared_guard or not cleared_hook:
        chat_ids = write_roots._known_chat_ids()
        setter = getattr(guard, "set_write_roots", None) if (guard is not None and not cleared_guard) else None
        hook_setter = hook.get("set_write_roots") if (hook and not cleared_hook) else None
        for cid in chat_ids:
            if callable(setter):
                setter(cid, ())
            if callable(hook_setter):
                hook_setter(cid, ())
    write_roots._clear_published_tracking()
    return True


def unregister(bpy=None):
    """Remove document handlers, timer and live-validation hooks and drop all published roots."""
    from . import write_roots
    _set_native_observer(None)
    _set_standin_verifier(None)
    bpy_mod = write_roots._bpy_or_none(bpy if bpy is not None else _live_bpy_ref[0])
    if bpy_mod is not None:
        timers = getattr(getattr(bpy_mod, "app", None), "timers", None)
        if _init_timer_fn[0] is not None and timers is not None and hasattr(timers, "unregister"):
            try:
                timers.unregister(_init_timer_fn[0])
            except (ValueError, RuntimeError):
                pass
        _init_timer_fn[0] = None
        handlers = getattr(getattr(bpy_mod, "app", None), "handlers", None)
        if handlers is not None:
            for attr, cb in list(_registered_handlers):
                lst = getattr(handlers, attr, None)
                if lst is not None and cb in lst:
                    try:
                        lst.remove(cb)
                    except ValueError:
                        pass
        _registered_handlers.clear()
    else:
        _init_timer_fn[0] = None
        _registered_handlers.clear()
    _live_bpy_ref[0] = None
    revoke_all()
    write_roots.invalidate_for_lifecycle()
    from . import write_refusal_notice
    write_refusal_notice.clear_all()
