# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Core Blender execution engine for Rig & Skinning Transfer (donor wrap, rig refit, weights & correctives)."""

import json

import bpy
import numpy as np

from . import (
    char_conform_body3d as body3d,
    char_conform_landmarks as lm_mod,
    char_conform_mesh3d as mesh3d,
    char_conform_ops as conform_ops,
    char_conform_pin_modal as pin_modal,
    char_conform_transfer as xfer,
    rig_transfer_armature as arm_mod,
    rig_transfer_backup as backup_mod,
    rig_transfer_drivers as drv_mod,
    rig_transfer_geom as geom_mod,
    rig_transfer_skin as skin_mod,
    rig_transfer_studio_donor as studio_mod,
)
from .char_conform_spec import MAX_CASCADE_GARMENTS, validate_landmark_pairs
from .cloth_refit_pipeline import _mesh_world_arrays, run_avatar_refit
from .cloth_refit_transaction import restore_garment_full, snapshot_garment_full
from .cloth_refit_weights import find_body_armature
from .rig_transfer_armature import (  # noqa: F401
    HELPER_BONE_RE,
    _INTERNAL_KEYS,
    apply_bone_endpoints,
    build_bvh_with_tri as _build_bvh_with_tri,
    collect_armature_arrays,
    collect_auto_joints,
    make_kdtree_query as _make_kdtree_query,
    mirror_bone_name as _mirror_bone_name,
)
from .rig_transfer_backup import extract_mesh_weights, snapshot_target_state, write_target_weights  # noqa: F401
from .rig_transfer_spec import (
    FINGER_JOINT_NAMES,
    MAX_DONOR_BONES,
    MAX_DONOR_VERTS,
    MAX_TARGET_VERTS,
    RIG_TRANSFER_BACKUP_PROP,
    RIG_TRANSFER_JOINTS_PROP,
    RIG_TRANSFER_PROP,
    validate_joint_overrides,
)
from .ui_text import rpt_, n_
from .display_text import Text

_HELPER_RE = HELPER_BONE_RE


def _check_invertible(obj, label):
    if obj is None or abs(float(obj.matrix_world.determinant())) < 1e-12:
        nm = obj.name if obj is not None else label
        raise ValueError(Text(n_("Object '{name}' has a singular world transform"), name=nm))


def _load_pre_transfer_overrides(target_obj, explicit_overrides):
    if explicit_overrides is not None:
        return validate_joint_overrides(explicit_overrides)
    stored = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_JOINTS_PROP, {})
    if not isinstance(stored, dict):
        return {}
    ov_loc = stored.get("overrides_local")
    if isinstance(ov_loc, dict) and ov_loc:
        mw = np.array(target_obj.matrix_world, dtype=np.float64)
        world_ov = {}
        for k, v in ov_loc.items():
            if isinstance(v, (list, tuple)) and len(v) == 3:
                p = np.asarray(v, dtype=np.float64) @ mw[:3, :3].T + mw[:3, 3]
                world_ov[k] = [float(p[0]), float(p[1]), float(p[2])]
        return validate_joint_overrides(world_ov)
    return validate_joint_overrides(stored.get("overrides"))


def run_rig_transfer(
    target_obj, *, donor_mesh=None, donor_arm=None, use_studio_donor=False, scene=None, view_layer=None,
    collection=None, region="AUTO", custom_pairs=(), joint_overrides=None, transfer_helpers=True,
    transfer_shape_keys=True, include_fingers=True, cross_section_center=True, symmetry_x=True,
    preserve_volume=True, max_influences=0, smooth_iters=2, driver_policy="CONVERT_NATIVE",
    cascade_garments=(), rig_name=None, stiffness=1.0, iterations=4, depsgraph=None,
    identity_map=None, stage_context=None,
):
    """Transfer a donor rig's bones, helpers, weights, corrective shape keys & drivers onto ``target_obj``."""
    _check_invertible(target_obj, "target")
    tv, _te, tt = _mesh_world_arrays(target_obj)
    if len(tv) < 4 or len(tt) < 2:
        raise ValueError(Text(n_("Target mesh '{name}' must contain valid faces"), name=target_obj.name))
    if len(tv) > MAX_TARGET_VERTS:
        raise OverflowError(f"Target mesh vertex count {len(tv)} exceeds limit {MAX_TARGET_VERTS}")
    garments = [go for go in (cascade_garments or ()) if go is not None and go not in (target_obj, donor_mesh)]
    if len(garments) > MAX_CASCADE_GARMENTS:
        raise ValueError(Text(n_("At most {n} cascade garments are supported"), n=MAX_CASCADE_GARMENTS))
    for go in garments:
        if go.type != "MESH" or len(go.data.polygons) < 1:
            raise ValueError(Text(n_("Cascade garment '{name}' must be a valid mesh"), name=go.name))
    tgt_edges = mesh3d.build_mesh_edges(tt)
    target_col = collection or (stage_context.collection if stage_context is not None else (
        target_obj.users_collection[0] if target_obj.users_collection else scene.collection
    ))

    temp_donor_objs = []
    if use_studio_donor or donor_mesh is None:
        if not use_studio_donor and donor_mesh is None:
            raise ValueError(Text(n_("Select a rigged donor mesh or enable Studio Donor")))
        t_loc = (float(np.median(tv[:, 0])), float(np.median(tv[:, 1])), float(tv[:, 2].min()))
        donor_mesh, donor_arm, _sinfo = studio_mod.build_studio_donor(
            target_col, mesh_name="_Angelo_Tmp_StudioDonor", rig_name="_Angelo_Tmp_StudioRig",
            target_height=max(float(np.ptp(tv[:, 2])), 0.4), location=t_loc, stage_context=stage_context,
        )
        temp_donor_objs = [donor_mesh, donor_arm]
    else:
        donor_arm = donor_arm if donor_arm is not None else find_body_armature(donor_mesh)
        if donor_arm is None or donor_arm.type != "ARMATURE":
            raise ValueError(Text(n_("Donor mesh '{name}' has no bound armature"), name=donor_mesh.name))

    cloned_arm = None
    prev_backup = conform_ops.parse_json_prop(target_obj.data, RIG_TRANSFER_BACKUP_PROP, {})
    backup_snap = prev_backup if (isinstance(prev_backup, dict) and prev_backup) else backup_mod.snapshot_target_state(target_obj)
    prev_rig = backup_mod.resolve_transferred_rig(target_obj, prev_backup, scene=scene) if (
        stage_context is None and isinstance(prev_backup, dict) and prev_backup
    ) else None
    mutated = False
    try:
        _check_invertible(donor_mesh, "donor_mesh")
        _check_invertible(donor_arm, "donor_armature")
        if len(donor_arm.data.bones) > MAX_DONOR_BONES:
            raise OverflowError(f"Donor armature bone count {len(donor_arm.data.bones)} exceeds limit {MAX_DONOR_BONES}")
        dv, _de, dt = _mesh_world_arrays(donor_mesh)
        if len(dv) < 4 or len(dt) < 2:
            raise ValueError(Text(n_("Donor mesh '{name}' must contain valid faces"), name=donor_mesh.name))
        if len(dv) > MAX_DONOR_VERTS:
            raise OverflowError(f"Donor mesh vertex count {len(dv)} exceeds limit {MAX_DONOR_VERTS}")
        donor_edges = mesh3d.build_mesh_edges(dt)

        # Unified canonical -Y-facing character frame (eliminates yaw/180-deg facing collapse).
        tgt_frame = geom_mod.compute_character_frame(tv, tt, region=region)
        donor_frame = geom_mod.compute_character_frame(dv, dt, region=region)
        tv_c = geom_mod.to_canonical(tv, tgt_frame)
        dv_c = geom_mod.to_canonical(dv, donor_frame)
        tgt_lm_c = lm_mod.extract_mesh_landmarks(tv_c, tt, region=region)
        donor_lm_c = lm_mod.extract_mesh_landmarks(dv_c, dt, region=region)

        clean_overrides = _load_pre_transfer_overrides(target_obj, joint_overrides)
        ov_c = {k: geom_mod.to_canonical(v, tgt_frame).tolist() for k, v in clean_overrides.items()}
        finger_ov_c = {k: v for k, v in ov_c.items() if k in FINGER_JOINT_NAMES}
        auto_joints_w, tgt_digits = collect_auto_joints(
            tv_c, tt, tgt_edges, tgt_lm_c, include_fingers=include_fingers, frame=tgt_frame, override_tips=finger_ov_c or None,
        )
        auto_joints_c = {k: geom_mod.to_canonical(v, tgt_frame).tolist() for k, v in auto_joints_w.items()}
        donor_digits = geom_mod.detect_hand_digits(dv_c, donor_edges, donor_lm_c) if include_fingers else {
            "points": {}, "sources": {}, "digit_ids": np.zeros(len(dv), dtype=np.int8), "isolated_sides": set(),
        }

        raw_pins = (pin_modal.load_pins(donor_mesh.data) if not temp_donor_objs else []) + list(custom_pairs or ())
        canon_pins = [
            {
                "name": p["name"],
                "source": geom_mod.to_canonical(p["source"], donor_frame).tolist(),
                "target": geom_mod.to_canonical(p["target"], tgt_frame).tolist(),
                "weight": p.get("weight", 1.0),
            }
            for p in validate_landmark_pairs(raw_pins)
        ]
        digit_pairs = geom_mod.build_digit_landmark_pairs(donor_digits, tgt_digits) if include_fingers else []
        merged_pairs = validate_landmark_pairs(canon_pins + digit_pairs)

        wrapped_dv_c, wrap_rep = mesh3d.conform_mesh_3d(
            dv_c, dt, tv_c, tt, region=region, custom_pairs=merged_pairs, symmetry_x=symmetry_x,
            preserve_loops=True, stiffness=float(stiffness), iterations=int(iterations),
            nearest_query=conform_ops._make_bvh_nearest_query(tv_c, tt),
            src_query_builder=(lambda v, t: conform_ops._make_bvh_nearest_query(v, t, with_tri=True)),
        )
        wrapped_dv = geom_mod.from_canonical(wrapped_dv_c, tgt_frame)
        field_c = xfer.build_deformation_field(dv_c, wrapped_dv_c, max_anchors=256)
        target_origin = (float(tgt_frame["origin"][0]), float(tgt_frame["origin"][1]), float(tgt_frame["origin"][2]))

        d_bones, d_names, _do, _dp, _ds, d_oh, d_ot, d_oz = collect_armature_arrays(donor_arm, frame=donor_frame)
        donor_by_name = {n: i for i, n in enumerate(d_names)}
        donor_local_lens = {b.name: max(float((b.tail_local - b.head_local).length), 1e-6) for b in d_bones}
        all_donor_deform = [b.name for b in d_bones if b.use_deform]
        donor_w_all = backup_mod.extract_mesh_weights(donor_mesh, all_donor_deform)
        if donor_w_all.shape[1] > 0 and float(np.max(donor_w_all)) <= 1e-6:
            raise ValueError(Text(n_("Donor mesh '{name}' has no skin weights matching its armature bones"), name=donor_mesh.name))

        mutated = True
        cloned_arm, rm_merge = arm_mod.clone_armature(
            donor_arm, donor_mesh, target_obj, target_col, target_origin,
            rig_name=rig_name, transfer_helpers=transfer_helpers, stage_context=stage_context,
        )
        if stage_context is not None and cloned_arm.name not in target_col.objects:
            target_col.objects.link(cloned_arm)
        c_bones, names, order, parent_idx, sym_pairs, _ch, _ct, _cx = collect_armature_arrays(cloned_arm, frame=donor_frame)
        oh = np.array([d_oh[donor_by_name[n]] for n in names], dtype=np.float64)
        ot = np.array([d_ot[donor_by_name[n]] for n in names], dtype=np.float64)
        oz_w = np.array([d_oz[donor_by_name[n]] for n in names], dtype=np.float64)
        oh_c, ot_c = geom_mod.to_canonical(oh, donor_frame), geom_mod.to_canonical(ot, donor_frame)
        oz_c = oz_w @ donor_frame["rot"]

        active_sym = sym_pairs if symmetry_x else ()
        nh_c, nt_c = xfer.compute_refit_bone_endpoints(
            oh_c, ot_c, field_c, symmetry_pairs=active_sym, pivot_x=0.0, min_length=1e-3,
            src_verts=dv_c, dst_verts=wrapped_dv_c,
        )
        nh_c, nt_c = arm_mod.protect_external_and_root_bones(
            names, c_bones, oh_c, ot_c, nh_c, nt_c, dv_c, tv_c, arm_mod.make_kdtree_query(dv_c),
        )
        t_parts_c = body3d.classify_body_parts_and_digits(tv_c, tgt_lm_c)["part_tags"]
        cs_diag = {"joints_centered": 0, "mean_shift_mm": 0.0}
        if cross_section_center:
            nh_c, nt_c, cs_diag = geom_mod.center_joint_pivots_cross_section(
                nh_c, nt_c, parent_idx, tv_c, tgt_lm_c,
                symmetry_pairs=active_sym, pivot_x=0.0, min_length=1e-3, part_tags=t_parts_c, bone_names=names,
            )
        if symmetry_x:
            nh_c, nt_c = geom_mod.enforce_bone_symmetry(nh_c, nt_c, sym_pairs, names=names, pivot_x=0.0)
        base_h_c, base_t_c = nh_c.copy(), nt_c.copy()
        ov_diag = {"moved_joints": 0, "max_delta_mm": 0.0, "moved_bones": 0}
        if ov_c:
            nh_c, nt_c, ov_diag = geom_mod.apply_joint_overrides_to_bones(
                base_h_c, base_t_c, auto_joints_c, ov_c, symmetry_pairs=active_sym, pivot_x=0.0, min_length=1e-3,
            )
        nz_c = geom_mod.compute_parallel_transport_z(oh_c, ot_c, nh_c, nt_c, oz_c, symmetry_pairs=active_sym)
        nh, nt = geom_mod.from_canonical(nh_c, tgt_frame), geom_mod.from_canonical(nt_c, tgt_frame)
        base_h, base_t = geom_mod.from_canonical(base_h_c, tgt_frame), geom_mod.from_canonical(base_t_c, tgt_frame)
        nz_w = nz_c @ tgt_frame["rot"].T
        d_lens = np.array([donor_local_lens[n] for n in names], dtype=np.float64)
        bone_metric_scale = float(np.clip(np.median(np.linalg.norm(nt - nh, axis=1) / np.maximum(d_lens, 1e-6)), 1e-4, 1e4)) if len(names) else 1.0
        world_scale_ratio = float(np.clip(max(float(np.ptp(tv_c[:, 2])), 0.1) / max(float(np.ptp(dv_c[:, 2])), 0.1), 0.05, 20.0))

        apply_bone_endpoints(
            cloned_arm, nh, nt, names, order, target_z_w=nz_w, bone_metric_scale=bone_metric_scale,
            stage_context=stage_context, save_backup_key=None,
        )
        con_rep = drv_mod.retarget_armature_constraints_and_drivers(
            cloned_arm, donor_arm, target_obj, donor_mesh=donor_mesh, driver_policy=driver_policy,
            scale_ratio=bone_metric_scale,
        )

        deform_bones = [b.name for b in cloned_arm.data.bones if b.use_deform]
        all_idx, surv_idx = {bn: i for i, bn in enumerate(all_donor_deform)}, {bn: i for i, bn in enumerate(deform_bones)}
        donor_w = np.zeros((len(dv), len(deform_bones)), dtype=np.float32)
        for bn, col in surv_idx.items():
            if bn in all_idx:
                donor_w[:, col] = donor_w_all[:, all_idx[bn]]
        for rm_b, anc_b in rm_merge.items():
            if rm_b in all_idx and anc_b in surv_idx:
                donor_w[:, surv_idx[anc_b]] += donor_w_all[:, all_idx[rm_b]]
        if rm_merge and donor_w.shape[1]:
            rs = np.sum(donor_w, axis=1, keepdims=True)
            donor_w = np.where(rs > 1e-8, donor_w / np.maximum(rs, 1e-8), donor_w)

        hit_pts_c, hit_nrms_c, hit_tris = arm_mod.build_bvh_with_tri(wrapped_dv_c, dt)(tv_c)
        hit_pts = geom_mod.from_canonical(hit_pts_c, tgt_frame)
        wrapped_lm_c = lm_mod.extract_mesh_landmarks(wrapped_dv_c, dt, region=region)
        final_w, conf_mask, w_diag = skin_mod.transfer_weights_masked(
            tv_c, tt, tgt_edges, wrapped_dv_c, dt, donor_w, hit_tris, hit_pts_c, hit_nrms_c,
            tgt_lm=tgt_lm_c, donor_lm=wrapped_lm_c,
            tgt_digits=tgt_digits["digit_ids"] if include_fingers else None,
            donor_digits=donor_digits["digit_ids"] if include_fingers else None,
            max_influences=int(max_influences), smooth_iters=int(smooth_iters),
            preserve_rigid_islands=True, make_kdtree_query=arm_mod.make_kdtree_query,
        )
        groups_written = backup_mod.write_target_weights(target_obj, deform_bones, final_w)
        added_mod_name = backup_mod.bind_target_to_armature(
            target_obj, cloned_arm, preserve_volume=preserve_volume, set_parent=(stage_context is None),
        )

        keys_transferred, key_max_mms, drv_rep, rbf_count = (
            arm_mod.transfer_shape_keys(
                donor_mesh, donor_arm, target_obj, cloned_arm, dv, wrapped_dv, dt, donor_edges, tv, tgt_edges,
                hit_tris, hit_pts, conf_mask, tgt_lm_c, t_parts_c, tgt_digits,
                include_fingers=include_fingers, driver_policy=driver_policy, scale_ratio=world_scale_ratio,
                stage_context=stage_context,
            ) if transfer_shape_keys else ([], [], {"drivers_rebound": 0, "drivers_converted": 0, "skipped_scripted_drivers": []}, 0)
        )
        drv_mod.assert_no_scripted_drivers(
            cloned_arm, cloned_arm.data, target_obj, target_obj.data, getattr(target_obj.data, "shape_keys", None),
        )

        garments_done = []
        g_snaps = [(go, snapshot_garment_full(go)) for go in garments]
        try:
            for go in garments:
                run_avatar_refit(go, target_obj, armature_obj=cloned_arm, depsgraph=depsgraph, identity_map=identity_map, stage_context=stage_context)
                garments_done.append(conform_ops.clean_name(go.name))
        except Exception:
            for go, gsnap in g_snaps:
                restore_garment_full(go, gsnap)
            raise

        if prev_rig is not None and prev_rig is not cloned_arm and prev_rig.type == "ARMATURE":
            old_ad = prev_rig.data
            bpy.data.objects.remove(prev_rig, do_unlink=True)
            if old_ad is not None and old_ad.users == 0:
                bpy.data.armatures.remove(old_ad)

        inv_t = np.array(target_obj.matrix_world.inverted(), dtype=np.float64)
        to_loc = lambda a: np.asarray(a, dtype=np.float64) @ inv_t[:3, :3].T + inv_t[:3, 3]
        base_z_loc = nz_w @ inv_t[:3, :3].T
        base_z_loc /= np.maximum(np.linalg.norm(base_z_loc, axis=1, keepdims=True), 1e-8)
        helper_n = sum(1 for b in cloned_arm.data.bones if HELPER_BONE_RE.search(b.name))
        meta = {
            "target": conform_ops.clean_name(target_obj.name),
            "donor": "Angelo_Studio_Donor" if temp_donor_objs else conform_ops.clean_name(donor_mesh.name),
            "rig_name": conform_ops.clean_name(cloned_arm.name),
            "used_studio_donor": bool(temp_donor_objs),
            "bone_count": len(cloned_arm.data.bones),
            "helper_bone_count": int(helper_n),
            "groups_written": int(groups_written),
            "shape_keys_transferred": len(keys_transferred),
            "shape_key_names": keys_transferred,
            "drivers_rebound": int(drv_rep["drivers_rebound"]),
            "drivers_converted": int(drv_rep["drivers_converted"]),
            "rbf_entries_cloned": int(rbf_count),
            "skipped_scripted_drivers": list(drv_rep["skipped_scripted_drivers"]) + list(con_rep["skipped_bone_scripted_drivers"]),
            "mean_wrap_mm": float(wrap_rep.get("mean_surface_mm", 0.0)),
            "p95_wrap_mm": float(wrap_rep.get("p95_surface_mm", 0.0)),
            "min_iou": float(wrap_rep.get("min_iou_after", 0.0)),
            "masked_verts_pct": float(w_diag.get("masked_pct", 0.0)),
            "unweighted_count": int(w_diag.get("unweighted_count", 0)),
            "joints_centered": int(cs_diag.get("joints_centered", 0)),
            "finger_landmarks_found": sum(1 for v in tgt_digits.get("sources", {}).values() if v == "FOUND"),
            "override_count": int(ov_diag.get("moved_joints", 0)),
            "garments_refit": garments_done,
            "created_shape_keys": keys_transferred,
        }
        backup_snap = dict(backup_snap)
        backup_snap["created_rig_name"] = cloned_arm.name
        backup_snap["created_rig_uid"] = int(getattr(cloned_arm, "session_uid", 0))
        backup_snap["added_modifier_name"] = added_mod_name
        backup_snap["created_shape_keys"] = list(dict.fromkeys(list(backup_snap.get("created_shape_keys") or ()) + list(keys_transferred)))
        target_obj.data[RIG_TRANSFER_PROP] = json.dumps(meta, sort_keys=True)
        target_obj.data[RIG_TRANSFER_BACKUP_PROP] = json.dumps(backup_snap)
        target_obj.data[RIG_TRANSFER_JOINTS_PROP] = json.dumps({
            "auto": auto_joints_w,
            "auto_local": {k: [round(float(c), 6) for c in to_loc(v)] for k, v in auto_joints_w.items()},
            "overrides": clean_overrides,
            "overrides_local": {k: [round(float(c), 6) for c in to_loc(v)] for k, v in clean_overrides.items()},
            "base_heads": [[round(float(c), 6) for c in row] for row in base_h],
            "base_tails": [[round(float(c), 6) for c in row] for row in base_t],
            "base_heads_local": [[round(float(c), 6) for c in row] for row in to_loc(base_h)],
            "base_tails_local": [[round(float(c), 6) for c in row] for row in to_loc(base_t)],
            "base_z_local": [[round(float(c), 6) for c in row] for row in base_z_loc],
            "bone_names": names,
            "max_influences": int(max_influences),
            "include_fingers": bool(include_fingers),
            "dirty": False,
        })
        _cleanup_temp_donors(temp_donor_objs, stage_context)
        if view_layer is not None:
            view_layer.update()
        return cloned_arm, {**meta, **con_rep, "weight_diagnostics": w_diag, "cross_section": cs_diag, "key_max_mms": key_max_mms}
    except Exception:
        if stage_context is None and mutated:
            if cloned_arm is not None:
                ad = cloned_arm.data
                try:
                    bpy.data.objects.remove(cloned_arm, do_unlink=True)
                    if ad is not None and ad.users == 0:
                        bpy.data.armatures.remove(ad)
                except Exception:
                    pass
            try:
                backup_mod.restore_target_backup(target_obj, backup_snap, scene=scene, remove_rig=False)
            except Exception:
                pass
        raise
    finally:
        _cleanup_temp_donors(temp_donor_objs, stage_context)


def _cleanup_temp_donors(temp_donor_objs, stage_context):
    for tmp_obj in list(temp_donor_objs):
        data = tmp_obj.data
        sk_tmp = getattr(data, "shape_keys", None)
        if stage_context is not None:
            stage_context.untrack_id(tmp_obj)
            if sk_tmp is not None:
                stage_context.untrack_id(sk_tmp)
            if data is not None:
                stage_context.untrack_id(data)
        bpy.data.objects.remove(tmp_obj, do_unlink=True)
        if data is not None and data.users == 0:
            if isinstance(data, bpy.types.Armature):
                bpy.data.armatures.remove(data)
            elif isinstance(data, bpy.types.Mesh):
                bpy.data.meshes.remove(data)
    temp_donor_objs.clear()
