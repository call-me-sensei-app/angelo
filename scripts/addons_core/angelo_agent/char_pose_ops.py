# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 runtime & staged kernel for Pose Support Lock, Contact Pose Transfer & CSV Export."""

import bpy
from mathutils import Matrix, Vector
import numpy as np

from .action_budget import _update_stage
from .action_context import _readback
from .char_measure_csv import format_measure_csv, write_measure_csv_atomic
from .char_pose_audit_math import audit_evaluated_pose_overlaps
from .char_pose_support_math import (
    conjugate_pose_rotation,
    solve_support_plane_shift,
    solve_two_bone_chain_dls,
)
from .cloth_refit_weights import find_body_armature
from .refusal_codes import RefusalError
from .ui_text import n_, rpt_

_EXTREMITY_TOKENS = ("hand", "finger", "thumb", "index", "middle", "ring", "pinky", "little", "nail", "foot", "toe")
_REGION_TOKENS = {
    "FEET": ("foot", "toe", "heel", "ankle"),
    "HANDS": ("hand", "finger", "thumb", "index", "middle", "ring", "pinky", "little", "palm"),
    "HIPS": ("hip", "pelvis", "butt", "thigh"),
}
_LIMB_CHAINS = (
    (("thigh.l", "upperleg_l", "leftupleg"), ("shin.l", "lowerleg_l", "leftleg"), ("foot.l", "leftfoot")),
    (("thigh.r", "upperleg_r", "rightupleg"), ("shin.r", "lowerleg_r", "rightleg"), ("foot.r", "rightfoot")),
    (("upper_arm.l", "upperarm_l", "leftarm"), ("forearm.l", "lowerarm_l", "leftforearm"), ("hand.l", "lefthand")),
    (("upper_arm.r", "upperarm_r", "rightarm"), ("forearm.r", "lowerarm_r", "rightforearm"), ("hand.r", "righthand")),
)


def _extract_evaluated_world_mesh(obj, depsgraph, *, token_groups=None):
    """Extract evaluated world-space ``(verts, tris, mask)`` via depsgraph (handles Subsurf/Mirror/Solidify)."""
    ev_obj = obj.evaluated_get(depsgraph)
    me = ev_obj.to_mesh(preserve_all_data_layers=bool(token_groups), depsgraph=depsgraph)
    try:
        n_v = len(me.vertices)
        co = np.empty(n_v * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        verts = co.reshape(n_v, 3)
        mw = np.asarray(ev_obj.matrix_world, dtype=np.float64)
        verts = verts @ mw[:3, :3].T + mw[:3, 3]
        me.calc_loop_triangles()
        n_t = len(me.loop_triangles)
        if n_t > 0:
            tv = np.empty(n_t * 3, dtype=np.int32)
            me.loop_triangles.foreach_get("vertices", tv)
            tris = tv.reshape(n_t, 3)
        else:
            tris = np.zeros((0, 3), dtype=np.int32)
        mask = None
        if token_groups:
            vg_ids = {vg.index for vg in ev_obj.vertex_groups if any(tok in vg.name.lower() for tok in token_groups)}
            mask = np.zeros(n_v, dtype=bool)
            if vg_ids:
                for i, v in enumerate(me.vertices):
                    if any(g.group in vg_ids and g.weight > 0.15 for g in v.groups):
                        mask[i] = True
        return verts, tris, mask
    finally:
        ev_obj.to_mesh_clear()


def run_evaluated_pose_overlap_audit(obj, view_layer=None):
    """Read-only evaluated-pose self-intersection & digit/nail overlap audit for ``char_measure``."""
    vlay = view_layer or bpy.context.view_layer
    vlay.update()
    verts, tris, ext_mask = _extract_evaluated_world_mesh(obj, vlay.depsgraph, token_groups=_EXTREMITY_TOKENS)
    return audit_evaluated_pose_overlaps(verts, tris, extremity_vert_mask=ext_mask if (ext_mask is not None and np.any(ext_mask)) else None)


def _find_bone(arm, aliases):
    for a in aliases:
        for b in arm.pose.bones:
            if b.name.lower() == a:
                return b.name
    for a in aliases:
        for b in arm.pose.bones:
            if a in b.name.lower():
                return b.name
    return None


def _measure_bone_lengths(arm):
    if arm is None or arm.pose is None:
        return {}
    mw = arm.matrix_world
    return {pb.name: float(((mw @ pb.tail) - (mw @ pb.head)).length) for pb in arm.pose.bones}


def _apply_support_lock_live(obj, arm, params, view_layer=None):
    """Pin lowest evaluated skin contact flush onto ``n . x = d`` with zero bone stretching."""
    vlay = view_layer or bpy.context.view_layer
    vlay.update()
    region = str(params.get("contact_region") or "AUTO_LOWEST").upper()
    toks = _REGION_TOKENS.get(region)
    verts, _tris, mask = _extract_evaluated_world_mesh(obj, vlay.depsgraph, token_groups=toks)
    res = solve_support_plane_shift(
        verts,
        plane_normal=params.get("plane_normal") or (0.0, 0.0, 1.0),
        plane_offset=float(params.get("plane_offset", 0.0)),
        contact_mask=mask if (mask is not None and np.any(mask)) else None,
    )
    shift = Vector(res["shift_vec"].tolist())
    lengths_before = _measure_bone_lengths(arm)
    # Apply world-space shift via matrix_world (correct even under rotated/scaled parent transforms!).
    mover = arm if arm is not None else obj
    mw_new = mover.matrix_world.copy()
    mw_new.translation = mw_new.translation + shift
    mover.matrix_world = mw_new
    vlay.update()
    # Measure ACTUAL post-move evaluated skin contact distance (signed_min_before_m of the post-move mesh!).
    verts_after, _, mask_after = _extract_evaluated_world_mesh(obj, vlay.depsgraph, token_groups=toks)
    after_check = solve_support_plane_shift(
        verts_after,
        plane_normal=params.get("plane_normal") or (0.0, 0.0, 1.0),
        plane_offset=float(params.get("plane_offset", 0.0)),
        contact_mask=mask_after if (mask_after is not None and np.any(mask_after)) else None,
    )
    actual_after_mm = round(after_check["signed_min_before_m"] * 1000.0, 3)
    tol_mm = float(params.get("tolerance_mm", 0.5))
    if abs(actual_after_mm) > max(tol_mm, 1.0):
        raise RefusalError(
            f"char_pose_support SUPPORT_LOCK residual {actual_after_mm:.3f} mm exceeds tolerance {tol_mm:.3f} mm "
            "(object may be locked by an external transform constraint or driver)",
            code="VALIDATION",
        )
    lengths_after = _measure_bone_lengths(arm)
    bone_len_err_mm = max(
        (abs(lengths_after[k] - lengths_before[k]) * 1000.0 for k in lengths_before if k in lengths_after),
        default=0.0,
    )
    return {
        "moved_object": mover.name,
        "shift_mm": [round(float(x * 1000.0), 3) for x in res["shift_vec"]],
        "signed_min_before_mm": round(res["signed_min_before_m"] * 1000.0, 3),
        "signed_min_after_mm": actual_after_mm,
        "contact_vertices": res["contact_vertex_count"],
        "bone_length_error_mm": round(bone_len_err_mm, 5),
    }


def _topo_pose_bones(arm):
    """Order pose bones parent-before-child so hierarchical pose transfer never compounds parent deltas."""
    bones = list(arm.pose.bones)
    depth_cache = {}
    def _depth(pb):
        if pb.name in depth_cache:
            return depth_cache[pb.name]
        d = 0 if pb.parent is None else (_depth(pb.parent) + 1)
        depth_cache[pb.name] = d
        return d
    return sorted(bones, key=_depth)


def _apply_contact_pose_transfer_live(dst_arm, src_arm, params, view_layer=None):
    """Transfer static pose from ``src_arm`` to ``dst_arm`` preserving contact anchors via DLS IK."""
    if dst_arm is None or dst_arm.type != "ARMATURE":
        raise RefusalError("char_pose_support TRANSFER_POSE requires a target armature", code="VALIDATION")
    if src_arm is None or src_arm.type != "ARMATURE":
        raise RefusalError("char_pose_support TRANSFER_POSE requires source_armature", code="VALIDATION")

    vlay = view_layer or bpy.context.view_layer
    vlay.update()
    lengths_before = _measure_bone_lengths(dst_arm)

    # Traverse parent-before-child so each bone receives its parent-relative incremental delta (no compounding!).
    contact_names = list(params.get("contact_bones") or ())
    src_by_low = {b.name.lower(): b for b in src_arm.pose.bones}
    src_world_deltas = {}
    transferred = []
    for dst_pb in _topo_pose_bones(dst_arm):
        src_pb = src_by_low.get(dst_pb.name.lower())
        if src_pb is None:
            continue
        r_sr = np.asarray((src_arm.matrix_world @ src_pb.bone.matrix_local).to_3x3().normalized(), dtype=np.float64)
        r_sp = np.asarray((src_arm.matrix_world @ src_pb.matrix).to_3x3().normalized(), dtype=np.float64)
        r_dr = np.asarray((dst_arm.matrix_world @ dst_pb.bone.matrix_local).to_3x3().normalized(), dtype=np.float64)
        d_world = r_sp @ r_sr.T
        src_world_deltas[dst_pb.name] = d_world
        # Find nearest ancestor whose rotation was transferred to subtract inherited parent rotation.
        d_parent = None
        anc = dst_pb.parent
        while anc is not None:
            if anc.name in src_world_deltas:
                d_parent = src_world_deltas[anc.name]
                break
            anc = anc.parent
        r_loc = conjugate_pose_rotation(r_sr, r_sp, r_dr, D_parent=d_parent)
        m3 = Matrix(r_loc.tolist())
        dst_pb.rotation_mode = "QUATERNION"
        dst_pb.rotation_quaternion = m3.to_quaternion()
        transferred.append(dst_pb.name)

    vlay.update()
    # Preserve bone-length-invariant contact anchors via DLS 2-bone IK (parent first, then remaining child delta!).
    tol_m = float(params.get("tolerance_mm", 0.5)) * 1e-3
    max_it = int(params.get("max_iterations", 10))
    ik_reports = []
    max_err_mm = 0.0
    for r_al, m_al, e_al in _LIMB_CHAINS:
        rb = _find_bone(dst_arm, r_al)
        mb = _find_bone(dst_arm, m_al)
        eb = _find_bone(dst_arm, e_al)
        se = _find_bone(src_arm, e_al)
        if not (rb and mb and eb and se):
            continue
        if contact_names and eb not in contact_names and se not in contact_names:
            continue
        tgt_w = np.array(src_arm.matrix_world @ src_arm.pose.bones[se].head, dtype=np.float64)
        p_r = np.array(dst_arm.matrix_world @ dst_arm.pose.bones[rb].head, dtype=np.float64)
        p_m = np.array(dst_arm.matrix_world @ dst_arm.pose.bones[mb].head, dtype=np.float64)
        p_e = np.array(dst_arm.matrix_world @ dst_arm.pose.bones[eb].head, dtype=np.float64)
        sol = solve_two_bone_chain_dls(p_r, p_m, p_e, tgt_w, max_iterations=max_it, tolerance_m=tol_m)
        # 1) Apply parent rotation delta first, then update depsgraph so child inherits parent rotation!
        pb_r = dst_arm.pose.bones[rb]
        r_cur_r = np.asarray((dst_arm.matrix_world @ pb_r.matrix).to_3x3().normalized(), dtype=np.float64)
        pb_r.rotation_mode = "QUATERNION"
        pb_r.rotation_quaternion = pb_r.rotation_quaternion @ Matrix((r_cur_r.T @ sol["R_root_delta"] @ r_cur_r).tolist()).to_quaternion()
        vlay.update()
        # 2) Apply ONLY remaining world rotation delta (R_mid @ R_root^T) onto child bone!
        pb_m = dst_arm.pose.bones[mb]
        r_cur_m = np.asarray((dst_arm.matrix_world @ pb_m.matrix).to_3x3().normalized(), dtype=np.float64)
        r_rem = sol["R_mid_rem_world"]
        pb_m.rotation_mode = "QUATERNION"
        pb_m.rotation_quaternion = pb_m.rotation_quaternion @ Matrix((r_cur_m.T @ r_rem @ r_cur_m).tolist()).to_quaternion()
        vlay.update()
        # 3) Measure ACTUAL evaluated endpoint residual (not solver prediction)!
        eval_e = np.array(dst_arm.matrix_world @ dst_arm.pose.bones[eb].head, dtype=np.float64)
        actual_err_mm = round(float(np.linalg.norm(tgt_w - eval_e)) * 1000.0, 3)
        max_err_mm = max(max_err_mm, actual_err_mm)
        for bn in (rb, mb):
            if bn not in transferred:
                transferred.append(bn)
        ik_reports.append({"chain": [rb, mb, eb], "residual_mm": actual_err_mm, "feasible": sol["feasible"]})

    lengths_after = _measure_bone_lengths(dst_arm)
    max_len_err_mm = max(
        (abs(lengths_after[k] - lengths_before[k]) * 1000.0 for k in lengths_before if k in lengths_after),
        default=0.0,
    )
    return {
        "bones_transferred": len(transferred),
        "ik_chains": ik_reports,
        "max_contact_error_mm": max_err_mm,
        "bone_length_error_mm": round(max_len_err_mm, 5),
        "_posed_bones": transferred,
    }


def _handle_of(context, obj):
    if obj is None:
        return None
    for h, o in (getattr(context, "objects", None) or {}).items():
        if o == obj:
            return h
    for h, o in (getattr(context, "aliases", None) or {}).items():
        if o == obj:
            return h
    return None


def apply_char_pose_support(context, obj, operation):
    """Staged / live kernel for ``char_pose_support``."""
    p = operation["parameters"]
    op = str(p.get("operation") or "SUPPORT_LOCK").upper()
    scene = context.scene
    vlay = getattr(context, "view_layer", None) or bpy.context.view_layer
    is_staged = hasattr(context, "track_id") and hasattr(context, "objects")

    arm_ref = p.get("armature")
    arm = None
    if obj.type == "ARMATURE":
        arm = obj
    elif arm_ref:
        arm = context.resolve(arm_ref) if hasattr(context, "resolve") else scene.objects.get(arm_ref)
    else:
        cand = find_body_armature(obj)
        # Never mutate an unstaged live armature when running inside a staged preview!
        if cand is not None and (not is_staged or _handle_of(context, cand) is not None):
            arm = cand

    if op == "POSE_OVERLAP_AUDIT":
        if obj.type != "MESH":
            raise RefusalError("char_pose_support POSE_OVERLAP_AUDIT requires a MESH target", code="VALIDATION")
        audit = run_evaluated_pose_overlap_audit(obj, view_layer=vlay)
        return _readback(obj, operation, char_pose_support={"operation": op, **audit})

    if op == "SUPPORT_LOCK":
        if obj.type != "MESH":
            raise RefusalError("char_pose_support SUPPORT_LOCK requires a character MESH target", code="VALIDATION")
        res = _apply_support_lock_live(obj, arm, p, view_layer=vlay)
        _update_stage(context)
        return _readback(obj, operation, char_pose_support={"operation": op, **res})

    if op == "TRANSFER_POSE":
        src_ref = p.get("source_armature")
        src_arm = context.resolve(src_ref) if (src_ref and hasattr(context, "resolve")) else scene.objects.get(src_ref or "")
        res = _apply_contact_pose_transfer_live(arm, src_arm, p, view_layer=vlay)
        posed_bones = res.pop("_posed_bones", [])
        if is_staged and arm is not None and hasattr(context, "extras"):
            arm_h = _handle_of(context, arm)
            if arm_h is not None:
                prev = context.extras.setdefault("posed_bones", {}).get(arm_h)
                merged = list(dict.fromkeys(list(prev or ()) + posed_bones))
                context.extras["posed_bones"][arm_h] = merged
        _update_stage(context)
        return _readback(obj, operation, char_pose_support={"operation": op, **res})

    raise RefusalError(f"Unsupported char_pose_support operation: {op!r}", code="VALIDATION")


class ANGELO_OT_char_export_measure_csv(bpy.types.Operator):
    """Save active character's anthropometric measurements & pose audit as CSV"""

    bl_idname = "angelo.char_export_measure_csv"
    bl_label = "Character: Export Measurements CSV"
    bl_description = "Save the active character's anthropometric measurements and pose audit as CSV"
    bl_options = {"REGISTER"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH", default="//Angelo_Measurements.csv")

    def execute(self, context):
        from . import char_studio_ops as cops

        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"WARNING"}, rpt_(n_("Select a character mesh first.")))
            return {"CANCELLED"}
        try:
            rep = cops.run_char_measure(obj, audit_pose_overlap=True, include_csv=False, view_layer=context.view_layer)
            out = write_measure_csv_atomic(bpy.path.abspath(self.filepath), rep)
        except (RefusalError, ValueError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(n_("Saved {rows} measurement rows -> {path}"), rows=out["rows"], path=out["filepath"]))
        return {"FINISHED"}


class ANGELO_OT_char_pose_support(bpy.types.Operator):
    """Lock active character skin contact flush onto floor/support plane without stretching bones"""

    bl_idname = "angelo.char_pose_support"
    bl_label = "Character: Lock Skin Contact to Support Plane"
    bl_description = "Lock active character skin contact flush onto the support plane without stretching bones"
    bl_options = {"REGISTER", "UNDO"}

    plane_z: bpy.props.FloatProperty(name="Support Floor Z (m)", default=0.0)

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"WARNING"}, rpt_(n_("Select a character mesh first.")))
            return {"CANCELLED"}
        try:
            from . import v260_card_ctx as card_ctx
            live_ctx = card_ctx.LiveCardContext(context.scene, context.view_layer)
            res = apply_char_pose_support(live_ctx, obj, {
                "kind": "char_pose_support",
                "target": obj.name,
                "parameters": {
                    "operation": "SUPPORT_LOCK",
                    "armature": None,
                    "source_armature": None,
                    "plane_normal": [0.0, 0.0, 1.0],
                    "plane_offset": self.plane_z,
                    "contact_region": "AUTO_LOWEST",
                    "preserve_bone_lengths": True,
                    "max_iterations": 10,
                    "tolerance_mm": 0.5,
                    "contact_bones": None,
                },
            })
        except RefusalError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        info = res.get("char_pose_support") or {}
        self.report(
            {"INFO"},
            rpt_(
                n_("Locked contact onto Z={plane_z:.3f}m (residual {residual} mm)"),
                plane_z=self.plane_z,
                residual=info.get("signed_min_after_mm", 0.0),
            ),
        )
        return {"FINISHED"}


CLASSES = (ANGELO_OT_char_export_measure_csv, ANGELO_OT_char_pose_support)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
