# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Track 4 — Hardened Secondary Spring Chains, VRM 1.0 Wiring & Verified Skin Weights."""

import json
import math

from .anchors import ensure_param_uid, read_param_uid
from .secondary_chains_math import (  # noqa: F401
    compute_secondary_chain_weights,
    plan_secondary_chains,
)
from .secondary_chains_vrm import (  # noqa: F401
    _EXCLUDE_TOKENS,
    _ORIG_WEIGHTS_PROP,
    _find_parent_bone_name,
    _humanoid_role_map,
    _is_clean_deform,
    _measure_live_mesh_weights,
    _resolve_humanoid_bone,
    _restore_orig_deform_weights,
    _snapshot_orig_deform_weights,
    _sync_angelo_vrm_springs,
    synthesize_body_colliders,
)
from .spec import (
    COSTUME_TRIM_META_PROP,
    MULTITIER_SKIRT_META_PROP,
    SECONDARY_CHAIN_BONE_PREFIX,
    SECONDARY_CHAIN_META_PROP,
    SECONDARY_COLLIDER_PROP,
    build_spring_export_descriptors,
)


def _read_arm_meta(arm_obj):
    raw = arm_obj.get(SECONDARY_CHAIN_META_PROP) if arm_obj is not None else None
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        d = json.loads(raw)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _meta_key_for_mesh(meta, target_mesh):
    if target_mesh is None:
        return None
    uid = read_param_uid(target_mesh)
    if uid and uid in meta:
        return uid
    if target_mesh.name in meta:
        return target_mesh.name
    for k, entry in meta.items():
        if isinstance(entry, dict) and ((uid and entry.get("target_uid") == uid) or entry.get("target_mesh") == target_mesh.name):
            return k
    return None


def _enter_edit_guarded(scn, vl, arm_obj):
    import bpy

    prev_act = vl.objects.active
    prev_mode = prev_act.mode if prev_act is not None else "OBJECT"
    prev_sel = [o for o in scn.objects if o.select_get(view_layer=vl)]
    if prev_act is not None and prev_mode != "OBJECT":
        with bpy.context.temp_override(scene=scn, view_layer=vl, active_object=prev_act, object=prev_act):
            bpy.ops.object.mode_set(mode="OBJECT")
    vl.objects.active = arm_obj
    with bpy.context.temp_override(scene=scn, view_layer=vl, active_object=arm_obj, object=arm_obj, selected_objects=[arm_obj]):
        res = bpy.ops.object.mode_set(mode="EDIT")
        if "FINISHED" not in res:
            raise ValueError(f"Could not enter Edit Mode on armature '{arm_obj.name}'")
    return prev_act, prev_mode, prev_sel


def _exit_edit_guarded(scn, vl, arm_obj, prev_act, prev_mode, prev_sel):
    import bpy

    with bpy.context.temp_override(scene=scn, view_layer=vl, active_object=arm_obj, object=arm_obj, selected_objects=[arm_obj]):
        if arm_obj.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
    for o in scn.objects:
        o.select_set(o in prev_sel, view_layer=vl)
    vl.objects.active = prev_act
    if prev_act is not None and prev_mode != "OBJECT":
        try:
            with bpy.context.temp_override(scene=scn, view_layer=vl, active_object=prev_act, object=prev_act):
                bpy.ops.object.mode_set(mode=prev_mode)
        except Exception:
            pass


def build_secondary_bone_chains(
    target_mesh, arm_obj, scene, *, body_obj=None, chain_layout="AUTO", chain_count=8,
    segments_per_chain=4, spring_preset="BOUNCY_IDOL", add_colliders=True, parent_bone="", view_layer=None,
):
    """Inject namespaced secondary chains, verified <=4 skin weights, colliders & real VRM 1.0 springs."""
    import bpy
    import numpy as np
    from mathutils import Vector

    if target_mesh is None or target_mesh.type != "MESH" or target_mesh.data is None or len(target_mesh.data.vertices) < 4:
        raise ValueError("SECONDARY_CHAIN_BUILD requires a valid editable MESH target_mesh with >= 4 vertices")
    if getattr(target_mesh, "library", None) or getattr(target_mesh.data, "library", None) or getattr(target_mesh, "override_library", None):
        raise ValueError(f"Target mesh '{target_mesh.name}' is linked or library-overridden")
    if arm_obj is not None:
        if arm_obj.type != "ARMATURE" or arm_obj.data is None:
            raise ValueError(f"'{arm_obj.name}' is not an Armature")
        if getattr(arm_obj, "library", None) or getattr(arm_obj.data, "library", None) or getattr(arm_obj, "override_library", None):
            raise ValueError(f"Armature '{arm_obj.name}' is linked or library-overridden")
        if getattr(arm_obj.data, "users", 1) > 1:
            raise ValueError(f"Armature '{arm_obj.name}' shares multi-user armature data; make single-user first")
        if getattr(arm_obj, "hide_viewport", False):
            raise ValueError(f"Armature '{arm_obj.name}' is hidden in viewport; unhide before editing bones")
        if abs(float(np.linalg.det(np.asarray(arm_obj.matrix_world, dtype=np.float64)[:3, :3]))) <= 1e-12:
            raise ValueError(f"Armature '{arm_obj.name}' has a singular transform")
        if parent_bone and parent_bone not in arm_obj.data.bones:
            raise ValueError(f"Requested parent_bone {parent_bone!r} does not exist on armature '{arm_obj.name}'")

    n_v = len(target_mesh.data.vertices)
    co = np.empty(n_v * 3, dtype=np.float64)
    target_mesh.data.vertices.foreach_get("co", co)
    mw = np.asarray(target_mesh.matrix_world, dtype=np.float64)
    verts_w = co.reshape(n_v, 3) @ mw[:3, :3].T + mw[:3, 3]

    hint = str(target_mesh.get(MULTITIER_SKIRT_META_PROP, "")) + str(target_mesh.get(COSTUME_TRIM_META_PROP, ""))
    resolved_layout, chains = plan_secondary_chains(
        verts_w, layout=chain_layout, chain_count=chain_count, segments_per_chain=segments_per_chain,
        obj_name=target_mesh.name, meta_hint=hint,
    )

    created_armature = False
    if arm_obj is None:
        arm_data = bpy.data.armatures.new(f"{target_mesh.name[:44]}_SecRig")
        arm_obj = bpy.data.objects.new(f"{target_mesh.name[:44]}_SecRig", arm_data)
        if scene is not None:
            scene.collection.objects.link(arm_obj)
        created_armature = True

    scn = scene or bpy.context.scene
    vl = view_layer or bpy.context.view_layer
    target_uid = ensure_param_uid(target_mesh)
    existing_meta = _read_arm_meta(arm_obj)
    old_key = _meta_key_for_mesh(existing_meta, target_mesh)
    old_entry = existing_meta.pop(old_key, None) if old_key else None
    stale_bones = set((old_entry or {}).get("bones") or ())
    stale_springs = set((old_entry or {}).get("spring_names") or ())

    inv_amw = np.linalg.inv(np.asarray(arm_obj.matrix_world, dtype=np.float64))
    cx, cy = float(np.median(verts_w[:, 0])), float(np.median(verts_w[:, 1]))
    created_bones = []
    prev_act, prev_mode, prev_sel = _enter_edit_guarded(scn, vl, arm_obj)
    try:
        ebones = arm_obj.data.edit_bones
        if created_armature and "Hips" not in ebones:
            z_top = float(verts_w[:, 2].max())
            hb = ebones.new("Hips")
            hb.head = Vector((inv_amw[:3, :3] @ np.array([cx, cy, z_top]) + inv_amw[:3, 3]).tolist())
            hb.tail = Vector((inv_amw[:3, :3] @ np.array([cx, cy, z_top + 0.12]) + inv_amw[:3, 3]).tolist())
            hb.use_deform = True

        p_name = parent_bone if parent_bone else _find_parent_bone_name(arm_obj, resolved_layout)
        p_eb = ebones.get(p_name)

        new_bone_names = {bn for ch in chains for bn in ch["bones"]}
        for bn in (stale_bones | new_bone_names):
            old = ebones.get(bn)
            if old is not None:
                ebones.remove(old)

        for ch in chains:
            pts = ch["points"]
            prev_eb = p_eb
            for s_i, bn in enumerate(ch["bones"]):
                eb = ebones.new(bn)
                hl = inv_amw[:3, :3] @ np.asarray(pts[s_i], dtype=np.float64) + inv_amw[:3, 3]
                tl = inv_amw[:3, :3] @ np.asarray(pts[s_i + 1], dtype=np.float64) + inv_amw[:3, 3]
                if float(np.linalg.norm(tl - hl)) < 1e-4:
                    tl = hl + np.array([0.0, 0.0, -0.04], dtype=np.float64)
                eb.head, eb.tail = Vector(hl.tolist()), Vector(tl.tolist())
                eb.use_deform = True
                if resolved_layout in ("RADIAL_SKIRT", "COAT_TAIL"):
                    out_w = np.array([math.cos(ch["angle_rad"]), math.sin(ch["angle_rad"]), 0.0])
                    out_l = inv_amw[:3, :3] @ out_w
                    if float(np.linalg.norm(out_l)) > 1e-5:
                        eb.align_roll(Vector(out_l.tolist()))
                if prev_eb is not None:
                    eb.parent = prev_eb
                    eb.use_connect = s_i > 0
                prev_eb = eb
                created_bones.append(bn)
    finally:
        _exit_edit_guarded(scn, vl, arm_obj, prev_act, prev_mode, prev_sel)

    _snapshot_orig_deform_weights(target_mesh, arm_obj)
    for bn in (stale_bones - set(created_bones)):
        vg_old = target_mesh.vertex_groups.get(bn)
        if vg_old is not None and not vg_old.lock_weight:
            target_mesh.vertex_groups.remove(vg_old)
    deform_names = {b.name for b in arm_obj.data.bones if getattr(b, "use_deform", True)}
    all_v_idx = list(range(n_v))
    for vg in list(target_mesh.vertex_groups):
        if vg.name in deform_names and not vg.lock_weight:
            vg.remove(all_v_idx)

    weights_map, _plan_stats = compute_secondary_chain_weights(verts_w, chains, p_name, max_influences=4)
    for bname, entries in weights_map.items():
        if not entries:
            continue
        vg = target_mesh.vertex_groups.get(bname) or target_mesh.vertex_groups.new(name=bname)
        if vg.lock_weight:
            continue
        for vi, wv in entries:
            vg.add([int(vi)], float(wv), "REPLACE")

    live_w_stats = _measure_live_mesh_weights(target_mesh, arm_obj)
    live_w_stats["pinned_waist_verts"] = len(weights_map.get(p_name, ()))

    added_mod = False
    if not any(m.type == "ARMATURE" and m.object == arm_obj for m in target_mesh.modifiers):
        amod = target_mesh.modifiers.new(name="Angelo_SecondaryArmature", type="ARMATURE")
        amod.object = arm_obj
        added_mod = True

    colliders = synthesize_body_colliders(arm_obj, body_obj, resolved_layout) if add_colliders else []
    export_desc = build_spring_export_descriptors(arm_obj.name, resolved_layout, chains, colliders, spring_preset=spring_preset)
    vrm_sync = _sync_angelo_vrm_springs(
        arm_obj, chains, colliders, spring_preset, remove_spring_names=stale_springs,
    )

    existing_meta[target_uid] = {
        "schema": "angelo_secondary_chain_v2",
        "target_uid": target_uid,
        "target_mesh": target_mesh.name,
        "layout": resolved_layout,
        "parent_bone": p_name,
        "spring_preset": str(spring_preset),
        "chain_count": len(chains),
        "bones": created_bones,
        "spring_names": [ch["name"] for ch in chains],
        "collider_groups": sorted({c["group"] for c in colliders}),
        "colliders": colliders,
        "added_modifier": added_mod,
        "created_armature": created_armature,
        "export": export_desc,
    }
    arm_obj[SECONDARY_CHAIN_META_PROP] = json.dumps(existing_meta, separators=(",", ":"))
    arm_obj[SECONDARY_COLLIDER_PROP] = json.dumps(colliders, separators=(",", ":"))
    target_mesh[SECONDARY_CHAIN_META_PROP] = json.dumps({
        "armature": arm_obj.name, "target_uid": target_uid, "layout": resolved_layout, "bones": created_bones,
    }, separators=(",", ":"))

    return {
        "armature": arm_obj.name,
        "target_mesh": target_mesh.name,
        "layout": resolved_layout,
        "parent_bone": p_name,
        "chain_count": len(chains),
        "bone_count": len(created_bones),
        "bones": created_bones,
        "collider_count": len(colliders),
        "colliders": colliders,
        "weight_stats": live_w_stats,
        "vrm_springs_configured": bool(vrm_sync["vrm_springs_written"] > 0),
        "vrm_colliders_configured": int(vrm_sync["vrm_colliders_written"]),
        "vrm_spring_ready": bool(live_w_stats["normalized_ok"] and vrm_sync["vrm_springs_written"] > 0),
        "engine_descriptors": export_desc,
    }


def inspect_secondary_bone_chains(arm_obj, target_mesh=None):
    """Independent live inspection of owned secondary bones, actual mesh weights, modifiers & VRM config."""
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return {"armature": None, "groups": {}, "total_secondary_bones": 0, "vrm_spring_ready": False}
    meta = _read_arm_meta(arm_obj)
    existing_bones = {b.name for b in arm_obj.data.bones}
    sec_bones = [b.name for b in arm_obj.data.bones if b.name.startswith(SECONDARY_CHAIN_BONE_PREFIX)]

    if target_mesh is not None:
        k = _meta_key_for_mesh(meta, target_mesh)
        groups = {target_mesh.name: meta[k]} if k is not None else {}
    else:
        groups = {entry.get("target_mesh", k): entry for k, entry in meta.items() if isinstance(entry, dict)}

    expected_owned = {bn for entry in groups.values() for bn in (entry.get("bones") or ())}
    missing_bones = sorted(expected_owned - existing_bones)
    all_owned = {bn for entry in meta.values() if isinstance(entry, dict) for bn in (entry.get("bones") or ())}
    foreign_prefixed = sorted(set(sec_bones) - all_owned)
    w_stats = _measure_live_mesh_weights(target_mesh, arm_obj) if target_mesh is not None else None
    has_mod = bool(
        target_mesh is not None and any(m.type == "ARMATURE" and m.object == arm_obj for m in target_mesh.modifiers)
    )
    cfg = getattr(arm_obj.data, "angelo_vrm", None)
    vrm_sp_cnt = len(cfg.springs) if cfg is not None else 0
    vrm_col_cnt = len(cfg.colliders) if cfg is not None else 0
    return {
        "armature": arm_obj.name,
        "target_mesh": target_mesh.name if target_mesh is not None else None,
        "total_secondary_bones": len(sec_bones),
        "secondary_bones": sec_bones,
        "missing_bones": missing_bones,
        "foreign_prefixed_bones": foreign_prefixed,
        "group_count": len(groups),
        "groups": groups,
        "modifier_bound": has_mod,
        "weight_stats": w_stats,
        "vrm_springs_count": vrm_sp_cnt,
        "vrm_colliders_count": vrm_col_cnt,
        "vrm_spring_ready": bool(groups and not missing_bones and vrm_sp_cnt > 0 and (w_stats is None or w_stats["normalized_ok"])),
    }


def remove_secondary_bone_chains(arm_obj, target_mesh=None, *, scene=None, view_layer=None, remove_all=False):
    """Remove ONLY verified owned secondary chains, VRM entries & modifier, restoring original skin weights."""
    import bpy

    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return {"armature": None, "removed_bones": 0}
    if getattr(arm_obj, "hide_viewport", False):
        raise ValueError(f"Armature '{arm_obj.name}' is hidden in viewport; unhide before removing bones")

    meta = _read_arm_meta(arm_obj)
    to_remove = set()
    rm_springs = set()
    rm_col_groups = set()
    removed_entries = []

    if target_mesh is not None:
        key = _meta_key_for_mesh(meta, target_mesh)
        if key is None:
            raise ValueError(f"No owned secondary chains recorded for mesh '{target_mesh.name}' on armature '{arm_obj.name}'")
        entry = meta.pop(key)
        removed_entries.append(entry)
        to_remove.update(entry.get("bones") or ())
        rm_springs.update(entry.get("spring_names") or ())
    elif remove_all:
        for entry in list(meta.values()):
            if isinstance(entry, dict):
                removed_entries.append(entry)
                to_remove.update(entry.get("bones") or ())
                rm_springs.update(entry.get("spring_names") or ())
        meta = {}
    else:
        raise ValueError("SECONDARY_CHAIN_REMOVE requires target_mesh (or explicit remove_all=True)")

    still_used_cg = {g for entry in meta.values() if isinstance(entry, dict) for g in (entry.get("collider_groups") or ())}
    for entry in removed_entries:
        for g in (entry.get("collider_groups") or ()):
            if g not in still_used_cg:
                rm_col_groups.add(g)

    scn = scene or bpy.context.scene
    vl = view_layer or bpy.context.view_layer
    removed = 0
    if to_remove:
        prev_act, prev_mode, prev_sel = _enter_edit_guarded(scn, vl, arm_obj)
        try:
            ebones = arm_obj.data.edit_bones
            for bn in list(to_remove):
                eb = ebones.get(bn)
                if eb is not None:
                    ebones.remove(eb)
                    removed += 1
        finally:
            _exit_edit_guarded(scn, vl, arm_obj, prev_act, prev_mode, prev_sel)

    _sync_angelo_vrm_springs(arm_obj, (), (), "BOUNCY_IDOL", remove_spring_names=rm_springs, remove_collider_groups=rm_col_groups)

    restored_skin = False
    if target_mesh is not None and target_mesh.type == "MESH":
        for bn in to_remove:
            vg = target_mesh.vertex_groups.get(bn)
            if vg is not None and not vg.lock_weight:
                target_mesh.vertex_groups.remove(vg)
        if SECONDARY_CHAIN_META_PROP in target_mesh:
            del target_mesh[SECONDARY_CHAIN_META_PROP]
        if any(e.get("added_modifier") for e in removed_entries):
            mod = target_mesh.modifiers.get("Angelo_SecondaryArmature")
            if mod is not None and mod.object == arm_obj:
                target_mesh.modifiers.remove(mod)
        restored_skin = _restore_orig_deform_weights(target_mesh)

    if meta:
        arm_obj[SECONDARY_CHAIN_META_PROP] = json.dumps(meta, separators=(",", ":"))
    else:
        for prop in (SECONDARY_CHAIN_META_PROP, SECONDARY_COLLIDER_PROP):
            if prop in arm_obj:
                del arm_obj[prop]
    return {
        "armature": arm_obj.name,
        "target_mesh": target_mesh.name if target_mesh is not None else None,
        "removed_bones": int(removed),
        "restored_original_skin": restored_skin,
    }
