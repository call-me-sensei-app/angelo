# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Global Offset, 3D Spline Animation Repathing, and Full-Range Mirror Animation operators for Angelo Animator Pack."""

import json

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty
from mathutils import Matrix, Vector

from . import animator_pivot_xform as px, animator_tools_math as tmath
from .animator_repath_core import (
    _action_frame_bounds,
    _mirror_local_basis,
    _unwrap_entity_euler_curves,
    apply_global_offset,
    mirror_animation_range,
)
from .ui_text import n_, rpt_

_MSG_NEED_TARGET = n_("Select an armature or animated object first.")
_MSG_NEED_RIG = n_("Select an armature first.")
_MSG_NEED_CURVE = n_("Extract a Repath curve first, or select a 3D Curve object alongside the rig.")
_MSG_OFFSET_OK = n_("Applied Global Offset across {count} frames ({bones} channel groups updated).")
_MSG_REPATH_EXTRACTED = n_("Extracted editable 3D Repath curve {curve} ({knots} knots) — edit it and click Apply Repath.")
_MSG_REPATH_APPLIED = n_("Repathed {target} along {curve} across {count} frames ({followers} IK followers synced).")
_MSG_MIRROR_OK = n_("Mirrored animation ({mode}) on {bones} bones across {count} frames.")


def _find_root_bone(armature):
    for b in armature.data.bones:
        if b.parent is None:
            return b.name
    return armature.data.bones[0].name if armature.data.bones else ""


def _default_ik_followers(armature, root_bone_name):
    """Find independent/IK-style rootless pose bones (e.g., Hand.L/Foot.L IK controls) so Repath moves them together."""
    return [b.name for b in armature.data.bones if b.name != root_bone_name and b.parent is None]


def _sample_curve_world_polyline(curve_obj, samples=128):
    """Evaluate a Blender 3D Curve object into a dense world-space polyline for arc-length mapping."""
    if curve_obj is None or curve_obj.type != "CURVE" or not curve_obj.data.splines:
        raise ValueError("Animation Repathing requires a valid 3D Curve object with at least one spline")
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = curve_obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    try:
        pts = [tuple(curve_obj.matrix_world @ v.co) for v in mesh.vertices]
    finally:
        eval_obj.to_mesh_clear()
    if len(pts) < 2:
        sp = curve_obj.data.splines[0]
        pts = [tuple(curve_obj.matrix_world @ Vector(p.co[:3])) for p in (sp.bezier_points if sp.type == "BEZIER" else sp.points)]
    if len(pts) < 2:
        raise ValueError(f"Curve {curve_obj.name!r} has fewer than 2 evaluated points")
    return pts


def extract_animation_path(
    scene, target_obj, *, bone_name="", frame_start=None, frame_end=None, knot_count=6, view_layer=None,
):
    """Extract an animation's root/control trajectory into an editable 3D NURBS Curve for Animation Repathing."""
    px._check_not_linked(target_obj)
    vl = view_layer or scene.view_layers[0]
    a0, a1 = _action_frame_bounds(target_obj, scene)
    fs = int(a0 if frame_start is None else frame_start)
    fe = int(a1 if frame_end is None else frame_end)
    if fe <= fs:
        raise ValueError("Animation Repathing requires frame_end > frame_start")

    bname = bone_name
    if target_obj.type == "ARMATURE" and not bname:
        bname = target_obj.data.bones.active.name if target_obj.data.bones.active is not None else _find_root_bone(target_obj)

    orig_frame = int(scene.frame_current)
    sampled_pts = []
    try:
        for f in range(fs, fe + 1):
            scene.frame_set(f)
            vl.update()
            pos = px._read_world_matrix(target_obj, bone_name=bname).translation
            sampled_pts.append((float(pos.x), float(pos.y), float(pos.z)))
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    knots = tmath.fit_control_knots(sampled_pts, knot_count=max(2, min(32, int(knot_count))))
    cname = f"{tmath.REPATH_CURVE_PREFIX}{target_obj.name}"
    existing = bpy.data.objects.get(cname)
    if existing is not None:
        old_data = existing.data
        bpy.data.objects.remove(existing, do_unlink=True)
        if old_data is not None and old_data.users == 0 and old_data.name in bpy.data.curves:
            bpy.data.curves.remove(old_data)

    cd = bpy.data.curves.new(f"{cname}_Data", type="CURVE")
    cd.dimensions = "3D"
    cd.resolution_u = 24
    sp = cd.splines.new("NURBS")
    if len(knots) > 1:
        sp.points.add(len(knots) - 1)
    for pt, cp in zip(knots, sp.points):
        cp.co = (pt[0], pt[1], pt[2], 1.0)
    sp.use_endpoint_u = True
    sp.order_u = min(4, len(knots))

    curve_obj = bpy.data.objects.new(cname, cd)
    scene.collection.objects.link(curve_obj)
    curve_obj[tmath.REPATH_META_PROP] = json.dumps({
        "target_object": target_obj.name, "bone_name": bname or "",
        "frame_start": fs, "frame_end": fe, "knot_count": len(knots),
    }, separators=(",", ":"))
    vl.update()

    return {
        "curve_object": curve_obj.name, "target_object": target_obj.name, "bone_name": bname or "",
        "frame_start": fs, "frame_end": fe, "knot_count": len(knots),
        "path_length_m": round(tmath.polyline_arc_lengths(sampled_pts)[-1], 4),
    }


def apply_animation_repath(
    scene, target_obj, curve_obj, *,
    bone_name="", follower_bones=None, sync_ik_followers=True,
    frame_start=None, frame_end=None, align_heading=True, preserve_speed=True,
    bank_strength=0.0, cleanup_curve=False, view_layer=None,
):
    """Redirect ``target_obj``'s locomotion along ``curve_obj`` while preserving stride speed, bounce, sway, and IK followers."""
    px._check_not_linked(target_obj)
    vl = view_layer or scene.view_layers[0]
    meta = {}
    if curve_obj is not None and tmath.REPATH_META_PROP in curve_obj:
        try:
            meta = json.loads(curve_obj[tmath.REPATH_META_PROP])
        except (TypeError, ValueError):
            meta = {}

    a0, a1 = _action_frame_bounds(target_obj, scene)
    fs = int(frame_start if frame_start is not None else meta.get("frame_start", a0))
    fe = int(frame_end if frame_end is not None else meta.get("frame_end", a1))
    if fe <= fs:
        raise ValueError("Animation Repathing requires frame_end > frame_start")

    bname = bone_name or str(meta.get("bone_name") or "")
    if target_obj.type == "ARMATURE" and not bname:
        bname = _find_root_bone(target_obj)

    followers = []
    if target_obj.type == "ARMATURE":
        if follower_bones is not None:
            followers = [bn for bn in follower_bones if bn in target_obj.pose.bones and bn != bname]
        elif sync_ik_followers:
            followers = _default_ik_followers(target_obj, bname)

    curve_pts = _sample_curve_world_polyline(curve_obj)
    frames = list(range(fs, fe + 1))
    orig_frame = int(scene.frame_current)
    _action, created_action = px._ensure_action_slot(target_obj)

    orig_root_mats = []
    orig_follower_mats = {fn: [] for fn in followers}
    try:
        for f in frames:
            scene.frame_set(f)
            vl.update()
            orig_root_mats.append(px._read_world_matrix(target_obj, bone_name=bname))
            for fn in followers:
                orig_follower_mats[fn].append(px._read_world_matrix(target_obj, bone_name=fn))

        repath_data = tmath.compute_repath_frames(
            [tuple(m.translation) for m in orig_root_mats],
            curve_pts, preserve_speed=preserve_speed, bank_strength=bank_strength,
        )

        want_root = {}
        want_followers = {fn: {} for fn in followers}
        for idx, f in enumerate(frames):
            rd = repath_data[idx]
            p_old, p_new = Vector(rd["orig_pos"]), Vector(rd["new_pos"])
            yaw_m = Matrix.Rotation(rd["yaw_delta"], 4, "Z") if align_heading else Matrix.Identity(4)
            if align_heading and abs(rd["bank_rad"]) > 1e-6:
                bank_m = Matrix.Rotation(rd["bank_rad"], 4, Vector(rd["new_frame"][1]).normalized())
            else:
                bank_m = Matrix.Identity(4)
            frame_xfer = Matrix.Translation(p_new) @ (bank_m @ yaw_m) @ Matrix.Translation(-p_old)
            want_root[f] = frame_xfer @ orig_root_mats[idx]
            for fn in followers:
                want_followers[fn][f] = frame_xfer @ orig_follower_mats[fn][idx]

        for f in frames:
            scene.frame_set(f)
            vl.update()
            px._write_world_matrix_and_key(target_obj, want_root[f], f, bone_name=bname, view_layer=vl)
            for fn in followers:
                px._write_world_matrix_and_key(target_obj, want_followers[fn][f], f, bone_name=fn, view_layer=vl)

        _unwrap_entity_euler_curves(target_obj, bone_names=([bname] + followers) if target_obj.type == "ARMATURE" else None)
        scene.frame_set(fe)
        vl.update()
        end_err_mm, _ = px._measure_world_error_mm(px._read_world_matrix(target_obj, bone_name=bname), want_root[fe])
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    cname = curve_obj.name
    if cleanup_curve and curve_obj.name in bpy.data.objects:
        cd = curve_obj.data
        bpy.data.objects.remove(curve_obj, do_unlink=True)
        if cd is not None and cd.users == 0 and cd.name in bpy.data.curves:
            bpy.data.curves.remove(cd)

    return {
        "target_object": target_obj.name, "bone_name": bname or "", "curve_object": cname,
        "frames_repathed": len(frames), "synced_followers": followers,
        "end_err_mm": round(end_err_mm, 4), "created_action": created_action,
    }


def _find_repath_curve(scene, target_obj):
    if target_obj is not None:
        exact = bpy.data.objects.get(f"{tmath.REPATH_CURVE_PREFIX}{target_obj.name}")
        if exact is not None and exact.type == "CURVE":
            return exact
    for obj in getattr(scene, "objects", ()):
        if obj.type == "CURVE" and tmath.REPATH_META_PROP in obj:
            return obj
    for obj in getattr(bpy.context, "selected_objects", ()) or ():
        if obj.type == "CURVE" and obj != target_obj:
            return obj
    return None


class ANGELO_OT_anim_global_offset(bpy.types.Operator):
    """Apply a WORLD, LOCAL, or CAMERA-space offset across an entire animation range with optional smooth falloff"""

    bl_idname = "angelo.anim_global_offset"
    bl_label = "Global Animation Offset"
    bl_description = "Offset animated position and rotation across a range without fighting keyframes (supports smooth falloff)"
    bl_options = {"REGISTER", "UNDO"}

    space: EnumProperty(
        name="Space",
        items=(
            ("WORLD", n_("World Space"), n_("Offset in world coordinates")),
            ("LOCAL", n_("Local Space"), n_("Offset in local bone/object space (preserves sparse keys)")),
            ("CAMERA", n_("Camera Space"), n_("Offset relative to the active camera view")),
        ),
        default="WORLD",
    )
    delta_location: FloatVectorProperty(name="Location Delta", size=3, default=(0.0, 0.0, 0.0), subtype="TRANSLATION")
    delta_rotation_deg: FloatVectorProperty(name="Rotation Delta (deg)", size=3, default=(0.0, 0.0, 0.0))
    capture_from_current: BoolProperty(name="Capture From Current Pose", default=False)
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    falloff_frames: IntProperty(name="Falloff Frames", default=0, min=0, max=60)

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        try:
            res = apply_global_offset(
                context.scene, obj,
                delta_location=tuple(self.delta_location), delta_rotation_euler_deg=tuple(self.delta_rotation_deg),
                space=self.space, frame_start=self.frame_start, frame_end=self.frame_end,
                falloff_frames=self.falloff_frames, capture_from_current=self.capture_from_current,
                view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_OFFSET_OK).format(count=res["frames_modified"], bones=max(1, len(res["bones"]))))
        return {"FINISHED"}


class ANGELO_OT_anim_repath_extract(bpy.types.Operator):
    """Extract an animated rig's root trajectory into an editable 3D spline curve for Animation Repathing"""

    bl_idname = "angelo.anim_repath_extract"
    bl_label = "Extract Repath Curve"
    bl_description = "Extract character or object locomotion onto an editable 3D NURBS curve"
    bl_options = {"REGISTER", "UNDO"}

    bone_name: StringProperty(name="Root Bone", default="")
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    knot_count: IntProperty(name="Control Knots", default=6, min=2, max=32)

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        try:
            res = extract_animation_path(
                context.scene, obj, bone_name=self.bone_name.strip(),
                frame_start=self.frame_start, frame_end=self.frame_end,
                knot_count=self.knot_count, view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_REPATH_EXTRACTED).format(curve=res["curve_object"], knots=res["knot_count"]))
        return {"FINISHED"}


class ANGELO_OT_anim_repath_apply(bpy.types.Operator):
    """Redirect character or object locomotion along an edited 3D curve while preserving stride speed and IK followers"""

    bl_idname = "angelo.anim_repath_apply"
    bl_label = "Apply Animation Repath"
    bl_description = "Bend an existing animation along an editable 3D spline with arc-length stride preservation"
    bl_options = {"REGISTER", "UNDO"}

    bone_name: StringProperty(name="Root Bone", default="")
    curve_name: StringProperty(name="Path Curve", default="")
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    align_heading: BoolProperty(name="Align Heading", default=True)
    preserve_speed: BoolProperty(name="Preserve Stride Speed", default=True)
    sync_ik_followers: BoolProperty(name="Sync IK Followers", default=True)
    bank_strength: FloatProperty(name="Turn Banking", default=0.0, min=0.0, max=2.0)
    cleanup_curve: BoolProperty(name="Remove Curve After Apply", default=False)

    def execute(self, context):
        obj = context.active_object
        if obj is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_TARGET))
            return {"CANCELLED"}
        curve = bpy.data.objects.get(self.curve_name) if self.curve_name else _find_repath_curve(context.scene, obj)
        if curve is None or curve.type != "CURVE":
            self.report({"ERROR"}, rpt_(_MSG_NEED_CURVE))
            return {"CANCELLED"}
        try:
            res = apply_animation_repath(
                context.scene, obj, curve, bone_name=self.bone_name.strip(),
                sync_ik_followers=self.sync_ik_followers, frame_start=self.frame_start, frame_end=self.frame_end,
                align_heading=self.align_heading, preserve_speed=self.preserve_speed,
                bank_strength=self.bank_strength, cleanup_curve=self.cleanup_curve, view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_REPATH_APPLIED).format(
            target=res["bone_name"] or res["target_object"], curve=res["curve_object"],
            count=res["frames_repathed"], followers=len(res["synced_followers"]),
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_mirror_animation(bpy.types.Operator):
    """Mirror an entire armature animation across X (supports L->R, R->L, and half-cycle walk/run phase flip)"""

    bl_idname = "angelo.anim_mirror_animation"
    bl_label = "Mirror Animation Range"
    bl_description = "Mirror pose animation across keyframes left<->right, including half-cycle walk/run phase shift"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(
        name="Mirror Mode",
        items=(
            ("MIRROR_CLIP", n_("Mirror Whole Clip (L ↔ R)"), n_("Swap left and right trajectories and mirror center bones")),
            ("MIRROR_L_TO_R", n_("Left → Right"), n_("Copy left-side animation mirrored onto right-side bones")),
            ("MIRROR_R_TO_L", n_("Right → Left"), n_("Copy right-side animation mirrored onto left-side bones")),
        ),
        default="MIRROR_CLIP",
    )
    frame_start: IntProperty(name="Start Frame", default=1)
    frame_end: IntProperty(name="End Frame", default=24)
    cycle_half_offset: BoolProperty(name="Half-Cycle Phase Flip", default=False)

    def execute(self, context):
        arm = context.active_object if (context.active_object and context.active_object.type == "ARMATURE") else None
        if arm is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_RIG))
            return {"CANCELLED"}
        try:
            res = mirror_animation_range(
                context.scene, arm, mode=self.mode, frame_start=self.frame_start, frame_end=self.frame_end,
                cycle_half_offset=self.cycle_half_offset, view_layer=context.view_layer,
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_MIRROR_OK).format(
            mode=self.mode, bones=res["bones_mirrored"], count=res["frames_mirrored"],
        ))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_anim_global_offset,
    ANGELO_OT_anim_repath_extract,
    ANGELO_OT_anim_repath_apply,
    ANGELO_OT_anim_mirror_animation,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
