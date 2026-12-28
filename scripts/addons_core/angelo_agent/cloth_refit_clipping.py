# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic multi-pose movement-clipping detection and automatic repair for refitted garments.

Sweeps a yaw-invariant pose battery (plus optional frame range) with once-per-sweep MASK muting,
temporary IK constraint muting + pose verification, dirty-pose iteration pruning, unilateral L/R
non-stacking corrective Shape Keys, and exact visible + physical penetration reporting.
"""

from .cloth_body_eval import eval_body_rest_world, find_body_armature, mesh_world_arrays_fast
from .cloth_clipping_skin import (
    build_topo_stack_base_binding, garment_extra_deform_modifiers, garment_uses_dual_quaternion,
    open_border_verts as _open_border_verts, scatter_eval_push_to_base,
)
from .cloth_pose_eval import measure_pose_with_inner_layers
from .cloth_refit_align import detect_rigid_islands, infer_body_frame
from .cloth_refit_correctives import (
    CorrectiveHistory, _create_corrective_shape_key, create_pose_corrective_keys,  # noqa: F401
    contact_fractions, pending_samples, sample_driver_angles,
)
from .cloth_refit_mask import active_mask_specs
from .cloth_refit_poses import (
    apply_pose_definition_full, armature_bones_world, close_world_surface, eval_garment_world,
    eval_world_surface, muted_body_masks, muted_pose_constraints, restore_pose,
    smooth_rest_delta as _smooth_rest_delta, snapshot_pose, update_covered_body_mask,
    verify_pose_applied, world_push_to_rest_local,  # noqa: F401
)
from .cloth_refit_rollback import (
    restore_garment_geom, restore_mask_group_and_mod, snapshot_garment_geom, snapshot_mask_group_and_mod,
)
from .cloth_refit_spec import (
    MAX_BODY_VERTS, MAX_GARMENT_VERTS, POSE_PROFILES, mask_group_name, mask_modifier_name,
)
from .cloth_refit_state import (
    add_rest_delta_to_garment as _add_rest_delta_to_garment, check_armature_rest_matrices,
    check_invertible_matrix, check_mask_modifier_slot, check_mesh_finite_coords,
    effective_garment_local_coords, first_topology_modifier, is_garment_skinned_to_armature,
)
from .cloth_shoulder_drape import initial_drape, mobile_cloth
from .cloth_sleeve_contact import refine_sleeve_contacts
from .cloth_visibility_math import classify_body_vertex_regions, regions_for_hit_tris


def _sweep_poses(
    scene, view_layer, body_obj, garment_obj, arm, body_frame, pose_list, frame_list,
    saved, clearance_m, *, need_deltas=True, rest_pose_mats=None, g_world_rest=None,
    g_edges=None, topo_binding=None, inner_garments=(), layer_gap_m=0.0025,
    drape_mask=None, body_vert_regions=None,
):
    """Evaluate visible + physical clipping across poses/frames (muting MASK drivers ONCE per sweep)."""
    import numpy as np

    saved_pose, bone_roles, orient = saved[0], body_frame.bone_roles, getattr(body_frame, "orient", None)
    n_g = len(garment_obj.data.vertices)
    union_clipped, phys_union = np.zeros(n_g, dtype=bool), np.zeros(n_g, dtype=bool)
    worst_pose, worst_pen_m, phys_worst_pen_m = "rest", 0.0, 0.0
    pose_results, all_hit_body_verts, unverified_poses = [], set(), []
    all_topo_matches, topo_mismatch_garment = True, False

    with muted_body_masks(body_obj, view_layer.depsgraph) as mask_specs:
        def _eval_one(label, bone_name=None, q_local=None, role_quats=None):
            nonlocal worst_pose, worst_pen_m, phys_worst_pen_m, all_topo_matches, topo_mismatch_garment
            view_layer.update()
            pose_applied = True
            if bone_name is not None and rest_pose_mats is not None:
                pose_applied = bool(verify_pose_applied(arm, bone_name, rest_pose_mats, q_local))
                if not pose_applied:
                    unverified_poses.append(label)
            depsgraph = view_layer.depsgraph
            surf = eval_world_surface(body_obj, depsgraph, mask_specs=mask_specs)
            try:
                if not surf["topo_ok"]:
                    all_topo_matches = False
                gv, gt = eval_garment_world(garment_obj, depsgraph)
                c_cnt, mp, pd, pw, hit_tris = measure_pose_with_inner_layers(
                    surf, gv, gt, clearance_m, inner_garments=inner_garments, depsgraph=depsgraph,
                    layer_gap_m=layer_gap_m, use_visible_bvh=True,
                )
                if surf["hidden_tris"]:
                    p_cnt, p_mp, p_pd, _ppw, _pht = measure_pose_with_inner_layers(
                        surf, gv, gt, clearance_m, inner_garments=inner_garments, depsgraph=depsgraph,
                        layer_gap_m=layer_gap_m, use_visible_bvh=False,
                    )
                else:
                    p_cnt, p_mp, p_pd = c_cnt, mp, pd
                if len(gv) != n_g:
                    if topo_binding is not None and len(gv) == topo_binding.eval_vert_count:
                        rest_delta = (
                            world_push_to_rest_local(garment_obj, arm, scatter_eval_push_to_base(topo_binding, pw))
                            if (need_deltas and np.any(pw)) else None
                        )
                    else:
                        topo_mismatch_garment, rest_delta = True, None
                else:
                    np.logical_or(union_clipped, pd > 1e-4, out=union_clipped)
                    np.logical_or(phys_union, p_pd > 1e-4, out=phys_union)
                    rest_delta = (
                        world_push_to_rest_local(
                            garment_obj, arm, pw, rest_world=g_world_rest, eval_world=gv, edges=g_edges,
                        ) if (need_deltas and np.any(pw)) else None
                    )
                drape = None
                if drape_mask is not None and len(gv) == n_g and not surf["hidden_tris"]:
                    proposal = initial_drape(
                        garment_obj, arm, body_frame, label, role_quats, surf, g_world_rest,
                        gv, gt, g_edges, drape_mask, clearance_m, inner_garments, c_cnt or mp,
                    )
                    if proposal is not None:
                        drape = world_push_to_rest_local(garment_obj, arm, proposal)
                bt = surf["tris_np"]
                if surf["topo_ok"]:
                    for ti in hit_tris:
                        if 0 <= ti < len(bt):
                            all_hit_body_verts.update((int(bt[ti, 0]), int(bt[ti, 1]), int(bt[ti, 2])))
                regions = (
                    regions_for_hit_tris(
                        hit_tris, bt, body_vert_regions if surf["topo_ok"] else None,
                        fallback_points=(gv[pd > 1e-4] if (c_cnt > 0 and len(gv) == len(pd)) else None),
                        body_frame=body_frame,
                    ) if (hit_tris or c_cnt > 0) else []
                )
                if mp > worst_pen_m:
                    worst_pen_m, worst_pose = mp, label
                phys_worst_pen_m = max(phys_worst_pen_m, p_mp)
                pose_results.append({
                    "pose": label, "clipped_verts": c_cnt, "max_penetration_mm": round(mp * 1000.0, 3),
                    # Balance count with total depth and the worst (possibly face-only) hit in mm.
                    "contact_loss": c_cnt + 1000.0 * (float(np.sum(pd)) + mp),
                    "physical_clipped_verts": p_cnt, "physical_max_penetration_mm": round(p_mp * 1000.0, 3),
                    "bone_name": bone_name, "q_local": q_local, "role_quats": role_quats or {},
                    "fraction": contact_fractions(pd, pw) if c_cnt and need_deltas and len(pd) == n_g else None,
                    "rest_delta": rest_delta, "drape": drape, "regions": regions, "applied": pose_applied,
                })
            finally:
                close_world_surface(surf)

        restore_pose(arm, None, (saved_pose, None))
        _eval_one("rest")

        if arm is not None and pose_list:
            for pid in pose_list:
                bname, qloc, rquats = apply_pose_definition_full(arm, bone_roles, pid, saved_pose, orient=orient)
                if bname is not None:
                    _eval_one(pid, bname, qloc, rquats)
            restore_pose(arm, None, (saved_pose, None))

        if scene is not None and frame_list:
            for fr in frame_list:
                scene.frame_set(int(fr))
                _eval_one("frame_%d" % int(fr))
            restore_pose(arm, scene, saved, restore_frame=True)

    total_clipped = int(np.count_nonzero(union_clipped))
    if total_clipped == 0 and pose_results:
        total_clipped = max(r["clipped_verts"] for r in pose_results)
    phys_clipped = int(np.count_nonzero(phys_union))
    if phys_clipped == 0 and pose_results:
        phys_clipped = max(r["physical_clipped_verts"] for r in pose_results)
    return {
        "clipped": total_clipped, "max_mm": round(worst_pen_m * 1000.0, 3), "worst": worst_pose,
        "phys_clipped": phys_clipped, "phys_max_mm": round(phys_worst_pen_m * 1000.0, 3),
        "results": pose_results, "hit_body": all_hit_body_verts, "topo_ok": all_topo_matches,
        "unverified_poses": unverified_poses, "topo_mismatch_garment": topo_mismatch_garment,
    }


def detect_and_fix_clipping(
    scene, view_layer, body_obj, garment_obj, armature_obj=None, *,
    pose_profile="STANDARD", frame_start=None, frame_end=None, frame_step=5,
    fix_mode="HYBRID", clearance_mm=3.0, max_iterations=6,
    create_corrective_keys=False, mask_covered_body=False, mask_group=None,
    mask_modifier=None, preserve_rigid_islands=True, scan_only=False,
    stage_context=None, inner_garments=(), layer_gap_mm=2.5,
):
    """Evaluate multi-pose movement clipping and optionally fix it, returning an exact quantitative receipt."""
    import numpy as np

    if len(garment_obj.data.vertices) > MAX_GARMENT_VERTS:
        raise OverflowError("Garment vertex count exceeds the %d vertex limit" % MAX_GARMENT_VERTS)
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise OverflowError("Target body vertex count exceeds the %d vertex limit" % MAX_BODY_VERTS)
    if len(garment_obj.data.vertices) < 3 or len(body_obj.data.vertices) < 4:
        raise ValueError("Garment and body meshes must contain valid geometry")
    if len(body_obj.data.polygons) == 0:
        raise ValueError("Target body mesh must contain faces to measure clipping")

    arm = armature_obj or find_body_armature(body_obj)
    for obj in (garment_obj, body_obj):
        check_mesh_finite_coords(obj.data, obj.name)
        check_invertible_matrix(obj.matrix_world, obj.name)
    check_armature_rest_matrices(arm, garment_obj)

    eff_mask_group = mask_group_name(garment_obj.name, mask_group)
    eff_mask_mod = mask_modifier_name(mask_modifier, garment_name=garment_obj.name)
    use_mask = (not scan_only) and (fix_mode == "BODY_MASK" or bool(mask_covered_body))
    use_rest_push = (not scan_only) and fix_mode in ("REST_PUSH", "HYBRID")
    use_corrective = (not scan_only) and (fix_mode == "CORRECTIVE_KEYS" or bool(create_corrective_keys))

    if use_mask:
        check_mask_modifier_slot(body_obj, eff_mask_mod)
        topo_mod = first_topology_modifier(body_obj)
        if topo_mod is not None:
            raise ValueError(
                "Cannot write base-mesh body mask while topology-changing modifier '%s' is active on '%s'"
                % (topo_mod.name, body_obj.name)
            )
    if (use_rest_push or use_corrective) and arm is not None:
        if not is_garment_skinned_to_armature(garment_obj, arm):
            raise ValueError(
                "Cannot run posed clipping repair on unskinned garment '%s': transfer weights to '%s' first"
                % (garment_obj.name, arm.name)
            )

    b_world, _be, _bt, _bs = eval_body_rest_world(body_obj)
    arm_bones = armature_bones_world(arm)
    body_frame = infer_body_frame(b_world, arm_bones)
    body_vert_regions = classify_body_vertex_regions(b_world, body_frame, bones=arm_bones)
    pose_list = list(POSE_PROFILES.get(pose_profile, POSE_PROFILES["STANDARD"]))
    frame_list = (
        list(range(int(frame_start), int(frame_end) + 1, max(1, int(frame_step))))
        if (frame_start is not None and frame_end is not None) else []
    )

    g_local = effective_garment_local_coords(garment_obj)
    g_world_rest, g_edges, g_tris = mesh_world_arrays_fast(garment_obj, local_override=g_local)
    cloth_mask, rigid_islands = (
        detect_rigid_islands(g_local, g_edges) if preserve_rigid_islands else (np.ones(len(g_local), dtype=bool), [])
    )
    clearance_m = max(0.0005, float(clearance_mm) * 0.001)
    has_extra_deform = bool(garment_extra_deform_modifiers(garment_obj))
    use_dq = garment_uses_dual_quaternion(garment_obj, arm)
    skinning_mode = "MODIFIER_STACK" if has_extra_deform else ("DUAL_QUATERNION" if use_dq else "LINEAR_BLEND")
    topo_binding = None
    # Convert world-space step cap into garment local space so scaled FBX garments aren't under-capped.
    g_scale = max(float(np.mean(np.linalg.norm(np.array(garment_obj.matrix_world.to_3x3(), dtype=np.float64), axis=0))), 1e-4)
    border_v = _open_border_verts(garment_obj)
    saved = snapshot_pose(arm, scene)
    init_geom_snap = None if scan_only else snapshot_garment_geom(garment_obj)
    init_mask_snap = snapshot_mask_group_and_mod(body_obj, eff_mask_group, eff_mask_mod) if use_mask else None

    corrective_created, driver_registry = [], {}
    masked_n, iters_run, repair_skipped_reason = 0, 0, None
    target_bones = set(body_frame.bone_roles.values())

    try:
        with muted_pose_constraints(arm, target_bones):
            restore_pose(arm, None, (saved[0], None))
            view_layer.update()
            rest_pose_mats = (
                {pb.name: pb.matrix.to_3x3().copy() for pb in arm.pose.bones if pb.name in target_bones}
                if (arm is not None and arm.pose is not None) else {}
            )
            gv_rest_eval, _gt_rest_eval = eval_garment_world(garment_obj, view_layer.depsgraph)
            if len(gv_rest_eval) != len(garment_obj.data.vertices) and len(gv_rest_eval) > 0 and len(g_tris) > 0:
                m_axes = [False, False, False]
                for mod in getattr(garment_obj, "modifiers", ()):
                    if mod.type == "MIRROR" and getattr(mod, "show_viewport", True):
                        for ax in range(3):
                            m_axes[ax] = m_axes[ax] or bool(mod.use_axis[ax])
                topo_binding = build_topo_stack_base_binding(g_world_rest, g_tris, gv_rest_eval, mirror_axes=tuple(m_axes))
                skinning_mode = "MODIFIER_STACK"

            inner_list = tuple(o for o in (inner_garments or ()) if o is not None and o != garment_obj)
            sw_kw = {
                "rest_pose_mats": rest_pose_mats, "g_world_rest": g_world_rest, "g_edges": g_edges,
                "topo_binding": topo_binding, "inner_garments": inner_list,
                "layer_gap_m": max(0.0005, float(layer_gap_mm) * 0.001),
                "body_vert_regions": body_vert_regions,
            }
            drape_mask = None
            if (not scan_only and fix_mode in ("HYBRID", "CORRECTIVE_KEYS")
                    and not has_extra_deform and topo_binding is None):
                drape_mask = mobile_cloth(garment_obj, cloth_mask, border_v)
            sw0 = _sweep_poses(
                scene, view_layer, body_obj, garment_obj, arm, body_frame,
                pose_list, frame_list, saved, clearance_m, need_deltas=(not scan_only), drape_mask=drape_mask, **sw_kw,
            )
            pre_clipped, pre_max_mm, worst_pose = sw0["clipped"], sw0["max_mm"], sw0["worst"]
            cur_sw = sw0
            if sw0["topo_mismatch_garment"] and (not scan_only) and (use_rest_push or use_corrective):
                g_tmod = first_topology_modifier(garment_obj)
                mname = g_tmod.name if g_tmod is not None else "topology modifier"
                repair_skipped_reason = (
                    "Garment '%s' has active topology-changing modifier '%s'; vertex-level push/corrective repair skipped"
                    % (garment_obj.name, mname)
                )

            if (not scan_only) and (repair_skipped_reason is None) and (pre_clipped > 0 or pre_max_mm > 0.0):
                best_metric = (cur_sw["clipped"], cur_sw["max_mm"])
                best_geom = snapshot_garment_geom(garment_obj)
                best_sw = cur_sw

                def _full_verify():
                    return _sweep_poses(
                        scene, view_layer, body_obj, garment_obj, arm, body_frame,
                        pose_list, frame_list, saved, clearance_m, need_deltas=True, **sw_kw,
                    )

                def _run_rest_push(rows_pred, max_iters, max_step_world_m=None):
                    nonlocal iters_run, cur_sw, best_metric, best_geom, best_sw
                    local_cap = (float(max_step_world_m) / g_scale) if max_step_world_m else None
                    n_v = len(garment_obj.data.vertices)
                    ran_any = False
                    for _it in range(max(1, int(max_iters))):
                        env_delta = np.zeros((n_v, 3), dtype=np.float64)
                        for row in cur_sw["results"]:
                            rd = row["rest_delta"]
                            if rd is not None and rows_pred(row) and (row["clipped_verts"] > 0 or row["max_penetration_mm"] > 0.0):
                                bigger = np.linalg.norm(rd, axis=1) > np.linalg.norm(env_delta, axis=1)
                                env_delta[bigger] = rd[bigger]
                        if not np.any(np.linalg.norm(env_delta, axis=1) > 1e-6):
                            break
                        iters_run += 1
                        ran_any = True
                        _add_rest_delta_to_garment(
                            garment_obj,
                            _smooth_rest_delta(env_delta, g_edges, cloth_mask, rigid_islands, border_verts=border_v, max_push_m=local_cap),
                        )
                        dp, df = pending_samples(cur_sw["results"], pose_list, frame_list)
                        cur_sw = _sweep_poses(
                            scene, view_layer, body_obj, garment_obj, arm, body_frame,
                            dp, df, saved, clearance_m, need_deltas=True, **sw_kw,
                        )
                        if cur_sw["clipped"] == 0 and cur_sw["max_mm"] == 0.0:
                            break
                    if ran_any:
                        cur_sw = _full_verify()
                        if (cur_sw["clipped"], cur_sw["max_mm"]) < best_metric:
                            best_metric = (cur_sw["clipped"], cur_sw["max_mm"])
                            best_geom = snapshot_garment_geom(garment_obj)
                            best_sw = cur_sw
                        elif (cur_sw["clipped"], cur_sw["max_mm"]) > best_metric:
                            restore_garment_geom(garment_obj, best_geom)
                            cur_sw = best_sw

                has_rig_poses = (arm is not None) and any(
                    r["pose"] != "rest" and (not r["pose"].startswith("frame_")) and r["bone_name"] is not None
                    for r in cur_sw["results"]
                )
                if fix_mode == "REST_PUSH":
                    _run_rest_push(lambda _r: True, max_iterations)
                elif fix_mode == "HYBRID":
                    if sw0["results"][0].get("drape") is not None:
                        _add_rest_delta_to_garment(garment_obj, sw0["results"][0]["drape"])
                        cur_sw = _full_verify()
                    _run_rest_push((lambda r: r["pose"] == "rest" or r["pose"].startswith("frame_")) if has_rig_poses else (lambda _r: True), max_iterations)

                ran_corr = False
                if use_corrective or (fix_mode == "HYBRID" and has_rig_poses and (cur_sw["clipped"] > 0 or cur_sw["max_mm"] > 0.0)):
                    driver_samples = sample_driver_angles(sw0["results"])
                    history = CorrectiveHistory()
                    drapes = {r["pose"]: r["drape"] for r in sw0["results"] if r.get("drape") is not None}
                    passes = min(16, 4 * max(1, int(max_iterations))) if fix_mode in ("CORRECTIVE_KEYS", "HYBRID") else 2
                    # Tight folds can oscillate. Restart from the best verified keys
                    # with shorter steps only if the first phase is still improving.
                    extra = min(8, passes // 2) if drape_mask is not None else 0
                    for cpass in range(passes + extra):
                        if cpass == passes:
                            history.restore(garment_obj.data.shape_keys)
                            cur_sw = _full_verify()
                            history = CorrectiveHistory()
                            if not history.observe(garment_obj.data.shape_keys, driver_registry, cur_sw["results"]):
                                break
                        made_any = False
                        for row in cur_sw["results"]:
                            pid = row["pose"]
                            rd_raw = row["rest_delta"]
                            if pid == "rest" or pid.startswith("frame_") or row["bone_name"] is None:
                                continue
                            drape = drapes.pop(pid, None)
                            if drape is not None or (rd_raw is not None and (row["clipped_verts"] or row["max_penetration_mm"])):
                                if cpass >= passes and row["fraction"] is not None:
                                    rd = rd_raw * (row["fraction"] * drape_mask)[:, None]
                                else:
                                    rd = drape if drape is not None else _smooth_rest_delta(
                                        rd_raw, g_edges, cloth_mask, rigid_islands, border_verts=None, max_push_m=0.055 / g_scale,
                                    )
                                    if cpass >= passes:
                                        rd *= 0.45
                                keys_made = create_pose_corrective_keys(
                                    garment_obj, arm, pid, row["bone_name"], row["q_local"], rd,
                                    role_quats=row.get("role_quats"), body_frame=body_frame,
                                    g_world_rest=g_world_rest, driver_registry=driver_registry,
                                    driver_samples=driver_samples, context=stage_context,
                                )
                                if keys_made:
                                    corrective_created.extend(name for name in keys_made if name not in corrective_created)
                                    made_any = True
                        if not made_any:
                            break
                        ran_corr = True
                        # A full clearance push can bounce between opposing surfaces
                        # in tight folds. After the first projection, progressively
                        # reduce the extra padding on remaining contacts. Keep the
                        # layer gap and full verification at the requested values.
                        padding = max(0.0005, clearance_m * (2.0 / 3.0) ** (cpass + 1))
                        dp, _ = pending_samples(cur_sw["results"], pose_list, frame_list)
                        if not cpass and drape_mask is not None:
                            dp = pose_list
                        cur_sw = _sweep_poses(
                            scene, view_layer, body_obj, garment_obj, arm, body_frame,
                            dp, (), saved, padding, need_deltas=True, **sw_kw,
                        )
                        if not history.observe(garment_obj.data.shape_keys, driver_registry, cur_sw["results"]):
                            break
                    if ran_corr:
                        history.restore(garment_obj.data.shape_keys)
                        cur_sw = _full_verify()
                        if (cur_sw["clipped"], cur_sw["max_mm"]) < best_metric:
                            best_metric = (cur_sw["clipped"], cur_sw["max_mm"])
                            best_geom = snapshot_garment_geom(garment_obj)
                            best_sw = cur_sw
                        elif (cur_sw["clipped"], cur_sw["max_mm"]) > best_metric:
                            restore_garment_geom(garment_obj, best_geom)
                            cur_sw = best_sw
                            existing_sk = getattr(garment_obj.data, "shape_keys", None)
                            kept = set(existing_sk.key_blocks.keys()) if existing_sk is not None else set()
                            corrective_created = [k for k in corrective_created if k in kept]

                if fix_mode == "HYBRID" and has_rig_poses and (cur_sw["clipped"] > 0 or cur_sw["max_mm"] > 0.0):
                    _run_rest_push(lambda _r: True, max(1, min(3, int(max_iterations) - iters_run)), max_step_world_m=0.004)

                if ran_corr and drape_mask is not None and corrective_created and not active_mask_specs(body_obj):
                    changed = refine_sleeve_contacts(
                        garment_obj, body_obj, arm, view_layer, body_frame, saved, cur_sw["results"], driver_registry,
                        driver_samples, inner_list, drape_mask, clearance_m, stage_context,
                    )
                    if changed:
                        corrective_created.extend(name for name in changed if name not in corrective_created)
                        cur_sw = _full_verify()

            if use_mask:
                acc_hits = set(cur_sw["hit_body"]) if cur_sw["topo_ok"] else set()
                for _mpass in range(3):
                    masked_n = update_covered_body_mask(
                        body_obj, garment_obj, mask_group=eff_mask_group, mask_modifier=eff_mask_mod,
                        extra_body_verts=(acc_hits if cur_sw["topo_ok"] else None),
                        verified_base_indices=cur_sw["topo_ok"],
                    )
                    cur_sw = _sweep_poses(
                        scene, view_layer, body_obj, garment_obj, arm, body_frame,
                        pose_list, frame_list, saved, clearance_m, need_deltas=False, **sw_kw,
                    )
                    new_hits = (cur_sw["hit_body"] - acc_hits) if cur_sw["topo_ok"] else set()
                    # A triangle centroid can penetrate even when all its vertices clear the body.
                    if (cur_sw["clipped"] == 0 and cur_sw["max_mm"] == 0.0) or not new_hits:
                        break
                    acc_hits |= new_hits
    except Exception:
        if init_geom_snap is not None:
            restore_garment_geom(garment_obj, init_geom_snap)
        if init_mask_snap is not None:
            restore_mask_group_and_mod(body_obj, init_mask_snap)
        raise
    finally:
        restore_pose(arm, scene, saved, restore_frame=bool(frame_list))
        view_layer.update()

    poses_eval = [r["pose"] for r in cur_sw["results"]]
    per_pose = [
        {
            "pose_id": str(r["pose"]), "penetrating_verts": int(r["clipped_verts"]),
            "max_depth_mm": float(r["max_penetration_mm"]),
            "regions": list(r.get("regions", ())), "applied": bool(r.get("applied", True)),
        }
        for r in cur_sw["results"]
    ]
    return {
        "pre_clipped_verts": int(pre_clipped), "pre_max_penetration_mm": float(pre_max_mm),
        "worst_pose": str(worst_pose), "post_clipped_verts": int(cur_sw["clipped"]),
        "post_max_penetration_mm": float(cur_sw["max_mm"]), "post_worst_pose": str(cur_sw["worst"]),
        "physical_post_clipped_verts": int(cur_sw["phys_clipped"]),
        "physical_post_max_penetration_mm": float(cur_sw["phys_max_mm"]),
        "poses_evaluated": poses_eval, "per_pose": per_pose,
        "movement_poses_count": int(sum(1 for p in poses_eval if p != "rest")),
        "unverified_poses": list(dict.fromkeys(cur_sw["unverified_poses"])),
        "repair_skipped_reason": repair_skipped_reason, "skinning_mode": skinning_mode,
        "modifier_stack_repaired": bool((topo_binding is not None or has_extra_deform) and not scan_only and repair_skipped_reason is None),
        "has_armature": bool(arm is not None), "iterations_run": int(iters_run),
        "corrective_keys_created": corrective_created, "masked_body_vertices": int(masked_n),
        "mask_group": eff_mask_group if masked_n > 0 else None,
        "mask_modifier": eff_mask_mod if masked_n > 0 else None,
        "clean": bool(cur_sw["clipped"] == 0 and cur_sw["max_mm"] == 0.0),
    }
