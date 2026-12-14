# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Joint-nudge Refit, 1-click Restore/Revert, and read-only Inspect for Rig & Skinning Transfer."""

import json

import numpy as np
from mathutils import Vector

from . import (
    action_edit_context,
    char_conform_body3d as body3d,
    char_conform_landmarks as lm_mod,
    char_conform_mesh3d as mesh3d,
    char_conform_ops as conform_ops,
    rig_edit,
    rig_transfer_armature as arm_mod,
    rig_transfer_backup as backup_mod,
    rig_transfer_geom as geom_mod,
    rig_transfer_ops as ops_mod,
    rig_transfer_skin as skin_mod,
)
from .cloth_refit_pipeline import _mesh_world_arrays
from .cloth_refit_weights import find_body_armature
from .rig_transfer_spec import (
    RIG_TRANSFER_BACKUP_PROP,
    RIG_TRANSFER_JOINTS_PROP,
    RIG_TRANSFER_PROP,
    RIG_TRANSFER_REFIT_BACKUP_PROP,
    validate_joint_overrides,
)
from .ui_text import rpt_, n_
from .display_text import Text


def _local_to_world(obj, pts):
    mw = np.array(obj.matrix_world, dtype=np.float64)
    return np.asarray(pts, dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3]


def _world_to_local(obj, pts):
    inv = np.array(obj.matrix_world.inverted(), dtype=np.float64)
    return np.asarray(pts, dtype=np.float64) @ inv[:3, :3].T + inv[:3, 3]


def _advect_and_refresh_weights(
    target_obj, arm, tv_c, tt, prev_ov_c, merged_ov_c, auto_c, *,
    smooth_iters=2, max_influences=0, include_fingers=True,
):
    """Locally advect & smooth skin weights near moved joints via inverse displacement + part/digit isolation."""
    deform_bones = [b.name for b in arm.data.bones if b.use_deform]
    if not deform_bones or len(tv_c) < 4:
        return False, None
    cur_w = backup_mod.extract_mesh_weights(target_obj, deform_bones)
    if cur_w.shape[1] == 0:
        return False, None

    # Compute step displacement from previous override pose -> new override pose.
    prev_anchors = {k: prev_ov_c.get(k, auto_c[k]) for k in auto_c if k in prev_ov_c or k in merged_ov_c}
    next_anchors = {k: merged_ov_c.get(k, auto_c[k]) for k in prev_anchors}
    step_disp, _moved_n, _max_d = geom_mod.eval_joint_override_field(tv_c, prev_anchors, next_anchors)
    step_mag = np.linalg.norm(step_disp, axis=1)
    near_mask = step_mag > 2e-4
    if not np.any(near_mask):
        return False, None

    near_idx = np.flatnonzero(near_mask)
    edges = mesh3d.build_mesh_edges(tt)
    tgt_lm_c = lm_mod.extract_mesh_landmarks(tv_c, tt)
    t_parts = body3d.classify_body_parts_and_digits(tv_c, tgt_lm_c)["part_tags"]
    t_digits = geom_mod.detect_hand_digits(tv_c, edges, tgt_lm_c)["digit_ids"] if include_fingers else None

    # Snapshot pre-refit sparse weights on near vertices for lossless LAST_REFIT rollback.
    patch = {}
    for vi in near_idx:
        row = cur_w[vi]
        nz = np.flatnonzero(row > 1e-5)
        if len(nz):
            patch[str(int(vi))] = [[int(c), round(float(row[c]), 5)] for c in nz]

    # Inverse-field advection on target mesh surface (prevents repeated blur compounding).
    bvh_query = ops_mod._build_bvh_with_tri(tv_c, tt)
    q_pts = tv_c[near_idx] - step_disp[near_idx]
    h_pts, _h_nrm, h_tris = bvh_query(q_pts)
    new_w = cur_w.copy()
    for local_i, vi in enumerate(near_idx):
        ti = int(h_tris[local_i])
        if ti < 0 or ti >= len(tt):
            continue
        ia, ib, ic = int(tt[ti, 0]), int(tt[ti, 1]), int(tt[ti, 2])
        tri_v = tv_c[[ia, ib, ic]]
        bary = skin_mod.compute_barycentric_coords(h_pts[local_i:local_i + 1], tri_v[None, 0], tri_v[None, 1], tri_v[None, 2])[0]
        # Respect part & digit boundaries when sampling advected triangle corners.
        w_sum = 0.0
        acc = np.zeros(cur_w.shape[1], dtype=np.float32)
        for ci, cidx in enumerate((ia, ib, ic)):
            if t_parts[cidx] != t_parts[vi]:
                continue
            if t_digits is not None and t_digits[vi] > 0 and t_digits[cidx] > 0 and t_digits[cidx] != t_digits[vi]:
                continue
            bw = float(bary[ci])
            if bw > 1e-6:
                acc += bw * cur_w[cidx]
                w_sum += bw
        if w_sum > 1e-5:
            new_w[vi] = acc / w_sum

    if int(smooth_iters) > 0:
        iso_e, _ = skin_mod.build_part_digit_isolated_edges(edges, t_parts, t_digits, verts=tv_c, tgt_lm=tgt_lm_c)
        new_w = skin_mod.smooth_weights_topology(new_w, iso_e, cloth_mask=near_mask, iterations=int(smooth_iters), lam=0.35)
    new_w = skin_mod.prune_and_normalize_weights(new_w, max_influences=int(max_influences))
    backup_mod.write_target_weights(target_obj, deform_bones, new_w, subset_indices=near_idx)
    return True, {"deform_bones": deform_bones, "verts": patch}


def run_rig_transfer_refit_joints(
    target_obj,
    *,
    armature_obj=None,
    joint_overrides=None,
    symmetry_x=True,
    reproject_weights=True,
    smooth_iters=2,
    view_layer=None,
    stage_context=None,
):
    """Apply nudged joint overrides onto a transferred rig and optionally refresh affected local weights."""
    arm = armature_obj if armature_obj is not None else find_body_armature(target_obj)
    if arm is None or arm.type != "ARMATURE":
        raise ValueError(Text(n_("Target mesh '{name}' has no transferred armature to refit"), name=target_obj.name))

    stored = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_JOINTS_PROP, {})
    if not isinstance(stored, dict):
        stored = {}
    tv, _te, tt = _mesh_world_arrays(target_obj)
    tgt_frame = geom_mod.compute_character_frame(tv, tt)
    tv_c = geom_mod.to_canonical(tv, tgt_frame)

    if isinstance(stored.get("auto_local"), dict) and stored["auto_local"]:
        auto_joints = {k: _local_to_world(target_obj, v).tolist() for k, v in stored["auto_local"].items()}
    else:
        auto_joints = dict(stored.get("auto") or {})
    if not auto_joints:
        tgt_lm_c = lm_mod.extract_mesh_landmarks(tv_c, tt)
        auto_joints, _ = ops_mod.collect_auto_joints(tv_c, tt, mesh3d.build_mesh_edges(tt), tgt_lm_c, frame=tgt_frame)

    if isinstance(stored.get("overrides_local"), dict) and stored["overrides_local"]:
        prev_ov = {k: _local_to_world(target_obj, v).tolist() for k, v in stored["overrides_local"].items()}
    else:
        prev_ov = dict(stored.get("overrides") or {})

    merged_ov = dict(prev_ov)
    had_explicit_reset = False
    if joint_overrides is not None:
        if len(joint_overrides) == 0:
            merged_ov = {}
            had_explicit_reset = True
        else:
            parsed_ov = validate_joint_overrides(joint_overrides, allow_clear=True)
            for k, v in parsed_ov.items():
                if v is None:
                    merged_ov.pop(k, None)
                    had_explicit_reset = True
                else:
                    merged_ov[k] = v

    if not merged_ov and not prev_ov and not had_explicit_reset and not bool(stored.get("dirty", False)):
        raise ValueError(Text(n_("No joint overrides specified; drag joints or pass joint_overrides first")))

    _bones, names, order, _pidx, sym_pairs, cur_h, cur_t, cur_z = ops_mod.collect_armature_arrays(arm, frame=tgt_frame)
    if stored.get("bone_names") == names and len(stored.get("base_heads_local") or ()) == len(names):
        base_h = _local_to_world(target_obj, stored["base_heads_local"])
        base_t = _local_to_world(target_obj, stored["base_tails_local"])
    elif stored.get("bone_names") == names and len(stored.get("base_heads") or ()) == len(names):
        base_h = np.asarray(stored["base_heads"], dtype=np.float64)
        base_t = np.asarray(stored["base_tails"], dtype=np.float64)
    else:
        base_h, base_t = cur_h, cur_t

    if stored.get("bone_names") == names and len(stored.get("base_z_local") or ()) == len(names):
        mw3 = np.array(target_obj.matrix_world.to_3x3(), dtype=np.float64)
        base_z = np.asarray(stored["base_z_local"], dtype=np.float64) @ mw3.T
        base_z /= np.maximum(np.linalg.norm(base_z, axis=1, keepdims=True), 1e-8)
    else:
        base_z = cur_z

    base_h_c, base_t_c = geom_mod.to_canonical(base_h, tgt_frame), geom_mod.to_canonical(base_t, tgt_frame)
    base_z_c = base_z @ tgt_frame["rot"]
    auto_c = {k: geom_mod.to_canonical(v, tgt_frame).tolist() for k, v in auto_joints.items()}
    prev_ov_c = {k: geom_mod.to_canonical(v, tgt_frame).tolist() for k, v in prev_ov.items()}
    merged_ov_c = {k: geom_mod.to_canonical(v, tgt_frame).tolist() for k, v in merged_ov.items()}
    active_sym = sym_pairs if symmetry_x else ()

    if merged_ov_c:
        nh_c, nt_c, ov_diag = geom_mod.apply_joint_overrides_to_bones(
            base_h_c, base_t_c, auto_c, merged_ov_c, symmetry_pairs=active_sym, pivot_x=0.0, min_length=1e-3,
        )
    else:
        nh_c, nt_c = base_h_c.copy(), base_t_c.copy()
        deltas = np.linalg.norm(cur_h - base_h, axis=1)
        ov_diag = {
            "moved_joints": 0,
            "moved_bones": int(np.sum(deltas > 1e-4)),
            "max_delta_mm": round(float(np.max(deltas) * 1000.0), 3) if len(deltas) else 0.0,
        }
    nz_c = geom_mod.compute_parallel_transport_z(base_h_c, base_t_c, nh_c, nt_c, base_z_c, symmetry_pairs=active_sym)
    nh, nt = geom_mod.from_canonical(nh_c, tgt_frame), geom_mod.from_canonical(nt_c, tgt_frame)
    nz_w = nz_c @ tgt_frame["rot"].T

    weights_refreshed, w_patch = (
        _advect_and_refresh_weights(
            target_obj, arm, tv_c, tt, prev_ov_c, merged_ov_c, auto_c,
            smooth_iters=int(smooth_iters),
            max_influences=int(stored.get("max_influences", 0)),
            include_fingers=bool(stored.get("include_fingers", True)),
        ) if reproject_weights else (False, None)
    )
    backup_extra = {
        "prev_overrides": prev_ov,
        "prev_overrides_local": {k: [round(float(c), 6) for c in _world_to_local(target_obj, v)] for k, v in prev_ov.items()},
        "weights_patch": w_patch,
    }
    ops_mod.apply_bone_endpoints(
        arm, nh, nt, names, order, target_z_w=nz_w, stage_context=stage_context,
        save_backup_key=RIG_TRANSFER_REFIT_BACKUP_PROP, save_backup_extra=backup_extra,
    )

    stored["auto"] = auto_joints
    stored["auto_local"] = {k: [round(float(c), 6) for c in _world_to_local(target_obj, v)] for k, v in auto_joints.items()}
    stored["overrides"] = merged_ov
    stored["overrides_local"] = {k: [round(float(c), 6) for c in _world_to_local(target_obj, v)] for k, v in merged_ov.items()}
    stored["base_heads"] = [[round(float(c), 6) for c in row] for row in base_h]
    stored["base_tails"] = [[round(float(c), 6) for c in row] for row in base_t]
    stored["base_heads_local"] = [[round(float(c), 6) for c in row] for row in _world_to_local(target_obj, base_h)]
    stored["base_tails_local"] = [[round(float(c), 6) for c in row] for row in _world_to_local(target_obj, base_t)]
    stored["bone_names"] = names
    stored["dirty"] = False
    target_obj.data[RIG_TRANSFER_JOINTS_PROP] = json.dumps(stored)

    meta = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_PROP, {})
    meta["override_count"] = int(ov_diag["moved_joints"])
    target_obj.data[RIG_TRANSFER_PROP] = json.dumps(meta, sort_keys=True)
    if view_layer is not None:
        view_layer.update()

    return {
        "target": conform_ops.clean_name(target_obj.name),
        "rig_name": conform_ops.clean_name(arm.name),
        "moved_joints": int(ov_diag["moved_joints"]),
        "moved_bones": int(ov_diag["moved_bones"]),
        "max_delta_mm": float(ov_diag["max_delta_mm"]),
        "weights_refreshed": bool(weights_refreshed),
    }


def run_rig_transfer_restore(
    target_obj, *, restore_mode="FULL", scene=None, view_layer=None, armature_obj=None, stage_context=None,
):
    """Restore ``target_obj`` to pre-transfer state (``FULL``) or revert last joint refit (``LAST_REFIT``)."""
    mode_u = str(restore_mode or "FULL").upper()
    arm = armature_obj if armature_obj is not None else find_body_armature(target_obj)

    if mode_u == "LAST_REFIT":
        if arm is None or arm.type != "ARMATURE":
            raise ValueError(Text(n_("No transferred armature found on '{name}'"), name=target_obj.name))
        saved = conform_ops.parse_json_prop(arm.data, RIG_TRANSFER_REFIT_BACKUP_PROP, {})
        if not saved or not isinstance(saved, dict):
            raise ValueError(Text(n_("No joint refit backup found on '{name}'"), name=arm.name))
        bones_map = saved.get("bones") if ("bones" in saved and isinstance(saved.get("bones"), dict)) else saved
        # Extract plain bone name list BEFORE entering Edit Mode (avoids StructRNA invalidation).
        order_names = [b.name for b in sorted(list(arm.data.bones), key=lambda b: len(b.parent_recursive))]
        ctx = action_edit_context._edit_override(stage_context, arm) if stage_context is not None else rig_edit.edit_bones(arm)
        restored_b = 0
        with ctx:
            ebones = arm.data.edit_bones
            for bname in order_names:
                rec, eb = bones_map.get(bname), ebones.get(bname)
                if eb is not None and isinstance(rec, (list, tuple)) and len(rec) >= 2:
                    if eb.use_connect and eb.parent is not None:
                        eb.tail = Vector(rec[1])
                    else:
                        eb.head, eb.tail = Vector(rec[0]), Vector(rec[1])
                    if len(rec) >= 3:
                        eb.roll = float(rec[2])
                    restored_b += 1
        arm_mod.refresh_rest_constraints(arm)

        weights_restored = False
        w_patch = saved.get("weights_patch") if isinstance(saved.get("weights_patch"), dict) else None
        if w_patch and w_patch.get("deform_bones") and w_patch.get("verts"):
            dbones = list(w_patch["deform_bones"])
            cur_w = backup_mod.extract_mesh_weights(target_obj, dbones)
            sub_idx = []
            for vi_s, entries in w_patch["verts"].items():
                vi = int(vi_s)
                if 0 <= vi < len(cur_w):
                    cur_w[vi, :] = 0.0
                    for col, wv in entries:
                        if 0 <= int(col) < cur_w.shape[1]:
                            cur_w[vi, int(col)] = float(wv)
                    sub_idx.append(vi)
            if sub_idx:
                backup_mod.write_target_weights(target_obj, dbones, cur_w, subset_indices=sub_idx)
                weights_restored = True

        prev_ov = saved.get("prev_overrides") if isinstance(saved.get("prev_overrides"), dict) else {}
        prev_ov_loc = saved.get("prev_overrides_local") if isinstance(saved.get("prev_overrides_local"), dict) else {}
        stored = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_JOINTS_PROP, {})
        if isinstance(stored, dict):
            stored["overrides"] = prev_ov
            stored["overrides_local"] = prev_ov_loc
            stored["dirty"] = False
            target_obj.data[RIG_TRANSFER_JOINTS_PROP] = json.dumps(stored)
        meta = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_PROP, {})
        if isinstance(meta, dict) and meta:
            meta["override_count"] = len(prev_ov)
            target_obj.data[RIG_TRANSFER_PROP] = json.dumps(meta, sort_keys=True)
        if RIG_TRANSFER_REFIT_BACKUP_PROP in arm.data:
            del arm.data[RIG_TRANSFER_REFIT_BACKUP_PROP]
        if view_layer is not None:
            view_layer.update()
        return {
            "target": conform_ops.clean_name(target_obj.name),
            "restore_mode": "LAST_REFIT",
            "bones_restored": restored_b,
            "weights_restored": weights_restored,
        }

    backup = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_BACKUP_PROP, {})
    if not backup:
        raise ValueError(Text(n_("No pre-transfer rig backup found on '{name}'"), name=target_obj.name))
    rinfo = backup_mod.restore_target_backup(target_obj, backup, scene=scene, stage_context=stage_context)
    if view_layer is not None:
        view_layer.update()
    return {
        "target": conform_ops.clean_name(target_obj.name),
        "restore_mode": "FULL",
        "restored": True,
        "rig_removed": rinfo["rig_removed"],
        **({"orphaned_rig": rinfo["orphaned_rig"]} if rinfo.get("orphaned_rig") else {}),
    }


def inspect_rig_transfer(target_obj, *, donor_mesh=None, donor_arm=None):
    """Read-only diagnostics for Rig & Skinning Transfer readiness, donor assets, and saved overrides."""
    t_arm = find_body_armature(target_obj)
    meta = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_PROP, {})
    joints = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_JOINTS_PROP, {})
    backup = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_BACKUP_PROP, {})
    out = {
        "target": conform_ops.clean_name(target_obj.name),
        "target_vertices": len(target_obj.data.vertices),
        "target_armature": conform_ops.clean_name(t_arm.name) if t_arm is not None else "",
        "has_transfer_backup": bool(backup),
        "has_refit_backup": bool(t_arm is not None and RIG_TRANSFER_REFIT_BACKUP_PROP in t_arm.data),
        "saved_joint_overrides": len(joints.get("overrides") or {}),
        "dirty_overrides": bool(joints.get("dirty", False)),
        "last_transfer": meta if isinstance(meta, dict) else {},
    }
    if donor_mesh is not None:
        d_arm = donor_arm if donor_arm is not None else find_body_armature(donor_mesh)
        sk = getattr(donor_mesh.data, "shape_keys", None)
        kbs = [kb.name for kb in sk.key_blocks[1:] if kb.name not in ops_mod._INTERNAL_KEYS] if sk is not None else []
        scripted_sk = 0
        if sk is not None and getattr(sk, "animation_data", None):
            scripted_sk = sum(1 for fc in sk.animation_data.drivers if fc.driver.type == "SCRIPTED")
        scripted_arm = 0
        for owner in (d_arm, getattr(d_arm, "data", None)):
            anim = getattr(owner, "animation_data", None)
            if anim is not None and getattr(anim, "drivers", None):
                scripted_arm += sum(1 for fc in anim.drivers if fc.driver.type == "SCRIPTED")
        out.update({
            "donor": conform_ops.clean_name(donor_mesh.name),
            "donor_armature": conform_ops.clean_name(d_arm.name) if d_arm is not None else "",
            "donor_bones": len(d_arm.data.bones) if d_arm is not None else 0,
            "donor_helper_bones": sum(1 for b in d_arm.data.bones if ops_mod.HELPER_BONE_RE.search(b.name)) if d_arm is not None else 0,
            "donor_shape_keys": len(kbs),
            "donor_scripted_key_drivers": int(scripted_sk),
            "donor_scripted_arm_drivers": int(scripted_arm),
        })
    return out
