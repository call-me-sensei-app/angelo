# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animator Tactile Pack Blender operators, card source, and chat + menu registration.

Reachable from ``+ -> Rig -> Animator Pack`` and F3 search via ``angelo.animator_pack_card``.
"""

import bpy

from . import (
    animator_pack_card as card_mod,
    animator_space_switch as sw,
    animator_trails_ghost as tg,
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    live_windows,
    puppet_pose_core as pcore,
    puppet_pose_ops as pops,
)
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Animator Pack")
WHY = n_("Live Puppet Pose, Tactile Hand Feel, Pose Tweener, Space Switch, Bone Masks, 3D Trails, Ghosts & 2D Rig Picker")
GLYPH = "animator_pack"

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


def _space_label(code, translate=iface_):
    smap = dict(card_mod.SPACE_CHOICES)
    key = str(code or "WORLD").upper()
    return translate(smap.get(key, card_mod.SPACE_CHOICES[0][1]))


def _mask_label(code, translate=iface_):
    mmap = dict(card_mod.MASK_CHOICES)
    key = str(code or "ALL").upper()
    return translate(mmap.get(key, card_mod.MASK_CHOICES[0][1]))


def _resolve_frame_range(scene, range_mode="AROUND_CURRENT", half_span=24, max_span=None):
    s_start, s_end = int(scene.frame_start), int(scene.frame_end)
    if s_end < s_start:
        s_start, s_end = s_end, s_start
    cur = int(scene.frame_current)
    if str(range_mode or "AROUND_CURRENT").upper() == "SCENE_RANGE":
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


def _invoke_view3d_modal(window, scene, vl, op_callable, ok_msg, **kwargs):
    """Invoke a 3D Viewport modal inside a valid ``VIEW_3D``/``WINDOW`` override and verify startup."""
    areas = live_windows.areas(window if window is not None else getattr(bpy.context, "window", None))
    v3d = next((a for a in areas if a.type == "VIEW_3D"), None)
    v3d_win = next((r for r in v3d.regions if r.type == "WINDOW"), None) if v3d is not None else None
    if v3d is None or v3d_win is None:
        return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_VIEW3D), ""
    override = {"area": v3d, "region": v3d_win, "scene": scene, "view_layer": vl}
    if window is not None:
        override["window"] = window
    try:
        with bpy.context.temp_override(**override):
            res = op_callable("INVOKE_DEFAULT", **kwargs)
    except Exception as exc:
        return False, card_mod.ERROR_KIND, str(exc), ""
    if res & {"RUNNING_MODAL", "FINISHED"}:
        return True, card_mod.INFO_KIND, ok_msg, ""
    return False, card_mod.ERROR_KIND, iface_(_MSG_MODAL_CANCELLED), ""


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


class _AnimatorSource:
    """Undo-safe adapter binding ``AnimatorPackCard`` to the card's bound scene via ``card_scene``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def _scene_and_layer(self, host=None):
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def snapshot(self):
        _window, _scene, vl = self._scene_and_layer()
        arm, mesh, target_obj = _find_targets(vl)
        active_bone = ""
        parent_bone = ""
        picker_bones = ()
        picker_layout = ()
        action_layers = ()
        bone_collections = ()
        if arm is not None and arm.data is not None:
            ab = arm.data.bones.active or (arm.data.bones[0] if arm.data.bones else None)
            if ab is not None:
                active_bone = ab.name
                parent_bone = _resolve_parent_bone(arm, ab)
            pdata = tg.read_rig_picker_data(arm)
            picker_bones = tuple(b["bone"] for b in pdata)
            picker_layout = tuple((b["bone"], b.get("region", "OTHER"), float(b.get("u", 0.5)), float(b.get("v", 0.5))) for b in pdata)
            action_layers = sw.list_action_layers(arm)
            bone_collections = sw.list_bone_collections(arm)
        tracked = [o for o in (arm, mesh) if o is not None]
        return card_mod.Snapshot(
            armature_name=arm.name if arm else "",
            active_bone=active_bone,
            parent_bone=parent_bone,
            target_object=target_obj.name if target_obj else "",
            mesh_name=mesh.name if mesh else "",
            picker_bones=picker_bones,
            picker_layout=picker_layout,
            action_layers=action_layers,
            bone_collections=bone_collections,
            overlay_active=tg.overlay_active(),
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
        )

    def apply(self, action, value, options, host=None):
        window, scene, vl = self._scene_and_layer(host)
        if scene is None or vl is None:
            return False, card_mod.ERROR_KIND, iface_(card_scene.SCENE_GONE), ""
        arm, mesh, target_obj = _find_targets(vl)
        opts = options or {}

        range_mode = opts.get("frame_range", "AROUND_CURRENT")

        if action == "space_switch":
            if arm is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            ab = arm.data.bones.active or (arm.data.bones[0] if arm.data.bones else None)
            if ab is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_BONE), ""
            space = opts.get("space_type", "WORLD")
            parent_bone = _resolve_parent_bone(arm, ab) if space == "BONE" else None
            if space == "BONE" and not parent_bone:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_PARENT), ""
            if space == "OBJECT" and target_obj is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_TARGET), ""
            fs, fe = _resolve_frame_range(scene, range_mode, half_span=24)
            try:
                res = sw.zero_pop_space_switch(
                    scene, arm, ab.name, space_type=space,
                    parent_bone=parent_bone,
                    target_obj=target_obj if space == "OBJECT" else None,
                    frame_start=fs, frame_end=fe, view_layer=vl,
                )
            except ValueError as exc:
                return False, card_mod.ERROR_KIND, str(exc), ""
            bpy.ops.ed.undo_push(message=f"Space Switch {ab.name}")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, iface_(_MSG_SWITCHED).format(
                bone=ab.name, space=_space_label(space), pop=res["max_pop_mm"],
            ), ""

        if action == "apply_mask":
            if arm is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            preset = opts.get("mask_preset", "UPPER_BODY")
            try:
                res = sw.apply_layer_bone_mask(
                    arm, preset=preset,
                    layer_name=str(opts.get("mask_layer") or ""),
                    collection_name=str(opts.get("mask_collection") or ""),
                )
            except ValueError as exc:
                return False, card_mod.ERROR_KIND, str(exc), ""
            bpy.ops.ed.undo_push(message=f"Bone Mask {preset}")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, iface_(_MSG_MASKED).format(
                preset=_mask_label(preset), unmuted=res["unmuted_fcurves"], muted=res["muted_fcurves"],
            ), ""

        if action == "show_trail":
            tgt = arm or mesh
            if tgt is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            bname = arm.data.bones.active.name if (arm is not None and arm.data.bones.active is not None) else ""
            fs, fe = _resolve_frame_range(scene, range_mode, half_span=30)
            res = tg.sample_bone_motion_trail(scene, tgt, bone_name=bname, frame_start=fs, frame_end=fe, view_layer=vl)
            tg.install_ghost_overlay(trail_lines=res["trail_lines"], trail_knots=res["trail_knots"])
            return True, card_mod.SUCCESS_KIND, iface_(_MSG_TRAIL).format(count=len(res["knot_frames"])), ""

        if action == "capture_ghosts":
            if mesh is None:
                return False, "error", iface_(_MSG_NEED_MESH), ""
            step = max(1, int(opts.get("ghost_step", 4)))
            cur = int(scene.frame_current)
            frames = [cur - 2 * step, cur - step, cur + step, cur + 2 * step]
            res = tg.capture_mesh_ghosts(scene, mesh, frames=frames, view_layer=vl)
            tg.install_ghost_overlay(past_lines=res["past_lines"], future_lines=res["future_lines"])
            return True, "success", iface_(_MSG_GHOST).format(count=len(res["frames"])), ""

        if action == "clear_overlay":
            tg.clear_ghost_overlay()
            return True, "success", iface_(_MSG_CLEARED), ""

        if action == "build_picker":
            if arm is None:
                return False, "error", iface_(_MSG_NEED_RIG), ""
            res = tg.build_rig_picker_data(arm, mask_preset=opts.get("mask_preset", "ALL"))
            bpy.ops.ed.undo_push(message="Build 2D Rig Picker")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_PICKER).format(count=res["button_count"]), ""

        if action == "pick_bone":
            if arm is None:
                return False, "error", iface_(_MSG_NEED_RIG), ""
            if tg.select_picker_bone(arm, value):
                return True, "success", iface_(_MSG_PICKED).format(bone=value), ""
            return False, "error", str(value), ""

        if action == "edit_trail_knots":
            tgt = arm or mesh
            if tgt is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            bname = arm.data.bones.active.name if (arm is not None and arm.data.bones.active is not None) else ""
            fs, fe = _resolve_frame_range(scene, range_mode, half_span=30)
            return _invoke_view3d_modal(
                window, scene, vl, bpy.ops.angelo.anim_motion_trail_edit, iface_(_MSG_TRAIL_EDIT),
                target_name=tgt.name, bone_name=bname, frame_start=fs, frame_end=fe,
            )

        if action == "live_puppet":
            if arm is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            return _invoke_view3d_modal(
                window, scene, vl, bpy.ops.angelo.puppet_pose_modal, iface_(_MSG_LIVE_PUPPET),
                armature_name=arm.name,
            )

        if action == "live_hand_feel":
            if arm is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            return _invoke_view3d_modal(
                window, scene, vl, bpy.ops.angelo.tactile_hand_feel, iface_(_MSG_LIVE_HAND),
                armature_name=arm.name,
            )

        if action == "tween_slider":
            if arm is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            return _invoke_view3d_modal(
                window, scene, vl, bpy.ops.angelo.pose_tween_slider, iface_(_MSG_TWEEN_OPEN),
                armature_name=arm.name,
            )

        if action == "plant_feet":
            if arm is None:
                return False, card_mod.ERROR_KIND, iface_(_MSG_NEED_RIG), ""
            fs, fe = _resolve_frame_range(scene, range_mode, half_span=24, max_span=239)
            res = pcore.plant_feet_between_keys(scene, vl, arm, fs, fe)
            bpy.ops.ed.undo_push(message="Plant Feet Between Keys")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, plural_(
                int(res["frames_planted"]),
                "Planted grounded feet across {count} frame.",
                "Planted grounded feet across {count} frames.",
            ), ""

        if action == "mirror_pose":
            if arm is None:
                return False, "error", iface_(_MSG_NEED_RIG), ""
            res = pcore.paste_mirrored_pose(scene, vl, arm)
            bpy.ops.ed.undo_push(message="Paste Mirrored Pose")  # i18n: Blender undo step label
            return True, "success", iface_(_MSG_MIRRORED).format(count=res["mirrored_bones"]), ""

        return False, "error", str(action), ""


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
        except ValueError as exc:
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

    def execute(self, context):
        if self.clear:
            tg.clear_ghost_overlay()
            self.report({"INFO"}, rpt_(_MSG_CLEARED))
            return {"FINISHED"}
        _arm, mesh, _tgt = _find_targets(context.view_layer)
        if mesh is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_MESH))
            return {"CANCELLED"}
        res = tg.capture_mesh_ghosts(context.scene, mesh, view_layer=context.view_layer)
        tg.install_ghost_overlay(past_lines=res["past_lines"], future_lines=res["future_lines"])
        self.report({"INFO"}, rpt_(_MSG_GHOST).format(count=len(res["frames"])))
        return {"FINISHED"}


class ANGELO_OT_animator_pack_card(bpy.types.Operator):
    """Open the Angelo Animator Tactile Pack corner card"""

    bl_idname = "angelo.animator_pack_card"
    bl_label = "Animator Pack"
    bl_description = "Open the Animator Pack corner card for space switching, layer masks, trails, ghosts, and rig picking"
    bl_options = {"REGISTER"}

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
            arm, mesh, tgt = _find_targets(scope.view_layer())
            scope.take([o for o in (arm, mesh, tgt) if o is not None])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _AnimatorSource(scope)
        card = card_mod.AnimatorPackCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_anim_space_switch,
    ANGELO_OT_anim_bone_mask,
    ANGELO_OT_anim_ghost_overlay,
    ANGELO_OT_animator_pack_card,
)


def register():
    tg.register()
    pops.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "animator_pack", TITLE, WHY, glyph=GLYPH, order=62,
        operator="angelo.animator_pack_card", owner="animator_pack_ui", opens="card",
        keywords=("puppet", "hand feel", "tween", "breakdown", "plant feet", "space switch", "bone mask", "ghost", "onion skin", "motion trail", "picker"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("animator_pack")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    pops.unregister()
    tg.unregister()
