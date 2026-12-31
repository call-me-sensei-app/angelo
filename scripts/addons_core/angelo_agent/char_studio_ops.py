# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender runtime & staged scene-program kernels for Angelo v3.3.0 Character Studio.

Implements:
- ``run_char_measure``: read-only anthropometric tape survey, extremity audit & canonical cameras
- ``run_char_proportion_sculpt``: smooth proportion sculpting + Woodbury measurement pinning
- ``run_char_extremity_detail``: foot/hand padding, plantar ground squash & nail-bed sculpting
- ``run_char_skin_reduce``: exact 1..4-bone simplex-QP motion-fitted skin weight reduction
- ``apply_char_studio_op``: unified staged dispatcher for all 6 Character & Textile Studio verbs
"""

import math

import bpy
from mathutils import Euler, Matrix
import numpy as np

from . import (
    char_measure_math as cmeas,
    char_sculpt_math as csculpt,
    char_skin_reduce_math as cskin,
    cloth_body_eval as cbe,
    garment_textile_ops as gtex,
)
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .cloth_refit_weights import find_body_armature
from .refusal_codes import RefusalError


def _require_editable_mesh(obj, label):
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise RefusalError(f"{label} requires a MESH object", code="VALIDATION")
    if obj.library or getattr(obj, "override_library", None) or obj.data.library or getattr(obj.data, "override_library", None):
        raise RefusalError(f"{label} cannot edit linked or library-override mesh '{obj.name}'", code="UNSUPPORTED")
    if getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
        raise RefusalError(f"{label} requires Object Mode on '{obj.name}' (exit Edit/Sculpt mode first)", code="VALIDATION")
    if obj.data.users - int(bool(obj.data.use_fake_user)) > 1:
        raise RefusalError(f"{label} requires single-user mesh data on '{obj.name}'", code="VALIDATION")
    if len(obj.data.vertices) < 4:
        raise RefusalError(f"{label} requires a mesh with at least 4 vertices", code="VALIDATION")
    if abs(float(obj.matrix_world.determinant())) < 1e-12:
        raise RefusalError(f"{label} requires an invertible transform (non-zero scale) on '{obj.name}'", code="VALIDATION")


def _extract_mesh_arrays(obj, *, world_space=True, include_tris=False, eval_shape_keys=True):
    """Return ``(verts, edges)`` or ``(verts, edges, tris)`` respecting active shape keys."""
    mesh = obj.data
    n_v = len(mesh.vertices)
    if eval_shape_keys and getattr(mesh, "shape_keys", None) is not None:
        local_co, _used = cbe.eval_shape_key_rest_local(obj)
        verts = np.asarray(local_co, dtype=np.float64)
    else:
        co = np.empty(n_v * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", co)
        verts = co.reshape(n_v, 3)
    if world_space:
        mw = np.asarray(obj.matrix_world, dtype=np.float64)
        verts = verts @ mw[:3, :3].T + mw[:3, 3]
    n_e = len(mesh.edges)
    if n_e > 0:
        ev = np.empty(n_e * 2, dtype=np.int32); mesh.edges.foreach_get("vertices", ev); edges = ev.reshape(n_e, 2)
    else:
        edges = np.zeros((0, 2), dtype=np.int32)
    if not include_tris:
        return verts, edges
    mesh.calc_loop_triangles()
    n_t = len(mesh.loop_triangles)
    if n_t > 0:
        tv = np.empty(n_t * 3, dtype=np.int32); mesh.loop_triangles.foreach_get("vertices", tv); tris = tv.reshape(n_t, 3)
        if world_space and float(obj.matrix_world.to_3x3().determinant()) < 0.0:
            tris = tris[:, ::-1].copy()
    else:
        tris = np.zeros((0, 3), dtype=np.int32)
    return verts, edges, tris


def _extract_bone_anchors(arm_obj, *, obj=None, world_space=True):
    """Extract optional anatomical Z anchors from a humanoid armature in matching coordinate space."""
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.data is None:
        return None
    if world_space:
        xf = arm_obj.matrix_world
    elif obj is not None and abs(float(obj.matrix_world.determinant())) > 1e-12:
        xf = obj.matrix_world.inverted() @ arm_obj.matrix_world
    else:
        xf = Matrix.Identity(4)
    anchors = {}
    for b in arm_obj.data.bones:
        low = b.name.lower()
        head = xf @ b.head_local
        tail = xf @ b.tail_local
        if any(tok in low for tok in ("pelvis", "hips", "hip")) and "hip_z" not in anchors:
            anchors["hip_z"] = float(head.z)
        elif "neck" in low and "neck_z" not in anchors:
            anchors["neck_z"] = float(head.z)
        elif any(tok in low for tok in ("shin", "calf", "lowerleg")) and "knee_z" not in anchors:
            anchors["knee_z"] = float(head.z)
            anchors["ankle_z"] = float(tail.z)
    return anchors or None


def _write_mesh_or_shapekey(obj, new_verts_world, *, write_as_shape_key=False,
                            shape_key_name="Angelo_Sculpt", stage=None):
    """Write ``new_verts_world`` back into ``obj.data`` (handling existing shape keys cleanly)."""
    mesh = obj.data
    inv_mw = np.asarray(obj.matrix_world.inverted(), dtype=np.float64)
    local_v = new_verts_world @ inv_mw[:3, :3].T + inv_mw[:3, 3]
    flat = np.ascontiguousarray(local_v, dtype=np.float32).ravel()

    if write_as_shape_key:
        key_name = (shape_key_name or "").strip()[:63] or "Angelo_Sculpt"
        if mesh.shape_keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
            if stage is not None and hasattr(stage, "track_id"):
                stage.track_id(mesh.shape_keys)
        ref_key = mesh.shape_keys.reference_key or mesh.shape_keys.key_blocks[0]
        if key_name == ref_key.name:
            raise RefusalError(f"shape_key_name cannot overwrite reference key '{ref_key.name}'", code="VALIDATION")
        sk = mesh.shape_keys.key_blocks.get(key_name)
        if sk is None:
            sk = obj.shape_key_add(name=key_name, from_mix=False)
        # Preserve existing relative keys: store delta on top of Basis so active mix reaches local_v.
        if len(mesh.shape_keys.key_blocks) > 2:
            cur_eval, _ = cbe.eval_shape_key_rest_local(obj)
            n = len(mesh.vertices)
            ref_co = np.empty(n * 3, dtype=np.float32)
            ref_key.data.foreach_get("co", ref_co)
            old_sk = np.empty(n * 3, dtype=np.float32)
            sk.data.foreach_get("co", old_sk)
            base_wo_sk = cur_eval - (old_sk.reshape(n, 3).astype(np.float64) - ref_co.reshape(n, 3).astype(np.float64)) * float(sk.value)
            target_sk = ref_co.reshape(n, 3).astype(np.float64) + (local_v - base_wo_sk)
            sk.data.foreach_set("co", np.ascontiguousarray(target_sk, dtype=np.float32).ravel())
        else:
            sk.data.foreach_set("co", flat)
        sk.value = 1.0
        mesh.update()
        return {"written_to": "SHAPE_KEY", "shape_key": sk.name}

    if getattr(mesh, "shape_keys", None) is not None and len(mesh.shape_keys.key_blocks) > 0:
        cur_eval, _ = cbe.eval_shape_key_rest_local(obj)
        delta_local = local_v - cur_eval
        n = len(mesh.vertices)
        buf = np.empty(n * 3, dtype=np.float32)
        for kb in mesh.shape_keys.key_blocks:
            if kb.name == "_Angelo_ParamBase":
                continue
            kb.data.foreach_get("co", buf)
            upd = buf.reshape(n, 3).astype(np.float64) + delta_local
            kb.data.foreach_set("co", np.ascontiguousarray(upd, dtype=np.float32).ravel())
        mesh.vertices.foreach_get("co", buf)
        upd_m = buf.reshape(n, 3).astype(np.float64) + delta_local
        mesh.vertices.foreach_set("co", np.ascontiguousarray(upd_m, dtype=np.float32).ravel())
        mesh.update()
        return {"written_to": "MESH_AND_SHAPE_KEYS", "shape_key": None}

    mesh.vertices.foreach_set("co", flat)
    mesh.update()
    return {"written_to": "MESH", "shape_key": None}


def run_char_measure(obj, *, armature=None, space="WORLD", facing_axis="AUTO",
                     include_extremities=True, include_cameras=True, camera_lens_mm=50.0,
                     audit_pose_overlap=False, include_csv=False, include_cross_sections=False,
                     cross_section_rings=48, view_layer=None):
    """Run read-only anthropometric survey, extremity metrics & canonical close-up cameras."""
    if obj is None or obj.type != "MESH" or obj.data is None or len(obj.data.vertices) < 4:
        raise RefusalError("char_measure requires a MESH object with at least 4 vertices", code="VALIDATION")
    if getattr(obj.data, "is_editmode", False):
        raise RefusalError(f"char_measure requires Object Mode on '{obj.name}'", code="VALIDATION")
    world_sp = str(space).upper() != "LOCAL"
    arm = armature or find_body_armature(obj)
    verts, edges, tris = _extract_mesh_arrays(obj, world_space=world_sp, include_tris=True, eval_shape_keys=True)
    anchors = _extract_bone_anchors(arm, obj=obj, world_space=world_sp)
    report = cmeas.compute_anthropometric_report(
        verts, edges, tris=tris, bone_anchors=anchors, facing_axis=facing_axis,
        include_extremities=bool(include_extremities), include_cameras=bool(include_cameras),
        camera_lens_mm=float(camera_lens_mm),
    )
    report.update(object=obj.name, space=("WORLD" if world_sp else "LOCAL"),
                  armature=(arm.name if arm is not None else None), vertex_count=len(obj.data.vertices))
    if audit_pose_overlap:
        from .char_pose_ops import run_evaluated_pose_overlap_audit
        report["pose_overlap_audit"] = run_evaluated_pose_overlap_audit(obj, view_layer=view_layer)
    if include_csv:
        from .char_measure_csv import format_measure_csv
        report["csv_text"] = format_measure_csv(report)
    from .studios.parametric_character.coupled_recipe import apply_measure_extras
    return apply_measure_extras(obj, verts, report, tris=tris, include_cross_sections=include_cross_sections, cross_section_rings=cross_section_rings)


def run_char_proportion_sculpt(obj, params, *, armature=None, scene=None,
                               explicit_garments=None, explicit_trims=None, hair_obj=None, stage=None):
    """Apply parametric body sculpting with Woodbury pinning, cross-section mm fit & coupled cascade."""
    from .studios.parametric_character import coupled_recipe as crec
    _require_editable_mesh(obj, "char_proportion_sculpt")
    arm = armature or find_body_armature(obj)
    verts, edges, tris = _extract_mesh_arrays(obj, world_space=True, include_tris=True, eval_shape_keys=True)
    eff_p, base_v = crec.prepare_coupled_sculpt(obj, verts, params, stage=stage)
    lm = cmeas.infer_landmarks(base_v, edges, bone_anchors=_extract_bone_anchors(arm, obj=obj, world_space=True), tris=tris)
    targets = eff_p.get("target_measures_cm") or None
    if targets and any(v is not None for v in targets.values()):
        new_v, solved_p, pin_rec = csculpt.solve_pinned_proportions(
            base_v, edges, lm, eff_p, targets, iterations=int(eff_p.get("pin_iterations", 4)),
            damping=float(eff_p.get("pin_damping", 0.15)), bone_anchors=None, tris=tris,
        )
    else:
        solved_p, pin_rec = dict(eff_p), {"pinned": [], "iterations": 0, "max_error_mm": 0.0}
        new_v = csculpt.deform_body_proportions(base_v, lm, solved_p)
    new_v, xs_metrics = crec.apply_cross_section_fit(new_v, params, facing_axis=lm.get("facing_axis", "-Y"))
    write_info = _write_mesh_or_shapekey(
        obj, new_v, write_as_shape_key=bool(params.get("write_as_shape_key", False)),
        shape_key_name=params.get("shape_key_name") or "Angelo_Proportions", stage=stage,
    )
    cascade_rec = crec.finalize_coupled_sculpt(
        obj, base_v, new_v, params, body_tris=tris, scene=scene, armature=arm,
        explicit_garments=explicit_garments, explicit_trims=explicit_trims, hair_obj=hair_obj, stage=stage,
    )
    after_rep = cmeas.compute_anthropometric_report(
        new_v, edges, tris=tris, bone_anchors=None, include_extremities=False, include_cameras=False,
    )
    if targets and xs_metrics is not None and pin_rec.get("pinned"):
        meas_now = after_rep["measurements"]
        pin_rec["max_error_mm"] = round(max((abs(float(meas_now[k]) - float(targets[k])) * 10.0 for k in targets if targets.get(k) is not None and k in meas_now), default=0.0), 3)
    out = {
        "object": obj.name, **write_info,
        "max_displacement_mm": round(float(np.max(np.linalg.norm(new_v - base_v, axis=1)) * 1000.0), 3),
        "measurements": after_rep["measurements"], "symmetry": after_rep["symmetry"], "pinning": pin_rec,
        "solved_controls": {
            k: round(float(solved_p[k]), 4)
            for k in ("height_cm", "shoulder_scale", "chest_scale", "waist_scale", "hip_scale",
                      "thigh_scale", "calf_scale", "leg_length_scale") if solved_p.get(k) is not None
        },
    }
    if xs_metrics is not None:
        out["cross_section_fit"] = xs_metrics
    if cascade_rec is not None:
        out["coupled_cascade"] = cascade_rec
    return out


def run_char_extremity_detail(obj, params, *, armature=None, stage=None):
    """Apply anatomical foot/hand padding, plantar squash, toe grooves, and nail-bed seating."""
    _require_editable_mesh(obj, "char_extremity_detail")
    arm = armature or find_body_armature(obj)
    verts, edges = _extract_mesh_arrays(obj, world_space=True, eval_shape_keys=True)
    anchors = _extract_bone_anchors(arm, obj=obj, world_space=True)
    new_v, stats = csculpt.deform_extremity_detail(verts, edges, params, bone_anchors=anchors)
    write_info = _write_mesh_or_shapekey(
        obj, new_v,
        write_as_shape_key=bool(params.get("write_as_shape_key", False)),
        shape_key_name=params.get("shape_key_name") or "Angelo_Extremity",
        stage=stage,
    )
    return {"object": obj.name, **write_info, **stats}


def _sample_armature_pose_deltas(arm_obj, deform_bones, *, pose_suite="AUTO_HUMANOID",
                                 pose_samples=12, scene=None, view_layer=None, stage=None):
    """Sample world-space bone affine delta matrices ``(P, B, 3, 4)`` inside the active/stage scene."""
    if abs(float(arm_obj.matrix_world.determinant())) < 1e-12:
        raise RefusalError(f"Armature '{arm_obj.name}' has a singular (zero-scale) transform", code="VALIDATION")
    scn = scene or bpy.context.scene
    vlay = view_layer or bpy.context.view_layer
    saved_frame = scn.frame_current
    saved_subframe = float(getattr(scn, "frame_subframe", 0.0))
    saved_pose_pos = getattr(arm_obj.data, "pose_position", "POSE")
    saved_pose = []
    for pb in arm_obj.pose.bones:
        saved_pose.append((
            pb.name, pb.rotation_mode, pb.location.copy(), pb.rotation_euler.copy(),
            pb.rotation_quaternion.copy(), tuple(pb.rotation_axis_angle), pb.scale.copy(),
        ))

    b_names = [b.name for b in deform_bones]
    bind_inv = [arm_obj.data.bones[name].matrix_local.inverted() for name in b_names]
    arm_mw = arm_obj.matrix_world.copy()
    arm_inv = arm_mw.inverted()
    deltas = []
    frame_changed = False

    def _capture_current_pose():
        if stage is not None:
            _update_stage(stage)
        else:
            vlay.update()
        dg = vlay.depsgraph
        dg.update()
        eval_arm = arm_obj.evaluated_get(dg)
        pose_mats = np.zeros((len(b_names), 3, 4), dtype=np.float64)
        for bi, bname in enumerate(b_names):
            pb = eval_arm.pose.bones.get(bname)
            if pb is None:
                continue
            t_world = arm_mw @ pb.matrix @ bind_inv[bi] @ arm_inv
            arr = np.asarray(t_world, dtype=np.float64)[:3, :4]
            arr[0, 0] -= 1.0
            arr[1, 1] -= 1.0
            arr[2, 2] -= 1.0
            pose_mats[bi] = arr
        deltas.append(pose_mats)

    try:
        if saved_pose_pos == "REST":
            arm_obj.data.pose_position = "POSE"
        has_action = bool(arm_obj.animation_data and arm_obj.animation_data.action)
        if pose_suite == "ACTIVE_ACTION" and not has_action:
            raise RefusalError(f"pose_suite='ACTIVE_ACTION' requires an active Action on '{arm_obj.name}'", code="VALIDATION")
        if pose_suite in ("ACTIVE_ACTION", "BOTH") and has_action:
            act = arm_obj.animation_data.action
            f0, f1 = int(act.frame_range[0]), int(act.frame_range[1])
            n_act = max(2, min(int(pose_samples), max(2, f1 - f0 + 1)))
            frames = sorted({int(round(f0 + (f1 - f0) * i / max(1, n_act - 1))) for i in range(n_act)})
            for fr in frames:
                scn.frame_set(fr)
                frame_changed = True
                _capture_current_pose()

        if pose_suite in ("AUTO_HUMANOID", "BOTH") or len(deltas) < 2:
            n_auto = max(4, int(pose_samples) - len(deltas)) if pose_suite == "BOTH" else max(4, int(pose_samples))
            for pb in arm_obj.pose.bones:
                pb.location = (0.0, 0.0, 0.0)
                pb.scale = (1.0, 1.0, 1.0)
                pb.rotation_mode = "XYZ"
                pb.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
            for pi in range(n_auto):
                phase = (2.0 * math.pi * (pi + 1)) / float(n_auto)
                for bi, bname in enumerate(b_names):
                    pb = arm_obj.pose.bones.get(bname)
                    if pb is None:
                        continue
                    low = bname.lower()
                    is_digit = any(tok in low for tok in ("thumb", "index", "middle", "ring", "pinky", "little", "toe", "finger"))
                    amp = 0.72 if is_digit else 0.42
                    s = 1.0 if (bi % 2 == 0) else -1.0
                    pb.rotation_euler = Euler((
                        amp * math.sin(phase + 0.55 * bi) * s,
                        (0.18 if is_digit else 0.28) * math.cos(phase * 1.5 + 0.37 * bi),
                        (0.14 if is_digit else 0.34) * math.sin(phase * 0.75 + 0.83 * bi),
                    ), "XYZ")
                _capture_current_pose()
    finally:
        # Restore frame FIRST (if stepped) so unkeyed edits on animated channels aren't overwritten, then restore pose!
        if frame_changed:
            scn.frame_set(saved_frame, subframe=saved_subframe)
        if saved_pose_pos == "REST":
            arm_obj.data.pose_position = "REST"
        for name, rmode, loc, reul, rquat, raa, sc in saved_pose:
            pb = arm_obj.pose.bones.get(name)
            if pb is not None:
                pb.rotation_mode = rmode
                pb.location = loc
                pb.rotation_euler = reul
                pb.rotation_quaternion = rquat
                pb.rotation_axis_angle = raa
                pb.scale = sc
        if stage is not None:
            _update_stage(stage)
        else:
            vlay.update()

    return np.stack(deltas, axis=0)


def run_char_skin_reduce(obj, params, *, armature=None, scene=None, view_layer=None, stage=None):
    """Run exact 1..4-bone simplex-QP motion-fitted skin-weight reduction on ``obj``."""
    _require_editable_mesh(obj, "char_skin_reduce")
    arm = armature or find_body_armature(obj)
    if arm is None or arm.type != "ARMATURE" or not len(arm.data.bones):
        raise RefusalError("char_skin_reduce requires a rigged mesh with an Armature modifier or explicit armature", code="VALIDATION")
    if stage is not None and arm.name not in stage.scene.objects:
        raise RefusalError(
            f"Staged char_skin_reduce requires armature '{arm.name}' to be declared in read_set/write_set so live rigs stay isolated",
            code="VALIDATION",
        )

    deform_bones = [b for b in arm.data.bones if b.use_deform]
    if not deform_bones:
        raise RefusalError(f"Armature '{arm.name}' has no deforming bones (use_deform=True)", code="VALIDATION")
    bone_to_idx = {b.name: i for i, b in enumerate(deform_bones)}
    vg_to_bone = {vg.index: bone_to_idx[vg.name] for vg in obj.vertex_groups if vg.name in bone_to_idx}
    if not vg_to_bone:
        raise RefusalError(f"Mesh '{obj.name}' has no vertex groups matching deforming bones of '{arm.name}'", code="VALIDATION")
    locked_deform = [vg.name for vg in obj.vertex_groups if vg.index in vg_to_bone and getattr(vg, "lock_weight", False)]
    if locked_deform:
        raise RefusalError(f"char_skin_reduce cannot modify locked deform vertex group(s): {', '.join(locked_deform[:5])}", code="VALIDATION")

    verts_world, _edges = _extract_mesh_arrays(obj, world_space=True, eval_shape_keys=True)
    vert_weights = [
        [(vg_to_bone[g.group], float(g.weight)) for g in v.groups if g.group in vg_to_bone and g.weight > 1e-9]
        for v in obj.data.vertices
    ]

    f_scale = float(params.get("finger_weight_scale", 2.0))
    bone_scales = np.array([
        f_scale if any(tok in b.name.lower() for tok in ("thumb", "index", "middle", "ring", "pinky", "little", "toe", "finger")) else 1.0
        for b in deform_bones
    ], dtype=np.float64)

    pose_deltas = _sample_armature_pose_deltas(
        arm, deform_bones,
        pose_suite=str(params.get("pose_suite", "AUTO_HUMANOID")).upper(),
        pose_samples=int(params.get("pose_samples", 12)),
        scene=scene or (stage.scene if stage is not None else None),
        view_layer=view_layer or (stage.view_layer if stage is not None else None),
        stage=stage,
    )

    new_weights, stats = cskin.reduce_skin_weights_motion_fitted(
        verts_world, vert_weights, pose_deltas,
        max_influences=int(params.get("max_influences", 4)),
        candidate_limit=int(params.get("candidate_limit", 16)),
        fit_strength=float(params.get("fit_strength", 0.85)),
        regularization=float(params.get("regularization", 0.5)),
        bone_scales=bone_scales,
        prune_threshold=float(params.get("prune_threshold", 1e-4)),
        only_over_limit=bool(params.get("only_over_limit", True)),
    )
    modified_mask = stats.pop("modified_mask", None)
    touched_verts = [vi for vi, flag in enumerate(modified_mask) if flag] if modified_mask is not None else list(range(len(obj.data.vertices)))

    # Write reduced deform weights ONLY on modified vertices (leaving compliant & utility groups untouched).
    if touched_verts:
        deform_vg_by_idx = {bone_to_idx[vg.name]: vg for vg in obj.vertex_groups if vg.name in bone_to_idx}
        for vg in deform_vg_by_idx.values():
            vg.remove(touched_verts)
        per_bone_writes = {bi: [] for bi in deform_vg_by_idx}
        for vi in touched_verts:
            for bi, w in new_weights[vi]:
                if bi in per_bone_writes:
                    per_bone_writes[bi].append((vi, w))
        for bi, entries in per_bone_writes.items():
            vg = deform_vg_by_idx[bi]
            for vi, w in entries:
                vg.add([vi], float(w), "REPLACE")
        obj.data.update()

    return {"object": obj.name, "armature": arm.name, "max_influences": int(params.get("max_influences", 4)), **stats}


def apply_char_studio_op(context, obj, operation):
    """Unified staged scene-program dispatcher for all 6 Character & Textile Studio verbs."""
    kind = operation["kind"]
    p = operation["parameters"]
    _mesh(context, obj, readonly=(kind == "char_measure"))
    _update_stage(context)

    def _opt(key):
        ref = p.get(key)
        return context.resolve(ref) if ref else None

    if kind == "char_measure":
        res = run_char_measure(
            obj, armature=_opt("armature"), space=p["space"], facing_axis=p["facing_axis"],
            include_extremities=p["include_extremities"], include_cameras=p["include_cameras"],
            camera_lens_mm=p["camera_lens_mm"], audit_pose_overlap=bool(p.get("audit_pose_overlap", False)),
            include_csv=bool(p.get("include_csv", False)), include_cross_sections=bool(p.get("include_cross_sections", False)),
            cross_section_rings=int(p.get("cross_section_rings", 48)), view_layer=getattr(context, "view_layer", None),
        )
        return _readback(obj, operation, **res)
    if kind == "char_proportion_sculpt":
        from .studios.parametric_character.coupled_recipe import resolve_staged_cascade_targets
        cg, ct, ch, writes = resolve_staged_cascade_targets(context, p, _mesh)
        res = run_char_proportion_sculpt(obj, p, armature=_opt("armature"), scene=context.scene,
                                         explicit_garments=cg, explicit_trims=ct, hair_obj=ch, stage=context)
        _update_stage(context)
        return _readback(obj, operation, writes=writes, **res) if writes else _readback(obj, operation, **res)
    if kind == "char_extremity_detail":
        res = run_char_extremity_detail(obj, p, armature=_opt("armature"), stage=context)
        _update_stage(context)
        return _readback(obj, operation, **res)
    if kind == "char_skin_reduce":
        res = run_char_skin_reduce(obj, p, armature=_opt("armature"), scene=context.scene, view_layer=context.view_layer, stage=context)
        _update_stage(context)
        return _readback(obj, operation, **res)

    if kind == "garment_textile_bake":
        if p.get("export_dir"):
            raise RefusalError(
                "garment_textile_bake export_dir writes PNG files outside the transactional stage; "
                "omit export_dir in angelo_scene_program or invoke bpy.ops.angelo.garment_textile_bake directly",
                code="UNSUPPORTED",
            )
        res = gtex.run_garment_textile_bake(obj, p, rest_mesh=_opt("rest_mesh"), stage=context)
        _update_stage(context)
        return _readback(obj, operation, **res)

    if kind == "garment_fit_map":
        inners = [context.resolve(r) for r in (p.get("inner_garments") or ())]
        res = gtex.run_garment_fit_map(
            obj, p, body_obj=_opt("body_object"), rest_mesh=_opt("rest_mesh"), inner_garments=inners,
        )
        _update_stage(context)
        return _readback(obj, operation, **res)

    return None
