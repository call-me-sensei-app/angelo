# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Coordinate IPC cloth simulation, timeline sampling and publication."""

import json
import numpy as np
import time
from .deformable_solver_helpers import concat_coupled_cloth
from .ipc_physics_bridge import IpcClothSession
from .ipc_physics_materials import resolve_ipc_pressure
from .ipc_pointcache import _preflight_bphys_dir
from .ipc_geometry import (
    _eval_obj_world_verts, _extract_colliders_with_props, _is_object_animated, _make_floor_mesh,
    _merge_body_meshes, _safe_inv_xform,
)
from .ipc_cloth_inputs import prepare_cloth_inputs
from .ipc_cloth_steps import simulate_frames
from .ipc_cloth_bake import publish_cloth_bake


def run_ipc_deformable_simulation(
    obj,
    scene,
    *,
    role="CLOTH",
    colliders=(),
    coupled_targets=(),
    pin_target=None,
    pin_group="",
    stiffness_group="",
    density_group="",
    bending_group="",
    soft_attach=False,
    attach_stiffness=600.0,
    attach_max_force_n=0.0,
    fabric_preset=None,
    soft_body_preset="SQUISHY_RUBBER",
    solid_cell_size_m=0.0,
    pressure_preset="NONE",
    pressure_pa=None,
    gas_stiffness_pa=None,
    frames=24,
    start_frame=None,
    substeps=0,
    gravity_z=-9.80665,
    gravity_vec=None,
    air_damping=None,
    wind_strength=0.0,
    wind_dir=(0.0, 1.0, 0.0),
    preserve_rest_shape=False,
    fold_memory=0.0,
    stiffness_scale=1.0,
    body_thickness_mm=None,
    contact_gap_mm=None,
    stitch_stiffness=400.0,
    shrink_factor=0.0,
    fabric_overrides=None,
    solid_overrides=None,
    enable_tearing=False,
    tear_strength_nm=0.0,
    bake_mode="APPLY_FRAME",
    remove_loose_edges=False,
    has_floor="AUTO",
    loose_edge_filter="TAGGED_FIRST",
    cache_dir=None,
    compute_backend="AUTO",
    track_id=None,
    view_layer=None,
    exact_crossing_check=True,
    solver_routing_reason="",
    ignored_parameters=(),
    go_on=None,
    go_on_flag=None,
    progress_cb=None,
    modifier_ref=None,
    airflow=None,
    resolver=None,
    publish_airflow_cache=True,
    _deferred_airflow_commits=None,
):
    """Run Exact IPC zero-self-intersection cloth, volumetric Finite-Cell soft-body & inflatable physics."""
    t0 = time.perf_counter()
    if obj is None or obj.type != "MESH" or obj.data is None or not obj.data.vertices:
        raise ValueError("Exact IPC simulation requires a valid MESH target")

    role_u = str(role or "CLOTH").upper()
    bake_req = str(bake_mode or "APPLY_FRAME").upper()
    if bake_req not in ("APPLY_FRAME", "SHAPE_KEYS", "POINT_CACHE_PC2", "MODIFIER_CACHE"):
        raise ValueError(f"Unsupported bake_mode {bake_mode!r}")

    coupled = [
        o for o in (coupled_targets or ())
        if o is not None and o != obj and o.type == "MESH" and o.data and o.data.vertices
    ]
    sim_targets = [obj] + coupled

    # Validate transforms and pre-flight cache destinations BEFORE running any simulation work.
    for t_obj in sim_targets:
        _safe_inv_xform(t_obj)

    if bake_req == "POINT_CACHE_PC2":
        from .deformable_pc2 import owned_modifier
        for target in sim_targets:
            owned_modifier(target, strict=True)
    preflight_targets = {}
    if bake_req == "MODIFIER_CACHE" and track_id is None:
        for idx, t_obj in enumerate(sim_targets):
            m_name = modifier_ref.name if (idx == 0 and modifier_ref is not None) else ""
            preflight_targets[idx] = _preflight_bphys_dir(cache_dir, t_obj.name, mod_name=m_name)

    # Set timeline to start_frame before extracting initial rest geometry if animation is baked.
    fps = float(getattr(scene.render, "fps", 24)) if scene is not None else 24.0
    fps_base = float(getattr(scene.render, "fps_base", 1.0)) if scene is not None else 1.0
    dt = max(1e-5, fps_base / max(1.0, fps))
    n_frames = max(1, min(240, int(frames)))
    orig_frame = int(getattr(scene, "frame_current", 1)) if scene is not None else 1
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0)) if scene is not None else 0.0
    if start_frame is not None:
        sim_start_f = int(start_frame)
    elif scene is not None and bake_req in ("SHAPE_KEYS", "POINT_CACHE_PC2", "MODIFIER_CACHE") and n_frames > 1:
        sim_start_f = int(getattr(scene, "frame_start", orig_frame))
    else:
        sim_start_f = orig_frame

    any_col_anim = any(_is_object_animated(c) for c in (colliders or ()))
    any_target_anim = any(_is_object_animated(t_o) for t_o in sim_targets) or _is_object_animated(pin_target)
    any_nozzle_anim = False
    if isinstance(airflow, dict) and bool(airflow.get("enabled", True)) and scene is not None:
        from .studios.airflow.emitters import _lookup_scene_obj
        for _nz in (airflow.get("nozzles") or ()):
            if isinstance(_nz, dict) and _nz.get("object"):
                _no = _lookup_scene_obj(scene, _nz.get("object"), resolver=resolver)
                if _no is not None and _is_object_animated(_no):
                    any_nozzle_anim = True
                    break
        if not any_nozzle_anim and getattr(scene, "animation_data", None) is not None:
            if any(
                isinstance(n, dict) and str(n.get("op") or "").upper() == "ATTRIBUTE"
                for r in (airflow.get("recipes") or ()) if isinstance(r, dict)
                for n in (r.get("nodes") or ())
            ):
                any_nozzle_anim = True
    # Also detect animated body referenced by HOLD_WAIST surface-following anchors.
    waist_hold_bindings = []
    if scene is not None:
        from .studios.tailor.spec import TAILOR_WAIST_HOLD_PROP
        for t_idx, t_o in enumerate(sim_targets):
            if t_o is not None and t_o.data is not None and TAILOR_WAIST_HOLD_PROP in t_o.data:
                try:
                    wrec = json.loads(str(t_o.data[TAILOR_WAIST_HOLD_PROP]))
                    wb_obj = scene.objects.get(str(wrec.get("body_object") or ""))
                    if wb_obj is not None and wrec.get("anchors"):
                        waist_hold_bindings.append((
                            t_idx, wb_obj, wrec["anchors"],
                            float(wrec.get("hold_stiffness", 850.0)),
                            float(wrec.get("hold_damping", 0.15)),
                        ))
                        if _is_object_animated(wb_obj):
                            any_target_anim = True
                except (ValueError, TypeError):
                    pass
    can_step = bool(scene is not None and hasattr(scene, "frame_set") and (any_col_anim or any_target_anim or any_nozzle_anim))
    frame_changed = False

    try:
        if can_step and (sim_start_f != orig_frame or orig_subframe != 0.0):
            scene.frame_set(sim_start_f)
            frame_changed = True
            if view_layer is not None:
                view_layer.update()

        verts, tris, face_edges, loose_edges, pin_ids, pin_targets, stiff_m, dens_m, bend_m, slices = concat_coupled_cloth(
            sim_targets, pin_group, stiffness_group, density_group, bending_group, pin_target,
            loose_edge_filter=loose_edge_filter,
        )
        tris = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
        if len(tris) == 0:
            raise ValueError(f"Exact IPC simulation requires at least one triangle face on {obj.name!r}")

        from .garment_sewing_helpers import resolve_floor_enabled

        use_floor = resolve_floor_enabled(has_floor, verts, colliders)
        floor_z = min(0.0, float(verts[:, 2].min()) - 0.002) if (use_floor and len(verts)) else 0.0
        floor_mesh = _make_floor_mesh(verts, floor_z=floor_z) if use_floor else None

        inputs = prepare_cloth_inputs(
            air_damping=air_damping, bend_m=bend_m, dens_m=dens_m, enable_tearing=enable_tearing,
            fabric_overrides=fabric_overrides, fabric_preset=fabric_preset, fold_memory=fold_memory,
            loose_edges=loose_edges, obj=obj, pin_ids=pin_ids, pin_targets=pin_targets,
            preserve_rest_shape=preserve_rest_shape, role_u=role_u, shrink_factor=shrink_factor, slices=slices,
            soft_body_preset=soft_body_preset, solid_cell_size_m=solid_cell_size_m,
            solid_overrides=solid_overrides, stiff_m=stiff_m, stiffness_scale=stiffness_scale,
            tear_strength_nm=tear_strength_nm, tris=tris, verts=verts,
        )

        # Bind animated pin_target offsets at frame 0 so pins follow moving meshes/empties/armatures accurately.
        pin_bind_vert_ids = None
        pin_bind_local_offsets = None
        if pin_target is not None and inputs.pin_ids:
            if pin_target.type == "MESH" and pin_target.data is not None and len(pin_target.data.vertices) > 0:
                dg0 = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
                pt_w0 = _eval_obj_world_verts(pin_target, depsgraph=dg0, mute_physics=False)
                pin_bind_vert_ids = {}
                for pid in inputs.pin_ids:
                    if 0 <= int(pid) < len(inputs.verts):
                        best_vi = int(np.argmin(np.linalg.norm(pt_w0 - inputs.verts[int(pid)], axis=1)))
                        pin_bind_vert_ids[int(pid)] = (best_vi, inputs.verts[int(pid)] - pt_w0[best_vi])
            else:
                r_pt_inv_t, t_pt_inv = _safe_inv_xform(pin_target)
                pin_bind_local_offsets = {
                    int(pid): inputs.verts[int(pid)] @ r_pt_inv_t + t_pt_inv
                    for pid in inputs.pin_ids if 0 <= int(pid) < len(inputs.verts)
                }

        hold = np.zeros(len(inputs.verts), dtype=np.float64)
        for pid in inputs.pin_ids:
            if 0 <= int(pid) < len(hold):
                hold[int(pid)] = float(attach_stiffness) if soft_attach else -1.0
        hold_break = None
        if soft_attach and float(attach_max_force_n or 0.0) > 0.0:
            hold_break = np.where(hold > 0.0, float(attach_max_force_n), 0.0)

        seam_force = (
            np.full(len(inputs.seam_edges), max(10.0, float(stitch_stiffness)), dtype=np.float64)
            if len(inputs.seam_edges) > 0 else None
        )

        # Resolve aerodynamic wind, gravity vector & closed-shell pneumatic pressure.
        wdir = np.asarray(wind_dir, dtype=np.float64)
        wnrm = float(np.linalg.norm(wdir))
        wind_vec = (wdir / wnrm) * float(wind_strength) if (wnrm > 1e-6 and float(wind_strength) > 0.0) else np.zeros(3)
        grav_tuple = (
            tuple(float(v) for v in gravity_vec)
            if gravity_vec is not None
            else (0.0, 0.0, float(gravity_z))
        )
        press_dict = resolve_ipc_pressure(pressure_preset, pressure_pa=pressure_pa, gas_stiffness_pa=gas_stiffness_pa)
        has_press = any(abs(float(press_dict.get(k, 0.0))) > 1e-9 for k in ("pressure", "gas", "filling", "more"))

        body_thickness = max(0.0005, float(body_thickness_mm) * 0.001) if body_thickness_mm is not None else 0.002
        eff_contact_gap_m = max(0.0002, float(contact_gap_mm) * 0.001) if contact_gap_mm is not None else None
        if eff_contact_gap_m is not None:
            body_thickness = max(body_thickness, eff_contact_gap_m)
            for fab_d in inputs.fabrics_list:
                if float(fab_d.get("thickness", 0.0)) < eff_contact_gap_m:
                    fab_d["thickness"] = min(0.01, eff_contact_gap_m)

        def _sample_colliders(f_idx):
            nonlocal frame_changed
            if can_step:
                tf = sim_start_f + f_idx
                if f_idx > 0 or tf != orig_frame or orig_subframe != 0.0:
                    scene.frame_set(tf)
                    frame_changed = True
                    if view_layer is not None:
                        view_layer.update()
            dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
            col_v, col_t, col_f, col_l = _extract_colliders_with_props(
                colliders, depsgraph=dg, default_thickness=body_thickness,
            ) if colliders else (None, None, None, None)
            return _merge_body_meshes(col_v, col_t, floor_mesh, col_f, col_l)

        body_v0, body_t0, body_f0, body_l0 = _sample_colliders(0)

        hold_damping_arr = None
        if waist_hold_bindings:
            hd_tmp = np.zeros(len(inputs.verts), dtype=np.float64)
            any_hd = False
            for t_idx, _wb_obj, w_anchors, w_stiff, w_damp in waist_hold_bindings:
                if t_idx >= len(slices):
                    continue
                _so, v0_s, v1_s, _t0_s, _t1_s = slices[t_idx]
                for anc in w_anchors:
                    lv = int(anc.get("v", -1))
                    gv = v0_s + lv
                    if 0 <= lv < (v1_s - v0_s) and gv < len(hold):
                        if hold[gv] == 0.0:
                            hold[gv] = max(10.0, float(w_stiff))
                        if float(w_damp) > 0.0:
                            hd_tmp[gv] = max(hd_tmp[gv], float(w_damp))
                            any_hd = True
            if any_hd:
                hold_damping_arr = hd_tmp

        def _make_session(b_v, b_t, b_f, b_l, body_num=0):
            use_sep = bool(inputs.any_separate_start and inputs.orig_vert_map is None and len(inputs.rest_verts) == len(inputs.verts))
            skw = {
                "rest": inputs.rest_verts if use_sep else inputs.verts,
                "start": inputs.verts if use_sep else None,
                "triangle": inputs.tris,
                "grain": inputs.grain_arr,
                "fabric": inputs.fabrics_list if inputs.fabrics_list else None,
                "fabric_of": inputs.fabric_of if inputs.fabrics_list else None,
                "solid": inputs.solids_list if inputs.solids_list else None,
                "solid_of": inputs.solid_of if inputs.solids_list else None,
                "shrink": inputs.shrink_arr,
                "times": inputs.times_arr,
                "mass": inputs.mass_arr,
                "hold": hold if np.any(hold != 0.0) else None,
                "hold_damping": hold_damping_arr if (hold_damping_arr is not None and inputs.orig_vert_map is None) else None,
                "hold_break": hold_break,
                "seam": inputs.seam_edges if len(inputs.seam_edges) > 0 else None,
                "seam_force": seam_force,
                "seam_break": inputs.seam_break,
                "strut": inputs.strut_edges if (len(inputs.strut_edges) > 0 and inputs.orig_vert_map is None) else None,
                "strut_length": inputs.strut_length if (len(inputs.strut_edges) > 0 and inputs.orig_vert_map is None) else None,
                "strut_pull": inputs.strut_pull if (len(inputs.strut_edges) > 0 and inputs.orig_vert_map is None) else None,
                "strut_push": inputs.strut_push if (len(inputs.strut_edges) > 0 and inputs.orig_vert_map is None) else None,
                "strut_damping": inputs.strut_damping if (len(inputs.strut_edges) > 0 and inputs.orig_vert_map is None) else None,
                "strut_break": inputs.strut_break if (len(inputs.strut_edges) > 0 and inputs.orig_vert_map is None) else None,
                "body": b_v,
                "body_triangle": b_t,
                "body_friction": b_f if b_v is not None else None,
                "body_layer": b_l if b_v is not None else None,
                "body_thickness": body_thickness if b_v is not None else 0.0,
                "body_number": int(body_num),
                "device": compute_backend,
                "steps": max(0, int(substeps)),
                "count_crossings": bool(exact_crossing_check),
                "go_on": go_on,
                "go_on_flag": go_on_flag,
            }
            return IpcClothSession(**skw)

        results = simulate_frames(
            _make_session=_make_session, _sample_colliders=_sample_colliders, airflow=airflow,
            any_col_anim=any_col_anim, bake_req=bake_req, body_f0=body_f0, body_l0=body_l0, body_t0=body_t0,
            body_v0=body_v0, can_step=can_step, colliders=colliders, dt=dt,
            exact_crossing_check=exact_crossing_check, fps=fps, fps_base=fps_base, grav_tuple=grav_tuple,
            has_press=has_press, hold=hold, inputs=inputs, n_frames=n_frames, obj=obj,
            pin_bind_local_offsets=pin_bind_local_offsets, pin_bind_vert_ids=pin_bind_vert_ids,
            pin_target=pin_target, press_dict=press_dict, progress_cb=progress_cb, resolver=resolver,
            role_u=role_u, scene=scene, sim_start_f=sim_start_f, sim_targets=sim_targets, slices=slices,
            track_id=track_id, view_layer=view_layer, waist_hold_bindings=waist_hold_bindings,
            wind_vec=wind_vec,
        )
    finally:
        if frame_changed and scene is not None and hasattr(scene, "frame_set"):
            scene.frame_set(orig_frame, subframe=orig_subframe)
            if view_layer is not None:
                view_layer.update()

    return publish_cloth_bake(
        _deferred_airflow_commits=_deferred_airflow_commits, airflow=airflow, bake_req=bake_req,
        cache_dir=cache_dir, colliders=colliders, compute_backend=compute_backend, coupled=coupled, dt=dt,
        exact_crossing_check=exact_crossing_check, ignored_parameters=ignored_parameters, inputs=inputs,
        loose_edge_filter=loose_edge_filter, modifier_ref=modifier_ref, n_frames=n_frames, obj=obj,
        preflight_targets=preflight_targets, press_dict=press_dict, publish_airflow_cache=publish_airflow_cache,
        remove_loose_edges=remove_loose_edges, results=results, role_u=role_u, scene=scene,
        sim_start_f=sim_start_f, slices=slices, solver_routing_reason=solver_routing_reason,
        stitch_stiffness=stitch_stiffness, t0=t0, track_id=track_id, use_floor=use_floor,
    )
