# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender driver-based shape key sync, scoped unlink, value copy, and staged commit remap.

Shared driver/path/cycle helpers live in ``shape_key_drivers``; cleanup, batch, audit, and presets
live in ``shape_key_tools`` (no circular imports). Public helpers are re-exported here as the facade.
"""

import bpy

from . import shape_key_drivers as drv
from .id_session import original_uid
from .shape_key_drivers import (  # noqa: F401 (public facade re-exports)
    SYNC_VAR_NAME, animated_key_names, check_no_driver_cycle, external_driver_key_refs,
    extract_key_name, extract_key_value_name, find_broken_drivers, has_indexed_key_paths,
    is_angelo_sync_driver, is_face_controls_driver, key_block_data_path,
    object_key_block_data_path, sync_driver_source_name, value_driver_map,
)
from .shape_key_tools import (  # noqa: F401 (public facade re-exports, acyclic!)
    apply_preset_dict, audit_shape_keys, batch_shape_keys, cleanup_shape_keys,
    export_preset_dict, load_preset_file, read_mesh_key_arrays, save_preset_file, select_keys,
)


def _copy_slider_range(src_blk, tgt_blk):
    """Copy slider bounds in safe non-clamping order regardless of direction."""
    new_min, new_max = float(src_blk.slider_min), float(src_blk.slider_max)
    if new_min >= new_max:
        return
    if new_max > tgt_blk.slider_max:
        tgt_blk.slider_max = new_max
    if new_min < tgt_blk.slider_min:
        tgt_blk.slider_min = new_min
    tgt_blk.slider_min = new_min
    tgt_blk.slider_max = new_max


def _match_pairs(source_key, target_key, selected_source_names, *, match_mode="EXACT", mapping=None):
    """Match source->target non-Basis blocks: exact matches reserved first, unambiguous CI 1-to-1."""
    src_basis = source_key.key_blocks[0] if len(source_key.key_blocks) else None
    tgt_basis = target_key.key_blocks[0] if len(target_key.key_blocks) else None
    pairs, ambiguous = [], []
    if mapping:
        allowed_src = set(selected_source_names)
        used_tgt = set()
        for tgt_name, src_name in mapping.items():
            if src_name not in allowed_src or tgt_name in used_tgt:
                continue
            src_blk = source_key.key_blocks.get(src_name)
            tgt_blk = target_key.key_blocks.get(tgt_name)
            if src_blk is None or tgt_blk is None or src_blk == src_basis or tgt_blk == tgt_basis:
                continue
            used_tgt.add(tgt_name)
            pairs.append((src_blk, tgt_blk))
        return pairs, ambiguous

    # Pass 1: reserve ALL exact matches first so case-folded fallbacks never steal exact pairs.
    used_src, used_tgt = set(), set()
    for src_name in selected_source_names:
        src_blk = source_key.key_blocks.get(src_name)
        if src_blk is None or src_blk == src_basis:
            continue
        tgt_blk = target_key.key_blocks.get(src_name)
        if tgt_blk is not None and tgt_blk != tgt_basis and tgt_blk.name not in used_tgt:
            used_src.add(src_name)
            used_tgt.add(tgt_blk.name)
            pairs.append((src_blk, tgt_blk))

    if match_mode != "CASE_INSENSITIVE":
        return pairs, ambiguous

    # Pass 2: match remaining unambiguous folded names strictly 1-to-1.
    rem_src = [n for n in selected_source_names if n not in used_src and (b := source_key.key_blocks.get(n)) is not None and b != src_basis]
    rem_tgt = [b for b in list(target_key.key_blocks)[1:] if b.name not in used_tgt]
    src_ci, tgt_ci = {}, {}
    for s in rem_src:
        src_ci.setdefault(s.lower(), []).append(s)
    for b in rem_tgt:
        tgt_ci.setdefault(b.name.lower(), []).append(b)
    seen_ambig = set()
    for s in rem_src:
        low = s.lower()
        s_group, t_group = src_ci[low], tgt_ci.get(low, [])
        if len(s_group) == 1 and len(t_group) == 1:
            pairs.append((source_key.key_blocks[s], t_group[0]))
            used_tgt.add(t_group[0].name)
        elif t_group and low not in seen_ambig:
            seen_ambig.add(low)
            ambiguous.append({"sources": list(s_group), "targets": [b.name for b in t_group]})
    return pairs, ambiguous


def _read_eval_value(tgt, tgt_key, blk_name, blk, depsgraph):
    if depsgraph is not None:
        ev_key = tgt_key.evaluated_get(depsgraph)
        if ev_key is not None and blk_name in ev_key.key_blocks:
            return float(ev_key.key_blocks[blk_name].value)
        ev_tgt = tgt.evaluated_get(depsgraph)
        ev_blocks = getattr(getattr(ev_tgt.data, "shape_keys", None), "key_blocks", None) if ev_tgt else None
        if ev_blocks and blk_name in ev_blocks:
            return float(ev_blocks[blk_name].value)
    return float(blk.value)


def _unlink_target(source, source_key, tgt, tgt_key, value_drivers, *, mapping, names, categories, prefix,
                   keep_values, all_drivers, allow_face_controls, depsgraph, skipped_existing,
                   source_obj_uid=None, source_key_uid=None):
    entry = {"target": tgt.name, "matched": 0, "changed": 0, "skipped_drivers": []}
    allowed_map, allowed_tgt = None, None
    if mapping:
        if categories or names or prefix:
            allowed_src = set(select_keys(list(mapping.values()), categories=categories, names=names, prefix=prefix))
            allowed_map = {t: s for t, s in mapping.items() if s in allowed_src}
        else:
            allowed_map = dict(mapping)
    elif names or categories or prefix:
        tgt_all = [b.name for b in list(tgt_key.key_blocks)[1:]]
        allowed_tgt = set(select_keys(tgt_all, categories=categories, names=names, prefix=prefix))

    unlinked = 0
    anim = getattr(tgt_key, "animation_data", None)
    for blk_name, fc in list(value_drivers.items()):
        if allowed_map is not None and blk_name not in allowed_map:
            continue
        if allowed_tgt is not None and blk_name not in allowed_tgt:
            continue
        if drv.is_face_controls_driver(tgt_key, fc, tgt) and not allow_face_controls:
            entry["skipped_drivers"].append(blk_name)
            skipped_existing.append("%s:%s" % (tgt.name, blk_name))
            continue
        if not all_drivers:
            matched_src = drv.sync_driver_source_name(
                fc, source, source_key, source_obj_uid=source_obj_uid, source_key_uid=source_key_uid)
            if matched_src is None:
                if not drv.is_angelo_sync_driver(fc, expected_dest_name=blk_name, key=tgt_key):
                    entry["skipped_drivers"].append(blk_name)
                    skipped_existing.append("%s:%s" % (tgt.name, blk_name))
                continue
            if allowed_map is not None and matched_src != allowed_map[blk_name]:
                continue
        blk = tgt_key.key_blocks.get(blk_name)
        saved = _read_eval_value(tgt, tgt_key, blk_name, blk, depsgraph) if (keep_values and blk is not None) else None
        anim.drivers.remove(fc)
        if keep_values and blk is not None and saved is not None:
            blk.value = max(blk.slider_min, min(blk.slider_max, saved))
        entry["matched"] += 1
        entry["changed"] += 1
        unlinked += 1
    return entry, unlinked


def sync_shape_keys(source, targets, *, action="LINK", match_mode="EXACT", mapping=None,
                    categories=None, names=None, prefix=None, overwrite_drivers=False,
                    match_ranges=True, keep_values=True, all_drivers=False,
                    allow_face_controls=False, depsgraph=None, identity_map=None):
    """Link (OBJECT-targeted), scoped-unlink, or copy shape keys from ``source`` mesh to ``targets``."""
    if source is None or source.type != "MESH":
        raise ValueError("Source must be a MESH object")
    source_key = getattr(source.data, "shape_keys", None)
    if action != "UNLINK":
        if source_key is None or len(source_key.key_blocks) < 2:
            raise ValueError("Source mesh %r has no non-Basis shape keys" % source.name)
        if not source_key.use_relative:
            raise ValueError("Shape key sync is not supported for absolute shape keys on %r" % source.name)

    src_obj_cid = drv.canonical_id_key(source, identity_map)
    src_mesh_cid = drv.canonical_id_key(source.data, identity_map)
    src_key_cid = drv.canonical_id_key(source_key, identity_map) if source_key is not None else None
    live_src = drv._resolve_live_block(source, identity_map)
    live_src_key = drv._resolve_live_block(source_key, identity_map) if source_key is not None else (
        getattr(getattr(live_src, "data", None), "shape_keys", None) if live_src is not None else None)
    source_obj_uid = int(live_src.session_uid) if live_src is not None else int(source.session_uid)
    source_key_uid = int(live_src_key.session_uid) if live_src_key is not None else (
        int(source_key.session_uid) if source_key is not None else None)

    # Full preflight of ALL targets BEFORE any mutation!
    plan_targets, seen_key_cids, eligible_targets = [], set(), []
    for tgt in targets:
        if tgt is None or tgt.type != "MESH":
            raise ValueError("All sync targets must be MESH objects")
        t_obj_cid = drv.canonical_id_key(tgt, identity_map)
        t_mesh_cid = drv.canonical_id_key(tgt.data, identity_map)
        if t_obj_cid == src_obj_cid or t_mesh_cid == src_mesh_cid:
            raise ValueError("Cannot sync shape keys from an object to itself or shared mesh data")
        tgt_key = getattr(tgt.data, "shape_keys", None)
        if tgt_key is None or len(tgt_key.key_blocks) < 2:
            plan_targets.append((tgt, None, "no_shape_keys"))
            continue
        t_key_cid = drv.canonical_id_key(tgt_key, identity_map)
        if src_key_cid is not None and t_key_cid == src_key_cid:
            raise ValueError("Cannot sync shape keys to the same Key datablock")
        if action != "UNLINK" and not tgt_key.use_relative:
            raise ValueError("Shape key sync is not supported for absolute shape keys on %r" % tgt.name)
        if t_key_cid in seen_key_cids:
            plan_targets.append((tgt, None, "shared_datablock"))
            continue
        seen_key_cids.add(t_key_cid)
        plan_targets.append((tgt, tgt_key, None))
        eligible_targets.append(tgt)

    if action == "LINK" and eligible_targets:
        drv.check_no_driver_cycle(source, source_key, eligible_targets, identity_map=identity_map)

    selected_src = (select_keys([b.name for b in list(source_key.key_blocks)[1:]],
                                categories=categories, names=names, prefix=prefix)
                    if source_key is not None and len(source_key.key_blocks) >= 2 else [])
    linked_total = unlinked_total = copied_total = 0
    skipped_existing, skipped_shared, per_target, ambiguous_all = [], [], [], []

    for tgt, tgt_key, skip_reason in plan_targets:
        if skip_reason is not None:
            if skip_reason == "shared_datablock":
                skipped_shared.append(tgt.name)
            per_target.append({"target": tgt.name, "matched": 0, "changed": 0, "skipped_reason": skip_reason})
            continue
        val_drivers = drv.value_driver_map(tgt_key)
        if action == "UNLINK":
            entry, count = _unlink_target(
                source, source_key, tgt, tgt_key, val_drivers, mapping=mapping, names=names,
                categories=categories, prefix=prefix, keep_values=keep_values, all_drivers=all_drivers,
                allow_face_controls=allow_face_controls, depsgraph=depsgraph, skipped_existing=skipped_existing,
                source_obj_uid=source_obj_uid, source_key_uid=source_key_uid)
            unlinked_total += count
            per_target.append(entry)
            continue

        pairs, ambig = _match_pairs(source_key, tgt_key, selected_src, match_mode=match_mode, mapping=mapping)
        if ambig:
            ambiguous_all.append({"target": tgt.name, "ambiguous": ambig})
        entry = {"target": tgt.name, "matched": len(pairs), "changed": 0, "skipped_drivers": []}
        for src_blk, tgt_blk in pairs:
            tgt_path = drv.key_block_data_path(tgt_blk.name)
            existing = val_drivers.get(tgt_blk.name)
            if existing is not None and drv.is_face_controls_driver(tgt_key, existing, tgt) and not allow_face_controls:
                entry["skipped_drivers"].append(tgt_blk.name)
                skipped_existing.append("%s:%s" % (tgt.name, tgt_blk.name))
                continue
            if action == "LINK":
                if (existing is not None
                        and not drv.is_angelo_sync_driver(existing, expected_dest_name=tgt_blk.name, key=tgt_key)
                        and not overwrite_drivers):
                    entry["skipped_drivers"].append(tgt_blk.name)
                    skipped_existing.append("%s:%s" % (tgt.name, tgt_blk.name))
                    continue
                if existing is not None:
                    tgt_key.animation_data.drivers.remove(existing)
                fc = tgt_key.driver_add(tgt_path)
                d = fc.driver
                d.type = "AVERAGE"
                d.expression = drv.SYNC_VAR_NAME
                var = d.variables.new()
                var.name, var.type = drv.SYNC_VAR_NAME, "SINGLE_PROP"
                var.targets[0].id_type = "OBJECT"
                var.targets[0].id = source
                var.targets[0].data_path = drv.object_key_block_data_path(src_blk.name)
                if match_ranges:
                    _copy_slider_range(src_blk, tgt_blk)
                tgt_blk.value = max(tgt_blk.slider_min, min(tgt_blk.slider_max, float(src_blk.value)))
                entry["changed"] += 1
                linked_total += 1
            elif action == "COPY_VALUES":
                if existing is not None:
                    if not overwrite_drivers:
                        entry["skipped_drivers"].append(tgt_blk.name)
                        skipped_existing.append("%s:%s" % (tgt.name, tgt_blk.name))
                        continue
                    tgt_key.animation_data.drivers.remove(existing)
                if match_ranges:
                    _copy_slider_range(src_blk, tgt_blk)
                tgt_blk.value = max(tgt_blk.slider_min, min(tgt_blk.slider_max, float(src_blk.value)))
                tgt_blk.mute = bool(src_blk.mute)
                entry["changed"] += 1
                copied_total += 1
        per_target.append(entry)

    res = {
        "action": action, "source": source.name, "linked": linked_total, "unlinked": unlinked_total,
        "copied": copied_total, "skipped_existing_drivers": skipped_existing,
        "skipped_shared_targets": skipped_shared, "targets": per_target,
    }
    if ambiguous_all:
        res["ambiguous_matches"] = ambiguous_all
    return res


def unlink_shape_keys(source, targets, **kwargs):
    """Remove Angelo sync drivers from ``source`` (or all drivers when ``all_drivers=True``) on ``targets``."""
    return sync_shape_keys(source, targets, action="UNLINK", **kwargs)


def copy_values(source, targets, **kwargs):
    """One-shot value & mute copy from ``source`` shape keys onto ``targets``."""
    return sync_shape_keys(source, targets, action="COPY_VALUES", **kwargs)


def remap_staged_drivers(stage, journals, new_objects, source_map, settings_journal):
    """At program commit, retarget drivers pointing at staged Objects, reference copies, or unswapped Keys."""
    remap = {}
    for staged_uid, live_id in source_map.items():
        if live_id is not None and original_uid(live_id) != staged_uid:
            remap[staged_uid] = live_id
    for staged_obj in stage.objects.values():
        live_obj = source_map.get(original_uid(staged_obj))
        if live_obj is None or live_obj == staged_obj:
            continue
        remap[original_uid(staged_obj)] = live_obj
        if staged_obj.data is None or live_obj.data is None or staged_obj.data == live_obj.data:
            continue
        s_key = getattr(staged_obj.data, "shape_keys", None)
        l_key = getattr(live_obj.data, "shape_keys", None)
        if s_key is not None and l_key is not None and s_key != l_key:
            remap[original_uid(s_key)] = l_key
    if not remap:
        return
    seen = set()
    for obj in [item for item, _ in journals] + list(new_objects):
        key = getattr(getattr(obj, "data", None), "shape_keys", None)
        if key is None or original_uid(key) in seen:
            continue
        seen.add(original_uid(key))
        anim = getattr(key, "animation_data", None)
        if anim is None:
            continue
        for fc in anim.drivers:
            for var in fc.driver.variables:
                for target in var.targets:
                    source = target.id
                    dest = remap.get(original_uid(source)) if source is not None else None
                    if dest is not None and dest != source:
                        settings_journal.append((target, "id", source))
                        target.id = dest


def check_writable_meshes(objs):
    """Preflight writable local non-override meshes in Object mode before any live mutation."""
    for obj in objs:
        if obj is None or obj.type != "MESH":
            raise ValueError("Shape key operation requires MESH objects")
        if getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
            raise ValueError("Leave Edit Mode on %r first" % obj.name)
        key = getattr(obj.data, "shape_keys", None)
        action = key.animation_data.action if (key is not None and key.animation_data is not None) else None
        for blk in (obj, obj.data, key, action):
            if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
                raise ValueError("%r comes from a linked or overridden library: make it local first" % obj.name)


def snapshot_sync_state(targets):
    """Capture target Key values/ranges/mutes and drivers so interactive errors restore cleanly."""
    snap = {}
    for tgt in targets:
        key = getattr(getattr(tgt, "data", None), "shape_keys", None)
        if key is None or original_uid(key) in snap:
            continue
        blocks = [(b.name, float(b.slider_min), float(b.slider_max), float(b.value), bool(b.mute))
                  for b in list(key.key_blocks)[1:]]
        drivers = []
        anim = getattr(key, "animation_data", None)
        if anim is not None:
            for fc in anim.drivers:
                d = fc.driver
                vars_snap = [(v.name, v.type, [
                    (t.id_type, original_uid(t.id) if t.id is not None else None, t.data_path,
                     t.bone_target, t.transform_type, t.transform_space,
                     t.rotation_mode, getattr(t, "use_fallback_value", False), getattr(t, "fallback_value", 0.0))
                    for t in v.targets]) for v in d.variables]
                drivers.append((fc.data_path, fc.array_index, d.type, d.expression, d.use_self, bool(fc.mute), vars_snap))
        snap[original_uid(key)] = (blocks, drivers)
    return snap


def restore_sync_state(snap):
    """Restore a snapshot taken by ``snapshot_sync_state`` on interactive operator failure."""
    from .program_dependencies import _main_ids

    live_ids = _main_ids()
    for key_uid, (blocks, drivers) in snap.items():
        key = live_ids.get(key_uid)
        if key is None:
            continue
        anim = getattr(key, "animation_data", None)
        if anim is not None:
            for fc in list(anim.drivers):
                anim.drivers.remove(fc)
        for name, smin, smax, val, mute in blocks:
            blk = key.key_blocks.get(name)
            if blk is not None:
                if smax > blk.slider_max:
                    blk.slider_max = smax
                if smin < blk.slider_min:
                    blk.slider_min = smin
                blk.slider_min, blk.slider_max = smin, smax
                blk.value, blk.mute = val, mute
        for path, aidx, dtype, expr, use_self, mute, vars_snap in drivers:
            try:
                fc = key.driver_add(path, aidx) if aidx >= 0 else key.driver_add(path)
                fc.mute = mute
                d = fc.driver
                d.type, d.expression, d.use_self = dtype, expr, use_self
                for vname, vtype, tlist in vars_snap:
                    v = d.variables.new()
                    v.name, v.type = vname, vtype
                    for ti, (id_t, tid, dp, bt, tt, ts, rm, ufb, fbv) in enumerate(tlist):
                        if ti < len(v.targets):
                            t = v.targets[ti]
                            if vtype == "SINGLE_PROP":
                                t.id_type = id_t
                            t.id = live_ids.get(tid)
                            if vtype == "SINGLE_PROP":
                                t.data_path = dp
                                if hasattr(t, "use_fallback_value"):
                                    t.use_fallback_value, t.fallback_value = ufb, fbv
                            else:
                                t.bone_target, t.transform_type, t.transform_space, t.rotation_mode = bt, tt, ts, rm
            except (TypeError, ValueError, RuntimeError):
                continue
