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
from .cloth_fabric_library import FABRIC_PRESETS
from .cloth_fabric_settings import motion_fabric, resolve_garment_fabric
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .deformable_solver_colliders import (
    _extract_evaluated_colliders, _make_evaluated_collider_query, _resolve_sim_target_and_colliders,
)
from .deformable_solver_core import DeformableSimSession, load_neural_step_weights
from .deformable_solver_helpers import (
    attach_tear_geonodes_modifier, bake_sim_frames_to_object, write_torn_face_attr,
    concat_coupled_cloth as _concat_coupled_cloth,
    extract_mesh_topology as _extract_mesh_topology,  # noqa: F401
)
from .deformable_solver_motion import moving_cloth_solver
from .deformable_solver_spec import (
    ATTR_TORN_FACE, CACHE_MOD_NAME, DEFORMABLE_BAKE_MODES, DEFORMABLE_META_PROP,
    DEFORMABLE_REST_SK, DEFORMABLE_ROLES, SOFT_BODY_PRESETS, TEAR_MOD_NAME, TEAR_NG_NAME,
)
from .refusal_codes import RefusalError
from .display_text import error_message
from .ui_text import plural_, rpt_

PENDING_TEAR_MOD_PROP = "_angelo_pending_tear_mod"
_LAST_DEFORMABLE_RECEIPT = {}


def last_deformable_receipt():
    return dict(_LAST_DEFORMABLE_RECEIPT)


def _check_not_linked(obj, label):
    if obj is None:
        return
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
                    if m is None:
                        m = target.modifiers.new(TEAR_MOD_NAME, "NODES")
                    m.node_group = old_ng
                elif m is not None:
                    target.modifiers.remove(m)
                if created_ng is not None and created_ng.users == 0:
                    bpy.data.node_groups.remove(created_ng)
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
    for mod_name in (CACHE_MOD_NAME, TEAR_MOD_NAME):
        m = obj.modifiers.get(mod_name)
        if m is not None:
            ng = getattr(m, "node_group", None) if m.type == "NODES" else None
            obj.modifiers.remove(m)
            if ng is not None and ng.name.startswith(TEAR_NG_NAME) and ng.users == 0:
                bpy.data.node_groups.remove(ng)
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
    wind_dir=(0.0, 1.0, 0.0), preserve_rest_shape=True, body_thickness_mm=None,
    self_collision=True, enable_dat=True, joint_body_dat=True, dat_gamma=0.85,
    stitch_stiffness=400.0, enable_plasticity=False, yield_strain=0.12, plastic_flow_rate=0.35,
    enable_tearing=False, tear_stretch_ratio=1.65, bake_mode="APPLY_FRAME",
    cache_dir=None, compute_backend="AUTO", optimizer_mode="AUTO",
    weights_npz_path=None, weights_sha256=None, track_id=None, view_layer=None,
):
    """Execute unified cloth / volumetric soft-body physics with DAT, coupling, tearing, plasticity, and baking."""
    if obj is None or obj.type != "MESH" or obj.data is None or not obj.data.vertices:
        raise ValueError("Deformable simulation requires a valid MESH target")

    blend_dir = Path(bpy.data.filepath).resolve().parent if getattr(bpy.data, "filepath", "") else None
    weights = (
        load_neural_step_weights(weights_npz_path, expected_sha256=weights_sha256, confined=True, blend_dir=blend_dir)
        if weights_npz_path else None
    )
    role_u = str(role or "CLOTH").upper()
    coupled = [o for o in (coupled_targets or ()) if o is not None and o != obj and o.type == "MESH" and o.data and o.data.vertices]
    sim_targets = [obj] + (coupled if role_u == "CLOTH" else [])
    verts, tris, edges, loose_edges, pin_ids, pin_targets, stiff_m, dens_m, bend_m, slices = _concat_coupled_cloth(
        sim_targets, pin_group, stiffness_group, density_group, bending_group, pin_target,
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
    if air_damping is None:
        air_damping = overrides.get("damping", 0.12)
    if body_thickness_mm is None:
        body_thickness_mm = overrides.get("clearance_mm", 3.0)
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
    sim_start_f = (
        int(getattr(scene, "frame_start", orig_frame))
        if (scene is not None and bake_req in ("SHAPE_KEYS", "POINT_CACHE_PC2") and n_frames > 1) else orig_frame
    )
    can_step = bool(colliders and scene is not None and hasattr(scene, "frame_set"))
    frame_changed = False

    def _sync_frame_colliders(f_idx):
        nonlocal frame_changed
        if not colliders:
            return None
        if can_step:
            tf = sim_start_f + f_idx
            if f_idx > 0 or tf != orig_frame or orig_subframe != 0.0:
                scene.frame_set(tf)
                frame_changed = True
                if view_layer is not None:
                    view_layer.update()
        dg = getattr(view_layer, "depsgraph", None) if view_layer is not None else None
        col_v, col_t = _extract_evaluated_colliders(colliders, depsgraph=dg)
        if sess.native is not None:
            if col_v is not None:
                solver.set_collider_mesh(col_v, col_t)
            return None
        return _make_evaluated_collider_query(col_v, col_t)

    baked_per_target, total_dat, last_stats = [[] for _ in slices], 0, {}
    peak_steps = int(substeps)
    first_output = int(scene.frame_start) if scene is not None and bake_req in ("SHAPE_KEYS", "POINT_CACHE_PC2") else sim_start_f
    peak_stretch, peak_frame = 1., first_output
    peak_p95_stretch, max_crossings, frames_with_crossings, slept_frames = 1.0, 0, 0, 0
    try:
        sleep_configured = bool(sess.set_local_sleep(local_sleep_steps)) if local_sleep_steps > 0 else False
        if role_u == "CLOTH":
            from .deformable_ortho_cloth import apply_mesh_panel_fabrics_to_session
            from .garment_interlining import apply_mesh_structure_to_session
            for t_obj, v0, _v1, t0, _t1 in slices:
                apply_mesh_panel_fabrics_to_session(sess, t_obj, fallback_preset=fabric_preset or "COTTON_POPLIN", vert_offset=v0, tri_offset=t0)
                apply_mesh_structure_to_session(sess, t_obj, vert_offset=v0)
        solver = moving_cloth_solver(sess, slices, colliders, n_frames, weights is not None, requested_fabric, bend_m)
        for f_idx in range(n_frames):
            body_q = _sync_frame_colliders(f_idx)
            last_stats = solver.step_frame(dt=dt, substeps=substeps, iterations=iterations, body_query=body_q, init_mode=init_mode)
            total_dat += last_stats["dat_truncations"]
            if last_stats.get("is_sleeping"):
                slept_frames += 1
            peak_steps = max(peak_steps, last_stats.get("contact_steps", 0))
            if last_stats["max_stretch_ratio"] > peak_stretch:
                peak_stretch, peak_frame = last_stats["max_stretch_ratio"], first_output + f_idx
            peak_p95_stretch = max(peak_p95_stretch, float(last_stats.get("p95_stretch_ratio", 1.0)))
            ce = int(last_stats.get("crossing_edges", -1))
            if ce > 0:
                frames_with_crossings += 1
                max_crossings = max(max_crossings, ce)
            surf_w = solver.current_surface_positions()
            for idx, (_t_obj, v0, v1, _t0, _t1) in enumerate(slices):
                r_inv_t, t_inv = inv_xforms[idx]
                baked_per_target[idx].append((surf_w[v0:v1] @ r_inv_t + t_inv).astype(np.float32))
    finally:
        sess.close()
        if frame_changed and scene is not None and hasattr(scene, "frame_set"):
            scene.frame_set(orig_frame, subframe=orig_subframe)
            if view_layer is not None:
                view_layer.update()

    primary_bake = ("APPLY_FRAME", "", 0)
    for idx, (t_obj, _v0, _v1, t0, t1) in enumerate(slices):
        b_res = bake_sim_frames_to_object(
            t_obj, scene, baked_per_target[idx], bake_mode=bake_mode, cache_dir=cache_dir, track_id=track_id,
        )
        if idx == 0:
            primary_bake = b_res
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
                compute_backend=compute_backend, optimizer_mode=optimizer_mode, weights_npz_path=weights_npz_path,
                weights_sha256=weights_sha256, track_id=track_id, view_layer=view_layer,
            )

    nn_active = bool(sess.weights is not None and sess.optimizer_mode != "ANALYTICAL")
    sleep_note = "" if local_sleep_steps == 0 else (
        "native_sleep_unavailable_or_numpy_backend" if not sleep_configured else (
            "sleep_deferred_while_neural_optimizer_active_use_ANALYTICAL" if nn_active else ""
        )
    )
    bake_u, cache_path, shape_keys_written = primary_bake
    meta = {
        "role": role_u, "frames": n_frames, "bake_mode": bake_u, "bake_mode_effective": bake_u,
        "coupled_targets_count": len(coupled), "collider_count": len(colliders), "peak_substeps": peak_steps,
        "dat_truncations": int(total_dat), "torn_faces": int(last_stats.get("torn_faces", 0)),
        "max_stretch_ratio": last_stats.get("max_stretch_ratio", 1.0), "tet_count": int(last_stats.get("tet_count", 0)),
        "loose_stitch_edges": len(loose_edges), "neural_weights_active": nn_active,
        "requested_backend": getattr(sess, "requested_backend", compute_backend),
        "effective_backend": last_stats.get("compute_backend", sess.active_backend),
        "compute_backend": last_stats.get("compute_backend", sess.active_backend),
        "fallback_reason": getattr(sess, "fallback_reason", ""),
        "device_name": last_stats.get("device_name", sess.device_name),
        "step_ms": float(last_stats.get("step_ms", 0.0)),
        "local_sleep_steps": local_sleep_steps, "local_sleep_active": bool(sleep_configured and not nn_active),
        "local_sleep_note": sleep_note, "slept_frames": int(slept_frames),
        "is_sleeping": bool(last_stats.get("is_sleeping", False)),
        "shape_keys_written": shape_keys_written, "cache_path": cache_path,
    }
    if role_u == "CLOTH":
        meta.update(
            peak_stretch_ratio=peak_stretch,
            peak_stretch_frame=peak_frame,
            p95_stretch_ratio=round(float(last_stats.get("p95_stretch_ratio", peak_p95_stretch)), 4),
            peak_p95_stretch_ratio=round(float(peak_p95_stretch), 4),
            crossing_edges_final=int(last_stats.get("crossing_edges", -1)),
            max_crossing_edges=int(max_crossings),
            frames_with_crossings=int(frames_with_crossings),
        )
    for t_obj, _v0, _v1, _t0, _t1 in slices:
        t_obj.data[DEFORMABLE_META_PROP] = json.dumps(meta)
    return meta


def apply_deformable_physics_sim(context, obj, operation):
    """Staged transactional kernel for ``deformable_physics_sim``."""
    params = operation["parameters"]
    _mesh(context, obj)
    _check_not_linked(obj, "deformable_physics_sim target")  # i18n: model-facing staged action refusal label
    colliders = []
    for ref in params["colliders"]:
        c_obj = context.resolve(ref)
        _mesh(context, c_obj, readonly=True)
        colliders.append(c_obj)
    coupled_objs = []
    for ref in params.get("coupled_targets") or ():
        co_obj = context.resolve(ref)
        _mesh(context, co_obj)
        _check_not_linked(co_obj, "deformable_physics_sim coupled target")  # i18n: model-facing staged action refusal label
        coupled_objs.append(co_obj)
    pin_target = None
    if params["pin_target"] is not None:
        pin_target = context.resolve(params["pin_target"])
        _mesh(context, pin_target, readonly=True)

    op = params["operation"]
    try:
        if op == "RESET_REST":
            res = reset_deformable_rest(obj)
        else:
            frames = 1 if op == "STEP_FRAME" else params["frames"]
            # Staged transactional execution never writes external disk files; map POINT_CACHE_PC2 -> SHAPE_KEYS in stage.
            bmode = "SHAPE_KEYS" if params["bake_mode"] == "POINT_CACHE_PC2" else params["bake_mode"]
            res = run_deformable_simulation(
                obj, context.scene, role=params["role"], colliders=colliders, coupled_targets=coupled_objs,
                pin_target=pin_target, pin_group=params["pin_group"] or "",
                stiffness_group=params["stiffness_group"] or "", density_group=params["density_group"] or "",
                bending_group=params["bending_group"] or "", soft_attach=params["soft_attach"],
                attach_stiffness=params["attach_stiffness"],
                attach_max_force_n=params.get("attach_max_force_n", 0.0),
                fabric_preset=params["fabric_preset"],
                soft_body_preset=params["soft_body_preset"], tet_resolution=params["tet_resolution"],
                frames=frames, substeps=params["substeps"], iterations=params["iterations"],
                chebyshev_rho=params.get("chebyshev_rho", 0.0),
                strain_limit=params.get("strain_limit", 0.0),
                local_sleep_steps=params.get("local_sleep_steps", 0),
                crossing_repair=params.get("crossing_repair", False),
                init_mode=params["init_mode"], gravity_z=params["gravity_z"], air_damping=params["air_damping"],
                wind_strength=params["wind_strength"], wind_dir=params["wind_dir"],
                preserve_rest_shape=params["preserve_rest_shape"], body_thickness_mm=params["body_thickness_mm"],
                self_collision=params["self_collision"], enable_dat=params["enable_dat"],
                joint_body_dat=params["joint_body_dat"], dat_gamma=params["dat_gamma"],
                stitch_stiffness=params["stitch_stiffness"], enable_plasticity=params["enable_plasticity"],
                yield_strain=params["yield_strain"], plastic_flow_rate=params["plastic_flow_rate"],
                enable_tearing=params["enable_tearing"], tear_stretch_ratio=params["tear_stretch_ratio"],
                bake_mode=bmode, compute_backend=params["compute_backend"], optimizer_mode=params["optimizer_mode"],
                weights_npz_path=params["weights_npz_path"], weights_sha256=params["weights_sha256"],
                track_id=context.track_id, view_layer=context.view_layer,
            )
            res["bake_mode_effective"] = bmode
    except Exception as err:
        from . import policy_deny_read
        if isinstance(err, policy_deny_read.Denied):
            raise RefusalError("deformable_physics_sim: %s" % err, code="DECLINED",
                               details={"policy": "deny_read"}) from err
        if isinstance(err, ValueError):
            raise RefusalError("deformable_physics_sim: %s" % err, code="VALIDATION") from err
        raise

    _update_stage(context)
    writes = {}
    if op != "RESET_REST":
        for ref in params.get("coupled_targets") or ():
            if not ref.startswith("$"):
                writes[ref] = ["object", "mesh", "modifiers", "kind:deformable_physics_sim"]  # i18n: staged program mutation token
    extra = {"writes": writes} if writes else {}
    return _readback(obj, operation, sim_operation=op, **extra, **res)


class ANGELO_OT_deformable_simulate(bpy.types.Operator):
    """Simulate unified cloth or volumetric tetrahedral soft-body physics with DAT collision, plasticity, and tearing"""

    bl_idname = "angelo.deformable_simulate"
    bl_label = "Unified Cloth & Soft-Body Physics"
    bl_description = "Simulate cloth or tetrahedral soft-body physics with DAT collision, plasticity, and tearing"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    body_name: bpy.props.StringProperty(name="Body", default="", options={"SKIP_SAVE"})
    collider_names: bpy.props.StringProperty(name="Colliders", default="", options={"SKIP_SAVE"},
                                              description="Comma-separated mesh names. Leave blank to use selected meshes")
    pin_group: bpy.props.StringProperty(name="Pin Group", default="")
    stiffness_group: bpy.props.StringProperty(name="Stiffness Group", default="")
    density_group: bpy.props.StringProperty(name="Density Group", default="")
    bending_group: bpy.props.StringProperty(name="Bending Group", default="")
    role: bpy.props.EnumProperty(name="Role", items=[(r, r.replace("_", " ").title(), "") for r in DEFORMABLE_ROLES], default="CLOTH")
    fabric_preset: bpy.props.EnumProperty(name="Fabric", items=[(f, f.replace("_", " ").title(), "") for f in (*FABRIC_PRESETS, "AUTO")], default="AUTO", options={"SKIP_SAVE"})
    soft_body_preset: bpy.props.EnumProperty(name="Soft Body", items=[(s, s.replace("_", " ").title(), "") for s in SOFT_BODY_PRESETS], default="SQUISHY_RUBBER")
    frames: bpy.props.IntProperty(name="Frames", default=12, min=1, max=240)
    substeps: bpy.props.IntProperty(name="Substeps", default=4, min=1, max=40)
    enable_dat: bpy.props.BoolProperty(name="Penetration-Free DAT", default=True)
    crossing_repair: bpy.props.BoolProperty(name="Repair Self-Crossings", default=False)
    enable_plasticity: bpy.props.BoolProperty(name="Plasticity", default=False)
    enable_tearing: bpy.props.BoolProperty(name="Tearing / Fracture", default=False)
    wind_strength: bpy.props.FloatProperty(name="Wind", default=0.0, min=0.0, max=50.0)
    bake_mode: bpy.props.EnumProperty(name="Bake Mode", items=[(m, m.replace("_", " ").title(), "") for m in DEFORMABLE_BAKE_MODES], default="APPLY_FRAME")

    def execute(self, context):
        try:
            _scope, scene, layer, obj, colliders = _resolve_sim_target_and_colliders(
                context, self.target_name, self.collider_names, self.body_name,
            )
            check_writable_targets([obj])
            check_readable_meshes(colliders)
            res = run_deformable_simulation(
                obj, scene, role=self.role, colliders=colliders,
                pin_group=self.pin_group, stiffness_group=self.stiffness_group,
                density_group=self.density_group, bending_group=self.bending_group,
                fabric_preset=self.fabric_preset, soft_body_preset=self.soft_body_preset,
                frames=self.frames, substeps=self.substeps,
                enable_dat=self.enable_dat, crossing_repair=self.crossing_repair,
                enable_plasticity=self.enable_plasticity,
                enable_tearing=self.enable_tearing, wind_strength=self.wind_strength,
                bake_mode=self.bake_mode, view_layer=layer,
            )
            if layer is not None:
                layer.update()
        except (ValueError, OSError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_DEFORMABLE_RECEIPT.clear()
        _LAST_DEFORMABLE_RECEIPT.update(res)
        if self.role == "CLOTH":
            self.report({"INFO"}, rpt_("Simulated {frames} frames · {count} colliders · Peak stretch {ratio}× at frame {frame}",
                                      frames=res["frames"], count=res["collider_count"],
                                      ratio=res["peak_stretch_ratio"], frame=res["peak_stretch_frame"]))
        else:
            frames_txt = plural_(int(res["frames"]), "{count} frame", "{count} frames")
            colliders_txt = plural_(int(res["collider_count"]), "{count} collider", "{count} colliders")
            self.report({"INFO"}, rpt_("Simulated {frames} ({role}, {colliders})",
                                      frames=frames_txt, role=res["role"], colliders=colliders_txt))
        return {"FINISHED"}


class ANGELO_OT_deformable_reset(bpy.types.Operator):
    """Restore unified cloth or soft-body mesh to its pre-simulation rest shape"""

    bl_idname = "angelo.deformable_reset"
    bl_label = "Reset Deformable Simulation"
    bl_description = "Restore simulated cloth or soft-body mesh to its pre-simulation rest shape"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")

    def execute(self, context):
        try:
            _scope, _scene, layer, obj, _col = _resolve_sim_target_and_colliders(context, self.target_name)
            check_writable_targets([obj]); res = reset_deformable_rest(obj)
            if layer is not None: layer.update()
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err)); return {"CANCELLED"}
        _LAST_DEFORMABLE_RECEIPT.clear(); _LAST_DEFORMABLE_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Reset deformable mesh '{name}'", name=obj.name)); return {"FINISHED"}


CLASSES = (ANGELO_OT_deformable_simulate, ANGELO_OT_deformable_reset)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
