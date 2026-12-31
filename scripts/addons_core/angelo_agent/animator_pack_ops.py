# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared helpers, localized messages, and standalone Blender operators for Animator Pack."""

import bpy

from . import (
    animator_leg_antipop as leg_antipop,
    animator_leg_antipop_math as leg_math,
    animator_pack_card as card_mod,
    animator_space_switch as sw,
    animator_trails_ghost as tg,
    ik_controls,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, plural_, rpt_

_MSG_NEED_RIG = n_("Select an armature in the 3D view.")
_MSG_NEED_BONE = n_("Select an active pose bone on the armature.")
_MSG_NEED_TARGET = n_("Select a second target object in the 3D view for Object Space switching.")
_MSG_NEED_PARENT = n_("Active bone has no parent bone for Parent Bone space switching.")
_MSG_SWITCHED = n_("Space switched {bone} to {space} ({pop:.2f} mm max pop).")
_MSG_MASKED = n_("Applied {preset} bone mask ({unmuted} active, {muted} muted F-Curves).")
_MSG_TRAIL = n_("Displayed 3D Motion Trail ({count} keyframe knots).")
_MSG_GHOST = n_("Captured 3D Mesh Ghosts across {count} frames.")
_MSG_CLEARED = n_("Cleared 3D Motion Trail & Ghost overlay.")
_MSG_PICKER = n_("Built 2D Rig Picker with {count} bone buttons.")
_MSG_PICKED = n_("Selected bone {bone}.")
_MSG_NEED_MESH = n_("Select a mesh object for 3D Mesh Ghosting.")
_MSG_LIVE_PUPPET = n_("Started Live Puppet Pose — drag handles or mesh in 3D view, Enter to commit.")
_MSG_LIVE_HAND = n_("Started Live Tactile Hand Feel — drag hand across surfaces, Enter to commit.")
_MSG_TWEEN_OPEN = n_("Started Viewport Pose Tweener — move mouse to scrub, click/Enter to apply.")
_MSG_TRAIL_EDIT = n_("Started 3D Motion Trail Knot Edit — drag knots in 3D view, Enter to commit.")
_MSG_MODAL_CANCELLED = n_("Could not start interactive viewport tool in the current 3D view.")
_MSG_NEED_VIEW3D = n_("Open a 3D Viewport area to run interactive animation tools.")
_MSG_MIRRORED = n_("Mirrored {count} pose bones across X.")
_MSG_IK_SHOWN = n_("Shown IK effector and pole controls.")
_MSG_IK_HIDDEN = n_("Hidden IK effector and pole controls.")
_MSG_ANTIPOP_CLEAN = n_("Knees look clean ({ext_after:.1f}% max extension); no frames needed adjustment.")
_MSG_ANTIPOP_CHECK_CLEAN = n_("Knees look clean across f{f0}–{f1} ({ext:.1f}% peak, {snap:.1f}° max snap).")
_MSG_ANTIPOP_CHECK_FOUND = n_("Peak {ext:.1f}% at f{worst} ({hyper} hyperextended, {pops} pop frames, {snap:.1f}° snap) — ready to soften.")
_MSG_ANTIPOP_JUMPED = n_("Jumped to frame {frame}.")
_MSG_ANTIPOP_NO_ISSUES = n_("No knee-pop issue frames cached — click Check Knees first.")
_MSG_ANTIPOP_PARTIAL_HINT = n_("Some frames stayed near straight (drop cap or stance filter). Try All Frames or run F3 Soften Leg Knee Pop with a larger Max Pelvis Drop.")
_MSG_ANTIPOP_FAILED = n_("Knee Anti-Pop detected a rig instability ({drift:.1f} mm foot drift, {flips} knee flips). Undo or try a different mode.")
_MSG_SLIDER_SCRUB = n_("Started Animation Slider scrub — drag left/right, LMB/Enter to apply, Esc to cancel.")
_MSG_SLIDERS_BAR_ON = n_("Shown inline Animation Sliders in Timeline and Graph Editor.")
_MSG_SLIDERS_BAR_OFF = n_("Collapsed inline Animation Sliders bar.")
_MSG_LIVE_TRAIL_ON = n_("Enabled live auto-refresh on 3D motion trail.")
_MSG_LIVE_TRAIL_OFF = n_("Disabled live motion trail auto-refresh.")
_MSG_SPEED_LABELS_ON = n_("Shown physical m/s speed badges on 3D motion trail.")
_MSG_SPEED_LABELS_OFF = n_("Hidden m/s speed badges on 3D motion trail.")
_MSG_OVERSHOOT_CLAMP_HINT = n_("Overshoot was clamped to path ends; disable Lock 3D Path Shape or use Extend Along Tangent for full Back/Elastic travel.")
_MSG_DENSE_SEG_HINT = n_("Every frame already has a keyframe; disable Per Keyframe Segment to re-time across the full range.")
_MSG_NEED_CAMERA = n_("Set an active scene camera first for Camera Space.")


def _space_label(code, translate=iface_):
    smap = dict(card_mod.SPACE_CHOICES)
    key = str(code or "WORLD").upper()
    return translate(smap.get(key, card_mod.SPACE_CHOICES[0][1]))


def _mask_label(code, translate=iface_):
    mmap = dict(card_mod.MASK_CHOICES)
    key = str(code or "ALL").upper()
    return translate(mmap.get(key, card_mod.MASK_CHOICES[0][1]))


def _resolve_frame_range(scene, range_mode="AROUND_CURRENT", half_span=24, max_span=None, obj=None):
    s_start, s_end = int(scene.frame_start), int(scene.frame_end)
    if s_end < s_start:
        s_start, s_end = s_end, s_start
    cur = int(scene.frame_current)
    mode = str(range_mode or "AROUND_CURRENT").upper()
    if mode == "ACTION_RANGE" and obj is not None:
        a0, a1 = ik_controls._action_bounds(obj)
        if a0 is not None and a1 is not None:
            fs, fe = int(round(a0)), int(round(a1))
        else:
            fs, fe = s_start, s_end
    elif mode == "SCENE_RANGE":
        fs, fe = s_start, s_end
    else:
        fs = max(s_start, cur - int(half_span))
        fe = min(s_end, cur + int(half_span))
        if fe < fs:
            fs, fe = cur, cur
    if max_span is not None and (fe - fs) > int(max_span):
        half = int(max_span) // 2
        fs = max(s_start, cur - half)
        fe = min(s_end, fs + int(max_span))
        fs = max(s_start, fe - int(max_span))
    return int(fs), int(fe)


def _limb_ends(arm, limb_scope):
    scope = str(limb_scope or "ALL").upper()
    if scope in ("ALL", "AUTO"):
        return None
    roles, _, _ = ik_controls.role_map(arm)
    part = "Hand" if scope == "ARMS" else "Foot"
    return {roles.get(side + part) for side in ("Left", "Right")} - {None}


def _has_existing_leg_ik(arm):
    if arm is None or arm.type != "ARMATURE":
        return False
    for pb in arm.pose.bones:
        for con in pb.constraints:
            if con.type == "IK" and con.name != ik_controls.IK_NAME:
                return True
    return False


def _find_targets(view_layer):
    if view_layer is None:
        return None, None, None
    active = getattr(view_layer.objects, "active", None)
    arm = active if (active and active.type == "ARMATURE") else None
    mesh = active if (active and active.type == "MESH") else None
    target_obj = None
    for obj in view_layer.objects.selected:
        if arm is None and obj.type == "ARMATURE":
            arm = obj
        elif mesh is None and obj.type == "MESH":
            mesh = obj
    if arm is None and mesh is not None:
        for mod in mesh.modifiers:
            if mod.type == "ARMATURE" and mod.object is not None:
                arm = mod.object
                break
    for obj in view_layer.objects.selected:
        if obj != arm and obj != mesh:
            target_obj = obj
            break
    if target_obj is None and mesh is not None and arm is not None:
        # Allow switching into the selected non-armature object if it isn't bound to this rig.
        bound_to_arm = any(m.type == "ARMATURE" and m.object == arm for m in mesh.modifiers)
        if not bound_to_arm:
            target_obj = mesh
    return arm, mesh, target_obj


def _resolve_parent_bone(arm, active_bone):
    if arm is None or active_bone is None:
        return ""
    if active_bone.parent is not None:
        return active_bone.parent.name
    for bone in arm.data.bones:
        if bone.name != active_bone.name and bone.parent is None:
            return bone.name
    return ""


class ANGELO_OT_anim_space_switch(bpy.types.Operator):
    """Switch a pose bone's parent/constraint space across frames with zero world-space pop"""

    bl_idname = "angelo.anim_space_switch"
    bl_label = "Zero-Pop Space Switch"
    bl_description = "Switch a pose bone's parent or constraint space across frames with zero world-space pop"
    bl_options = {"REGISTER", "UNDO"}

    bone_name: bpy.props.StringProperty(name="Bone", default="")
    space_type: bpy.props.EnumProperty(
        name="Space",
        items=[(k, v, "") for k, v in card_mod.SPACE_CHOICES],
        default="WORLD",
    )
    parent_bone: bpy.props.StringProperty(name="Parent Bone", default="")
    frame_start: bpy.props.IntProperty(name="Start Frame", default=1)
    frame_end: bpy.props.IntProperty(name="End Frame", default=24)

    def execute(self, context):
        arm = context.active_object if (context.active_object and context.active_object.type == "ARMATURE") else None
        if arm is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_RIG))
            return {"CANCELLED"}
        bname = self.bone_name.strip() or (arm.data.bones.active.name if arm.data.bones.active else "")
        if not bname:
            self.report({"ERROR"}, rpt_(_MSG_NEED_BONE))
            return {"CANCELLED"}
        try:
            res = sw.zero_pop_space_switch(
                context.scene, arm, bname, space_type=self.space_type,
                parent_bone=self.parent_bone.strip() or None,
                frame_start=self.frame_start, frame_end=self.frame_end,
                view_layer=context.view_layer,
            )
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_SWITCHED).format(
            bone=bname, space=_space_label(self.space_type, rpt_), pop=res["max_pop_mm"],
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_bone_mask(bpy.types.Operator):
    """Apply a non-destructive per-bone mask preset to the active armature's Action F-Curves"""

    bl_idname = "angelo.anim_bone_mask"
    bl_label = "Apply Action Layer Bone Mask"
    bl_description = "Apply a non-destructive per-bone or bone-collection mask to a single Action Layer"
    bl_options = {"REGISTER", "UNDO"}

    preset: bpy.props.EnumProperty(
        name="Mask Preset",
        items=[(k, v, "") for k, v in card_mod.MASK_CHOICES],
        default="UPPER_BODY",
    )
    layer_name: bpy.props.StringProperty(name="Action Layer", default="")
    collection_name: bpy.props.StringProperty(name="Bone Collection", default="")

    def execute(self, context):
        arm = context.active_object if (context.active_object and context.active_object.type == "ARMATURE") else None
        if arm is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_RIG))
            return {"CANCELLED"}
        try:
            res = sw.apply_layer_bone_mask(
                arm, preset=self.preset,
                layer_name=self.layer_name.strip(),
                collection_name=self.collection_name.strip(),
            )
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_MASKED).format(
            preset=_mask_label(self.preset, rpt_), unmuted=res["unmuted_fcurves"], muted=res["muted_fcurves"],
        ))
        return {"FINISHED"}


class ANGELO_OT_anim_ghost_overlay(bpy.types.Operator):
    """Capture or clear 3D onion-skin mesh ghosting and motion-trail viewport overlay"""

    bl_idname = "angelo.anim_ghost_overlay"
    bl_label = "3D Mesh Ghosting & Motion Trail"
    bl_description = "Capture or clear 3D onion-skin mesh ghosting and motion-trail viewport overlay"
    bl_options = {"REGISTER"}

    clear: bpy.props.BoolProperty(name="Clear Overlay", default=False)
    ghost_mode: bpy.props.EnumProperty(
        name="Display Mode",
        items=[(k, v, "") for k, v in card_mod.GHOST_MODE_CHOICES],
        default="WIREFRAME",
    )
    ghost_step: bpy.props.IntProperty(name="Frame Step", default=4, min=1, max=24)
    use_range: bpy.props.BoolProperty(name="Range Mode (Every N)", default=False)
    color_by_speed: bpy.props.BoolProperty(name="Color by Speed", default=True)

    def execute(self, context):
        if self.clear:
            tg.clear_ghost_overlay()
            self.report({"INFO"}, rpt_(_MSG_CLEARED))
            return {"FINISHED"}
        _arm, mesh, _tgt = _find_targets(context.view_layer)
        if mesh is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_MESH))
            return {"CANCELLED"}
        fs, fe = _resolve_frame_range(context.scene, "ACTION_RANGE", half_span=24, obj=mesh)
        frames = tg.resolve_ghost_frame_list(
            context.scene, fs, fe, step=self.ghost_step, use_range=self.use_range,
        )
        res = tg.capture_mesh_ghosts(
            context.scene,
            mesh,
            frames=frames,
            ghost_mode=self.ghost_mode,
            color_by_speed=self.color_by_speed,
            view_layer=context.view_layer,
        )
        tg.install_ghost_overlay(
            past_lines=res["past_lines"],
            future_lines=res["future_lines"],
            ghost_colored_lines=res["ghost_colored_lines"],
            ghost_line_colors=res["ghost_line_colors"],
            ghost_tris=res["ghost_tris"],
            ghost_tri_colors=res["ghost_tri_colors"],
            ghost_points=res["ghost_points"],
            ghost_point_colors=res["ghost_point_colors"],
            ghost_labels=res["speed_labels"] if self.color_by_speed else [],
            ghost_cfg={
                "mesh": mesh.name,
                "frames": list(res["frames"]),
                "ghost_mode": res["ghost_mode"],
                "color_by_speed": res["color_by_speed"],
            },
        )
        self.report({"INFO"}, rpt_(_MSG_GHOST, count=len(res["frames"])))
        return {"FINISHED"}


class ANGELO_OT_anim_leg_antipop(bpy.types.Operator):
    """Eliminate straight-leg knee popping and hyperextension across frames while keeping planted feet locked"""

    bl_idname = "angelo.anim_leg_antipop"
    bl_label = "Soften Leg Knee Pop"
    bl_description = "Eliminate straight-leg knee popping and hyperextension across frames while keeping planted feet locked"
    bl_options = {"REGISTER", "UNDO"}

    frame_start: bpy.props.IntProperty(name="Start Frame", default=1)
    frame_end: bpy.props.IntProperty(name="End Frame", default=24)
    legs: bpy.props.EnumProperty(
        name="Legs",
        items=[(k, v, "") for k, v in card_mod.ANTIPOP_LEG_CHOICES],
        default="BOTH",
    )
    limb_scope: bpy.props.EnumProperty(
        name="Limb Scope",
        items=[(k, v, "") for k, v in card_mod.ANTIPOP_LIMB_SCOPE_CHOICES],
        default="LEGS",
    )
    jitter_damp: bpy.props.FloatProperty(
        name="Micro-Jitter Damping",
        description="Gated high-frequency oscillation damping for straight-limb chatter (0 = off)",
        default=leg_math.DEFAULT_JITTER_DAMP,
        min=0.0,
        max=1.0,
        precision=2,
    )
    soft_ratio: bpy.props.FloatProperty(
        name="Soft Threshold",
        description="Leg extension ratio where soft knee easing begins (0.955 = 95.5% of straight leg length)",
        default=leg_math.DEFAULT_SOFT_RATIO,
        min=leg_math.MIN_SOFT_RATIO,
        max=leg_math.MAX_SOFT_RATIO,
        precision=3,
    )
    max_ratio: bpy.props.FloatProperty(
        name="Max Extension",
        description="Asymptotic extension ceiling kept strictly below 1.0 to avoid IK singularity snapping",
        default=leg_math.DEFAULT_MAX_RATIO,
        min=leg_math.MIN_MAX_RATIO,
        max=leg_math.MAX_MAX_RATIO,
        precision=3,
    )
    strength: bpy.props.FloatProperty(name="Strength", default=1.0, min=0.0, max=1.0)
    max_pelvis_drop_ratio: bpy.props.FloatProperty(
        name="Max Pelvis Drop",
        description="Maximum pelvis compensation as a share of leg length",
        default=leg_math.DEFAULT_MAX_DROP_RATIO,
        min=0.0,
        max=0.35,
        precision=3,
    )
    solve_mode: bpy.props.EnumProperty(
        name="Mode",
        items=[(k, v, "") for k, v in card_mod.ANTIPOP_MODE_CHOICES],
        default="AUTO",
    )
    contact_mode: bpy.props.EnumProperty(
        name="Stance Detection",
        items=[(k, v, "") for k, v in card_mod.ANTIPOP_CONTACT_CHOICES],
        default="AUTO",
    )
    output_mode: bpy.props.EnumProperty(
        name="Output Target",
        items=(
            ("BASE", "Base", "Write directly into the base Action channelbag"),
            ("OFFSET_LAYER", "Action Layer", "Write non-destructively into an Offset Action Layer"),
        ),
        default="BASE",
    )
    key_mode: bpy.props.EnumProperty(
        name="Keying Mode",
        items=(
            ("DENSE", "Dense", "Key all frames in active popping spans"),
            ("KEYFRAMES_ONLY", "Keys Only", "Update only existing keyframes (sparse blocking-safe)"),
            ("CURRENT_FRAME", "Current Frame", "Fix only the current frame with neighbor guard keys"),
        ),
        default="DENSE",
    )
    layer_name: bpy.props.StringProperty(name="Action Layer", default="Leg Anti-Pop")
    pin_boundaries: bpy.props.BoolProperty(name="Pin Boundary Frames", default=False)
    pelvis_bone: bpy.props.StringProperty(name="Pelvis Bone", default="")
    left_foot_bone: bpy.props.StringProperty(name="Left Foot Bone", default="")
    right_foot_bone: bpy.props.StringProperty(name="Right Foot Bone", default="")

    @classmethod
    def poll(cls, context):
        arm, _mesh, _tgt = _find_targets(getattr(context, "view_layer", None))
        return arm is not None

    def invoke(self, context, _event):
        arm, _mesh, _tgt = _find_targets(getattr(context, "view_layer", None))
        if context.scene is not None:
            a0, a1 = ik_controls._action_bounds(arm) if arm is not None else (None, None)
            if not self.properties.is_property_set("frame_start"):
                self.frame_start = int(round(a0)) if a0 is not None else int(context.scene.frame_start)
            if not self.properties.is_property_set("frame_end"):
                self.frame_end = int(round(a1)) if a1 is not None else int(context.scene.frame_end)
        if not bpy.app.background and getattr(context, "window_manager", None) is not None:
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        arm, _mesh, _tgt = _find_targets(getattr(context, "view_layer", None))
        if arm is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_RIG))
            return {"CANCELLED"}
        rs, rm, alpha, drop_cap = leg_math.clamp_soft_params(
            self.soft_ratio, self.max_ratio, self.strength, self.max_pelvis_drop_ratio,
        )
        max_r = min(leg_math.MAX_MAX_RATIO, max(rm, rs + 0.004))
        pin_arg = bool(self.pin_boundaries) if self.properties.is_property_set("pin_boundaries") else None
        try:
            res = leg_antipop.soften_leg_knee_pop(
                context.scene,
                arm,
                frame_start=self.frame_start,
                frame_end=self.frame_end,
                legs=self.legs,
                limb_scope=self.limb_scope,
                soft_ratio=rs,
                max_ratio=max_r,
                strength=alpha,
                max_pelvis_drop_ratio=drop_cap,
                solve_mode=self.solve_mode,
                contact_mode=self.contact_mode,
                output_mode=self.output_mode,
                key_mode=self.key_mode,
                layer_name=self.layer_name.strip(),
                pin_boundaries=pin_arg,
                jitter_damp=self.jitter_damp,
                pelvis_bone=self.pelvis_bone.strip(),
                left_foot_bone=self.left_foot_bone.strip(),
                right_foot_bone=self.right_foot_bone.strip(),
                view_layer=context.view_layer,
            )
        except (ValueError, RefusalError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        verdict = str(res.get("verdict", "SOLVED")).upper()
        if verdict == "CLEAN":
            self.report({"INFO"}, rpt_(
                _MSG_ANTIPOP_CLEAN, ext_after=res["max_extension_after"] * 100.0,
            ))
            return {"FINISHED"}
        if verdict == "UNCHANGED" or res["frames_adjusted"] <= 0:
            self.report({"WARNING"}, rpt_(
                "No frames adjusted (peak reach {pct:.1f}%).",
                pct=res["max_extension_after"] * 100.0,
            ))
            return {"FINISHED"}
        level = {"ERROR"} if verdict == "FAILED" else ({"WARNING"} if verdict == "PARTIAL" else {"INFO"})
        layer_tag = f" [{res['layer_name']}]" if (res.get("output_mode") == "OFFSET_LAYER" and res.get("layer_name")) else ""
        used_shift = res.get("solve_mode") == "SOFT_IK_EFFECTOR" or (
            self.limb_scope in ("ARMS", "ALL")
            and float(res.get("max_effector_shift_mm", 0.0)) > 0.05
            and float(res.get("max_pelvis_drop_mm", 0.0)) <= 0.05
        )
        if used_shift:
            msg = plural_(
                res["frames_adjusted"],
                "Softened limb pop across {count} frame (ext {ext_before:.1f}% → {ext_after:.1f}%, snap {snap_before:.1f}° → {snap_after:.1f}°, shift {shift:.1f} mm){layer}.",
                "Softened limb pop across {count} frames (ext {ext_before:.1f}% → {ext_after:.1f}%, snap {snap_before:.1f}° → {snap_after:.1f}°, shift {shift:.1f} mm){layer}.",
                ext_before=res["max_extension_before"] * 100.0,
                ext_after=res["max_extension_after"] * 100.0,
                snap_before=res["max_knee_snap_deg_before"],
                snap_after=res["max_knee_snap_deg_after"],
                shift=res.get("max_effector_shift_mm", 0.0),
                layer=layer_tag,
            )
        else:
            msg = plural_(
                res["frames_adjusted"],
                "Softened limb pop across {count} frame (ext {ext_before:.1f}% → {ext_after:.1f}%, snap {snap_before:.1f}° → {snap_after:.1f}°, drop {drop:.1f} mm){layer}.",
                "Softened limb pop across {count} frames (ext {ext_before:.1f}% → {ext_after:.1f}%, snap {snap_before:.1f}° → {snap_after:.1f}°, drop {drop:.1f} mm){layer}.",
                ext_before=res["max_extension_before"] * 100.0,
                ext_after=res["max_extension_after"] * 100.0,
                snap_before=res["max_knee_snap_deg_before"],
                snap_after=res["max_knee_snap_deg_after"],
                drop=res["max_pelvis_drop_mm"],
                layer=layer_tag,
            )
        self.report(level, msg)
        return {"FINISHED"}


OP_CLASSES = (
    ANGELO_OT_anim_space_switch,
    ANGELO_OT_anim_leg_antipop,
    ANGELO_OT_anim_bone_mask,
    ANGELO_OT_anim_ghost_overlay,
)
