# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animator Tactile Pack Blender operators, card source, and chat + menu registration.

Reachable from ``+ -> Rig -> Animator Pack`` and F3 search via ``angelo.animator_pack_card``.
"""

import bpy

from . import (
    animator_pack_card as card_mod,
    animator_pack_ops as ap_ops,
    animator_pack_ui_actions as ui_actions,
    animator_pack_ui_tools as ui_tools,
    animator_path_timing as pt,
    animator_pivot_xform as px,
    animator_repath_offset as ro,
    animator_selection_sets as ssets,
    animator_sliders as sl,
    animator_space_switch as sw,
    animator_trails_ghost as tg,
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    ik_controls,
    live_windows,
    puppet_pose_ops as pops,
)
from .animator_pack_ops import (  # noqa: F401
    ANGELO_OT_anim_bone_mask,
    ANGELO_OT_anim_ghost_overlay,
    ANGELO_OT_anim_leg_antipop,
    ANGELO_OT_anim_space_switch,
    _MSG_ANTIPOP_CHECK_CLEAN,
    _MSG_ANTIPOP_CHECK_FOUND,
    _MSG_ANTIPOP_CLEAN,
    _MSG_ANTIPOP_FAILED,
    _MSG_ANTIPOP_JUMPED,
    _MSG_ANTIPOP_NO_ISSUES,
    _MSG_ANTIPOP_PARTIAL_HINT,
    _MSG_CLEARED,
    _MSG_GHOST,
    _MSG_IK_HIDDEN,
    _MSG_IK_SHOWN,
    _MSG_LIVE_HAND,
    _MSG_LIVE_PUPPET,
    _MSG_LIVE_TRAIL_OFF,
    _MSG_LIVE_TRAIL_ON,
    _MSG_MASKED,
    _MSG_MIRRORED,
    _MSG_MODAL_CANCELLED,
    _MSG_NEED_BONE,
    _MSG_NEED_CAMERA,
    _MSG_NEED_MESH,
    _MSG_NEED_PARENT,
    _MSG_NEED_RIG,
    _MSG_NEED_TARGET,
    _MSG_NEED_VIEW3D,
    _MSG_PICKED,
    _MSG_PICKER,
    _MSG_SLIDERS_BAR_OFF,
    _MSG_SLIDERS_BAR_ON,
    _MSG_SLIDER_SCRUB,
    _MSG_SWITCHED,
    _MSG_TRAIL,
    _MSG_TRAIL_EDIT,
    _MSG_TWEEN_OPEN,
    _find_targets,
    _has_existing_leg_ik,
    _limb_ends,
    _mask_label,
    _resolve_frame_range,
    _resolve_parent_bone,
    _space_label,
)
from .ui_text import iface_, n_

TITLE = n_("Animator Pack")
WHY = n_("Sliders, Temp Pivot, World Xform, Global Offset, Repath, Mirror Clip, Selection Sets, Knee Anti-Pop, Space Switch & Puppet Pose")
GLYPH = "animator_pack"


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


class _AnimatorSource:
    """Undo-safe adapter binding ``AnimatorPackCard`` to the card's bound scene via ``card_scene``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def _scene_and_layer(self, host=None):
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def snapshot(self):
        _window, scene, vl = self._scene_and_layer()
        arm, mesh, target_obj = _find_targets(vl)
        active_bone = ""
        parent_bone = ""
        picker_bones = ()
        picker_layout = ()
        action_layers = ()
        bone_collections = ()
        ik_limb_states = ()
        ik_controls_visible = True
        has_existing_leg_ik = False
        selection_sets = ()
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
            states = ik_controls.limb_states(arm)
            ik_limb_states = tuple((s["end"], s["kind"], s["mode"], s["visible"]) for s in states)
            ik_controls_visible = any(s["visible"] for s in states) if states else True
            has_existing_leg_ik = _has_existing_leg_ik(arm)
            raw_sets = ssets.read_selection_sets(arm)
            selection_sets = tuple((sname, len(info["bones"])) for sname, info in sorted(raw_sets.items()))
        active_obj = getattr(vl.objects, "active", None) if vl is not None else None
        motion_tgt = arm or active_obj or mesh
        active_object_name = active_obj.name if active_obj is not None else ""
        action_range_text = ""
        scene_range_text = ""
        around_range_text = ""
        if scene is not None:
            a0, a1 = _resolve_frame_range(scene, "ACTION_RANGE", half_span=24, obj=motion_tgt)
            s0, s1 = _resolve_frame_range(scene, "SCENE_RANGE", half_span=24, obj=motion_tgt)
            c0, c1 = _resolve_frame_range(scene, "AROUND_CURRENT", half_span=24, obj=motion_tgt)
            action_range_text = f"f{a0}–{a1}"
            scene_range_text = f"f{s0}–{s1}"
            around_range_text = f"f{c0}–{c1}"
        has_camera = bool(scene is not None and getattr(scene, "camera", None) is not None)
        has_temp_pivot = bool(scene is not None and px._find_temp_pivot_in_scene(scene) is not None)
        has_repath_curve = bool(scene is not None and ro._find_repath_curve(scene, motion_tgt) is not None)
        has_xform_clip = px._XFORM_CLIPBOARD["single"] is not None
        has_face_travel_backup = pt.has_face_travel_backup(motion_tgt, bone_name=active_bone, check_action_match=True)
        tracked = [o for o in (arm, mesh, active_obj) if o is not None]
        return card_mod.Snapshot(
            armature_name=arm.name if arm else "",
            active_bone=active_bone,
            parent_bone=parent_bone,
            target_object=target_obj.name if target_obj else "",
            mesh_name=mesh.name if mesh else "",
            active_object_name=active_object_name,
            action_range_text=action_range_text,
            scene_range_text=scene_range_text,
            around_range_text=around_range_text,
            picker_bones=picker_bones,
            picker_layout=picker_layout,
            action_layers=action_layers,
            bone_collections=bone_collections,
            overlay_active=tg.overlay_active(),
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
            ik_limb_states=ik_limb_states,
            ik_controls_visible=ik_controls_visible,
            has_existing_leg_ik=has_existing_leg_ik,
            has_camera=has_camera,
            has_temp_pivot=has_temp_pivot,
            has_repath_curve=has_repath_curve,
            has_xform_clip=has_xform_clip,
            has_face_travel_backup=has_face_travel_backup,
            live_trail=tg.live_trail_enabled(),
            speed_labels_on=tg.speed_labels_enabled(),
            selection_sets=selection_sets,
        )

    def apply(self, action, value, options, host=None):
        window, scene, vl = self._scene_and_layer(host)
        if scene is None or vl is None:
            return False, card_mod.ERROR_KIND, iface_(card_scene.SCENE_GONE), ""
        arm, mesh, target_obj = _find_targets(vl)
        opts = options or {}

        res = ui_actions.apply_rig_and_space_action(self, action, value, opts, scene, vl, arm, target_obj)
        if res is not None:
            return res
        res = ui_tools.apply_tool_action(action, value, opts, window, scene, vl, arm, mesh, _invoke_view3d_modal)
        if res is not None:
            return res
        return False, card_mod.ERROR_KIND, str(action), ""


class ANGELO_OT_animator_pack_card(bpy.types.Operator):
    """Open the Angelo Animator Tactile Pack corner card"""

    bl_idname = "angelo.animator_pack_card"
    bl_label = "Animator Pack"
    bl_description = "Open the Animator Pack corner card for Puppet Pose, Knee Anti-Pop, IK/FK bake, space switching, layer masks, trails, ghosts, and rig picking"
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


CLASSES = (*ap_ops.OP_CLASSES, ANGELO_OT_animator_pack_card)


def register():
    tg.register()
    pops.register()
    sl.register()
    px.register()
    ro.register()
    pt.register()
    ssets.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "animator_pack", TITLE, WHY, glyph=GLYPH, order=62,
        operator="angelo.animator_pack_card", owner="animator_pack_ui", opens="card",
        keywords=("puppet", "hand feel", "tween", "breakdown", "plant feet", "space switch", "camera space", "bone mask", "ghost", "speed ghost", "onion skin", "motion trail", "bezier handle", "arc tracker", "ease preset", "even speed", "face travel", "auto rotate", "picker", "selection set", "sliders", "stagger", "temp pivot", "xform", "global offset", "repath", "mirror animation", "ik", "fk", "bake", "arm ik", "mmd", "knee pop", "soft ik", "hyperextension", "anti-pop", "leg pop", "animo", "animbot"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("animator_pack")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    ssets.unregister()
    pt.unregister()
    ro.unregister()
    px.unregister()
    sl.unregister()
    pops.unregister()
    tg.unregister()
