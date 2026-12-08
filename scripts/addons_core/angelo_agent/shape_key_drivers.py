# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime helpers for shape key RNA paths, driver validation, animation refs, and cycle checks."""

import collections
import re

import bpy

from .shape_key_classify import classify_shape_key

SYNC_VAR_NAME = "angelo_sk_sync"
_REF_MARKER = "_angelo_stage_reference_uid"
_SUB_MARKER = "_angelo_stage_substitute_uid"
_STAND_IN_MARKER = "_angelo_stage_stand_in_uid"
_PREFIX = r'(?:(?:data\.)?shape_keys\.)?'
_DQ_RE = re.compile(r'^' + _PREFIX + r'key_blocks\["((?:[^"\\]|\\.)*)"\](?:\.(.*))?$')
_SQ_RE = re.compile(r'^' + _PREFIX + r"key_blocks\['((?:[^'\\]|\\.)*)'\](?:\.(.*))?$")
_IDX_RE = re.compile(r'^' + _PREFIX + r'key_blocks\[(-?\d+)\](?:\.(.*))?$')
_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "\\": "\\", '"': '"', "'": "'"}


def key_block_data_path(name):
    """Canonical Blender RNA data path on a Key datablock for a shape key block's value."""
    return 'key_blocks["%s"].value' % bpy.utils.escape_identifier(name)


def object_key_block_data_path(name):
    """Canonical Blender RNA data path on an Object datablock for a shape key block's value."""
    return 'data.shape_keys.key_blocks["%s"].value' % bpy.utils.escape_identifier(name)


def unescape_rna_string(raw):
    """Decode BLI_str_escape backslash sequences from a quoted RNA bracket string."""
    if "\\" not in raw:
        return raw
    out, idx, size = [], 0, len(raw)
    while idx < size:
        ch = raw[idx]
        if ch == "\\" and idx + 1 < size:
            out.append(_ESCAPES.get(raw[idx + 1], raw[idx + 1]))
            idx += 2
        else:
            out.append(ch)
            idx += 1
    return "".join(out)


def _parse_key_path(data_path, key=None):
    if not isinstance(data_path, str):
        return None, None, None
    for regex, kind in ((_DQ_RE, "double"), (_SQ_RE, "single")):
        match = regex.match(data_path)
        if match:
            return unescape_rna_string(match.group(1)), match.group(2) or "", kind
    match = _IDX_RE.match(data_path)
    if match:
        idx = int(match.group(1))
        name = key.key_blocks[idx].name if (key is not None and 0 <= idx < len(key.key_blocks)) else None
        return name, match.group(2) or "", "index"
    return None, None, None


def extract_key_name(data_path, key=None):
    """Extract the shape key block name from double-quoted, single-quoted, or indexed ``key_blocks[...]``."""
    return _parse_key_path(data_path, key=key)[0]


def extract_key_value_name(data_path, key=None):
    """Extract the shape key block name only when ``data_path`` targets ``.value`` exactly."""
    name, suffix, _kind = _parse_key_path(data_path, key=key)
    return name if name is not None and suffix == "value" else None


def is_indexed_key_path(data_path):
    """Whether ``data_path`` addresses ``key_blocks`` via a numeric index ``key_blocks[N]``."""
    return isinstance(data_path, str) and _IDX_RE.match(data_path) is not None


def _path_resolves(owner, path):
    try:
        owner.path_resolve(path)
        return True
    except (ValueError, TypeError, AttributeError, KeyError, IndexError, ReferenceError):
        return False


def _single_quote_equivalent_resolves(owner, path):
    name, suffix, kind = _parse_key_path(path)
    if kind != "single" or name is None:
        return False
    prefix = "data.shape_keys." if path.startswith("data.shape_keys.") else (
        "shape_keys." if path.startswith("shape_keys.") else "")
    rebuilt = '%skey_blocks["%s"]%s' % (prefix, bpy.utils.escape_identifier(name), ("." + suffix) if suffix else "")
    return _path_resolves(owner, rebuilt)


def is_angelo_sync_driver(fcurve, *, expected_dest_name=None, key=None):
    """Whether ``fcurve`` is an Angelo-managed shape key sync driver (OBJECT or legacy KEY format)."""
    if getattr(fcurve, "array_index", 0) != 0:
        return False
    dest_name = extract_key_value_name(getattr(fcurve, "data_path", None), key=key)
    if dest_name is None or (expected_dest_name is not None and dest_name != expected_dest_name):
        return False
    drv = getattr(fcurve, "driver", None)
    if drv is None or drv.type != "AVERAGE" or len(drv.variables) != 1:
        return False
    var = drv.variables[0]
    if var.name != SYNC_VAR_NAME or var.type != "SINGLE_PROP" or len(var.targets) < 1:
        return False
    target = var.targets[0]
    t_path = target.data_path or ""
    if target.id_type == "OBJECT":
        return t_path.startswith("data.shape_keys.key_blocks[") and t_path.endswith("].value")
    return target.id_type == "KEY" and t_path.startswith("key_blocks[") and t_path.endswith("].value")


def _id_matches(candidate, expected, expected_uid=None):
    if candidate is None:
        return False
    if expected is not None and candidate.session_uid == expected.session_uid:
        return True
    if expected_uid is None:
        return False
    if int(getattr(candidate, "session_uid", -1)) == expected_uid:
        return True
    return any(candidate.get(m) == expected_uid for m in (_REF_MARKER, _SUB_MARKER))


def sync_driver_source_name(fcurve, source_obj, source_key=None, *, source_obj_uid=None, source_key_uid=None):
    """If ``fcurve`` is a sync driver reading from ``source_obj``/``source_key``, return source block name else None."""
    if not is_angelo_sync_driver(fcurve):
        return None
    target = fcurve.driver.variables[0].targets[0]
    t_id = target.id
    if t_id is None:
        return None
    obj_uid = source_obj_uid if source_obj_uid is not None else (int(source_obj.session_uid) if source_obj else None)
    key_uid = source_key_uid if source_key_uid is not None else (int(source_key.session_uid) if source_key else None)
    if target.id_type == "OBJECT" and _id_matches(t_id, source_obj, obj_uid):
        resolved_key = getattr(getattr(t_id, "data", None), "shape_keys", None) or source_key
        return extract_key_value_name(target.data_path, key=resolved_key)
    if target.id_type == "KEY" and _id_matches(t_id, source_key, key_uid):
        resolved_key = t_id if isinstance(t_id, bpy.types.Key) else source_key
        return extract_key_value_name(target.data_path, key=resolved_key)
    return None


def is_face_controls_driver(key, fcurve, obj=None):
    """Whether ``fcurve`` belongs to an Angelo Face Controls board and should be protected by default."""
    from . import face_rig_controls as frc
    drv = getattr(fcurve, "driver", None)
    if drv is None or key is None:
        return False
    board = key.get(frc.LINK)
    if isinstance(board, bpy.types.Object) and board.type == "ARMATURE":
        owner = obj or (next((o for o in bpy.data.objects if o.type == "MESH" and o.data == key.user), None)
                        if key.user is not None else None)
        if owner is not None and frc._ours(fcurve, board, owner):
            return True
        ids = [t.id for v in drv.variables for t in v.targets if t.id is not None]
        if ids and all(i.session_uid == board.session_uid for i in ids):
            return True
    return any(v.name == "cap" and any(isinstance(t.id, bpy.types.Object) and t.id.get(frc.BOARD) for t in v.targets)
               for v in drv.variables)


def value_driver_map(key):
    """Map ``block_name -> fcurve`` for drivers targeting ``key_blocks[...].value`` (array_index 0)."""
    anim = getattr(key, "animation_data", None)
    if anim is None:
        return {}
    out = {}
    for fc in anim.drivers:
        if getattr(fc, "array_index", 0) == 0:
            name = extract_key_value_name(fc.data_path, key=key)
            if name is not None:
                out[name] = fc
    return out


def _is_stage_placeholder(block):
    return block is not None and hasattr(block, "get") and any(
        block.get(m) is not None for m in (_SUB_MARKER, _STAND_IN_MARKER))


def _live_driver_index(live_key):
    anim = getattr(live_key, "animation_data", None) if live_key is not None else None
    index = {}
    for lfc in getattr(anim, "drivers", ()):
        index.setdefault((lfc.data_path or "", getattr(lfc, "array_index", 0)), []).append(lfc)
    return index


def _matching_live_target(live_index, fc, var_idx, var, target_idx, target):
    t_type, t_path = getattr(target, "id_type", None), target.data_path or ""
    for lfc in live_index.get((fc.data_path or "", getattr(fc, "array_index", 0)), ()):
        ldrv = getattr(lfc, "driver", None)
        if ldrv is not None and var_idx < len(ldrv.variables):
            lvar = ldrv.variables[var_idx]
            if lvar.type == var.type and lvar.name == var.name and target_idx < len(lvar.targets):
                lt = lvar.targets[target_idx]
                if getattr(lt, "id_type", None) == t_type and (lt.data_path or "") == t_path:
                    return lt
    return None


def _target_problem(var, target, *, live_target=None):
    check_id = target.id
    if check_id is None:
        return None if (live_target is not None and live_target.id is not None) else "missing_target_id"
    if _is_stage_placeholder(check_id):
        resolved = _resolve_live_block(check_id)
        if resolved is None or resolved is check_id or _is_stage_placeholder(resolved):
            return None
        check_id = resolved
    if var.type != "SINGLE_PROP" or not (target.data_path or "") or getattr(target, "use_fallback_value", False):
        return None
    if _path_resolves(check_id, target.data_path) or _single_quote_equivalent_resolves(check_id, target.data_path):
        return None
    return "missing_source_key_block" if (isinstance(check_id, bpy.types.Key) or "key_blocks[" in target.data_path) else "missing_target_property"


def find_broken_drivers(key, *, categories=None, exclude_names=None, stage_originals=None):
    """Return ``[(fcurve, reason), ...]`` for genuinely broken drivers on ``key``, respecting RNA resolution."""
    anim = getattr(key, "animation_data", None)
    if anim is None:
        return []
    allowed_cats = {c.upper() for c in categories} if categories else None
    excluded = set(exclude_names or ())
    live_key, live_index, broken = _live_from_map(key, stage_originals), None, []
    for fc in anim.drivers:
        path = fc.data_path or ""
        dest_name = extract_key_name(path, key=key)
        if (dest_name is not None and dest_name in excluded) or (
                allowed_cats is not None and (dest_name is None or classify_shape_key(dest_name) not in allowed_cats)):
            continue
        if not path or (not _path_resolves(key, path) and not _single_quote_equivalent_resolves(key, path)):
            broken.append((fc, "missing_key_block" if path.startswith("key_blocks[") else "invalid_data_path"))
            continue
        drv = getattr(fc, "driver", None)
        if drv is None:
            continue
        for vi, v in enumerate(drv.variables):
            if v.type == "CONTEXT_PROP":
                continue
            for ti, t in enumerate(v.targets):
                live_target = None
                if t.id is None and live_key is not None:
                    live_index = _live_driver_index(live_key) if live_index is None else live_index
                    live_target = _matching_live_target(live_index, fc, vi, v, ti, t)
                if (problem := _target_problem(v, t, live_target=live_target)):
                    broken.append((fc, problem))
                    break
            else:
                continue
            break
    return broken


def _iter_action_fcurves(action, slot=None):
    if action is None:
        return
    layers = getattr(action, "layers", ())
    if layers:
        has_slots = bool(getattr(action, "slots", ()))
        if slot is None and has_slots:
            return
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                if slot is not None and hasattr(strip, "channelbag"):
                    bag = strip.channelbag(slot, ensure=False)
                    if bag is not None:
                        yield from getattr(bag, "fcurves", ())
                elif not has_slots:
                    for bag in getattr(strip, "channelbags", ()):
                        yield from getattr(bag, "fcurves", ())
        return
    yield from getattr(action, "fcurves", ())


def _iter_nla_strips(strips):
    for strip in strips:
        yield strip
        children = getattr(strip, "strips", None)
        if children:
            yield from _iter_nla_strips(children)


def animated_key_names(key, *, stage_originals=None):
    """Return ``(driven_names, keyframed_names)`` for non-broken drivers and keyframes on ``key``."""
    driven, keyframed = set(), set()
    anim = getattr(key, "animation_data", None)
    if anim is None:
        return driven, keyframed
    broken_ptrs = {fc.as_pointer() for fc, _ in find_broken_drivers(key, stage_originals=stage_originals)}
    for fc in anim.drivers:
        if fc.as_pointer() not in broken_ptrs and (name := extract_key_name(fc.data_path, key=key)) is not None:
            driven.add(name)
    for fc in _iter_action_fcurves(anim.action, getattr(anim, "action_slot", None)):
        if (name := extract_key_name(fc.data_path, key=key)) is not None:
            keyframed.add(name)
    for track in getattr(anim, "nla_tracks", ()):
        for strip in _iter_nla_strips(getattr(track, "strips", ())):
            for fc in _iter_action_fcurves(getattr(strip, "action", None), getattr(strip, "action_slot", None)):
                if (name := extract_key_name(fc.data_path, key=key)) is not None:
                    keyframed.add(name)
    return driven, keyframed


def _owner_identities(key, obj=None, stage_originals=None):
    key_uids = {key.session_uid}
    mesh_uids, obj_uids = set(), set()
    if (mesh := getattr(key, "user", None)) is not None:
        mesh_uids.add(mesh.session_uid)
    live = _live_from_map(obj, stage_originals) if obj is not None else None
    for owner in (obj, live):
        if owner is not None:
            obj_uids.add(owner.session_uid)
            if (mesh := getattr(owner, "data", None)) is not None:
                mesh_uids.add(mesh.session_uid)
                if (shape_keys := getattr(mesh, "shape_keys", None)) is not None:
                    key_uids.add(shape_keys.session_uid)
    for candidate in bpy.data.objects:
        if candidate.type == "MESH" and candidate.data is not None and candidate.data.session_uid in mesh_uids:
            obj_uids.add(candidate.session_uid)
    return key_uids, mesh_uids, obj_uids


def _matches_set(block, uids):
    return block.session_uid in uids or any(block.get(marker) in uids for marker in (_REF_MARKER, _SUB_MARKER))


def _scan_external_drivers(key, obj=None, stage_originals=None):
    key_uids, mesh_uids, obj_uids = _owner_identities(key, obj, stage_originals)
    for col in (bpy.data.shape_keys, bpy.data.objects, bpy.data.meshes, bpy.data.materials,
                bpy.data.armatures, bpy.data.node_groups):
        for holder in col:
            if isinstance(holder, bpy.types.Key) and _matches_set(holder, key_uids):
                continue
            anim = getattr(holder, "animation_data", None)
            if anim is None or not len(anim.drivers):
                continue
            for fc in anim.drivers:
                for var in getattr(getattr(fc, "driver", None), "variables", ()):
                    if var.type != "SINGLE_PROP":
                        continue
                    for t in var.targets:
                        t_id, t_path = t.id, t.data_path or ""
                        if t_id is None or "key_blocks[" not in t_path:
                            continue
                        if ((isinstance(t_id, bpy.types.Key) and _matches_set(t_id, key_uids))
                                or (isinstance(t_id, bpy.types.Mesh) and _matches_set(t_id, mesh_uids))
                                or (isinstance(t_id, bpy.types.Object) and _matches_set(t_id, obj_uids))):
                            yield holder, fc, t, t_path


def external_driver_key_refs(key, obj=None, *, stage_originals=None):
    """Return shape key names on ``key`` referenced by drivers on other datablocks."""
    return {name for _, _, _, t_path in _scan_external_drivers(key, obj, stage_originals)
            if (name := extract_key_name(t_path, key=key)) is not None}


def has_indexed_key_paths(key, obj=None, *, stage_originals=None):
    """Whether any driver or F-Curve (internal or external) references ``key`` via numeric ``key_blocks[N]``."""
    anim = getattr(key, "animation_data", None)
    if anim is not None:
        if any(is_indexed_key_path(fc.data_path) for fc in anim.drivers):
            return True
        if any(is_indexed_key_path(fc.data_path)
               for fc in _iter_action_fcurves(anim.action, getattr(anim, "action_slot", None))):
            return True
        for track in getattr(anim, "nla_tracks", ()):
            for strip in _iter_nla_strips(getattr(track, "strips", ())):
                if any(is_indexed_key_path(fc.data_path)
                       for fc in _iter_action_fcurves(getattr(strip, "action", None), getattr(strip, "action_slot", None))):
                    return True
    return any(is_indexed_key_path(t_path) for _, _, _, t_path in _scan_external_drivers(key, obj, stage_originals))


def _live_from_map(block, identity_map):
    if not identity_map:
        return None
    entry = identity_map.get(block.session_uid)
    if entry is None:
        return None
    return entry[1] if isinstance(entry, tuple) else entry


def canonical_id_key(block, identity_map=None):
    """Stable canonical key ``(id_type, session_uid)`` mapping staged/reference copies back to live IDs."""
    if block is None:
        return None
    live = _live_from_map(block, identity_map)
    if live is not None:
        return (live.id_type, int(live.session_uid))
    for marker in (_REF_MARKER, _SUB_MARKER):
        uid = block.get(marker)
        if uid is not None:
            return (block.id_type, int(uid))
    return (block.id_type, int(block.session_uid))


def _collection_for_block(block):
    if hasattr(bpy.data, "bl_rna") and hasattr(block, "bl_rna"):
        from . import stage_links
        name = stage_links._collection_name(block)
        if name:
            return getattr(bpy.data, name, None)
    return (bpy.data.objects if isinstance(block, bpy.types.Object) else
            bpy.data.shape_keys if isinstance(block, bpy.types.Key) else
            bpy.data.meshes if isinstance(block, bpy.types.Mesh) else None)


def _resolve_live_block(block, identity_map=None):
    if block is None:
        return None
    live = _live_from_map(block, identity_map)
    if live is not None:
        return live
    for marker in (_REF_MARKER, _SUB_MARKER, _STAND_IN_MARKER):
        uid = block.get(marker) if hasattr(block, "get") else None
        if uid is not None:
            col = _collection_for_block(block)
            if col is not None:
                found = next((b for b in col if int(b.session_uid) == int(uid)
                              and b.as_pointer() != block.as_pointer()), None)
                if found is not None:
                    return found
    return block


def check_no_driver_cycle(source_obj, source_key, target_objs, *, identity_map=None):
    """Raise ``ValueError`` if linking ``source_obj`` -> any target in ``target_objs`` creates a driver cycle."""
    target_ids, staged_by_live = {}, {}
    for tgt in target_objs:
        for blk in (tgt, getattr(tgt, "data", None), getattr(getattr(tgt, "data", None), "shape_keys", None)):
            if blk is not None:
                target_ids[canonical_id_key(blk, identity_map)] = tgt.name
                live = _resolve_live_block(blk, identity_map)
                if live is not None:
                    target_ids[canonical_id_key(live, identity_map)] = tgt.name
    if isinstance(identity_map, dict):
        for val in identity_map.values():
            if isinstance(val, tuple) and len(val) == 2:
                staged_by_live.setdefault(val[1].session_uid, []).append(val[0])

    queue, visited = collections.deque(), set()

    def _enqueue(blk):
        if blk is None:
            return
        live = _resolve_live_block(blk, identity_map)
        cands = [blk] + ([live] if live is not None and live.session_uid != blk.session_uid else [])
        if live is not None:
            cands.extend(staged_by_live.get(live.session_uid, ()))
        for cand in cands:
            cid = canonical_id_key(cand, identity_map)
            if cid in target_ids:
                raise ValueError("Cannot link shape keys from %r to %r: would create a driver dependency cycle" % (
                    source_obj.name, target_ids[cid]))
            uid = cand.session_uid
            if uid not in visited:
                visited.add(uid)
                queue.append(cand)

    for seed in (source_obj, getattr(source_obj, "data", None), source_key):
        _enqueue(seed)
    while queue:
        cur = queue.popleft()
        anim = getattr(cur, "animation_data", None)
        if anim is not None:
            for fc in anim.drivers:
                for var in getattr(getattr(fc, "driver", None), "variables", ()):
                    for t in var.targets:
                        if t.id is not None:
                            _enqueue(t.id)
                            if (t_data := getattr(t.id, "data", None)) is not None:
                                _enqueue(t_data)
                                _enqueue(getattr(t_data, "shape_keys", None))
                            if isinstance(t.id, bpy.types.Key) and t.id.user is not None:
                                _enqueue(t.id.user)
                                for o in bpy.data.objects:
                                    if o.type == "MESH" and o.data == t.id.user:
                                        _enqueue(o)
        if isinstance(cur, bpy.types.Object) and cur.data is not None:
            _enqueue(cur.data)
            _enqueue(getattr(cur.data, "shape_keys", None))
        elif isinstance(cur, bpy.types.Mesh):
            _enqueue(getattr(cur, "shape_keys", None))
