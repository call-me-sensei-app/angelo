# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Incremental per-session scene-context deltas for continuing turns (no bpy).

Tracks a bounded lightweight per-object RNA signature snapshot per chat session
so continuing turns in multi-object scenes (>= ``MIN_DELTA_OBJECTS``) within
the same verified native session (exact ``native_id`` match, established ledger,
no rebase/reset/epoch/compaction) emit only active, mentioned, recently changed,
added, modified and selected object rows plus budgeted removed object records
and an accurate ``unchanged: N objects`` summary computed after final trimming.

Snapshots commit ONLY at the controller's accepted-delivery boundary, carry
forward any added/modified/removed items omitted by caps or payload trimming,
and can expand back into a complete full observation without touching ``bpy``
if a retry or toolset upgrade switches to a fresh context.
"""

from collections import OrderedDict
from itertools import islice
import json
import sys
import threading
import time

from .scene_read_values import label

MIN_DELTA_OBJECTS = 8
MAX_SESSIONS = 32
MAX_TRACKED_OBJECTS = 2048
MAX_REMOVED_NAMES = 64
MAX_SIG_MODIFIERS = 8
CAPTURE_BUDGET_SECONDS = 0.05
_UNDELIVERED_SIG = ('__UNDELIVERED__',)

_snapshots = OrderedDict()
_lock = threading.Lock()


def clear():
    """Drop all cached turn-context snapshots (add-on unregister / test cleanup)."""
    with _lock:
        _snapshots.clear()
    qa_hooks = sys.modules.get(f"{__package__}.agent_auto_qa_hooks")
    if qa_hooks is not None:
        try:
            qa_hooks.clear()
        except Exception:
            pass


def reset(chat_id):
    """Invalidate the cached snapshot for one chat so its next turn emits full."""
    if chat_id is not None:
        with _lock:
            _snapshots.pop(chat_id, None)
        qa_hooks = sys.modules.get(f"{__package__}.agent_auto_qa_hooks")
        if qa_hooks is not None:
            try:
                qa_hooks.clear(chat_id)
            except Exception:
                pass


def _rounded_tuple(values, places=6):
    return tuple(0 if (r := round(float(v), places)) == 0.0 else (int(r) if r.is_integer() else r) for v in values)


def _object_signature(obj, hidden=None, layer=None):
    """Deterministic RNA signature covering transforms, rotation modes, parenting, data, modifiers, materials, mesh counts."""
    raw_name = str(getattr(obj, 'name', ''))[:1024]
    disp_name = label(raw_name)
    rot_mode = getattr(obj, 'rotation_mode', 'XYZ')
    try:
        loc = _rounded_tuple(obj.location)
    except (AttributeError, TypeError, ValueError, ReferenceError):
        loc = ()
    try:
        scale = _rounded_tuple(obj.scale)
    except (AttributeError, TypeError, ValueError, ReferenceError):
        scale = ()
    try:
        if rot_mode == 'QUATERNION':
            rot = _rounded_tuple(obj.rotation_quaternion)
        elif rot_mode == 'AXIS_ANGLE':
            rot = _rounded_tuple(obj.rotation_axis_angle)
        else:
            rot = _rounded_tuple(obj.rotation_euler)
    except (AttributeError, TypeError, ValueError, ReferenceError):
        rot = ()
    mat = getattr(obj, 'matrix_world', None)
    mat_tuple = ()
    if mat is not None:
        try:
            mat_tuple = _rounded_tuple(v for row in mat for v in row)
        except (AttributeError, TypeError, ValueError, ReferenceError, IndexError):
            mat_tuple = ()
    xform = (loc, scale, rot, mat_tuple)
    try:
        dims = _rounded_tuple(obj.dimensions) if hasattr(obj, 'dimensions') else ()
    except (AttributeError, TypeError, ValueError, ReferenceError):
        dims = ()
    parent = getattr(obj, 'parent', None)
    parent_uid = int(parent.session_uid) if parent is not None and hasattr(parent, 'session_uid') else None
    data = getattr(obj, 'data', None)
    data_name = str(getattr(data, 'name', ''))[:256] if data is not None else ''
    mesh_counts = ()
    if getattr(obj, 'type', '') == 'MESH' and data is not None:
        try:
            mesh_counts = (len(data.vertices), len(data.polygons))
        except (AttributeError, TypeError, ReferenceError):
            mesh_counts = ()
    try:
        mods_col = obj.modifiers
        mod_count = len(mods_col)
        mods = tuple((label(m.name, 64), m.type) for m in islice(mods_col, MAX_SIG_MODIFIERS))
    except (AttributeError, TypeError, ReferenceError):
        mod_count, mods = 0, ()
    try:
        mat_slots = len(getattr(obj, 'material_slots', ()))
    except (AttributeError, TypeError, ReferenceError):
        mat_slots = 0
    vis = tuple(sorted(hidden.entry(obj).items())) if hidden is not None else ()
    mode = getattr(obj, 'mode', 'OBJECT')
    try:
        selected = bool(obj.select_get(view_layer=layer))
    except (AttributeError, TypeError, ReferenceError):
        selected = False
    sig = (raw_name, obj.type, xform, rot_mode, parent_uid, data_name, mesh_counts, dims, mod_count, mods, mat_slots, mode, vis, selected)
    fallback_row = {'name': disp_name, 'type': obj.type, 'location': list(loc) if len(loc) == 3 else [0, 0, 0],
                    'selected': selected, 'mode': mode, 'vis': dict(vis)}
    return disp_name, sig, fallback_row


def capture_snapshot(scene, layer, epoch, native_id, hidden=None, *, budget_seconds=CAPTURE_BUDGET_SECONDS):
    """Capture a bounded lightweight snapshot of ``scene.objects`` within ``budget_seconds``."""
    from . import scene_queries
    count = len(scene.objects)
    if count < MIN_DELTA_OBJECTS or count > MAX_TRACKED_OBJECTS:
        return {
            'native_id': native_id, 'scene_uid': int(scene.session_uid), 'epoch': epoch,
            'object_count': count, 'complete': False, 'objects': {}, 'fallback_rows': {},
        }
    deadline = time.perf_counter() + budget_seconds
    objects, fallback_rows = {}, {}
    for index, obj in enumerate(scene.objects):
        if index and (index & 63) == 0 and time.perf_counter() > deadline:
            return {
                'native_id': native_id, 'scene_uid': int(scene.session_uid), 'epoch': epoch,
                'object_count': count, 'complete': False, 'objects': {}, 'fallback_rows': {},
            }
        handle = scene_queries.object_handle(obj)
        disp_name, sig, fb = _object_signature(obj, hidden, layer=layer)
        objects[handle] = (disp_name, sig)
        fallback_rows[handle] = fb
    return {
        'native_id': native_id, 'scene_uid': int(scene.session_uid), 'epoch': epoch,
        'object_count': count, 'complete': True, 'objects': objects, 'fallback_rows': fallback_rows,
    }


def plan(chat_id, native_id, rebased, current, changed_handles=(), *, feed_overflow=False):
    """Decide whether to emit a delta turn context; requires exact matching ``native_id``."""
    if chat_id is None or not isinstance(native_id, str) or not native_id or rebased or feed_overflow:
        return None
    if not current or not current['complete'] or current['object_count'] < MIN_DELTA_OBJECTS:
        return None
    with _lock:
        prior = _snapshots.get(chat_id)
    if prior is None or not prior['complete']:
        return None
    if prior['native_id'] != native_id:
        return None
    if prior['scene_uid'] != current['scene_uid'] or prior['epoch'] != current['epoch']:
        return None

    prior_objs = prior['objects']
    curr_objs = current['objects']
    added = {handle for handle in curr_objs if handle not in prior_objs}
    modified = {handle for handle, (_name, sig) in curr_objs.items()
                if handle in prior_objs and prior_objs[handle][1] != sig}
    renamed = {handle: prior_objs[handle][0] for handle in modified
               if handle in prior_objs and prior_objs[handle][0] != curr_objs[handle][0]}
    for handle in changed_handles:
        if handle in curr_objs and handle not in added:
            modified.add(handle)
    removed = sorted(
        ({'handle': handle, 'name': prior_objs[handle][0]} for handle in prior_objs if handle not in curr_objs),
        key=lambda rec: (rec['name'], rec['handle']),
    )
    return {
        'added': added, 'modified': modified, 'renamed': renamed,
        'removed': removed, 'prior_objects': prior_objs,
    }


def commit(chat_id, snapshot, *, native_id=None):
    """Record a delivered turn snapshot bound to the delivered ``native_id``."""
    if chat_id is None or snapshot is None:
        return
    bound_id = native_id if (isinstance(native_id, str) and native_id) else snapshot.get('native_id')
    if not isinstance(bound_id, str) or not bound_id:
        return
    stored = dict(snapshot, native_id=bound_id)
    stored.pop('fallback_rows', None)  # Never retain extra fallback rows past delivery.
    with _lock:
        _snapshots.pop(chat_id, None)
        _snapshots[chat_id] = stored
        while len(_snapshots) > MAX_SESSIONS:
            _snapshots.popitem(last=False)


def ordered_delta_objects(scene, layer, active, mentioned, recent, delta_plan, max_objects):
    """Prioritized delta order: active -> mentioned -> recent -> added -> modified -> selected."""
    from . import scene_queries
    added_handles, modified_handles = delta_plan['added'], delta_plan['modified']
    for obj in recent:
        handle = scene_queries.object_handle(obj)
        if handle not in added_handles:
            modified_handles.add(handle)
    chosen, seen = [], set()

    def take(obj):
        if len(chosen) >= max_objects:
            return
        key = obj.session_uid
        if key not in seen:
            seen.add(key)
            chosen.append(obj)

    if active is not None:
        take(active)
    for obj in mentioned:
        take(obj)
    for obj in recent:
        take(obj)
    if added_handles:
        for obj in scene.objects:
            if len(chosen) >= max_objects:
                break
            if scene_queries.object_handle(obj) in added_handles:
                take(obj)
    if modified_handles:
        for obj in scene.objects:
            if len(chosen) >= max_objects:
                break
            if scene_queries.object_handle(obj) in modified_handles:
                take(obj)
    for obj in islice(layer.objects.selected, max_objects + 1):
        if len(chosen) >= max_objects:
            break
        take(obj)
    return chosen, (added_handles | modified_handles)


def finalize_delta_observation(observation, stats, delta_plan, object_count):
    """Annotate delta entries and initial removed list before payload bounding."""
    entries = observation['objects']
    added = delta_plan['added']
    modified = delta_plan['modified']
    renamed = delta_plan.get('renamed', {})
    for entry in entries:
        handle = entry['handle']
        if handle in added:
            entry['added'] = True
        elif handle in modified:
            entry['modified'] = True
            if handle in renamed:
                entry['previous_name'] = renamed[handle]
    for static_key in ('revision_note', 'order', 'rich_queries'):
        observation.pop(static_key, None)
    observation['delta'] = True
    removed = delta_plan['removed']
    if removed:
        observation['removed_objects'] = list(removed[:MAX_REMOVED_NAMES])
        if len(removed) > MAX_REMOVED_NAMES:
            observation['removed_objects_omitted'] = len(removed) - MAX_REMOVED_NAMES
    return reconcile_delta_after_bound(observation, stats, delta_plan, None, object_count)


def reconcile_delta_after_bound(observation, stats, delta_plan, snapshot, object_count):
    """Compute final truncation/unchanged counts from emitted rows and carry forward undelivered changes."""
    entries = observation['objects']
    emitted = {entry['handle'] for entry in entries}
    added = delta_plan['added']
    modified = delta_plan['modified']
    missing_added = added - emitted
    missing_modified = modified - emitted
    missing_relevant = len(missing_added | missing_modified)

    emitted_selected = sum(1 for entry in entries if entry.get('selected'))
    selected_omitted = max(0, observation.get('selected_count', 0) - emitted_selected)
    total_removed = len(delta_plan['removed'])
    emitted_removed = len(observation.get('removed_objects', ()))
    removed_omitted = max(0, total_removed - emitted_removed)
    if removed_omitted:
        observation['removed_objects_omitted'] = removed_omitted
    else:
        observation.pop('removed_objects_omitted', None)
    if not emitted_removed:
        observation.pop('removed_objects', None)

    unchanged = max(0, object_count - len(emitted) - missing_relevant)
    observation['unchanged_count'] = unchanged
    observation['unchanged_summary'] = 'unchanged: %d objects' % unchanged
    if missing_relevant:
        observation['omitted_changed_count'] = missing_relevant
    else:
        observation.pop('omitted_changed_count', None)
    observation['truncated'] = bool(missing_relevant or selected_omitted or removed_omitted)
    stats.update(
        delta=True,
        unchanged_objects=unchanged,
        added_objects=len(added),
        modified_objects=len(modified),
        removed_objects=total_removed,
    )

    # Carry forward undelivered changes so committing ``snapshot`` never drops unseen rows.
    if snapshot is not None and snapshot.get('complete'):
        snap_objs = snapshot['objects']
        prior_objs = delta_plan.get('prior_objects', {})
        for handle in missing_added:
            snap_objs.pop(handle, None)
        for handle in missing_modified:
            if handle in prior_objs:
                snap_objs[handle] = prior_objs[handle]
            elif handle in snap_objs:
                snap_objs[handle] = (snap_objs[handle][0], _UNDELIVERED_SIG)
        emitted_rem_handles = {rec['handle'] for rec in observation.get('removed_objects', ()) if isinstance(rec, dict)}
        for rec in delta_plan['removed']:
            h = rec['handle']
            if h not in emitted_rem_handles and h in prior_objs and h not in snap_objs:
                snap_objs[h] = prior_objs[h]
    return observation


def expand_to_full(observation, pending_turn=None):
    """Thread-safe, bpy-free conversion of a delta observation back into a full observation for a fresh context."""
    if not isinstance(observation, dict) or not observation.get('delta'):
        return observation
    from .turn_context import MAX_OBJECTS, MAX_PAYLOAD_CHARS, REVISION_NOTE, RICH_QUERIES
    full = {k: v for k, v in observation.items()
            if k not in ('delta', 'unchanged_count', 'unchanged_summary', 'removed_objects',
                         'removed_objects_omitted', 'omitted_changed_count')}
    entries = [{k: v for k, v in row.items() if k not in ('added', 'modified', 'previous_name')}
               for row in observation.get('objects', ())]
    emitted = {row['handle'] for row in entries}
    snap = getattr(pending_turn, '_delta_snapshot', None)
    fb_rows = snap.get('fallback_rows', {}) if isinstance(snap, dict) else {}
    for handle, fb in sorted(fb_rows.items(), key=lambda kv: not kv[1].get('selected', False)):
        if len(entries) >= MAX_OBJECTS:
            break
        if handle in emitted:
            continue
        row = {'name': fb['name'], 'type': fb['type'], 'handle': handle, 'location': list(fb['location']),
               'selected': bool(fb.get('selected', False)), 'active': False, **fb.get('vis', {})}
        if fb.get('mode', 'OBJECT') != 'OBJECT':
            row['mode'] = fb['mode']
        entries.append(row)
        emitted.add(handle)
    full['objects'] = entries
    full['order'] = 'ACTIVE_THEN_MENTIONED_THEN_SELECTED_VIEW_LAYER_ORDER_THEN_RECENTLY_CHANGED_THEN_SCENE_ORDER'
    full['rich_queries'] = list(RICH_QUERIES)
    full['revision_note'] = REVISION_NOTE
    full['truncated'] = full.get('object_count', len(entries)) > len(entries)
    while len(entries) > 1 and len(json.dumps(full, separators=(',', ':'))) > MAX_PAYLOAD_CHARS:
        entries.pop()
        full['truncated'] = True
    return full


def ensure_full_if_needed(observation, is_full_context, controller):
    """Guard inside ``Controller._context_blocks``: never deliver a delta into a fresh/full context."""
    if not is_full_context or not isinstance(observation, dict) or not observation.get('delta'):
        return observation
    state = getattr(controller, 'state', None)
    if isinstance(state, dict):
        reset(state.get('id'))
    return expand_to_full(observation, getattr(controller, '_pending_turn', None))


def finish_delivery(controller, accepted, native_id, compacted):
    """Commit or discard the controller's pending TurnContext at the accepted-delivery boundary."""
    pending = getattr(controller, '_pending_turn', None)
    controller._pending_turn = None
    state = getattr(controller, 'state', None)
    chat_id = state.get('id') if isinstance(state, dict) else None
    if compacted:
        reset(chat_id)
        return
    if accepted and pending is not None:
        pending.commit(native_id=native_id)


def prepare_plan(window, chat_id, epoch, native_id, rebased, changed, hidden, capture_delta):
    """Capture a bounded delta snapshot and compute a delta plan when eligible; else (None, None)."""
    from . import change_feed
    if not capture_delta or chat_id is None or len(window.scene.objects) < MIN_DELTA_OBJECTS:
        return None, None
    feed = change_feed._feeds.get(chat_id)
    feed_overflow = bool(
        feed is not None and (
            feed.objects.overflow or feed.shading_only.overflow
            or feed.datablocks.overflow or feed.epoch_change is not None
        )
    )
    feed_handles = {f"scn:{epoch}:{uid}" for uid, _name in changed}
    snap = capture_snapshot(window.scene, window.view_layer, epoch, native_id, hidden)
    return snap, plan(chat_id, native_id, rebased, snap, changed_handles=feed_handles, feed_overflow=feed_overflow)


def trim_removed(observation, target, size_fn):
    """Trim ``removed_objects`` within payload budget, returning the updated encoded size."""
    total = size_fn(observation)
    removed = observation.get('removed_objects')
    if isinstance(removed, list):
        omitted = int(observation.get('removed_objects_omitted', 0))
        while removed and total > target:
            removed.pop()
            omitted += 1
            observation['removed_objects_omitted'] = omitted
            total = size_fn(observation)
        if not removed:
            observation.pop('removed_objects', None)
    return total
