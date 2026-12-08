# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Safe shape key cleanup, O(K) category sort, and batch operations."""

import bpy

from . import shape_key_analyze as analyze, shape_key_drivers as drv, stage_names
from .shape_key_audit import (  # noqa: F401 (re-exported for callers)
    apply_preset_dict, audit_shape_keys, export_preset_dict, load_preset_file,
    read_mesh_key_arrays, save_preset_file, stream_analyze_mesh,
)


def select_keys(all_names, *, categories=None, names=None, prefix=None, query=None):
    """Filter shape key names by explicit name list, category, prefix, and substring query."""
    chosen = list(all_names)
    if names:
        wanted = set(names)
        chosen = [n for n in chosen if n in wanted]
    cats = categories if categories else None
    if cats is not None or prefix or query:
        chosen = analyze.filter_keys(chosen, query=query, categories=cats, prefix=prefix)
    return chosen


def cleanup_shape_keys(obj, *, dry_run=False, remove_empty=True, remove_duplicates=False,
                       remove_broken_drivers=True, reset_values=False, include_animated=False,
                       empty_epsilon=1e-5, dup_epsilon=1e-5, categories=None, exclude_names=None,
                       stage_originals=None, max_work=analyze.MAX_SHAPE_KEY_WORK):
    """Safely remove empty/duplicate shape keys and broken drivers while protecting Basis, locks, and refs."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Cleanup requires a MESH object")
    key = getattr(obj.data, "shape_keys", None)
    if key is None or len(key.key_blocks) == 0:
        return {
            "dry_run": bool(dry_run), "removed_empty": [], "removed_duplicates": [],
            "removed_broken_drivers": 0, "protected": [], "reset_count": 0,
            "remaining_keys": 0, "mutated": False,
        }
    if not key.use_relative:
        raise ValueError("Shape key cleanup is not supported for absolute shape keys (use_relative=False)")

    blocks = list(key.key_blocks)
    basis_name = blocks[0].name
    non_basis = blocks[1:]
    empty_cands, dup_cands = [], []
    if (remove_empty or remove_duplicates) and non_basis:
        report = stream_analyze_mesh(obj, empty_epsilon=empty_epsilon, dup_epsilon=dup_epsilon, max_work=max_work)
        empty_cands = list(report["empty_keys"]) if remove_empty else []
        dup_cands = [d for g in report["duplicate_groups"] for d in g["duplicates"]] if remove_duplicates else []

    allowed_cats = {c.upper() for c in categories} if categories else None
    if allowed_cats is not None:
        empty_cands = [n for n in empty_cands if analyze.classify_shape_key(n) in allowed_cats]
        dup_cands = [n for n in dup_cands if analyze.classify_shape_key(n) in allowed_cats]

    driven, keyframed = drv.animated_key_names(key, stage_originals=stage_originals)
    animated = driven | keyframed
    external_refs = drv.external_driver_key_refs(key, obj, stage_originals=stage_originals)
    locked = {b.name for b in non_basis if getattr(b, "lock_shape", False)}
    nonzero = {b.name for b in non_basis if abs(float(b.value)) > 1e-6}
    excluded = set(exclude_names or ())

    protected, tentative_empty, tentative_dups, seen_prot = [], [], [], set()
    for bucket, out in ((empty_cands, tentative_empty), (dup_cands, tentative_dups)):
        for name in bucket:
            reason = None
            if name == basis_name or name in excluded:
                reason = "excluded"
            elif name in locked:
                reason = "locked"
            elif name in external_refs:
                reason = "external_driver_source"
            elif not include_animated and name in animated:
                reason = "driven" if name in driven else "keyframed"
            elif not reset_values and name in nonzero:
                reason = "nonzero_value"
            if reason is not None:
                if name not in seen_prot:
                    protected.append({"name": name, "reason": reason})
                    seen_prot.add(name)
            else:
                out.append(name)

    # Transitive relative_key parent fixpoint closure over ALL surviving blocks.
    would_delete = set(tentative_empty) | set(tentative_dups)
    rel_map = {b.name: (b.relative_key.name if b.relative_key is not None else basis_name) for b in blocks}
    surviving = {b.name for b in blocks} - would_delete
    changed = True
    while changed:
        changed = False
        for s_name in list(surviving):
            parent = rel_map.get(s_name)
            if parent and parent not in surviving:
                surviving.add(parent)
                would_delete.discard(parent)
                changed = True

    final_empty, final_dups = [], []
    for bucket, out in ((tentative_empty, final_empty), (tentative_dups, final_dups)):
        for name in bucket:
            if name not in would_delete:
                if name not in seen_prot:
                    protected.append({"name": name, "reason": "relative_key_target"})
                    seen_prot.add(name)
            else:
                out.append(name)

    to_delete = list(dict.fromkeys(final_empty + final_dups))
    to_delete_set = set(to_delete)
    broken_list = (drv.find_broken_drivers(key, categories=allowed_cats, exclude_names=excluded,
                                           stage_originals=stage_originals)
                   if remove_broken_drivers else [])
    removed_broken = len(broken_list)

    if not dry_run:
        prev_idx = obj.active_shape_key_index
        has_active = hasattr(obj, "active_shape_key")
        prev_active = obj.active_shape_key if has_active else (
            key.key_blocks[prev_idx] if 0 <= prev_idx < len(key.key_blocks) else None)
        prev_empty = has_active and prev_active is None and prev_idx == 0
        prev_active_name = prev_active.name if prev_active is not None else None
        if remove_broken_drivers and broken_list:
            anim = key.animation_data
            for fc, _reason in list(broken_list):
                anim.drivers.remove(fc)
        for name in to_delete:
            blk = key.key_blocks.get(name)
            if blk is None or blk == key.key_blocks[0]:
                continue
            anim = key.animation_data
            if anim is not None:
                for fc in list(anim.drivers):
                    if drv.extract_key_name(fc.data_path, key=key) == name:
                        anim.drivers.remove(fc)
            obj.shape_key_remove(blk)
        cur_key = getattr(obj.data, "shape_keys", None)
        if to_delete and not prev_empty and cur_key is not None and len(cur_key.key_blocks) > 0:
            new_idx = cur_key.key_blocks.find(prev_active_name) if prev_active_name else -1
            obj.active_shape_key_index = new_idx if new_idx >= 0 else min(max(0, prev_idx), len(cur_key.key_blocks) - 1)

    reset_count = reset_changed = 0
    cur_key = getattr(obj.data, "shape_keys", None)
    if reset_values and cur_key is not None:
        cur_driven, cur_keyframed = (drv.animated_key_names(cur_key, stage_originals=stage_originals)
                                     if not dry_run else (driven, keyframed))
        for blk in list(cur_key.key_blocks)[1:]:
            if dry_run and blk.name in to_delete_set:
                continue
            if (blk.name in cur_driven or (not include_animated and blk.name in cur_keyframed)
                    or blk.name in locked or blk.name in external_refs or blk.name in excluded):
                continue
            if allowed_cats is not None and analyze.classify_shape_key(blk.name) not in allowed_cats:
                continue
            before = float(blk.value)
            if not dry_run:
                blk.value = 0.0
                if abs(float(blk.value) - before) > 1e-9:
                    reset_changed += 1
            elif abs(before) > 1e-9:
                reset_changed += 1
            reset_count += 1

    remaining = len(cur_key.key_blocks) if cur_key is not None else 0
    if dry_run:
        remaining = max(0, remaining - len(to_delete))
    return {
        "dry_run": bool(dry_run), "removed_empty": final_empty, "removed_duplicates": final_dups,
        "removed_broken_drivers": removed_broken, "protected": protected,
        "reset_count": reset_count, "remaining_keys": remaining,
        "mutated": bool(final_empty or final_dups or removed_broken or reset_changed),
    }


def _sort_keys_by_category(obj, *, scene=None, view_layer=None, stage_originals=None):
    key = obj.data.shape_keys
    if not key.use_relative:
        raise ValueError("Cannot sort absolute shape keys; enable Relative shape keys first")
    if drv.has_indexed_key_paths(key, obj, stage_originals=stage_originals):
        raise ValueError("Cannot reorder shape keys while drivers or animation curves use numeric key_blocks[N] paths")
    if len(key.key_blocks) <= 2:
        return [b.name for b in key.key_blocks], False
    non_basis = [b.name for b in list(key.key_blocks)[1:]]
    desired = sorted(non_basis, key=lambda n: analyze.CATEGORY_ORDER.get(analyze.classify_shape_key(n), 99))
    if desired == non_basis:
        return [b.name for b in key.key_blocks], False

    prev_idx = obj.active_shape_key_index
    has_active = hasattr(obj, "active_shape_key")
    prev_active = obj.active_shape_key if has_active else (
        key.key_blocks[prev_idx] if 0 <= prev_idx < len(key.key_blocks) else None)
    prev_empty = has_active and prev_active is None and prev_idx == 0
    prev_active_name = prev_active.name if prev_active is not None else None
    has_sel = hasattr(key.key_blocks[0], "select")
    prev_sel = {kb.name: bool(kb.select) for kb in key.key_blocks} if has_sel else {}
    override = {"object": obj, "active_object": obj, "selected_objects": [obj], "selected_editable_objects": [obj]}
    if scene is not None:
        override["scene"] = scene
    if view_layer is not None:
        override["view_layer"] = view_layer
    try:
        if has_sel:
            for kb in key.key_blocks:
                kb.select = False
        last_idx = len(key.key_blocks) - 1
        with bpy.context.temp_override(**override):
            for wanted_name in desired:
                cur = key.key_blocks.find(wanted_name)
                if cur < 1:
                    raise ValueError("Shape key %r not found during category sort" % wanted_name)
                if cur < last_idx:
                    obj.active_shape_key_index = cur
                    res = bpy.ops.object.shape_key_move(type="BOTTOM")
                    if res != {"FINISHED"}:
                        raise ValueError("shape_key_move(BOTTOM) failed for %r (%r)" % (wanted_name, res))
                    if has_sel:
                        key.key_blocks[last_idx].select = False
    finally:
        if has_sel:
            for kb in key.key_blocks:
                if kb.name in prev_sel:
                    kb.select = prev_sel[kb.name]
        if prev_empty:
            obj.active_shape_key_index = -1
        elif prev_active_name is not None:
            new_idx = key.key_blocks.find(prev_active_name)
            obj.active_shape_key_index = new_idx if new_idx >= 0 else min(max(0, prev_idx), len(key.key_blocks) - 1)
    actual_non_basis = [b.name for b in list(key.key_blocks)[1:]]
    if actual_non_basis != desired:
        raise ValueError("Shape key category sort verification failed: final order does not match expected")
    return [b.name for b in key.key_blocks], True


def _name_new_key_slot(extras, key):
    if extras is None:
        return
    anim = getattr(key, "animation_data", None)
    if anim is not None and (getattr(anim, "action_slot", None) is not None or anim.last_slot_identifier):
        return
    public = stage_names.public(extras, key.name)
    (anim or key.animation_data_create()).last_slot_identifier = "KE" + public


def batch_shape_keys(obj, mode, *, values=None, categories=None, query=None, names=None,
                     sync_targets=None, frame=None, scene=None, view_layer=None,
                     stage_originals=None, slot_extras=None):
    """Execute batch shape key ops (SET_VALUES, ZERO, MUTE, UNMUTE, SOLO, SORT_BY_CATEGORY)."""
    if obj is None or obj.type != "MESH":
        raise ValueError("Batch shape key operations require a MESH object")
    key = getattr(obj.data, "shape_keys", None)
    if key is None or len(key.key_blocks) < 2:
        raise ValueError("Mesh %r has no non-Basis shape keys" % obj.name)
    if not key.use_relative:
        raise ValueError("Batch shape key operations require relative shape keys (use_relative=True)")

    if mode == "SORT_BY_CATEGORY":
        if categories or query or names or sync_targets or values or frame is not None:
            raise ValueError("SORT_BY_CATEGORY does not accept filters, values, frame, or sync_targets")
        order, did_sort = _sort_keys_by_category(obj, scene=scene, view_layer=view_layer, stage_originals=stage_originals)
        return {"mode": mode, "affected": len(order) - 1 if did_sort else 0, "order": order,
                "skipped_driven": [], "missing": [], "frame": None, "keyed": 0, "keyed_keys": [],
                "mirrored_targets": [], "mutated": did_sort, "mutated_target_uids": []}

    for tgt in (sync_targets or ()):
        if tgt is None or tgt.type != "MESH":
            raise ValueError("All sync_targets must be MESH objects")
        t_key = getattr(tgt.data, "shape_keys", None)
        if t_key is not None and not t_key.use_relative:
            raise ValueError("Sync target %r uses absolute shape keys (use_relative=False)" % tgt.name)

    all_non_basis = [b.name for b in list(key.key_blocks)[1:]]
    has_filter = bool(categories or names or query)
    selected = select_keys(all_non_basis, categories=categories, names=names, query=query)
    selected_set = set(selected)
    driven, _ = drv.animated_key_names(key, stage_originals=stage_originals)
    affected, skipped_driven, missing = [], [], []
    mirrored_values, mirrored_mutes = {}, {}
    primary_mutated = False

    if mode == "SET_VALUES":
        plan = []
        for k_name, val in (values or {}).items():
            if has_filter and k_name not in selected_set:
                continue
            blk = key.key_blocks.get(k_name)
            if blk is None or blk == key.key_blocks[0]:
                missing.append(k_name)
                continue
            if k_name in driven:
                skipped_driven.append(k_name)
                continue
            num = float(val)
            if not blk.slider_min <= num <= blk.slider_max:
                raise ValueError("Value %g for shape key %r outside [%g, %g]" % (num, k_name, blk.slider_min, blk.slider_max))
            plan.append((k_name, blk, num))
        for k_name, blk, num in plan:
            before = float(blk.value)
            blk.value = num
            actual = float(blk.value)
            if abs(actual - before) > 1e-9:
                primary_mutated = True
            affected.append(k_name)
            mirrored_values[k_name] = actual
    elif mode == "ZERO":
        for k_name in selected:
            if k_name in driven:
                skipped_driven.append(k_name)
                continue
            blk = key.key_blocks[k_name]
            before = float(blk.value)
            blk.value = 0.0
            actual = float(blk.value)
            if abs(actual - before) > 1e-9:
                primary_mutated = True
            affected.append(k_name)
            mirrored_values[k_name] = actual
    elif mode in ("MUTE", "UNMUTE"):
        flag = mode == "MUTE"
        for k_name in selected:
            blk = key.key_blocks[k_name]
            if bool(blk.mute) != flag:
                blk.mute = flag
                primary_mutated = True
            affected.append(k_name)
            mirrored_mutes[k_name] = flag
    elif mode == "SOLO":
        if not selected:
            raise ValueError("SOLO matched no shape keys on %r" % obj.name)
        for k_name in all_non_basis:
            blk = key.key_blocks[k_name]
            flag = k_name not in selected_set
            if bool(blk.mute) != flag:
                blk.mute = flag
                primary_mutated = True
            mirrored_mutes[k_name] = flag
        affected = list(selected)
    else:
        raise ValueError("Unsupported batch mode: %r" % mode)

    keyed_keys = []
    if frame is not None and mode in ("SET_VALUES", "ZERO") and affected:
        _name_new_key_slot(slot_extras, key)
        override = {k: v for k, v in (("scene", scene), ("view_layer", view_layer)) if v is not None}
        ctx = bpy.context.temp_override(**override) if override else None
        if ctx is not None:
            ctx.__enter__()
        try:
            for k in affected:
                if not key.key_blocks[k].keyframe_insert("value", frame=frame):
                    raise ValueError("Keyframe insertion failed for shape key %r at frame %s" % (k, frame))
                keyed_keys.append(k)
        finally:
            if ctx is not None:
                ctx.__exit__(None, None, None)
        primary_mutated = True

    mirrored_targets, mutated_target_uids = [], []
    if sync_targets:
        seen = {key.session_uid}
        for tgt in sync_targets:
            t_key = getattr(getattr(tgt, "data", None), "shape_keys", None)
            if t_key is None or t_key.session_uid in seen:
                continue
            seen.add(t_key.session_uid)
            t_driven, _ = drv.animated_key_names(t_key, stage_originals=stage_originals)
            changed = 0
            for k_name, num in mirrored_values.items():
                t_blk = t_key.key_blocks.get(k_name)
                if t_blk is not None and t_blk != t_key.key_blocks[0] and k_name not in t_driven:
                    clamped = max(t_blk.slider_min, min(t_blk.slider_max, num))
                    if abs(float(t_blk.value) - clamped) > 1e-9:
                        t_blk.value = clamped
                        changed += 1
            for k_name, flag in mirrored_mutes.items():
                t_blk = t_key.key_blocks.get(k_name)
                if t_blk is not None and t_blk != t_key.key_blocks[0] and bool(t_blk.mute) != flag:
                    t_blk.mute = flag
                    changed += 1
            mirrored_targets.append({"target": tgt.name, "changed": changed})
            if changed > 0:
                mutated_target_uids.append(tgt.session_uid)

    return {
        "mode": mode, "affected": len(affected), "affected_keys": affected[:64],
        "skipped_driven": skipped_driven, "missing": missing,
        "frame": frame, "keyed": len(keyed_keys), "keyed_keys": keyed_keys,
        "mirrored_targets": mirrored_targets, "mutated": primary_mutated,
        "mutated_target_uids": mutated_target_uids,
    }
