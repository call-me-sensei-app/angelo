# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lossless snapshot, slot-preserving batched weight I/O, binding, and restore for Rig Transfer."""

import bpy
import numpy as np
from mathutils import Matrix

from . import char_conform_ops as conform_ops
from .rig_transfer_spec import RIG_TRANSFER_BACKUP_PROP, RIG_TRANSFER_JOINTS_PROP, RIG_TRANSFER_PROP

TRANSFER_ARMATURE_MOD_NAME = "Angelo_RigTransfer"
_RBF_PROPS = ("angelo_pose_rbf_table", "angelo_rbf_poses")


def extract_mesh_weights(mesh_obj, bone_names):
    """Extract per-vertex skin weights for ``bone_names`` in a single O(V * k) pass (float32)."""
    n = len(mesh_obj.data.vertices)
    b_idx = {bn: i for i, bn in enumerate(bone_names)}
    vg_to_col = {vg.index: b_idx[vg.name] for vg in mesh_obj.vertex_groups if vg.name in b_idx}
    w = np.zeros((n, len(bone_names)), dtype=np.float32)
    if not vg_to_col:
        return w
    for v in mesh_obj.data.vertices:
        vi = v.index
        for g in v.groups:
            col = vg_to_col.get(g.group)
            if col is not None and g.weight > 1e-6:
                w[vi, col] = float(g.weight)
    return w


def _write_vg_batched(vg, indices, values):
    """Write ``values`` at vertex ``indices`` into ``vg`` grouped by quantized weight (1e-4)."""
    if not len(indices):
        return
    q = np.rint(np.clip(values, 0.0, 1.0) * 10000.0).astype(np.int32)
    for qv in np.unique(q):
        if qv <= 0:
            continue
        vg.add(indices[q == qv].tolist(), float(qv) / 10000.0, "REPLACE")


def write_target_weights(target_obj, bone_names, weights, *, subset_indices=None):
    """Write bone weights in-place without deleting/reordering existing vertex-group slots."""
    n_t = len(target_obj.data.vertices)
    all_idx = list(range(n_t)) if subset_indices is None else None
    sub = np.asarray(subset_indices, dtype=np.int64) if subset_indices is not None else None
    if sub is not None:
        sub = sub[(sub >= 0) & (sub < n_t)]
    written_groups = 0
    for col, bn in enumerate(bone_names):
        col_w = np.asarray(weights[:, col], dtype=np.float32)
        vg = target_obj.vertex_groups.get(bn)
        if sub is None:
            nz = np.flatnonzero(col_w > 1e-5)
            nz = nz[nz < n_t]
            if vg is None:
                if not len(nz):
                    continue
                vg = target_obj.vertex_groups.new(name=bn)
            else:
                if all_idx:
                    vg.remove(all_idx)
            if len(nz):
                _write_vg_batched(vg, nz, col_w[nz])
                written_groups += 1
        else:
            sub_w = col_w[sub]
            nz_mask = sub_w > 1e-5
            if vg is None:
                if not np.any(nz_mask):
                    continue
                vg = target_obj.vertex_groups.new(name=bn)
            else:
                z_sub = sub[~nz_mask]
                if len(z_sub):
                    vg.remove(z_sub.tolist())
            nz_sub = sub[nz_mask]
            if len(nz_sub):
                _write_vg_batched(vg, nz_sub, sub_w[nz_mask])
                written_groups += 1
    return written_groups


def snapshot_target_state(target_obj, *, live_name_fn=None):
    """Capture lossless pre-transfer state of ``target_obj`` in a single O(V * k) pass."""
    _nm = live_name_fn if live_name_fn is not None else conform_ops.clean_name
    vg_order = [[vg.name, bool(vg.lock_weight)] for vg in target_obj.vertex_groups]
    buckets = [[] for _ in range(len(vg_order))]
    for v in target_obj.data.vertices:
        vi = int(v.index)
        for g in v.groups:
            if g.weight > 1e-6 and 0 <= g.group < len(buckets):
                buckets[g.group].append([vi, round(float(g.weight), 5)])
    vgs = {vg_order[i][0]: buckets[i] for i in range(len(vg_order))}

    arm_mods = []
    for m in target_obj.modifiers:
        if m.type != "ARMATURE":
            continue
        arm_mods.append({
            "name": m.name,
            "object_name": _nm(m.object.name) if m.object is not None else "",
            "object_uid": int(getattr(m.object, "session_uid", 0)) if m.object is not None else 0,
            "vertex_group": str(getattr(m, "vertex_group", "") or ""),
            "invert_vertex_group": bool(getattr(m, "invert_vertex_group", False)),
            "use_deform_preserve_volume": bool(getattr(m, "use_deform_preserve_volume", False)),
            "use_vertex_groups": bool(getattr(m, "use_vertex_groups", True)),
            "use_bone_envelopes": bool(getattr(m, "use_bone_envelopes", False)),
            "use_multi_modifier": bool(getattr(m, "use_multi_modifier", False)),
            "show_viewport": bool(getattr(m, "show_viewport", True)),
            "show_render": bool(getattr(m, "show_render", True)),
        })

    sk = getattr(target_obj.data, "shape_keys", None)
    par = target_obj.parent
    mpi = [round(float(x), 7) for row in target_obj.matrix_parent_inverse for x in row]
    rbf_prev = {p: (str(target_obj.data[p]) if p in target_obj.data else None) for p in _RBF_PROPS}
    return {
        "version": 2,
        "vertex_groups_order": vg_order,
        "vertex_groups": vgs,
        "shape_key_names": [kb.name for kb in sk.key_blocks] if sk is not None else [],
        "had_shape_keys": sk is not None,
        "armature_modifiers": arm_mods,
        "parent_name": _nm(par.name) if par is not None else "",
        "parent_uid": int(getattr(par, "session_uid", 0)) if par is not None else 0,
        "parent_type": str(getattr(target_obj, "parent_type", "OBJECT") or "OBJECT"),
        "parent_bone": str(getattr(target_obj, "parent_bone", "") or ""),
        "matrix_parent_inverse": mpi,
        "prev_rbf": rbf_prev,
    }


def unique_shape_key_name(mesh_obj, base_name):
    """Return ``base_name`` if unused on ``mesh_obj``, else a non-colliding suffixed name."""
    sk = getattr(mesh_obj.data, "shape_keys", None)
    if sk is None or base_name not in sk.key_blocks:
        return base_name
    cand = f"{base_name}_RigTransfer"
    idx = 2
    while cand in sk.key_blocks:
        cand = f"{base_name}_RigTransfer.{idx:03d}"
        idx += 1
    return cand


def bind_target_to_armature(target_obj, arm_obj, *, preserve_volume=True, set_parent=True):
    """Attach a dedicated Armature modifier without overwriting pre-existing Armature modifiers."""
    for m in target_obj.modifiers:
        if m.type == "ARMATURE" and m.name != TRANSFER_ARMATURE_MOD_NAME:
            m.show_viewport = False
            m.show_render = False
    mod_name = TRANSFER_ARMATURE_MOD_NAME
    if mod_name in target_obj.modifiers and target_obj.modifiers[mod_name].type != "ARMATURE":
        idx = 2
        while f"{TRANSFER_ARMATURE_MOD_NAME}.{idx:03d}" in target_obj.modifiers:
            idx += 1
        mod_name = f"{TRANSFER_ARMATURE_MOD_NAME}.{idx:03d}"
    arm_mod = target_obj.modifiers.get(mod_name)
    if arm_mod is None:
        arm_mod = target_obj.modifiers.new(mod_name, "ARMATURE")
    arm_mod.object = arm_obj
    arm_mod.use_deform_preserve_volume = bool(preserve_volume)
    arm_mod.show_viewport = True
    arm_mod.show_render = True
    if set_parent:
        world = target_obj.matrix_world.copy()
        target_obj.parent = arm_obj
        target_obj.parent_type = "OBJECT"
        target_obj.parent_bone = ""
        target_obj.matrix_parent_inverse = arm_obj.matrix_world.inverted()
        target_obj.matrix_world = world
    return arm_mod.name


def _find_object_in_scene(scene, name, uid=0, obj_type=None):
    pool = list(scene.objects) if scene is not None else list(bpy.data.objects)
    if uid:
        for o in pool:
            if int(getattr(o, "session_uid", 0)) == int(uid) and (obj_type is None or o.type == obj_type):
                return o
    if name:
        clean = conform_ops.clean_name(name)
        for o in pool:
            if (o.name == name or conform_ops.clean_name(o.name) == clean) and (obj_type is None or o.type == obj_type):
                return o
    return None


def resolve_transferred_rig(target_obj, backup, *, scene=None, armature_obj=None):
    """Safely resolve the rig created for ``target_obj`` without touching unrelated armatures."""
    if armature_obj is not None and getattr(armature_obj, "type", "") == "ARMATURE":
        return armature_obj
    added_mod = str((backup or {}).get("added_modifier_name") or TRANSFER_ARMATURE_MOD_NAME)
    m = target_obj.modifiers.get(added_mod)
    if m is not None and m.type == "ARMATURE" and m.object is not None and m.object.type == "ARMATURE":
        return m.object
    rig_uid = int((backup or {}).get("created_rig_uid") or 0)
    rig_name = str((backup or {}).get("created_rig_name") or "")
    cand = _find_object_in_scene(scene, rig_name, uid=rig_uid, obj_type="ARMATURE")
    if cand is None:
        return None
    # Guard against deleting an armature currently referenced by another unrelated mesh in the scene.
    pool = list(scene.objects) if scene is not None else list(bpy.data.objects)
    for o in pool:
        if o is target_obj or o.type != "MESH":
            continue
        if o.parent is cand or any(mod.type == "ARMATURE" and mod.object is cand for mod in o.modifiers):
            return None
    return cand


def _restore_vertex_groups(target_obj, backup):
    n_t = len(target_obj.data.vertices)
    order_meta = backup.get("vertex_groups_order")
    vgs_map = backup.get("vertex_groups") or {}
    if not order_meta:
        order_meta = [[name, False] for name in vgs_map.keys()]
    keep_names = [row[0] for row in order_meta]
    keep_set = set(keep_names)
    lock_map = {row[0]: bool(row[1]) for row in order_meta}
    # Remove any added groups from the end first; rebuild cleanly if slot order diverged.
    for vg in list(reversed(list(target_obj.vertex_groups))):
        if vg.name not in keep_set:
            target_obj.vertex_groups.remove(vg)
    cur_names = [vg.name for vg in target_obj.vertex_groups]
    if cur_names != keep_names:
        target_obj.vertex_groups.clear()
        for nm in keep_names:
            target_obj.vertex_groups.new(name=nm)
    all_idx = list(range(n_t))
    for nm in keep_names:
        vg = target_obj.vertex_groups[nm]
        vg.lock_weight = lock_map.get(nm, False)
        if all_idx:
            vg.remove(all_idx)
        entries = vgs_map.get(nm) or ()
        if entries:
            idx = np.array([int(vi) for vi, _w in entries if 0 <= int(vi) < n_t], dtype=np.int64)
            vals = np.array([float(wv) for vi, wv in entries if 0 <= int(vi) < n_t], dtype=np.float32)
            _write_vg_batched(vg, idx, vals)


def _restore_modifiers(target_obj, backup, scene):
    raw_mods = backup.get("armature_modifiers") or ()
    # Legacy v1 backups stored plain modifier name strings; v2 stores full dicts.
    if raw_mods and isinstance(raw_mods[0], str):
        keep = set(raw_mods)
        for m in list(target_obj.modifiers):
            if m.type == "ARMATURE" and m.name not in keep:
                target_obj.modifiers.remove(m)
        return
    added_name = str(backup.get("added_modifier_name") or TRANSFER_ARMATURE_MOD_NAME)
    saved_by_name = {d["name"]: d for d in raw_mods if isinstance(d, dict) and d.get("name")}
    for m in list(target_obj.modifiers):
        if m.type == "ARMATURE" and (m.name == added_name or m.name not in saved_by_name):
            target_obj.modifiers.remove(m)
    for d in raw_mods:
        if not isinstance(d, dict) or not d.get("name"):
            continue
        m = target_obj.modifiers.get(d["name"])
        if m is None:
            m = target_obj.modifiers.new(d["name"], "ARMATURE")
        m.object = _find_object_in_scene(scene, d.get("object_name", ""), uid=d.get("object_uid", 0), obj_type="ARMATURE")
        m.vertex_group = str(d.get("vertex_group", ""))
        m.invert_vertex_group = bool(d.get("invert_vertex_group", False))
        m.use_deform_preserve_volume = bool(d.get("use_deform_preserve_volume", False))
        m.use_vertex_groups = bool(d.get("use_vertex_groups", True))
        m.use_bone_envelopes = bool(d.get("use_bone_envelopes", False))
        m.use_multi_modifier = bool(d.get("use_multi_modifier", False))
        m.show_viewport = bool(d.get("show_viewport", True))
        m.show_render = bool(d.get("show_render", True))


def restore_target_backup(target_obj, backup, *, scene=None, stage_context=None, remove_rig=True):
    """Restore ``target_obj`` to its pre-transfer snapshot (VGs, shape keys, modifiers, parent, RBF)."""
    rig_to_remove = resolve_transferred_rig(target_obj, backup, scene=scene) if (stage_context is None and remove_rig) else None
    _restore_vertex_groups(target_obj, backup)

    sk = getattr(target_obj.data, "shape_keys", None)
    if sk is not None:
        basis_name = sk.key_blocks[0].name if len(sk.key_blocks) else ""
        pre_names = set(backup.get("shape_key_names") or ())
        created = [k for k in (backup.get("created_shape_keys") or ()) if k != basis_name and k not in pre_names]
        for kname in reversed(created):
            sk = getattr(target_obj.data, "shape_keys", None)
            if sk is None:
                break
            kb = sk.key_blocks.get(kname)
            if kb is not None:
                esc = kname.replace('"', '\\"')
                for dp in (f'key_blocks["{esc}"].value', f"key_blocks['{kname}'].value"):
                    try:
                        sk.driver_remove(dp)
                    except (RuntimeError, TypeError, ValueError):
                        pass
                target_obj.shape_key_remove(kb)
        sk = getattr(target_obj.data, "shape_keys", None)
        if stage_context is None and not backup.get("had_shape_keys", False) and sk is not None and len(sk.key_blocks) == 1:
            target_obj.shape_key_remove(sk.key_blocks[0])

    _restore_modifiers(target_obj, backup, scene)

    world = target_obj.matrix_world.copy()
    par_name = str(backup.get("parent_name") or "")
    par_uid = int(backup.get("parent_uid") or 0)
    par_obj = _find_object_in_scene(scene, par_name, uid=par_uid) if (par_name or par_uid) else None
    target_obj.parent = par_obj
    if par_obj is not None:
        target_obj.parent_type = str(backup.get("parent_type") or "OBJECT")
        target_obj.parent_bone = str(backup.get("parent_bone") or "")
        mpi = backup.get("matrix_parent_inverse")
        if isinstance(mpi, list) and len(mpi) == 16:
            target_obj.matrix_parent_inverse = Matrix([mpi[i:i + 4] for i in range(0, 16, 4)])
        else:
            target_obj.matrix_parent_inverse = par_obj.matrix_world.inverted()
    else:
        target_obj.parent_type = "OBJECT"
        target_obj.parent_bone = ""
    target_obj.matrix_world = world

    prev_rbf = backup.get("prev_rbf")
    if isinstance(prev_rbf, dict):
        for p in _RBF_PROPS:
            val = prev_rbf.get(p)
            if val is None:
                if p in target_obj.data:
                    del target_obj.data[p]
            else:
                target_obj.data[p] = str(val)
    else:
        for p in _RBF_PROPS:
            if p in target_obj.data:
                del target_obj.data[p]

    rig_removed = ""
    if rig_to_remove is not None and rig_to_remove.type == "ARMATURE":
        rig_removed = conform_ops.clean_name(rig_to_remove.name)
        arm_data = rig_to_remove.data
        bpy.data.objects.remove(rig_to_remove, do_unlink=True)
        if arm_data is not None and arm_data.users == 0:
            bpy.data.armatures.remove(arm_data)

    for prop in (RIG_TRANSFER_PROP, RIG_TRANSFER_BACKUP_PROP, RIG_TRANSFER_JOINTS_PROP):
        if prop in target_obj.data:
            del target_obj.data[prop]
    return {
        "rig_removed": rig_removed,
        "orphaned_rig": conform_ops.clean_name(str(backup.get("created_rig_name") or "")) if (stage_context is not None and not rig_removed) else "",
    }
