# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators, tear-mask GeoNodes modifier, timeline bakers, and staged kernel for Unified Deformable Physics."""

import json
from pathlib import Path

import bpy
import numpy as np

from . import card_scene, mesh_buffers
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .cloth_fabric_settings import motion_fabric, resolve_garment_fabric
from .deformable_solver_colliders import _extract_evaluated_colliders, _make_evaluated_collider_query, _resolve_sim_target_and_colliders
from .deformable_solver_core import DeformableSimSession, load_neural_step_weights
from .deformable_solver_helpers import attach_tear_geonodes_modifier, bake_sim_frames_to_object, concat_coupled_cloth as _concat_coupled_cloth, extract_mesh_topology as _extract_mesh_topology, write_torn_face_attr  # noqa: F401
from .deformable_solver_motion import moving_cloth_solver
from .deformable_solver_spec import (
    ATTR_TORN_FACE, DEFORMABLE_BAKE_MODES, DEFORMABLE_MEASURED_FABRICS, DEFORMABLE_META_PROP,
    DEFORMABLE_MODIFIER_KINDS, DEFORMABLE_PRESSURE_PRESETS, DEFORMABLE_REST_SK, DEFORMABLE_ROLES, DEFORMABLE_SOLVER_MODES,
    SOFT_BODY_PRESETS, TEAR_MOD_NAME, TEAR_NG_NAME,
)
from .refusal_codes import RefusalError

PENDING_TEAR_MOD_PROP = "_angelo_pending_tear_mod"
_LAST_DEFORMABLE_RECEIPT = {}


def last_deformable_receipt(): return dict(_LAST_DEFORMABLE_RECEIPT)
def _record_deformable_receipt(res): _LAST_DEFORMABLE_RECEIPT.clear(); _LAST_DEFORMABLE_RECEIPT.update(res)

def _check_not_linked(obj, label):
    if obj is None: return
    sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def install_tear_mask_modifier(obj, torn_face_mask, *, track_id=None):
    """Write ``angelo_torn`` face attribute; defer GeoNodes modifier to commit hook in staged mode."""
    n_torn = write_torn_face_attr(obj, torn_face_mask)
    if n_torn == 0 and len(obj.data.polygons) == 0:
        return None
    if track_id is not None:
        obj.data[PENDING_TEAR_MOD_PROP] = json.dumps({"attr": ATTR_TORN_FACE})
        return None
    mod, _ng = attach_tear_geonodes_modifier(obj, track_id=None)
    return mod


def install_pending_deformable_modifiers(live_scene, undo_journal=None):
    """Post-commit hook: attach pending ``Angelo_TearMask`` GeoNodes modifiers on committed live meshes."""
    installed = 0
    if live_scene is None:
        return installed
    for obj in live_scene.objects:
        if obj.type != "MESH" or obj.data is None or PENDING_TEAR_MOD_PROP not in obj.data:
            continue
        del obj.data[PENDING_TEAR_MOD_PROP]
        prev_ng = obj.modifiers[TEAR_MOD_NAME].node_group if TEAR_MOD_NAME in obj.modifiers else None
        _mod, new_ng = attach_tear_geonodes_modifier(obj, remove_old_ng=(undo_journal is None))
        installed += 1
        if undo_journal is not None:
            def _rollback(target=obj, old_ng=prev_ng, created_ng=new_ng):
                m = target.modifiers.get(TEAR_MOD_NAME)
                if old_ng is not None:
                    (m or target.modifiers.new(TEAR_MOD_NAME, "NODES")).node_group = old_ng
                elif m is not None: target.modifiers.remove(m)
                if created_ng is not None and created_ng.users == 0: bpy.data.node_groups.remove(created_ng)
            undo_journal.append(_rollback)
    return installed


def reset_deformable_rest(obj):
    """Restore mesh vertices & Basis to pre-sim rest shape, remove sim shape keys, cache & tear modifiers/node groups."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError("Reset requires a MESH object")
    sks = obj.data.shape_keys
    restored = False
    if sks is not None and DEFORMABLE_REST_SK in sks.key_blocks:
        src = sks.key_blocks[DEFORMABLE_REST_SK].data
        coords = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
        src.foreach_get("co", coords)
        mesh_buffers.write_positions(obj.data, coords)
        if len(sks.key_blocks) > 0:
            sks.key_blocks[0].data.foreach_set("co", coords)
        for kb in [k for k in sks.key_blocks if k.name.startswith("AngeloSim_F")]:
            obj.shape_key_remove(kb)
        obj.data.update()
        restored = True
    from .deformable_pc2 import remove_owned
    remove_owned(obj)
    m = obj.modifiers.get(TEAR_MOD_NAME)
    if m is not None and m.type == "NODES" and m.node_group and m.node_group.name.startswith(TEAR_NG_NAME):
        ng = m.node_group
        obj.modifiers.remove(m)
        if ng.users == 0: bpy.data.node_groups.remove(ng)
    if PENDING_TEAR_MOD_PROP in obj.data:
        del obj.data[PENDING_TEAR_MOD_PROP]
    torn_attr = obj.data.attributes.get(ATTR_TORN_FACE)
    if torn_attr is not None:
        obj.data.attributes.remove(torn_attr)
    return {"name": obj.name, "restored": restored}


def run_deformable_simulation(
    obj, scene, *, role="CLOTH", colliders=(), coupled_targets=(), pin_target=None,
    pin_group="", stiffness_group="", density_group="", bending_group="",
    soft_attach=False, attach_stiffness=600.0, attach_max_force_n=0.0, fabric_preset=None,
    soft_body_preset="SQUISHY_RUBBER", tet_resolution=4, frames=12, substeps=4, iterations=6,
    chebyshev_rho=0.0, strain_limit=0.0, local_sleep_steps=0, crossing_repair=False,
    init_mode="ADAPTIVE", gravity_z=-9.81, air_damping=None, wind_strength=0.0,
    wind_dir=(0.0, 1.0, 0.0), preserve_rest_shape=True, fold_memory=0.0, stiffness_scale=1.0,
    body_thickness_mm=None, contact_gap_mm=None,
    self_collision=True, enable_dat=True, joint_body_dat=True, dat_gamma=0.85,
    stitch_stiffness=400.0, enable_plasticity=False, yield_strain=0.12, plastic_flow_rate=0.35,
    enable_tearing=False, tear_stretch_ratio=1.65, tear_strength_nm=0.0, bake_mode="APPLY_FRAME",
    ramp_seams=True, remove_loose_edges=False, has_floor="AUTO", loose_edge_filter="TAGGED_FIRST",
    cache_dir=None, compute_backend="AUTO", optimizer_mode="AUTO", solver_mode="AUTO",
    pressure_preset="NONE", pressure_pa=None, gas_stiffness_pa=None, solid_cell_size_m=0.0,
    weights_npz_path=None, weights_sha256=None, airflow=None, track_id=None, view_layer=None, start_frame=None, resolver=None, publish_airflow_cache=True, _deferred_airflow_commits=None,
):
    """Execute unified cloth / volumetric soft-body physics with DAT or Exact IPC, tearing, inflatables, and baking."""
    if obj is None or obj.type != "MESH" or obj.data is None or not obj.data.vertices:
        raise ValueError("Deformable simulation requires a valid MESH target")

    sm_u = str(solver_mode or "AUTO").upper()
    has_pneumatic = str(pressure_preset or "NONE").upper() != "NONE" or pressure_pa is not None or gas_stiffness_pa is not None
    has_airflow = isinstance(airflow, dict) and bool(airflow.get("enabled", True))
    bake_u_req, fab_u_req = str(bake_mode or "").upper(), str(fabric_preset or "").upper()
    if sm_u == "IPC_EXACT": use_ipc, route_reason = True, "EXPLICIT_IPC_EXACT"
    elif sm_u == "AUTO" and has_airflow: use_ipc, route_reason = True, "AUTO_COUPLED_AIRFLOW -> IPC_EXACT"  # i18n: internal solver route diagnostic token
    elif sm_u == "AUTO" and has_pneumatic: use_ipc, route_reason = True, "AUTO_PNEUMATIC_PRESSURE -> IPC_EXACT"  # i18n: internal solver route diagnostic token
    elif sm_u == "AUTO" and bake_u_req == "MODIFIER_CACHE": use_ipc, route_reason = True, "AUTO_MODIFIER_CACHE -> IPC_EXACT"  # i18n: internal solver route diagnostic token
    elif sm_u == "AUTO" and fab_u_req in DEFORMABLE_MEASURED_FABRICS: use_ipc, route_reason = True, f"AUTO_MEASURED_FABRIC ({fab_u_req}) -> IPC_EXACT"  # i18n: internal solver route diagnostic token
    elif sm_u == "AUTO" and float(fold_memory or 0.0) > 0.0 and (obj.vertex_groups.get("angelo_pleat") is not None or (obj.data is not None and "fold_edge_angles" in str(obj.data.get("angelo_garment_pattern") or ""))):
        use_ipc, route_reason = True, "AUTO_CREASE_FOLD_MEMORY -> IPC_EXACT"  # i18n: internal solver route diagnostic token
    else: use_ipc, route_reason = False, ("EXPLICIT_FAST_DEFORMABLE" if sm_u == "FAST_DEFORMABLE" else "AUTO_FAST_DEFORMABLE")

    if use_ipc:
        from . import ipc_physics_ops
        ignored = [k for k, cond in (
            ("enable_plasticity", enable_plasticity), ("crossing_repair", crossing_repair),
            ("local_sleep_steps", int(local_sleep_steps or 0) > 0), ("weights_npz_path", bool(weights_npz_path)),
            ("tet_resolution", str(role or "CLOTH").upper() == "SOFT_BODY" and int(tet_resolution or 4) != 4),
        ) if cond]
        return ipc_physics_ops.run_ipc_deformable_simulation(
            obj, scene, role=role, colliders=colliders, coupled_targets=coupled_targets, pin_target=pin_target,
            pin_group=pin_group, stiffness_group=stiffness_group, density_group=density_group, bending_group=bending_group,
            soft_attach=soft_attach, attach_stiffness=attach_stiffness, attach_max_force_n=attach_max_force_n,
            fabric_preset=fabric_preset, soft_body_preset=soft_body_preset, solid_cell_size_m=solid_cell_size_m,
            pressure_preset=pressure_preset, pressure_pa=pressure_pa, gas_stiffness_pa=gas_stiffness_pa,
            frames=frames, start_frame=start_frame, substeps=max(0, int(substeps or 0)), gravity_z=gravity_z, air_damping=air_damping,
            wind_strength=wind_strength, wind_dir=wind_dir, preserve_rest_shape=preserve_rest_shape,
            fold_memory=fold_memory, stiffness_scale=stiffness_scale, body_thickness_mm=body_thickness_mm, contact_gap_mm=contact_gap_mm,
            stitch_stiffness=stitch_stiffness, enable_tearing=enable_tearing, tear_strength_nm=tear_strength_nm,
            bake_mode=bake_mode, remove_loose_edges=remove_loose_edges, has_floor=has_floor,
            loose_edge_filter=loose_edge_filter, cache_dir=cache_dir, compute_backend=compute_backend,
            airflow=airflow, track_id=track_id, view_layer=view_layer, resolver=resolver, publish_airflow_cache=publish_airflow_cache, _deferred_airflow_commits=_deferred_airflow_commits, solver_routing_reason=route_reason, ignored_parameters=ignored,
        )
    if has_airflow:
        raise ValueError("Two-way coupled airflow requires solver_mode='IPC_EXACT' or 'AUTO' (unsupported on FAST_DEFORMABLE).")
    if bake_u_req == "MODIFIER_CACHE":
        raise ValueError(
            "MODIFIER_CACHE (.bphys) requires solver_mode='IPC_EXACT' or 'AUTO'; "
            "FAST_DEFORMABLE supports APPLY_FRAME, SHAPE_KEYS, and POINT_CACHE_PC2."
        )

    blend_dir = Path(bpy.data.filepath).resolve().parent if getattr(bpy.data, "filepath", "") else None
    weights = (
        load_neural_step_weights(weights_npz_path, expected_sha256=weights_sha256, confined=True, blend_dir=blend_dir)
        if weights_npz_path else None
    )
    role_u = str(role or "CLOTH").upper()
    coupled = [o for o in (coupled_targets or ()) if o is not None and o != obj and o.type == "MESH" and o.data and o.data.vertices]
    sim_targets = [obj] + (coupled if role_u == "CLOTH" else [])
    if bake_u_req == "POINT_CACHE_PC2":
        from .deformable_pc2 import owned_modifier
        for target in sim_targets:
            owned_modifier(target, strict=True)
    verts, tris, edges, loose_edges, pin_ids, pin_targets, stiff_m, dens_m, bend_m, slices = _concat_coupled_cloth(
        sim_targets, pin_group, stiffness_group, density_group, bending_group, pin_target,
        loose_edge_filter=loose_edge_filter,
    )

    overrides, coupled_fabrics, requested_fabric = {}, [], fabric_preset
    if isinstance(local_sleep_steps, bool) or not isinstance(local_sleep_steps, int) or local_sleep_steps == 1 or local_sleep_steps < 0 or local_sleep_steps > 36000:
        raise ValueError("local_sleep_steps must be 0 (disabled) or an integer in [2, 36000]")
    if role_u == "CLOTH":
        from .garment_interlining import extract_mesh_structure_maps
        for t_obj, v0, v1, _t0, _t1 in slices:
            sm = extract_mesh_structure_maps(t_obj, v1 - v0)
            if sm["has_structure"]:
                stiff_m = np.ones(len(verts), dtype=np.float64) if stiff_m is None else stiff_m.copy()
                bend_m = np.ones(len(verts), dtype=np.float64) if bend_m is None else bend_m.copy()
                stiff_m[v0:v1] *= sm["stiff_mult"]
                bend_m[v0:v1] *= sm["bend_mult"]
        for target, start, stop, _, _ in slices[1:]:
            key, tuning = resolve_garment_fabric(target, fabric_preset, fallback="COTTON_POPLIN")
            coupled_fabrics.append((start, stop, key, tuning))
        fabric_preset, overrides = motion_fabric(obj, fabric_preset)
        eff_st = max(0.05, min(20.0, float(stiffness_scale if stiffness_scale is not None else 1.0)))
        eff_fm = max(0.0, min(1.0, float(fold_memory or 0.0)))
        if abs(eff_st - 1.0) > 1e-6 or eff_fm > 0.0:
            stiff_m = np.ones(len(verts), dtype=np.float64) if stiff_m is None else stiff_m.copy()
            bend_m = np.ones(len(verts), dtype=np.float64) if bend_m is None else bend_m.copy()
            if abs(eff_st - 1.0) > 1e-6:
                stiff_m *= eff_st
                bend_m *= eff_st
            if eff_fm > 0.0:
                preserve_rest_shape = True
                pvg = obj.vertex_groups.get("angelo_pleat")
                n_loc = slices[0][2] - slices[0][1]
                pmask = np.array([any(gr.group == pvg.index and float(gr.weight) > 0.1 for gr in v.groups) for v in obj.data.vertices[:n_loc]], dtype=bool) if pvg is not None else None
                if pmask is not None and bool(np.any(pmask)):
                    bend_m[slices[0][1]:slices[0][2]][pmask] *= (1.0 + 6.0 * eff_fm)
                else:
                    bend_m *= (1.0 + 4.0 * eff_fm)
    if air_damping is None: air_damping = overrides.get("damping", 0.12)
    if body_thickness_mm is None: body_thickness_mm = overrides.get("clearance_mm", 3.0)
    self_friction = float(overrides.get("friction_cloth", 0.0)) if role_u == "CLOTH" else 0.0
    sess = DeformableSimSession(
        verts, tris, edges, role=role_u, loose_stitch_edges=loose_edges,
        fabric_preset=fabric_preset, soft_body_preset=soft_body_preset, tet_resolution=tet_resolution,
        fabric_overrides=overrides, coupled_fabrics=coupled_fabrics,
        pin_indices=pin_ids, pin_targets=pin_targets if role_u == "CLOTH" else None,
        soft_attach=soft_attach, attach_stiffness=attach_stiffness, attach_max_force=attach_max_force_n,
        stiffness_map=stiff_m, density_map=dens_m, bending_map=bend_m,
        gravity_z=gravity_z, air_damping=air_damping, wind_strength=wind_strength, wind_dir=wind_dir,
        preserve_rest_shape=preserve_rest_shape, body_thickness_mm=body_thickness_mm,
        self_collision=self_collision, self_friction=self_friction, enable_dat=enable_dat,
        joint_body_dat=joint_body_dat, dat_gamma=dat_gamma, stitch_stiffness=stitch_stiffness,
        chebyshev_rho=chebyshev_rho, strain_limit=strain_limit,
        enable_crossing_repair=crossing_repair, report_crossings=bool(self_collision and role_u == "CLOTH"),
        enable_plasticity=enable_plasticity, yield_strain=yield_strain, plastic_flow_rate=plastic_flow_rate,
        enable_tearing=enable_tearing, tear_stretch_ratio=tear_stretch_ratio, weights_npz=weights,
        compute_backend=compute_backend, optimizer_mode=optimizer_mode,
    )
    sleep_configured = False
    fps = float(getattr(scene.render, "fps", 24)) if scene is not None else 24.0
    dt = 1.0 / max(1.0, fps)
    n_frames = max(1, min(240, int(frames)))
    inv_xforms = []
    for t_obj, _v0, _v1, _t0, _t1 in slices:
        mw_inv = np.asarray(t_obj.matrix_world.inverted(), dtype=np.float64)
        inv_xforms.append((mw_inv[:3, :3].T, mw_inv[:3, 3]))

    orig_frame = int(getattr(scene, "frame_current", 1)) if scene is not None else 1
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0)) if scene is not None else 0.0
    bake_req = str(bake_mode or "APPLY_FRAME").upper()
    sim_start_f = int(start_frame) if start_frame is not None else (
        int(getattr(scene, "frame_start", orig_frame)) if (scene is not None and bake_req in ("SHAPE_KEYS", "POINT_CACHE_PC2") and n_frames > 1) else orig_frame
    )
    can_step = bool(colliders and scene is not None and hasattr(scene, "frame_set"))
    frame_changed = False

    def _sync_frame_colliders(f_idx):
        nonlocal frame_changed
        if not colliders: return None
        if can_step:
            tf = sim_start_f + f_idx
            if f_idx > 0 or tf != orig_frame or orig_subframe != 0.0:
                scene.frame_set(tf); frame_changed = True
                if view_layer is not None: view_layer.update()
        dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
        col_v, col_t = _extract_evaluated_colliders(colliders, depsgraph=dg)
        if sess.native is not None:
            if col_v is not None: solver.set_collider_mesh(col_v, col_t)
            return None
        return _make_evaluated_collider_query(col_v, col_t)

    baked_per_target, total_dat, last_stats = [[] for _ in slices], 0, {}
    peak_steps = int(substeps)
    first_output = int(scene.frame_start) if scene is not None and bake_req in ("SHAPE_KEYS", "POINT_CACHE_PC2") else sim_start_f
    peak_stretch, peak_frame = 1., first_output
    peak_p95_stretch, max_crossings, frames_with_crossings, slept_frames = 1.0, 0, 0, 0
    from .garment_sewing_helpers import (
        apply_coupled_stitch_attrs, finish_deformable_seam_ramp, measure_stitch_gap_mm,
        prepare_deformable_seam_ramp, remove_loose_edges_from_object, resolve_floor_enabled,
        step_deformable_seam_ramp,
    )
    use_floor = resolve_floor_enabled(has_floor, verts, colliders)
    ramp_ctx, primary_mask, max_seam_gap_mm, mean_seam_gap_mm, loose_removed = None, None, 0.0, 0.0, 0
    try:
        sleep_configured = bool(sess.set_local_sleep(local_sleep_steps)) if local_sleep_steps > 0 else False
        if role_u == "CLOTH":
            from .deformable_ortho_cloth import apply_mesh_panel_fabrics_to_session
            from .garment_interlining import apply_mesh_structure_to_session
            st_offs, primary_mask = apply_coupled_stitch_attrs(sess, slices, loose_edge_filter=loose_edge_filter)
            for idx, (t_obj, v0, _v1, t0, _t1) in enumerate(slices):
                apply_mesh_panel_fabrics_to_session(sess, t_obj, fallback_preset=fabric_preset or "COTTON_POPLIN", vert_offset=v0, tri_offset=t0, stitch_offset=st_offs[idx])
                apply_mesh_structure_to_session(sess, t_obj, vert_offset=v0)
        ramp_ctx = prepare_deformable_seam_ramp(sess, n_frames, enabled=(role_u == "CLOTH" and bool(ramp_seams)))
        solver = moving_cloth_solver(sess, slices, colliders, n_frames, weights is not None, requested_fabric, bend_m)
        for f_idx in range(n_frames):
            step_deformable_seam_ramp(sess, ramp_ctx, f_idx)
            body_q = _sync_frame_colliders(f_idx)
            last_stats = solver.step_frame(dt=dt, substeps=substeps, iterations=iterations, body_query=body_q, init_mode=init_mode, has_floor=use_floor)
            total_dat += last_stats["dat_truncations"]
            if last_stats.get("is_sleeping"): slept_frames += 1
            peak_steps = max(peak_steps, last_stats.get("contact_steps", 0))
            if last_stats["max_stretch_ratio"] > peak_stretch:
                peak_stretch, peak_frame = last_stats["max_stretch_ratio"], first_output + f_idx
            peak_p95_stretch = max(peak_p95_stretch, float(last_stats.get("p95_stretch_ratio", 1.0)))
            ce = int(last_stats.get("crossing_edges", -1))
            if ce > 0: frames_with_crossings += 1; max_crossings = max(max_crossings, ce)
            surf_w = solver.current_surface_positions()
            for idx, (_t_obj, v0, v1, _t0, _t1) in enumerate(slices):
                r_inv_t, t_inv = inv_xforms[idx]
                baked_per_target[idx].append((surf_w[v0:v1] @ r_inv_t + t_inv).astype(np.float32))
        if role_u == "CLOTH" and len(sess.stitches):
            max_seam_gap_mm, mean_seam_gap_mm = measure_stitch_gap_mm(
                solver.current_surface_positions(), sess.stitches, stitch_scale=sess.stitch_scale, primary_mask=primary_mask,
            )
    finally:
        finish_deformable_seam_ramp(sess, ramp_ctx)
        sess.close()
        if frame_changed and scene is not None and hasattr(scene, "frame_set"):
            scene.frame_set(orig_frame, subframe=orig_subframe)
            if view_layer is not None: view_layer.update()

    primary_bake = ("APPLY_FRAME", "", 0)
    for idx, (t_obj, _v0, _v1, t0, t1) in enumerate(slices):
        b_res = bake_sim_frames_to_object(t_obj, scene, baked_per_target[idx], bake_mode=bake_mode, cache_dir=cache_dir, track_id=track_id)
        if idx == 0: primary_bake = b_res
        if remove_loose_edges and b_res[0] in ("APPLY_FRAME", "SHAPE_KEYS") and role_u == "CLOTH":
            loose_removed += remove_loose_edges_from_object(t_obj, loose_edge_filter=loose_edge_filter)
        if enable_tearing and len(sess.torn_faces) >= t1 and bool(np.any(sess.torn_faces[t0:t1])):
            install_tear_mask_modifier(t_obj, sess.torn_faces[t0:t1], track_id=track_id)

    if role_u == "SOFT_BODY" and coupled:
        for extra_obj in coupled:
            run_deformable_simulation(
                extra_obj, scene, role=role_u, colliders=tuple(colliders) + (obj,), soft_body_preset=soft_body_preset,
                tet_resolution=tet_resolution, frames=n_frames, substeps=substeps, iterations=iterations, init_mode=init_mode,
                gravity_z=gravity_z, air_damping=air_damping, body_thickness_mm=body_thickness_mm, enable_dat=enable_dat,
                joint_body_dat=joint_body_dat, dat_gamma=dat_gamma, chebyshev_rho=chebyshev_rho, strain_limit=strain_limit,
                local_sleep_steps=local_sleep_steps, crossing_repair=crossing_repair, bake_mode=bake_mode, cache_dir=cache_dir,
                has_floor=has_floor, compute_backend=compute_backend, optimizer_mode=optimizer_mode,
                weights_npz_path=weights_npz_path, weights_sha256=weights_sha256, track_id=track_id, view_layer=view_layer,
            )

    nn_active = bool(sess.weights is not None and sess.optimizer_mode != "ANALYTICAL")
    sleep_note = "" if local_sleep_steps == 0 else (
        "native_sleep_unavailable_or_numpy_backend" if not sleep_configured else (
            "sleep_deferred_while_neural_optimizer_active_use_ANALYTICAL" if nn_active else ""))
    bake_u, cache_path, shape_keys_written = primary_bake
    meta = {
        "role": role_u, "frames": n_frames, "bake_mode": bake_u, "bake_mode_effective": bake_u,
        "coupled_targets_count": len(coupled), "collider_count": len(colliders), "peak_substeps": peak_steps,
        "dat_truncations": int(total_dat), "torn_faces": int(last_stats.get("torn_faces", 0)),
        "max_stretch_ratio": last_stats.get("max_stretch_ratio", 1.0), "tet_count": int(last_stats.get("tet_count", 0)),
        "loose_stitch_edges": len(loose_edges), "loose_edges_removed": int(loose_removed),
        "seams_ramped": bool(ramp_ctx is not None), "has_floor_effective": bool(use_floor),
        "effective_stitch_stiffness": float(ramp_ctx["eff_sk"]) if ramp_ctx is not None else float(sess.stitch_k),
        "max_seam_gap_mm": max_seam_gap_mm, "mean_seam_gap_mm": mean_seam_gap_mm, "neural_weights_active": nn_active,
        "requested_backend": getattr(sess, "requested_backend", compute_backend),
        "effective_backend": last_stats.get("compute_backend", sess.active_backend),
        "compute_backend": last_stats.get("compute_backend", sess.active_backend),
        "fallback_reason": getattr(sess, "fallback_reason", ""), "device_name": last_stats.get("device_name", sess.device_name),
        "step_ms": float(last_stats.get("step_ms", 0.0)), "local_sleep_steps": local_sleep_steps,
        "local_sleep_active": bool(sleep_configured and not nn_active), "local_sleep_note": sleep_note,
        "slept_frames": int(slept_frames), "is_sleeping": bool(last_stats.get("is_sleeping", False)),
        "shape_keys_written": shape_keys_written, "cache_path": cache_path,
    }
    if role_u == "CLOTH":
        meta.update(
            peak_stretch_ratio=peak_stretch, peak_stretch_frame=peak_frame,
            p95_stretch_ratio=round(float(last_stats.get("p95_stretch_ratio", peak_p95_stretch)), 4),
            peak_p95_stretch_ratio=round(float(peak_p95_stretch), 4),
            crossing_edges_final=int(last_stats.get("crossing_edges", -1)),
            max_crossing_edges=int(max_crossings), frames_with_crossings=int(frames_with_crossings),
        )
    for t_obj, _v0, _v1, _t0, _t1 in slices: t_obj.data[DEFORMABLE_META_PROP] = json.dumps(meta)
    return meta


def apply_deformable_physics_sim(context, obj, operation):
    """Staged transactional kernel for ``deformable_physics_sim``."""
    params = operation["parameters"]
    op = params["operation"]
    if op == "INSPECT_IPC":
        mesh_obj = obj if (obj is not None and not isinstance(obj, bpy.types.Scene)) else None
        if mesh_obj is not None: _mesh(context, mesh_obj, readonly=True)
        ro_cols = [context.resolve(ref) for ref in (params.get("colliders") or ())]
        for c_obj in ro_cols: _mesh(context, c_obj, readonly=True)
        from . import ipc_physics_ops
        res = ipc_physics_ops.inspect_ipc_physics(mesh_obj, scene=context.scene, colliders=ro_cols, fabric_preset=params.get("fabric_preset") or "COTTON_POPLIN", role=params.get("role") or "CLOTH")
        return {"kind": operation["kind"], "sim_operation": op, **res} if mesh_obj is None else _readback(mesh_obj, operation, sim_operation=op, **res)
    if op == "INSPECT_SWEEP":
        mesh_obj = obj if (obj is not None and not isinstance(obj, bpy.types.Scene)) else None
        if mesh_obj is not None: _mesh(context, mesh_obj, readonly=True)
        from .studios.yarn_tailoring.cloth_sweep import inspect_cloth_sweep
        res = inspect_cloth_sweep(mesh_obj, scene=context.scene)
        return {"kind": operation["kind"], "sim_operation": op, **res} if mesh_obj is None else _readback(mesh_obj, operation, sim_operation=op, **res)
    if op == "CHECK_FIT_SLIDE":
        _mesh(context, obj, readonly=True)
        ro_cols = [context.resolve(r) for r in (params.get("colliders") or ())]
        if params.get("body_object") is not None: ro_cols.insert(0, context.resolve(params["body_object"]))
        for c_o in ro_cols: _mesh(context, c_o, readonly=True)
        from .studios.tailor.ops import dispatch_deformable_tailor_or_refine
        return _readback(obj, operation, target_read_only=True, sim_operation=op, **dispatch_deformable_tailor_or_refine(op, context, obj, operation, params, ro_cols))
    _mesh(context, obj)
    _check_not_linked(obj, "deformable_physics_sim target")  # i18n: model-facing staged action refusal label
    colliders = [context.resolve(ref) for ref in params["colliders"]]
    if params.get("body_object") is not None: colliders.insert(0, context.resolve(params["body_object"]))
    for c_obj in colliders: _mesh(context, c_obj, readonly=True)
    coupled_objs = []
    for ref in params.get("coupled_targets") or ():
        co_obj = context.resolve(ref); _mesh(context, co_obj)
        _check_not_linked(co_obj, "deformable_physics_sim coupled target")  # i18n: model-facing staged action refusal label
        coupled_objs.append(co_obj)
    pin_target = context.resolve(params["pin_target"]) if params["pin_target"] is not None else None
    if pin_target is not None: _mesh(context, pin_target, readonly=True)

    try:
        if op == "RESET_REST": res = reset_deformable_rest(obj)
        elif op in ("START_FROM_FRAME", "BACK_TO_FIRST_START", "HOLD_WAIST", "REFINE_SHELLS", "RESTORE_COARSE_MESH"):
            from .studios.tailor.ops import dispatch_deformable_tailor_or_refine
            res = dispatch_deformable_tailor_or_refine(op, context, obj, operation, params, colliders)
        elif op in ("PARAM_SWEEP", "APPLY_SWEEP_VARIANT", "CLEAR_SWEEP"):
            from .studios.yarn_tailoring import cloth_sweep
            res = cloth_sweep.dispatch_staged_sweep(op, obj, context, params, colliders, coupled_targets=coupled_objs, pin_target=pin_target)
        elif op == "BAKE_MODIFIER":
            from . import ipc_physics_ops
            raw_params = operation.get("_raw_parameters") or operation.get("parameters") or {}
            req_frames = params.get("frames") if "frames" in raw_params else None
            bmode_req = params.get("bake_mode", "MODIFIER_CACHE")
            pass_mode = "MODIFIER_CACHE" if bmode_req in ("MODIFIER_CACHE", "POINT_CACHE_PC2", "APPLY_FRAME") else bmode_req
            res = ipc_physics_ops.bake_blender_modifier_ipc(
                obj, context.scene, modifier_kind=params.get("modifier_kind", "AUTO"),
                frames=req_frames if ("frames" in raw_params and req_frames != 12) else None,
                compute_backend=params["compute_backend"], bake_mode=pass_mode,
                track_id=context.track_id, view_layer=context.view_layer, resolver=context.resolve,
            )
            res["bake_mode_requested"], res["bake_mode_effective"] = bmode_req, res.get("bake_mode", "SHAPE_KEYS")
        else:
            frames = 1 if op == "STEP_FRAME" else params["frames"]
            raw_bmode = str(params.get("bake_mode") or "APPLY_FRAME").upper()
            eff_solver = str(params.get("solver_mode") or "AUTO").upper()
            r_passes = max(1, int(params.get("refine_passes", 1) or 1))
            if eff_solver == "AUTO" and (raw_bmode == "MODIFIER_CACHE" or r_passes > 1): eff_solver = "IPC_EXACT"
            if r_passes > 1 and eff_solver == "FAST_DEFORMABLE": raise ValueError("Multi-pass adaptive refinement requires solver_mode='IPC_EXACT' or 'AUTO'.")
            bmode = "SHAPE_KEYS" if raw_bmode in ("POINT_CACHE_PC2", "MODIFIER_CACHE") else raw_bmode
            sim_kw = dict(
                role=params["role"], colliders=colliders, coupled_targets=coupled_objs, pin_target=pin_target,
                pin_group=params["pin_group"] or "", stiffness_group=params["stiffness_group"] or "",
                density_group=params["density_group"] or "", bending_group=params["bending_group"] or "",
                soft_attach=params["soft_attach"], attach_stiffness=params["attach_stiffness"],
                attach_max_force_n=params.get("attach_max_force_n", 0.0), fabric_preset=params["fabric_preset"],
                soft_body_preset=params["soft_body_preset"], tet_resolution=params["tet_resolution"], frames=frames, start_frame=params.get("start_frame"),
                substeps=params["substeps"], iterations=params["iterations"], chebyshev_rho=params.get("chebyshev_rho", 0.0),
                strain_limit=params.get("strain_limit", 0.0), local_sleep_steps=params.get("local_sleep_steps", 0),
                crossing_repair=params.get("crossing_repair", False), init_mode=params["init_mode"],
                gravity_z=params["gravity_z"], air_damping=params["air_damping"], wind_strength=params["wind_strength"],
                wind_dir=params["wind_dir"], preserve_rest_shape=params["preserve_rest_shape"],
                fold_memory=params.get("fold_memory", 0.0), stiffness_scale=params.get("stiffness_scale", 1.0),
                body_thickness_mm=params["body_thickness_mm"],
                contact_gap_mm=(params.get("refine_contact_gap_mm") if params.get("refine_contact_gap_mm") is not None else None),
                self_collision=params["self_collision"],
                enable_dat=params["enable_dat"], joint_body_dat=params["joint_body_dat"], dat_gamma=params["dat_gamma"],
                stitch_stiffness=params["stitch_stiffness"], ramp_seams=params.get("ramp_seams", True),
                remove_loose_edges=params.get("remove_loose_edges", False), has_floor=params.get("has_floor", "AUTO"),
                loose_edge_filter=params.get("loose_edge_filter", "TAGGED_FIRST"), enable_plasticity=params["enable_plasticity"],
                yield_strain=params["yield_strain"], plastic_flow_rate=params["plastic_flow_rate"],
                enable_tearing=params["enable_tearing"], tear_stretch_ratio=params["tear_stretch_ratio"],
                tear_strength_nm=params.get("tear_strength_nm", 0.0), bake_mode=bmode, compute_backend=params["compute_backend"],
                optimizer_mode=params["optimizer_mode"], solver_mode=eff_solver, pressure_preset=params.get("pressure_preset", "NONE"),
                pressure_pa=params.get("pressure_pa"), gas_stiffness_pa=params.get("gas_stiffness_pa"),
                solid_cell_size_m=params.get("solid_cell_size_m", 0.0), airflow=params.get("airflow"),
                weights_npz_path=params["weights_npz_path"], weights_sha256=params["weights_sha256"],
                track_id=context.track_id, view_layer=context.view_layer, resolver=context.resolve,
            )
            if r_passes > 1 and op == "SIMULATE_TIMELINE":
                from .studios.ipc_refine.ops import run_multipass_ipc_refinement
                res = run_multipass_ipc_refinement(obj, context.scene, passes=r_passes, max_increase=params.get("refine_max_increase", 2.0), fabric_preset=params.get("fabric_preset"), contact_gap_mm=params.get("refine_contact_gap_mm", 1.0), sim_runner=run_deformable_simulation, sim_kwargs=sim_kw)
            else: res = run_deformable_simulation(obj, context.scene, **sim_kw)
            res["bake_mode_requested"], res["bake_mode_effective"] = raw_bmode, bmode
        air_stage = res.pop("_air_cache_stage", None) if isinstance(res, dict) else None
        if air_stage and context.track_id is not None and hasattr(context, "extras"):
            context.extras["v300_staged_airflow_cache"] = air_stage; context.extras.setdefault("v300_multiphysics_commits", []).append({"rigids": [], "cloths": [], "strands": [], "airflow_cache_stage": air_stage})
    except Exception as err:
        from . import policy_deny_read
        from .ipc_physics_bridge import IpcPhysicsError, IpcPhysicsStopped
        if isinstance(err, policy_deny_read.Denied): raise RefusalError("deformable_physics_sim: %s" % err, code="DECLINED", details={"policy": "deny_read"}) from err
        if isinstance(err, IpcPhysicsStopped): raise RefusalError("deformable_physics_sim: %s" % err, code="CANCELLED") from err
        if isinstance(err, (ValueError, IpcPhysicsError)): raise RefusalError("deformable_physics_sim: %s" % err, code="VALIDATION") from err
        raise
    _update_stage(context)
    writes = {ref: ["object", "mesh", "modifiers", "kind:deformable_physics_sim"] for ref in (params.get("coupled_targets") or ()) if op != "RESET_REST" and not ref.startswith("$")}  # i18n: staged program mutation token
    return _readback(obj, operation, sim_operation=op, **({"writes": writes} if writes else {}), **res)


from .deformable_solver_ui_ops import (  # noqa: E402, F401
    ANGELO_OT_deformable_reset, ANGELO_OT_deformable_simulate, ANGELO_OT_ipc_bake_modifier,
    ANGELO_OT_ipc_free_cache, ANGELO_OT_ipc_inspect_mesh, ANGELO_OT_ipc_restore_cache,
    CLASSES, _IPC_PANEL_TYPES, _draw_ipc_modifier_bake, register, unregister,
)
