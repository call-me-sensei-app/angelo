# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""When the panels frame check runs (``detail_frame``): on each update of a scene of the file, for the updated objects
that hold panels or a record (the native query finds them); held while a person's operation is in progress and
retried after it; once after the add-on is enabled or a file is loaded, over every holder and every object bearing a
record; never across an Undo, Redo or file load, whose restored state needs no queued work."""

import threading

import bpy
from bpy.app.handlers import persistent

from . import detail_evidence as evidence, edit_tool_hold, scene_changes
from .detail_frame import (BASIS, SEEN, TAG, _binding, _bindings, _follow, _parsed, _pending, _report, _state,
                           holders)
from .render_extensions import frame_change_contract
from .ui_text import n_

PANELS_WAITING = n_("Panels on {objects} wait to take their frame from the first usable pose, which playback would "
                    "change: show such a pose, or remove the panels, before baking")


def _main_scene(scene):
    if threading.current_thread() is not threading.main_thread():
        return False   # A preview job's graph (render_preview.cc): never write the person's data from there.
    try:
        return scene is not None and bpy.data.scenes.get(scene.name) == scene
    except ReferenceError:
        return False


def _graph_key(depsgraph):
    try:
        return depsgraph.scene.name, depsgraph.view_layer.name
    except (AttributeError, ReferenceError):
        return None


def _graph(key):
    """The view layer's graph a held update came from, if it still exists (a pending frame is placed from it)."""
    if key is None:
        return None
    scene = bpy.data.scenes.get(key[0])
    layer = scene.view_layers.get(key[1]) if scene is not None else None
    return getattr(layer, "depsgraph", None)


def _note(touched, obj, geometry, transform, graph):
    _state["seen_updates"] += 1
    uid = obj.session_uid
    _, prior_geometry, prior_transform, prior_graph = touched.get(uid, (None, False, False, None))
    touched[uid] = obj, geometry or prior_geometry, transform or prior_transform, graph or prior_graph


def _remember(depsgraph, touched, quiet=False):
    """Collect original objects, OR their geometry/transform flags and keep the graph that reported them, across
    held evaluations. Only updated local objects that hold panels or a record reach Python: twelve thousand
    unrelated objects moved at once cost a native walk, not a Python one. With ``quiet`` (inline, never while an
    operation is held) Blender settles the quiet case itself (``detail_frame._quiet``: the kept matrix follows) and
    only the session binding is noted here."""
    graph = _graph_key(depsgraph)
    native = evidence.native_objects()
    if native is not None and quiet and evidence.native_quiet():
        for obj, geometry, transform, quieted in native(depsgraph, (SEEN, BASIS), (TAG,), quiet=True):
            if quieted:
                _settled(obj)
            else:
                _note(touched, obj, geometry, transform, graph)
        return
    if native is not None:
        for obj, geometry, transform in native(depsgraph, (SEEN, BASIS), (TAG,)):
            _note(touched, obj, geometry, transform, graph)
        return
    for update in depsgraph.updates:
        updated = update.id
        if not isinstance(updated, bpy.types.Object):
            continue
        geometry, transform = update.is_updated_geometry, update.is_updated_transform
        if geometry or transform:
            _note(touched, updated.original, geometry, transform, graph)


def _settled(obj):
    """What ``detail_frame._follow`` notes when its quiet case holds, for an object Blender settled natively."""
    _state["seen_updates"] += 1
    _state["visits"] += 1
    _bindings[obj.session_uid] = _binding(obj)
    _attempts.pop(obj.session_uid, None)


def _live_pending_object(uid, obj):
    try:
        return obj.session_uid == uid and bpy.data.objects.get((obj.name, None)) == obj
    except ReferenceError:
        return False   # Deleted or replaced while its update waited.


_attempts = {}   # Held work whose check failed, by session_uid: retried a few times, then reported and dropped.
_stash = {}   # Held work set aside when a file load starts, until the load's outcome is known.
RETRIES = 3


def _reconcile(touched, deferred=False, depsgraph=None):
    """Check each touched object. A pending frame is placed only from the graph that reported it: ``depsgraph``
    itself inline, the reporting view layer's graph for held work; with neither (a sweep, or a layer since removed)
    it stays pending (``False``: no placement). Held work whose check fails goes back to the queue for a bounded
    retry."""
    for uid, entry in touched.items():
        obj, geometry, _transform, graph = entry
        if deferred and not _live_pending_object(uid, obj):
            continue
        try:
            _follow(obj, geometry, depsgraph if depsgraph is not None else (_graph(graph) or False))
            _attempts.pop(uid, None)
        except Exception as error:   # One object's failure never stops the others or the update.
            _report(obj, error)
            if deferred and _attempts.get(uid, 0) < RETRIES:
                _attempts[uid] = _attempts.get(uid, 0) + 1
                _pending.setdefault(uid, entry)
                _ensure_retry()


def _ensure_retry():
    if _pending and not bpy.app.timers.is_registered(_retry_pending):
        # Restore can discard nonpersistent timers before refusing to replace the file.
        bpy.app.timers.register(_retry_pending, first_interval=edit_tool_hold.RETRY_SECONDS, persistent=True)


def _restore_stash():
    """Held work set aside by a load that failed or was refused: back in the queue for the objects still alive in
    the document that stayed open (a load that replaced it left none alive)."""
    for uid, entry in list(_stash.items()):
        if _live_pending_object(uid, entry[0]):
            _pending.setdefault(uid, entry)
    _stash.clear()
    _ensure_retry()


def _active():
    """Whether this file can hold anything to check: a tagged group, or a record left on an object (known from the
    load or enable sweep and from this module's own writes, and looked for again when objects come or go). When the
    last tagged group goes, the records it left are retired by one sweep, scheduled through the same hold as any
    other work."""
    count, objects = evidence.counts()
    if _state.get("groups") != count:   # A tag lands on a new group (Add, append, copy): the count changes then.
        _state["groups"] = count
        _state["tagged_now"] = evidence.any_group(TAG)   # Never a scan of thousands of groups on every update.
    tagged_now = _state["tagged_now"]
    if _state["tagged"] and not tagged_now:
        _schedule_sweep()
    _state["tagged"] = tagged_now
    if _state["records"] is None or (not _state["records"] and _state.get("objects") != objects):
        _state["records"] = bool(evidence.objects_with((SEEN, BASIS)))
    _state["objects"] = objects
    return tagged_now or _state["records"]


def _sweep():
    """Every local object bearing a record and every holder, checked once: what changed while the check was off (a
    removed holder, a copy through the data API) is caught, and records without panels are retired."""
    found = {obj.session_uid: (obj, True, True, None) for obj in evidence.objects_with((SEEN, BASIS))}
    for obj in holders():
        found.setdefault(obj.session_uid, (obj, True, True, None))
    _reconcile(found)
    _state["records"] = bool(evidence.objects_with((SEEN, BASIS)))


def _reconcile_pending():
    touched = _pending.copy()
    _pending.clear()
    _reconcile(touched, deferred=True)


@edit_tool_hold.guarded
def _retry_pending():
    """Deliver held work; while some is still queued (a check that failed and was requeued for a retry), ask again:
    a running timer is still registered, so a requeue cannot schedule it anew, and returning None would drop it."""
    if _pending and _active():
        _reconcile_pending()
    else:
        _pending.clear()
    return edit_tool_hold.RETRY_SECONDS if _pending else None


def _cancel_timers():
    for timer in (_retry_pending, _sweep_once):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)


def playback_changes(_scene):
    """Whether a frame change would now move panels geometry (``on_update``'s frame-change contract,
    ``render_extensions.frame_change_contract``): a panels frame still waiting to be placed is placed by the first
    frame change that reaches a usable pose, which changes what a camera sees. Every other thing a frame change does
    here keeps each frame as it plays (the record and kept matrix are custom properties no evaluation reads)."""
    waiting = []
    for obj in evidence.objects_with((SEEN,)):
        seen = _parsed(obj.get(SEEN))
        if seen is not None and any(entry["p"] for entry in seen["mods"].values()):
            waiting.append(obj.name)
    if not waiting:
        return None
    return PANELS_WAITING, {"objects": ", ".join(waiting[:4]) + (" ..." if len(waiting) > 4 else "")}


@frame_change_contract(playback_changes)
@persistent
def on_update(scene, depsgraph):
    """Reconcile touched objects inline when safe, preserving held updates even if no later graph update comes."""
    if depsgraph is None or not _main_scene(scene) or not _active():
        return
    if _stash:
        _restore_stash()   # A replacement refused without a failure event: the old document is still open.
    if not bpy.app.background and edit_tool_hold.running():
        _remember(depsgraph, _pending)
        _ensure_retry()
        return
    if _pending:
        # Check a held geometry update together with any later transform update of the same object.
        _remember(depsgraph, _pending)
        if bpy.app.timers.is_registered(_retry_pending):
            bpy.app.timers.unregister(_retry_pending)
        _reconcile_pending()
    else:
        touched = {}
        _remember(depsgraph, touched, quiet=True)
        _reconcile(touched, depsgraph=depsgraph)


@edit_tool_hold.guarded
def _sweep_once():
    """Once after the add-on is enabled or a file is loaded."""
    _state["records"] = None
    _state["tagged"] = evidence.any_group(TAG)
    if _active():
        _sweep()


def _schedule_sweep():
    if not bpy.app.timers.is_registered(_sweep_once):
        bpy.app.timers.register(_sweep_once, first_interval=0.1, persistent=True)


@persistent
def _clear_records(*_args):
    # Undo/Redo restore the saved properties and frames together with each object; queued work and session bindings
    # belong to the state before, so they go.
    _state["parsed"].clear()
    _state["logged"].clear()
    _state["records"] = None
    _state["groups"] = None
    _bindings.clear()
    _pending.clear()
    if bpy.app.timers.is_registered(_retry_pending):
        bpy.app.timers.unregister(_retry_pending)


@persistent
def _before_load(*_args):
    """A load may fail or be refused and leave this document open: its held work is set aside, not dropped."""
    _stash.update(_pending)
    _clear_records()


@persistent
def _file_loaded(*_args):
    _stash.clear()   # The document was replaced: its held work belonged to the old one.
    _attempts.clear()
    _clear_records()
    _schedule_sweep()


@persistent
def _load_failed(*_args):
    _restore_stash()


def _lifecycle_handlers():
    handlers = bpy.app.handlers
    pairs = [(handlers.load_pre, _before_load), (handlers.load_post, _file_loaded),
             (handlers.undo_pre, _clear_records), (handlers.undo_post, _clear_records),
             (handlers.redo_pre, _clear_records), (handlers.redo_post, _clear_records)]
    if hasattr(handlers, "load_post_fail"):
        pairs.append((handlers.load_post_fail, _load_failed))
    return tuple(pairs)


def register():
    scene_changes.watch(on_update)
    for handlers, handler in _lifecycle_handlers():
        if handler not in handlers:
            handlers.append(handler)
    _schedule_sweep()


def unregister():
    scene_changes.unwatch(on_update)
    for handlers, handler in _lifecycle_handlers():
        if handler in handlers:
            handlers.remove(handler)
    _cancel_timers()
    _clear_records()
    _stash.clear()
    _attempts.clear()
    evidence.unregister()
