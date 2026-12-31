# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Jolt 5.6.0 Rigid-Body World baker, bonded structural destruction & Blender transform/cache integration."""

import json
import time

import bpy
from mathutils import Matrix, Vector
import numpy as np

from .jolt_physics_bridge import (
    JoltBodyDescC,
    JoltPhysicsError,
    JoltWorldSession,
    MOTION_DYNAMIC,
    MOTION_KINEMATIC,
    MOTION_STATIC,
    write_blender_rigidbody_bphys_cache,
)
from .jolt_physics_cache import (  # noqa: F401  Re-exported for UI ops & callers.
    JOLT_META_PROP,
    JOLT_OWNED_CACHE_PROP,
    JOLT_PREV_CACHE_PROP,
    JOLT_REST_PROP,
    apply_world_pose_to_object as _apply_world_pose_to_object,
    bind_point_cache_on_scene,
    free_jolt_cache,
    prepare_jolt_action as _prepare_jolt_action,
    reset_jolt_rest_poses,
    restore_jolt_cache,
    safe_jolt_cache_dir as _safe_jolt_cache_dir,
    save_rest_pose as _save_rest_pose,
)
from .jolt_physics_inspect import (  # noqa: F401  Re-exported for callers & tests.
    collect_rbw_objects,
    has_animated_ancestor as _has_animated_ancestor,
    has_animated_kinematic as _has_animated_kinematic,
    inspect_jolt_world,
    resolve_gravity as _resolve_gravity,
    simulate_jolt_shards_geometry,
)
from .jolt_physics_shapes import (
    allowed_dofs_from_object,
    build_bonded_fracture_graph,
    build_jolt_shape_for_object,
    collision_mask_from_rbo,
    constraint_desc_from_blender,
)


def _run_jolt_session_once(
    scene,
    all_objs,
    primary_count,
    *,
    gravity,
    max_bodies,
    max_body_pairs,
    max_contact_constraints,
    solver_iterations,
    n_frames,
    frame_dt,
    substeps,
    sf,
    ground_z,
    constraint_objects,
    bonded_destruction,
    glue_strength_mpa,
    impact_point,
    impact_impulse_ns,
    field_radius,
    use_ccd,
    decompose_concave,
    depsgraph,
    progress_cb,
):
    body_idx_map = {}
    motion_by_body = {}
    kin_body_indices, kin_objs, kin_can_release = [], [], []
    dyn_indices, dyn_centers, dyn_radii, dyn_bboxes = [], [], [], []
    decomposed_count = shape_fallbacks = 0
    shape_cache = {}
    con_diagnostics = []

    with JoltWorldSession(
        gravity=gravity,
        max_bodies=max_bodies,
        max_body_pairs=max_body_pairs,
        max_contact_constraints=max_contact_constraints,
        num_velocity_steps=max(4, int(solver_iterations)),
        num_position_steps=max(2, min(8, int(solver_iterations) // 3)),
    ) as sess:
        for i, ob in enumerate(all_objs):
            is_extra_col = i >= primary_count
            rbo = getattr(ob, "rigid_body", None)
            anim_kin = bool(rbo is not None and rbo.type == "ACTIVE" and _has_animated_kinematic(ob))
            if is_extra_col or (rbo is not None and rbo.type == "PASSIVE"):
                motion = MOTION_KINEMATIC if (rbo is not None and getattr(rbo, "kinematic", False)) else MOTION_STATIC
            elif rbo is not None and (not getattr(rbo, "enabled", True) or getattr(rbo, "kinematic", False)):
                motion = MOTION_KINEMATIC
            else:
                motion = MOTION_DYNAMIC

            dofs_mask, all_locked = allowed_dofs_from_object(ob)
            if all_locked and motion == MOTION_DYNAMIC:
                motion = MOTION_STATIC

            sid, smeta = build_jolt_shape_for_object(
                sess, ob, is_dynamic=((motion == MOTION_DYNAMIC) or anim_kin),
                depsgraph=depsgraph, decompose_concave=decompose_concave, shape_cache=shape_cache,
            )
            if smeta.get("decomposed"):
                decomposed_count += 1
            if smeta.get("fallback"):
                shape_fallbacks += 1

            loc, rot, _ = ob.matrix_world.decompose()
            bdesc = JoltBodyDescC()
            bdesc.shape_id = sid
            bdesc.motion_type = motion
            bdesc.use_ccd = 1 if use_ccd else 0
            bdesc.start_asleep = 1 if (rbo is not None and getattr(rbo, "use_start_deactivated", False)) else 0
            bdesc.allow_sleeping = 1 if (rbo is None or getattr(rbo, "use_deactivation", True)) else 0
            bdesc.collision_mask = collision_mask_from_rbo(rbo)
            bdesc.allowed_dofs = 0 if all_locked else dofs_mask
            bdesc.pos[0], bdesc.pos[1], bdesc.pos[2] = float(loc.x), float(loc.y), float(loc.z)
            bdesc.rot_wxyz[0], bdesc.rot_wxyz[1], bdesc.rot_wxyz[2], bdesc.rot_wxyz[3] = (
                float(rot.w), float(rot.x), float(rot.y), float(rot.z),
            )
            bdesc.mass = max(1e-3, float(getattr(rbo, "mass", 1.0))) if rbo is not None else 1.0
            bdesc.friction = float(getattr(rbo, "friction", 0.5)) if rbo is not None else 0.5
            bdesc.restitution = float(getattr(rbo, "restitution", 0.1)) if rbo is not None else 0.1
            bdesc.linear_damping = float(getattr(rbo, "linear_damping", 0.04)) if rbo is not None else 0.04
            bdesc.angular_damping = float(getattr(rbo, "angular_damping", 0.1)) if rbo is not None else 0.1
            bdesc.gravity_factor = 1.0
            bid = sess.add_body(bdesc)
            if hasattr(ob, "as_pointer"):
                body_idx_map[ob.as_pointer()] = bid
            body_idx_map[ob.name] = bid
            motion_by_body[bid] = motion

            if motion == MOTION_KINEMATIC or anim_kin:
                kin_body_indices.append(bid)
                kin_objs.append(ob)
                kin_can_release.append(anim_kin)
            if (motion == MOTION_DYNAMIC or anim_kin) and not is_extra_col:
                dyn_indices.append(bid)
                bb = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
                ctr = sum(bb, Vector((0.0, 0.0, 0.0))) / 8.0
                rad = max(0.02, max((c - ctr).length for c in bb))
                mn = Vector((min(c.x for c in bb), min(c.y for c in bb), min(c.z for c in bb)))
                mx = Vector((max(c.x for c in bb), max(c.y for c in bb), max(c.z for c in bb)))
                dyn_centers.append(ctr)
                dyn_radii.append(rad)
                dyn_bboxes.append((mn, mx))

        if ground_z is not None:
            gsid = sess.shape_box(500.0, 500.0, 0.5, convex_radius=0.005)
            gdesc = JoltBodyDescC()
            gdesc.shape_id = gsid
            gdesc.motion_type = MOTION_STATIC
            gdesc.collision_mask = 0xFFFFFFFF
            gdesc.pos[0], gdesc.pos[1], gdesc.pos[2] = 0.0, 0.0, float(ground_z) - 0.5
            gdesc.rot_wxyz[0] = 1.0
            gdesc.friction = 0.6
            gdesc.restitution = 0.15
            sess.add_body(gdesc)

        n_user_cons = 0
        for co in constraint_objects:
            cdesc = constraint_desc_from_blender(
                co, body_idx_map, motion_by_body=motion_by_body, diagnostics=con_diagnostics,
            )
            if cdesc is not None:
                if sess.add_constraint(cdesc) >= 0:
                    n_user_cons += 1
                else:
                    con_diagnostics.append({"constraint": co.name, "reason": "jolt_rejected"})

        n_bonds = 0
        if bonded_destruction and len(dyn_indices) >= 2:
            for bdesc in build_bonded_fracture_graph(
                dyn_centers, dyn_radii, dyn_indices,
                glue_mpa=float(glue_strength_mpa), bboxes_w=dyn_bboxes,
            ):
                if sess.add_constraint(bdesc) >= 0:
                    n_bonds += 1

        kin_pos = kin_rot = kin_flags = None
        parent_worlds_by_idx = {}
        anim_par_indices = [i for i in range(primary_count) if _has_animated_ancestor(all_objs[i])]
        if (kin_objs or anim_par_indices) and scene is not None:
            if kin_objs:
                kin_pos = np.zeros((n_frames, len(kin_objs), 3), dtype=np.float64)
                kin_rot = np.zeros((n_frames, len(kin_objs), 4), dtype=np.float32)
                if any(kin_can_release):
                    kin_flags = np.ones((n_frames, len(kin_objs)), dtype=np.int8)
            for idx_p in anim_par_indices:
                parent_worlds_by_idx[idx_p] = []
            for fi in range(n_frames):
                scene.frame_set(sf + fi)
                for ki, ko in enumerate(kin_objs):
                    kl, kr, _ = ko.matrix_world.decompose()
                    kin_pos[fi, ki] = (kl.x, kl.y, kl.z)
                    kin_rot[fi, ki] = (kr.w, kr.x, kr.y, kr.z)
                    if kin_flags is not None:
                        krbo = getattr(ko, "rigid_body", None)
                        is_k = bool(krbo is None or getattr(krbo, "kinematic", False) or not getattr(krbo, "enabled", True))
                        kin_flags[fi, ki] = 1 if is_k else 0
                for idx_p in anim_par_indices:
                    par = all_objs[idx_p].parent
                    parent_worlds_by_idx[idx_p].append(par.matrix_world.copy() if par is not None else Matrix.Identity(4))
            scene.frame_set(sf)

        if impact_point is not None and abs(float(impact_impulse_ns)) > 1e-8:
            sess.apply_radial_impulse(impact_point, float(field_radius), float(impact_impulse_ns), upward_lift=0.1)

        out_pos, out_rot, _out_brk, stats = sess.step_frames(
            n_frames, frame_dt=frame_dt, substeps_per_frame=max(1, int(substeps)),
            kin_indices=kin_body_indices if kin_body_indices else None,
            kin_pos_xyz=kin_pos, kin_rot_wxyz=kin_rot, kin_active_flags=kin_flags, progress_cb=progress_cb,
        )

    return (
        out_pos, out_rot, stats, body_idx_map, set(dyn_indices),
        len(kin_body_indices), decomposed_count, shape_fallbacks,
        n_user_cons, n_bonds, con_diagnostics, parent_worlds_by_idx,
    )


def simulate_jolt_objects(
    scene,
    objects,
    *,
    frames=48,
    substeps=4,
    solver_iterations=10,
    gravity=None,
    time_scale=1.0,
    ground_z=None,
    colliders=(),
    constraint_objects=(),
    bonded_destruction=False,
    glue_strength_mpa=3.2,
    impact_point=None,
    impact_impulse_ns=0.0,
    field_radius=1.8,
    use_ccd=False,
    decompose_concave=True,
    bake_mode="KEYFRAMES",
    cache_dir=None,
    start_frame=None,
    allow_keyframes=True,
    is_staged=False,
    mutate_objects=True,
    target_rbw=None,
    progress_cb=None,
):
    """Run multi-threaded Jolt 5.6.0 rigid-body & optional bonded-destruction simulation on ``objects``."""
    t0 = time.perf_counter()
    if not objects:
        raise JoltPhysicsError("No rigid-body objects provided to Jolt solver.")
    eff_gravity = _resolve_gravity(scene, target_rbw, gravity)

    fps = float(getattr(getattr(scene, "render", None), "fps", 24) or 24.0)
    fps_base = float(getattr(getattr(scene, "render", None), "fps_base", 1.0) or 1.0)
    frame_dt = (fps_base / max(1.0, fps)) * max(0.01, float(time_scale))
    n_frames = max(1, int(frames))
    sf = int(start_frame if start_frame is not None else (getattr(scene, "frame_start", 1) if scene else 1))
    bm = str(bake_mode or "KEYFRAMES").upper()
    if bm == "POINT_CACHE" and sf < 1:
        raise JoltPhysicsError(
            f"Rigid Body Point Cache (.bphys) requires frame_start >= 1 (got {sf}). "
            "Use bake_mode='KEYFRAMES' or shift frame_start >= 1."
        )

    orig_frame = int(getattr(scene, "frame_current", sf)) if scene is not None else sf
    depsgraph = bpy.context.evaluated_depsgraph_get() if scene is not None else None
    if scene is not None and orig_frame != sf:
        scene.frame_set(sf)
        depsgraph = bpy.context.evaluated_depsgraph_get()

    extra_cols = [c for c in colliders if c is not None and c not in objects and c.type == "MESH"]
    all_objs = list(objects) + extra_cols
    max_bodies = max(256, len(all_objs) + 64)
    pairs_cap, contacts_cap = max(2048, max_bodies * 8), max(2048, max_bodies * 4)
    retried_capacity = False

    def _exec(p_cap, c_cap):
        return _run_jolt_session_once(
            scene, all_objs, len(objects),
            gravity=eff_gravity, max_bodies=max_bodies,
            max_body_pairs=p_cap, max_contact_constraints=c_cap,
            solver_iterations=solver_iterations, n_frames=n_frames,
            frame_dt=frame_dt, substeps=substeps, sf=sf, ground_z=ground_z,
            constraint_objects=constraint_objects, bonded_destruction=bonded_destruction,
            glue_strength_mpa=glue_strength_mpa, impact_point=impact_point,
            impact_impulse_ns=impact_impulse_ns, field_radius=field_radius,
            use_ccd=use_ccd, decompose_concave=decompose_concave,
            depsgraph=depsgraph, progress_cb=progress_cb,
        )

    try:
        try:
            run_out = _exec(pairs_cap, contacts_cap)
        except JoltPhysicsError as err:
            if err.error_code in (1, 2, 3, 4, 5, 6, 7) and not err.cancelled:
                retried_capacity = True
                run_out = _exec(
                    min(262144, max(pairs_cap * 4, err.max_body_pairs * 4)),
                    min(131072, max(contacts_cap * 4, err.max_contact_constraints * 4)),
                )
            else:
                raise
    finally:
        if scene is not None and scene.frame_current != orig_frame:
            scene.frame_set(orig_frame)

    (
        out_pos, out_rot, stats, body_idx_map, dyn_set, n_kin,
        decomposed_count, shape_fallbacks, n_user_cons, n_bonds,
        con_diagnostics, parent_worlds_by_idx,
    ) = run_out

    n_primary = len(objects)
    prim_pos, prim_rot = out_pos[:, :n_primary, :], out_rot[:, :n_primary, :]
    cache_written_dir, cache_files, max_disp = "", 0, 0.0
    if n_frames > 1 and n_primary > 0:
        disp = np.linalg.norm(prim_pos - prim_pos[0:1, :, :], axis=2)
        max_disp = float(disp.max()) if disp.size else 0.0

    if bm == "POINT_CACHE" and target_rbw is not None and scene is not None and not is_staged:
        out_dir, cname = _safe_jolt_cache_dir(cache_dir, scene.name)
        cache_written_dir, cache_files = write_blender_rigidbody_bphys_cache(
            out_dir, cname, prim_pos, prim_rot, start_frame=sf, index=int(target_rbw.point_cache.index), clean_stale=True,
        )
        bind_point_cache_on_scene(scene, target_rbw, cache_written_dir, cname, sf, n_frames)
    elif mutate_objects and not (is_staged and bm == "POINT_CACHE"):
        for i, ob in enumerate(objects):
            bid = body_idx_map.get(ob.as_pointer() if hasattr(ob, "as_pointer") else ob.name)
            if bid not in dyn_set:
                continue
            pws = parent_worlds_by_idx.get(i)
            if not is_staged:
                _save_rest_pose(ob)
            if allow_keyframes and bm == "KEYFRAMES":
                if not is_staged:
                    _prepare_jolt_action(ob)
                for fi in range(n_frames):
                    pmw = pws[fi] if (pws is not None and fi < len(pws)) else None
                    _apply_world_pose_to_object(ob, prim_pos[fi, i], prim_rot[fi, i], keyframe_frame=sf + fi, parent_matrix_world=pmw)
                rbo = getattr(ob, "rigid_body", None)
                if not is_staged and rbo is not None and rbo.type == "ACTIVE":
                    rbo.kinematic = True
            else:
                pmw = pws[-1] if (pws is not None and len(pws) > 0) else None
                _apply_world_pose_to_object(ob, prim_pos[-1, i], prim_rot[-1, i], keyframe_frame=None, parent_matrix_world=pmw)

    if scene is not None and scene.frame_current != orig_frame:
        scene.frame_set(orig_frame)

    result = {
        "backend": "JOLT_5_6", "solver_mode": "JOLT", "bake_mode": bm,
        "frames_simulated": n_frames, "frame_start": sf, "frame_end": sf + n_frames - 1,
        "rigid_count": n_primary, "dynamic_bodies": len(dyn_set), "kinematic_bodies": n_kin,
        "decomposed_concave_bodies": decomposed_count, "shape_fallbacks": shape_fallbacks,
        "constraints_count": n_user_cons, "constraints_skipped": len(con_diagnostics),
        "bonds_created": n_bonds, "max_displacement_m": round(max_disp, 4),
        "retried_for_capacity": retried_capacity, "cache_dir": cache_written_dir,
        "cache_files": cache_files, "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        **stats,
    }
    if con_diagnostics:
        result["constraint_diagnostics"] = con_diagnostics[:16]
    if scene is not None and not is_staged:
        scene[JOLT_META_PROP] = json.dumps({k: v for k, v in result.items() if not str(k).startswith("_")})
    result["_pos_traj"] = prim_pos
    result["_rot_traj"] = prim_rot
    result["_dyn_indices"] = sorted(
        i for i in range(n_primary)
        if body_idx_map.get(objects[i].as_pointer() if hasattr(objects[i], "as_pointer") else objects[i].name) in dyn_set
    )
    result["_dyn_names"] = [objects[i].name for i in result["_dyn_indices"]]
    result["_parent_worlds"] = parent_worlds_by_idx
    return result


def bake_jolt_rigid_body_world(
    scene,
    *,
    bake_mode="POINT_CACHE",
    use_ccd=False,
    decompose_concave=True,
    bonded_destruction=False,
    glue_strength_mpa=3.2,
    impact_point=None,
    impact_impulse_ns=0.0,
    field_radius=1.8,
    frames=None,
    substeps=None,
    cache_dir=None,
    allow_keyframes=True,
    is_staged=False,
    mutate_objects=True,
    source_rbw=None,
    progress_cb=None,
):
    """Drop-in multi-threaded Jolt 5.6.0 baker for Blender's ``scene.rigidbody_world``."""
    rbw = source_rbw if source_rbw is not None else getattr(scene, "rigidbody_world", None)
    if rbw is None:
        raise JoltPhysicsError("Scene has no Rigid Body World. Add Rigid Body physics to objects first.")
    objs = collect_rbw_objects(rbw)
    if not objs:
        raise JoltPhysicsError("Rigid Body World collection has no rigid-body objects.")
    pc = rbw.point_cache
    sf = int(getattr(pc, "frame_start", scene.frame_start))
    ef = int(getattr(pc, "frame_end", scene.frame_end))
    n_f = int(frames) if frames is not None else max(2, ef - sf + 1)
    cons = list(rbw.constraints.all_objects) if getattr(rbw, "constraints", None) is not None else []
    sub = int(substeps) if substeps is not None else max(1, int(getattr(rbw, "substeps_per_frame", 10)))
    iters = max(4, int(getattr(rbw, "solver_iterations", 10)))
    return simulate_jolt_objects(
        scene, objs, frames=n_f, substeps=min(16, sub), solver_iterations=iters,
        time_scale=float(getattr(rbw, "time_scale", 1.0)), constraint_objects=cons,
        bonded_destruction=bonded_destruction, glue_strength_mpa=glue_strength_mpa,
        impact_point=impact_point, impact_impulse_ns=impact_impulse_ns, field_radius=field_radius,
        use_ccd=use_ccd, decompose_concave=decompose_concave, bake_mode=bake_mode,
        cache_dir=cache_dir, start_frame=sf, allow_keyframes=allow_keyframes,
        is_staged=is_staged, mutate_objects=mutate_objects, target_rbw=rbw, progress_cb=progress_cb,
    )
