# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic multi-pose movement-clipping detection and automatic repair for refitted garments.

Sweeps a profile-free pose battery (plus optional custom frame range), repairs clipping via rest-space
damped inverse-LBS expansion with best-iterate rollback, pose-driven ``CORRECTIVE`` Shape Keys, and/or
non-destructive covered-body ``MASK`` expansion, and reports exact measured pre/post residual penetration.
"""

from .cloth_refit_align import detect_rigid_islands, infer_body_frame
from .cloth_refit_poses import (
    apply_pose_definition,
    armature_bones_world,
    eval_garment_world,
    eval_world_bvh,
    measure_pose_penetration,
    restore_pose,
    smooth_rest_delta as _smooth_rest_delta,
    snapshot_pose,
    update_covered_body_mask,  # noqa: F401
    world_push_to_rest_local,
)
from .cloth_refit_rollback import (
    restore_garment_geom,
    restore_mask_group_and_mod,
    snapshot_garment_geom,
    snapshot_mask_group_and_mod,
)
from .cloth_refit_spec import (
    MAX_BODY_VERTS,
    MAX_GARMENT_VERTS,
    ORIG_FP_PROP,
    POSE_PROFILES,
    corrective_key_name,
    mask_group_name,
    mask_modifier_name,
)
from .cloth_refit_state import (
    check_armature_rest_matrices,
    check_invertible_matrix,
    check_mask_modifier_slot,
    check_mesh_finite_coords,
    coords_fingerprint,
    effective_garment_local_coords,
    find_active_refit_key,
    first_topology_modifier,
    is_garment_skinned_to_armature,
    read_key_block_coords,
    write_key_block_coords,
)
from .cloth_refit_weights import find_body_armature


def _open_border_verts(garment_obj):
    """Return vertex indices on open garment boundary edges (collars, cuffs, hems)."""
    edge_uses = {}
    for poly in garment_obj.data.polygons:
        vs = poly.vertices
        m = len(vs)
        for i in range(m):
            a, b = int(vs[i]), int(vs[(i + 1) % m])
            k = (a, b) if a < b else (b, a)
            edge_uses[k] = edge_uses.get(k, 0) + 1
    out = set()
    for (a, b), cnt in edge_uses.items():
        if cnt == 1:
            out.add(a)
            out.add(b)
    return sorted(out)


def _add_rest_delta_to_garment(garment_obj, delta_local):
    """Apply rest-space displacement cleanly, preserving Basis when an active ``Refit_*`` key is live."""
    import numpy as np

    n = len(garment_obj.data.vertices)
    if len(delta_local) != n or n == 0:
        return
    if not np.all(np.isfinite(delta_local)):
        raise ValueError("Non-finite rest-space clipping correction")

    stored_fp = garment_obj.data.get(ORIG_FP_PROP)
    fp_was_valid = bool(stored_fp) and (str(stored_fp) == coords_fingerprint(effective_garment_local_coords(garment_obj)))

    active_refit = find_active_refit_key(garment_obj)
    if active_refit is not None:
        scale = 1.0 / max(float(active_refit.value), 0.5)
        moved = read_key_block_coords(active_refit, n) + delta_local * scale
        write_key_block_coords(active_refit, moved)
        garment_obj.data.update()
        if fp_was_valid:
            garment_obj.data[ORIG_FP_PROP] = coords_fingerprint(effective_garment_local_coords(garment_obj))
        return

    keys = getattr(garment_obj.data, "shape_keys", None)
    if keys is not None and len(keys.key_blocks) >= 1:
        for kb in keys.key_blocks:
            if kb.name == "Original_Fit":
                continue
            moved = read_key_block_coords(kb, n) + delta_local
            write_key_block_coords(kb, moved)
    co = np.empty(n * 3, dtype=np.float32)
    garment_obj.data.vertices.foreach_get("co", co)
    arr = co.reshape(n, 3).astype(np.float64) + delta_local
    flat = arr.astype(np.float32).ravel()
    if not np.all(np.isfinite(flat)):
        raise ValueError("Non-finite garment coordinates after rest-space clipping correction")
    garment_obj.data.vertices.foreach_set("co", flat)
    garment_obj.data.update()
    if fp_was_valid:
        garment_obj.data[ORIG_FP_PROP] = coords_fingerprint(effective_garment_local_coords(garment_obj))


def _create_corrective_shape_key(garment_obj, armature_obj, pose_id, bone_name, q_local, delta_local, context=None):
    """Create or refine a pose-driven ``CORRECTIVE`` Shape Key (skipping zero-angle dead poses)."""
    import bpy
    import numpy as np

    if armature_obj is None or not bone_name or q_local is None:
        return None
    if not np.all(np.isfinite(delta_local)):
        raise ValueError("Non-finite corrective shape-key delta")
    euler = q_local.to_euler("XYZ")
    axis_i = max(range(3), key=lambda k: abs(float(euler[k])))
    signed_rad = float(euler[axis_i])
    if abs(signed_rad) <= 1e-3:
        return None

    n = len(garment_obj.data.vertices)
    if garment_obj.data.shape_keys is None:
        garment_obj.shape_key_add(name="Basis", from_mix=False)
    sk = garment_obj.data.shape_keys
    if context is not None and hasattr(context, "track_id"):
        context.track_id(sk)

    kname = corrective_key_name(pose_id)
    kb = sk.key_blocks.get(kname)
    is_new = kb is None
    if is_new:
        kb = garment_obj.shape_key_add(name=kname, from_mix=False)
    kb.slider_min = 0.0
    kb.slider_max = 1.0
    kb.value = 0.0

    ref_blk = sk.key_blocks[0] if is_new else kb
    target_co = read_key_block_coords(ref_blk, n) + delta_local
    write_key_block_coords(kb, target_co)

    dpath = 'key_blocks["%s"].value' % bpy.utils.escape_identifier(kname)
    anim = sk.animation_data
    if anim is not None:
        for fc in list(anim.drivers):
            if fc.data_path == dpath:
                anim.drivers.remove(fc)
    fc = sk.driver_add(dpath)
    for mod in list(fc.modifiers):
        fc.modifiers.remove(mod)
    fc.extrapolation = "CONSTANT"
    fc.keyframe_points.add(2)
    if signed_rad > 0.0:
        fc.keyframe_points[0].co = (0.0, 0.0)
        fc.keyframe_points[1].co = (signed_rad, 1.0)
    else:
        fc.keyframe_points[0].co = (signed_rad, 1.0)
        fc.keyframe_points[1].co = (0.0, 0.0)
    fc.keyframe_points[0].interpolation = "LINEAR"
    fc.keyframe_points[1].interpolation = "LINEAR"
    fc.update()
    drv = fc.driver
    drv.type = "AVERAGE"
    drv.use_self = False
    var = drv.variables.new()
    var.name = "ang"
    var.type = "TRANSFORMS"
    tgt = var.targets[0]
    tgt.id = armature_obj
    tgt.bone_target = bone_name
    tgt.transform_type = ("ROT_X", "ROT_Y", "ROT_Z")[axis_i]
    tgt.transform_space = "LOCAL_SPACE"
    tgt.rotation_mode = "XYZ"
    sk.update_tag()
    return kname


def _sweep_poses(scene, view_layer, body_obj, garment_obj, arm, bone_roles, pose_list, frame_list, saved, clearance_m):
    """Evaluate clipping across all requested poses and/or frames, resetting timeline/pose per sweep."""
    import numpy as np

    saved_pose = saved[0]
    n_g = len(garment_obj.data.vertices)
    union_clipped = np.zeros(n_g, dtype=bool)
    worst_pose, worst_pen_m = "rest", 0.0
    pose_results = []
    all_hit_body_verts = set()
    all_topo_matches = True

    def _eval_one(label, bone_name=None, q_local=None):
        nonlocal worst_pose, worst_pen_m, all_topo_matches
        view_layer.update()
        depsgraph = view_layer.depsgraph
        b_bvh, b_verts, b_tris, hidden_tris, smooth_tris, topo_ok = eval_world_bvh(body_obj, depsgraph)
        if not topo_ok:
            all_topo_matches = False
        gv, gt = eval_garment_world(garment_obj, depsgraph)
        if len(gv) != n_g:
            c_cnt, mp, _pd, _pw, hit_tris = measure_pose_penetration(
                b_bvh, gv, gt, clearance_m, hidden_tris,
                body_verts=b_verts, body_tris=b_tris, smooth_mask_tris=smooth_tris,
            )
            rest_delta = np.zeros((n_g, 3), dtype=np.float64)
        else:
            c_cnt, mp, pd, pw, hit_tris = measure_pose_penetration(
                b_bvh, gv, gt, clearance_m, hidden_tris,
                body_verts=b_verts, body_tris=b_tris, smooth_mask_tris=smooth_tris,
            )
            np.logical_or(union_clipped, pd > 1e-4, out=union_clipped)
            rest_delta = world_push_to_rest_local(garment_obj, arm, pw) if np.any(pw) else np.zeros((n_g, 3), dtype=np.float64)
        if topo_ok:
            for ti in hit_tris:
                if 0 <= ti < len(b_tris):
                    all_hit_body_verts.update(b_tris[ti])
        if mp > worst_pen_m:
            worst_pen_m, worst_pose = mp, label
        pose_results.append({
            "pose": label, "clipped_verts": c_cnt, "max_penetration_mm": round(mp * 1000.0, 3),
            "bone_name": bone_name, "q_local": q_local, "rest_delta": rest_delta,
        })

    restore_pose(arm, None, (saved_pose, None))
    _eval_one("rest")

    if arm is not None:
        for pid in pose_list:
            bname, qloc = apply_pose_definition(arm, bone_roles, pid, saved_pose)
            if bname is not None:
                _eval_one(pid, bname, qloc)
        restore_pose(arm, None, (saved_pose, None))

    if scene is not None and frame_list:
        for fr in frame_list:
            scene.frame_set(int(fr))
            _eval_one("frame_%d" % int(fr))
        # Reset saved frame + pose cleanly after each sweep so multi-iteration repair never drifts frames!
        restore_pose(arm, scene, saved, restore_frame=True)

    total_clipped = int(np.count_nonzero(union_clipped))
    if total_clipped == 0 and pose_results:
        total_clipped = max(r["clipped_verts"] for r in pose_results)
    return total_clipped, round(worst_pen_m * 1000.0, 3), worst_pose, pose_results, all_hit_body_verts, all_topo_matches


def detect_and_fix_clipping(
    scene,
    view_layer,
    body_obj,
    garment_obj,
    armature_obj=None,
    *,
    pose_profile="STANDARD",
    frame_start=None,
    frame_end=None,
    frame_step=5,
    fix_mode="HYBRID",
    clearance_mm=3.0,
    max_iterations=6,
    create_corrective_keys=False,
    mask_covered_body=False,
    mask_group=None,
    mask_modifier=None,
    preserve_rigid_islands=True,
    scan_only=False,
    stage_context=None,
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
    check_mesh_finite_coords(garment_obj.data, garment_obj.name)
    check_mesh_finite_coords(body_obj.data, body_obj.name)
    check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
    check_invertible_matrix(body_obj.matrix_world, body_obj.name)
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

    bmw = body_obj.matrix_world
    b_world = np.array([tuple(bmw @ v.co) for v in body_obj.data.vertices], dtype=np.float64)
    bone_roles = infer_body_frame(b_world, armature_bones_world(arm)).bone_roles

    pose_list = list(POSE_PROFILES.get(pose_profile, POSE_PROFILES["STANDARD"]))
    frame_list = (
        list(range(int(frame_start), int(frame_end) + 1, max(1, int(frame_step))))
        if (frame_start is not None and frame_end is not None) else []
    )

    g_verts = np.array([tuple(v.co) for v in garment_obj.data.vertices], dtype=np.float64)
    g_edges = (
        np.array([(e.vertices[0], e.vertices[1]) for e in garment_obj.data.edges], dtype=np.int32)
        if len(garment_obj.data.edges) else np.zeros((0, 2), dtype=np.int32)
    )
    if preserve_rigid_islands:
        cloth_mask, rigid_islands = detect_rigid_islands(g_verts, g_edges)
    else:
        cloth_mask, rigid_islands = np.ones(len(g_verts), dtype=bool), []
    clearance_m = max(0.0005, float(clearance_mm) * 0.001)

    border_v = _open_border_verts(garment_obj)
    saved = snapshot_pose(arm, scene)
    init_geom_snap = None if scan_only else snapshot_garment_geom(garment_obj)
    init_mask_snap = snapshot_mask_group_and_mod(body_obj, eff_mask_group, eff_mask_mod) if use_mask else None
    corrective_created = []
    masked_n = 0
    iters_run = 0
    try:
        pre_clipped, pre_max_mm, worst_pose, results, hit_body, topo_ok = _sweep_poses(
            scene, view_layer, body_obj, garment_obj, arm, bone_roles,
            pose_list, frame_list, saved, clearance_m,
        )
        post_clipped, post_max_mm, post_worst = pre_clipped, pre_max_mm, worst_pose

        if not scan_only and (pre_clipped > 0 or pre_max_mm > 0.0):
            best_metric = (post_clipped, post_max_mm)
            best_geom = snapshot_garment_geom(garment_obj)
            best_state = (post_clipped, post_max_mm, post_worst, results, hit_body, topo_ok)

            def _run_rest_push(rows_pred, max_iters, max_step_m=None):
                nonlocal iters_run, post_clipped, post_max_mm, post_worst, results, hit_body, topo_ok
                nonlocal best_metric, best_geom, best_state
                cur_res = results
                for _it in range(max(1, int(max_iters))):
                    env_delta = np.zeros((len(garment_obj.data.vertices), 3), dtype=np.float64)
                    for row in cur_res:
                        if rows_pred(row) and (row["clipped_verts"] > 0 or row["max_penetration_mm"] > 0.0):
                            rd = row["rest_delta"]
                            bigger = np.linalg.norm(rd, axis=1) > np.linalg.norm(env_delta, axis=1)
                            env_delta[bigger] = rd[bigger]
                    if not np.any(np.linalg.norm(env_delta, axis=1) > 1e-6):
                        break
                    iters_run += 1
                    _add_rest_delta_to_garment(
                        garment_obj,
                        _smooth_rest_delta(env_delta, g_edges, cloth_mask, rigid_islands, border_verts=border_v, max_push_m=max_step_m),
                    )
                    post_clipped, post_max_mm, post_worst, cur_res, hit_body, topo_ok = _sweep_poses(
                        scene, view_layer, body_obj, garment_obj, arm, bone_roles,
                        pose_list, frame_list, saved, clearance_m,
                    )
                    if (post_clipped, post_max_mm) < best_metric:
                        best_metric = (post_clipped, post_max_mm)
                        best_geom = snapshot_garment_geom(garment_obj)
                        best_state = (post_clipped, post_max_mm, post_worst, cur_res, hit_body, topo_ok)
                    if post_clipped == 0 and post_max_mm == 0.0:
                        break
                if (post_clipped, post_max_mm) > best_metric:
                    restore_garment_geom(garment_obj, best_geom)
                    post_clipped, post_max_mm, post_worst, cur_res, hit_body, topo_ok = best_state
                results = cur_res

            has_rig_poses = (arm is not None) and any(
                r["pose"] != "rest" and (not r["pose"].startswith("frame_")) and r["bone_name"] is not None
                for r in results
            )
            # In HYBRID with rigged movement poses: repair rest-only clipping first, then route movement-pose
            # clipping to pose-driven CORRECTIVE_KEYS BEFORE any permanent rest push (prevents rest collar bloat!).
            if fix_mode == "REST_PUSH":
                _run_rest_push(lambda _r: True, max_iterations)
            elif fix_mode == "HYBRID":
                if has_rig_poses:
                    _run_rest_push(lambda r: r["pose"] == "rest" or r["pose"].startswith("frame_"), max_iterations)
                else:
                    _run_rest_push(lambda _r: True, max_iterations)

            if use_corrective or (fix_mode == "HYBRID" and has_rig_poses and (post_clipped > 0 or post_max_mm > 0.0)):
                for _cpass in range(6 if fix_mode in ("CORRECTIVE_KEYS", "HYBRID") else 2):
                    made_any = False
                    for row in results:
                        pid = row["pose"]
                        if pid == "rest" or pid.startswith("frame_") or row["bone_name"] is None:
                            continue
                        if row["clipped_verts"] > 0 or row["max_penetration_mm"] > 0.0:
                            rd = _smooth_rest_delta(row["rest_delta"], g_edges, cloth_mask, rigid_islands, border_verts=None)
                            if float(np.max(np.linalg.norm(rd, axis=1))) > 1e-6:
                                kname = _create_corrective_shape_key(
                                    garment_obj, arm, pid, row["bone_name"], row["q_local"], rd, context=stage_context,
                                )
                                if kname is not None:
                                    if kname not in corrective_created:
                                        corrective_created.append(kname)
                                    made_any = True
                    if not made_any:
                        break
                    post_clipped, post_max_mm, post_worst, results, hit_body, topo_ok = _sweep_poses(
                        scene, view_layer, body_obj, garment_obj, arm, bone_roles,
                        pose_list, frame_list, saved, clearance_m,
                    )
                    if (post_clipped, post_max_mm) < best_metric:
                        best_metric = (post_clipped, post_max_mm)
                        best_geom = snapshot_garment_geom(garment_obj)
                        best_state = (post_clipped, post_max_mm, post_worst, results, hit_body, topo_ok)
                    if post_clipped == 0 and post_max_mm == 0.0:
                        break
                if (post_clipped, post_max_mm) > best_metric:
                    restore_garment_geom(garment_obj, best_geom)
                    post_clipped, post_max_mm, post_worst, results, hit_body, topo_ok = best_state
                    existing_sk = getattr(garment_obj.data, "shape_keys", None)
                    kept_names = set(existing_sk.key_blocks.keys()) if existing_sk is not None else set()
                    corrective_created = [k for k in corrective_created if k in kept_names]

            # Final capped gentle rest-push cleanup in HYBRID ONLY if corrective keys could not clear all residuals
            if fix_mode == "HYBRID" and has_rig_poses and (post_clipped > 0 or post_max_mm > 0.0):
                rem_iters = max(1, min(3, int(max_iterations) - iters_run))
                _run_rest_push(lambda _r: True, rem_iters, max_step_m=0.004)

        if use_mask:
            masked_n = update_covered_body_mask(
                body_obj, garment_obj,
                mask_group=eff_mask_group, mask_modifier=eff_mask_mod,
                extra_body_verts=(hit_body if topo_ok else None),
                verified_base_indices=topo_ok,
            )
            post_clipped, post_max_mm, post_worst, results, _hb, _to = _sweep_poses(
                scene, view_layer, body_obj, garment_obj, arm, bone_roles,
                pose_list, frame_list, saved, clearance_m,
            )
    except Exception:
        if init_geom_snap is not None:
            restore_garment_geom(garment_obj, init_geom_snap)
        if init_mask_snap is not None:
            restore_mask_group_and_mod(body_obj, init_mask_snap)
        raise
    finally:
        restore_pose(arm, scene, saved, restore_frame=bool(frame_list))
        view_layer.update()

    poses_eval = [r["pose"] for r in results]
    return {
        "pre_clipped_verts": int(pre_clipped),
        "pre_max_penetration_mm": float(pre_max_mm),
        "worst_pose": str(worst_pose),
        "post_clipped_verts": int(post_clipped),
        "post_max_penetration_mm": float(post_max_mm),
        "post_worst_pose": str(post_worst),
        "poses_evaluated": poses_eval,
        "movement_poses_count": int(sum(1 for p in poses_eval if p != "rest")),
        "has_armature": bool(arm is not None),
        "iterations_run": int(iters_run),
        "corrective_keys_created": corrective_created,
        "masked_body_vertices": int(masked_n),
        "mask_group": eff_mask_group if masked_n > 0 else None,
        "mask_modifier": eff_mask_mod if masked_n > 0 else None,
        "clean": bool(post_clipped == 0 and post_max_mm == 0.0),
    }
