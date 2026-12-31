# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reference Studio Blender 5.3 operators, corner-card live bridge, and + menu / F3 registration."""

import os
import time

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    live_windows,
    ref_sandbox_build as build,
    ref_sandbox_card as card_mod,
    ref_sandbox_custom as custom_mod,
    ref_sandbox_look as look,
    ref_sandbox_ops as ops,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
)
from .cloth_refit_weights import find_body_armature
from .garment_live_drape_controls import list_fold_shape_keys, save_fold_shape_key
from .ref_sandbox_spec import REF_LOOK_PROP, REF_ROLE_PROP, REF_SANDBOX_PROP
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Reference Studio")
WHY = n_("Pose hands and live-draping clothing folds with Notan, Line Art, lighting presets & PNG capture")
GLYPH = "garment_studio"
_MSG_NO_SCENE = n_("No active scene available.")
_MSG_STAGED_HAND = n_("Spawned {style} reference hand ({pose}).")
_MSG_STAGED_POSE = n_("Staged 3D pose '{title}'.")
_MSG_STAGED_CLOTH = n_("Draped {garment} on {body} ({pose}).")
_MSG_POSED_HAND = n_("Applied hand pose '{pose}' ({bones} bones).")
_MSG_POSED_STARTER = n_("Applied 3D pose '{title}' ({bones} bones).")
_MSG_POSED_CLOTH = n_("Updated pose '{pose}' with live cloth drape.")
_MSG_FOLD_SAVED = n_("Saved fold snapshot '{name}' as a Shape Key.")
_MSG_LOOK_APPLIED = n_("Applied {shading} study look with {lighting} lighting.")
_MSG_VIEW_FRAMED = n_("Framed {view} reference camera.")
_MSG_CAPTURE_OK = n_("Saved reference PNG to {path}.")
_MSG_PACK_OK = n_("Exported {count} reference passes to {path}.")
_MSG_LIVE_PULL = n_("Live Pull active: drag cloth, W wind, R redrape, Enter commit.")
_MSG_CUSTOM_OK = n_("Fitted custom garment '{name}' onto mannequin — ready to pose & drape.")
_MSG_LIMB_OK = n_("Posed {limb} with live cloth drape.")
_MSG_ERR = n_("Reference Studio could not run: {reason}")


def _limb_rotations_from_params(params):
    limb = str(params.get("active_limb", "R_ARM")).upper()
    front = float(params.get("limb_front", 0.0))
    side = float(params.get("limb_side", 0.0))
    bend = float(params.get("limb_bend", 0.0))
    if limb == "R_ARM":
        return [("upper_arm_r", "FLEX_FWD", front), ("upper_arm_r", "ABDUCT", side), ("forearm_r", "BEND_ELBOW", bend)]
    if limb == "L_ARM":
        return [("upper_arm_l", "FLEX_FWD", front), ("upper_arm_l", "ABDUCT", side), ("forearm_l", "BEND_ELBOW", bend)]
    if limb == "R_LEG":
        return [("thigh_r", "FLEX_FWD", front), ("thigh_r", "ABDUCT", side), ("shin_r", "BEND_KNEE", bend)]
    if limb == "L_LEG":
        return [("thigh_l", "FLEX_FWD", front), ("thigh_l", "ABDUCT", side), ("shin_l", "BEND_KNEE", bend)]
    return [("spine", "FLEX_FWD", front * 0.45), ("chest", "TWIST", side * 0.60 - bend * 0.40)]


def _is_default_cube(obj):
    return (
        obj is not None and obj.name == "Cube" and obj.type == "MESH" and obj.data is not None
        and len(obj.data.vertices) == 8 and len(obj.data.polygons) == 6
        and max(abs(c) for c in obj.location) < 1e-4
    )


def _find_sandbox_targets(scene, scope=None):
    sel = list(card_ctx.scope_selected(scope)) if scope is not None else []
    act = scope.active() if scope is not None else getattr(bpy.context, "active_object", None)
    if act is not None and act not in sel:
        sel.insert(0, act)
    objs = list(scene.objects) if scene is not None else []
    garment = next((o for o in sel if o.type == "MESH" and o.get(REF_ROLE_PROP) == "SANDBOX_GARMENT"), None)
    if garment is None:
        garment = next((o for o in objs if o.type == "MESH" and o.get(REF_ROLE_PROP) == "SANDBOX_GARMENT"), None)
    body = next((o for o in sel if o.type == "MESH" and o != garment and o.get(REF_ROLE_PROP) == "MANNEQUIN_BODY"), None)
    if body is None:
        body = next((o for o in objs if o.type == "MESH" and o.get(REF_ROLE_PROP) == "MANNEQUIN_BODY"), None)
    if body is None:
        body = next((o for o in sel if o.type == "MESH" and o != garment
                     and o.get(REF_ROLE_PROP) != "HAND_MESH" and not _is_default_cube(o)), None)
    hand_arm = next((o for o in sel if o.type == "ARMATURE" and o.get(REF_ROLE_PROP) == "HAND_ARMATURE"), None)
    if hand_arm is None:
        hand_arm = next((o for o in objs if o.type == "ARMATURE" and o.get(REF_ROLE_PROP) == "HAND_ARMATURE"), None)
    arm = find_body_armature(body) if body is not None else None
    if arm is None:
        arm = next((o for o in sel if o.type == "ARMATURE" and o != hand_arm), None)
    if arm is None:
        arm = next((o for o in objs if o.type == "ARMATURE" and o.get(REF_ROLE_PROP) == "MANNEQUIN_ARMATURE"), None)
    return body, arm, garment, hand_arm


def _clear_previous_sandbox(scene, *, keep_custom_body=None):
    """Remove prior Reference Studio stage objects & untouched default Cube/Light."""
    for obj in list(scene.objects):
        if obj == keep_custom_body:
            continue
        is_prev = REF_SANDBOX_PROP in obj
        is_default_light = obj.name == "Light" and obj.type == "LIGHT"
        if is_prev or _is_default_cube(obj) or is_default_light:
            bpy.data.objects.remove(obj, do_unlink=True)


def _study_meshes(scene, body, garment, hand_arm):
    meshes = [o for o in scene.objects if o.type == "MESH" and REF_SANDBOX_PROP in o]
    for cand in (body, garment):
        if cand is not None and cand.type == "MESH" and cand not in meshes:
            meshes.append(cand)
    if hand_arm is not None:
        for o in scene.objects:
            if o.type == "MESH" and find_body_armature(o) == hand_arm and o not in meshes:
                meshes.append(o)
    return meshes


class _RefSandboxSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        body, arm, garment, hand_arm = _find_sandbox_targets(scene, self.scope)
        tracked = [o for o in (garment, body, hand_arm, arm) if o is not None]
        kc = card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING
        shade = str((garment or body).get(REF_LOOK_PROP, "DEFAULT")) if (garment or body) is not None else "DEFAULT"
        folds = list_fold_shape_keys(garment) if garment is not None else ()
        return card_mod.Snapshot(
            body_name=body.name if body else "",
            armature_name=arm.name if arm else "",
            garment_name=garment.name if garment else "",
            hand_armature=hand_arm.name if hand_arm else "",
            shading=shade,
            saved_folds=folds,
            keep_clear=kc,
        )

    def apply(self, action, params, host=None):
        window, scene, layer = card_scene.scene_and_layer(self.card, self.scope, host)
        if scene is None:
            return False, "warn", rpt_(_MSG_NO_SCENE), ""
        body, arm, garment, hand_arm = _find_sandbox_targets(scene, self.scope)
        subj = str(params.get("subject", "TOPS")).upper()
        area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
        try:
            if action == "stage":
                if subj == "HANDS":
                    _clear_previous_sandbox(scene)
                    h_arm, h_mesh = build.spawn_reference_hand(
                        scene, hand_mode=params["hand_mode"], hand_side=params["hand_side"],
                        style=params["hand_style"],
                    )
                    h_arm.hide_viewport = True
                    ops.apply_hand_pose_to_armature(
                        h_arm, hand_pose=params["hand_pose"], hand_side="BOTH",
                        curl_scale=params.get("curl_scale", 1.0),
                    )
                    look.apply_study_shading([h_mesh], shading=params["shading"],
                                             shadow_threshold=params["shadow_threshold"], line_width_mm=params["line_width_mm"])
                    look.apply_study_lighting(scene, [h_mesh], preset=params["lighting"])
                    look.frame_reference_camera(scene, [h_mesh], camera_view="PALM", area=area)
                    look.apply_study_viewport_look(scene, area=area, shading=params["shading"])
                    if layer is not None:
                        for o in list(layer.objects):
                            o.select_set(False)
                        layer.objects.active = h_mesh
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "success", rpt_(_MSG_STAGED_HAND, style=params["hand_style"], pose=params["hand_pose"]), ""
                if subj == "POSES":
                    from .studios.pose_library.pose_bank_apply import apply_starter_pose_to_scene
                    from .studios.pose_library.pose_bank_data import get_starter_pose

                    pid = str(params.get("pose_id") or "contrapposto_classic").strip().lower()
                    pspec = get_starter_pose(pid) or get_starter_pose("contrapposto_classic")
                    custom_arm = arm if (arm is not None and REF_SANDBOX_PROP not in arm) else None
                    partner_arm = None
                    partner_body = None
                    if custom_arm is None:
                        _clear_previous_sandbox(scene)
                        if pspec["is_duo"]:
                            arm, body, partner_arm, partner_body, floor_obj = build.spawn_duo_mannequins(
                                scene, cut=params["cut"],
                            )
                            arm.hide_viewport = True
                            partner_arm.hide_viewport = True
                        else:
                            arm, body, floor_obj = build.spawn_studio_mannequin(scene, cut=params["cut"], mode="POSES")
                            arm.hide_viewport = True
                    else:
                        arm = custom_arm
                    if layer is not None:
                        layer.update()
                    rec = apply_starter_pose_to_scene(
                        scene, arm, pid, partner_armature=partner_arm,
                        blend_factor=float(params.get("pose_blend", 1.0)),
                        mirror=bool(params.get("pose_mirror", False)),
                        view_layer=layer,
                    )
                    meshes = [o for o in (body, partner_body) if o is not None] or _study_meshes(scene, body, garment, hand_arm)
                    if meshes:
                        look.apply_study_shading(meshes, shading=params["shading"],
                                                 shadow_threshold=params["shadow_threshold"], line_width_mm=params["line_width_mm"])
                        look.apply_study_lighting(scene, meshes, preset=params["lighting"])
                        look.frame_reference_camera(scene, meshes, camera_view="THREE_QUARTER", area=area)
                        look.apply_study_viewport_look(scene, area=area, shading=params["shading"])
                    if layer is not None:
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "success", rpt_(_MSG_STAGED_POSE, title=rec["title"]), ""

                custom_body = body if (body is not None and REF_SANDBOX_PROP not in body) else None
                _clear_previous_sandbox(scene, keep_custom_body=custom_body)
                floor_obj = None
                if custom_body is None:
                    arm, body, floor_obj = build.spawn_studio_mannequin(scene, cut=params["cut"], mode=subj)
                    arm.hide_viewport = True
                else:
                    body = custom_body
                    arm = find_body_armature(body)
                if layer is not None:
                    layer.update()
                g_obj, _ = build.draft_and_drape_sandbox_garment(
                    scene, body, arm, garment=params["garment"], fit=params["fit"],
                    skirt_length=params["skirt_length"], unbutton_top=params["unbutton_top"], sim_steps=16,
                )
                if subj == "POSES":
                    from .studios.pose_library.pose_bank_apply import apply_starter_pose_to_scene
                    from .studios.pose_library.pose_bank_data import get_starter_pose

                    pid = str(params.get("pose_id") or "contrapposto_classic").strip().lower()
                    pspec = get_starter_pose(pid)
                    if pspec is None:
                        raise ValueError(f"Unknown pose '{pid}'")
                    partner_arm = next(
                        (o for o in scene.objects if o.type == "ARMATURE" and o != arm and o.get(REF_ROLE_PROP) == "MANNEQUIN_PARTNER_ARMATURE"),
                        None,
                    )
                    if arm is None or (pspec["is_duo"] and partner_arm is None and REF_SANDBOX_PROP in (arm or {})):
                        return self.apply("stage", params, host=host)
                    rec = apply_starter_pose_to_scene(
                        scene, arm, pid, partner_armature=partner_arm,
                        blend_factor=float(params.get("pose_blend", 1.0)),
                        mirror=bool(params.get("pose_mirror", False)),
                        view_layer=layer,
                    )
                    if layer is not None:
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "success", rpt_(_MSG_POSED_STARTER, title=rec["title"], bones=rec["bones_applied"]), ""

                ops.apply_body_pose_and_drape(
                    scene, arm, body, g_obj, body_pose=params["body_pose"],
                    stiffness=params["stiffness"], creases=params["creases"],
                    unbutton_top=params["unbutton_top"], wind_speed=params["wind_speed"],
                    wind_dir=params["wind_dir"], sim_steps=16, view_layer=layer,
                )
                meshes = [o for o in (body, g_obj, floor_obj) if o is not None]
                look.apply_study_shading(meshes, shading=params["shading"],
                                         shadow_threshold=params["shadow_threshold"], line_width_mm=params["line_width_mm"])
                look.apply_study_lighting(scene, meshes, preset=params["lighting"])
                look.frame_reference_camera(scene, meshes, camera_view="FRONT", area=area)
                look.apply_study_viewport_look(scene, area=area, shading=params["shading"])
                if layer is not None:
                    for o in list(layer.objects):
                        o.select_set(False)
                    layer.objects.active = g_obj
                    layer.update()
                card_ctx.push_undo(iface_(TITLE))
                return True, "success", rpt_(_MSG_STAGED_CLOTH, garment=params["garment"], body=body.name, pose=params["body_pose"]), ""

            if action == "apply_pose":
                if subj == "HANDS":
                    target_arm = hand_arm or arm
                    ov = None
                    if params.get("finger_override_active"):
                        ov = [{"finger": params["finger"], "joint": params["joint"],
                               "flex": params["finger_flex"], "spread": params["finger_spread"]}]
                    rec = ops.apply_hand_pose_to_armature(
                        target_arm, hand_pose=params["hand_pose"], hand_side="BOTH",
                        curl_scale=params["curl_scale"], finger_overrides=ov,
                    )
                    if layer is not None:
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "success", rpt_(_MSG_POSED_HAND, pose=rec["hand_pose"], bones=rec["bones_written"]), ""
                if subj == "POSES":
                    from .studios.pose_library.pose_bank_apply import apply_starter_pose_to_scene
                    from .studios.pose_library.pose_bank_data import get_starter_pose

                    pid = str(params.get("pose_id") or "contrapposto_classic").strip().lower()
                    pspec = get_starter_pose(pid)
                    if pspec is None:
                        raise ValueError(f"Unknown pose '{pid}'")
                    partner_arm = next(
                        (o for o in scene.objects if o.type == "ARMATURE" and o != arm and o.get(REF_ROLE_PROP) == "MANNEQUIN_PARTNER_ARMATURE"),
                        None,
                    )
                    if arm is None or (pspec["is_duo"] and partner_arm is None and REF_SANDBOX_PROP in (arm or {})):
                        return self.apply("stage", params, host=host)
                    rec = apply_starter_pose_to_scene(
                        scene, arm, pid, partner_armature=partner_arm,
                        blend_factor=float(params.get("pose_blend", 1.0)),
                        mirror=bool(params.get("pose_mirror", False)),
                        view_layer=layer,
                    )
                    if layer is not None:
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "success", rpt_(_MSG_POSED_STARTER, title=rec["title"], bones=rec["bones_applied"]), ""

                ops.apply_body_pose_and_drape(
                    scene, arm, body, garment, body_pose=params["body_pose"],
                    stiffness=params["stiffness"], creases=params["creases"],
                    unbutton_top=params["unbutton_top"], wind_speed=params["wind_speed"],
                    wind_dir=params["wind_dir"], sim_steps=20, view_layer=layer,
                )
                card_ctx.push_undo(iface_(TITLE))
                return True, "success", rpt_(_MSG_POSED_CLOTH, pose=params["body_pose"]), ""

            if action == "limb_pose":
                rots = _limb_rotations_from_params(params)
                if subj == "POSES":
                    from .studios.pose_library.pose_bank_apply import apply_starter_pose_to_scene
                    from .studios.pose_library.pose_bank_data import get_starter_pose

                    pid = str(params.get("pose_id") or "contrapposto_classic").strip().lower()
                    pspec = get_starter_pose(pid)
                    if pspec is None:
                        raise ValueError(f"Unknown pose '{pid}'")
                    partner_arm = next(
                        (o for o in scene.objects if o.type == "ARMATURE" and o != arm and o.get(REF_ROLE_PROP) == "MANNEQUIN_PARTNER_ARMATURE"),
                        None,
                    )
                    if arm is None or (pspec["is_duo"] and partner_arm is None and REF_SANDBOX_PROP in (arm or {})):
                        return self.apply("stage", params, host=host)
                    rec = apply_starter_pose_to_scene(
                        scene, arm, pid, partner_armature=partner_arm,
                        blend_factor=float(params.get("pose_blend", 1.0)),
                        mirror=bool(params.get("pose_mirror", False)),
                        view_layer=layer,
                    )
                    if layer is not None:
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "success", rpt_(_MSG_POSED_STARTER, title=rec["title"], bones=rec["bones_applied"]), ""

                ops.apply_body_pose_and_drape(
                    scene, arm, body, garment, limb_rotations=rots,
                    stiffness=params["stiffness"], creases=params["creases"],
                    unbutton_top=params["unbutton_top"], wind_speed=params["wind_speed"],
                    wind_dir=params["wind_dir"], sim_steps=16, view_layer=layer,
                )
                card_ctx.push_undo(iface_(TITLE))
                return True, "success", rpt_(_MSG_LIMB_OK, limb=params.get("active_limb", "Limb")), ""

            if action == "upload_garment":
                ovr = {"scene": scene, "view_layer": layer}
                if window is not None:
                    ovr["window"] = window
                if area is not None:
                    ovr["area"] = area
                with bpy.context.temp_override(**ovr):
                    bpy.ops.angelo.ref_sandbox_import_garment(
                        "INVOKE_DEFAULT", cut=params["cut"], shading=params["shading"], lighting=params["lighting"],
                    )
                return True, "info", rpt_("Choose a .glb, .obj, .fbx, .stl, .svg, or .dxf garment file."), ""

            if action == "use_selected":
                sel = list(card_ctx.scope_selected(self.scope)) if self.scope is not None else list(bpy.context.selected_objects)
                cand = custom_mod.find_custom_scene_garment(scene, sel, body)
                if cand is None:
                    raise ValueError("Select a 3D garment mesh in the scene first (or click Upload Garment)")
                g_obj, body_n, arm_n, floor_n, _rec = custom_mod.prepare_custom_garment_for_sandbox(
                    scene, cand, body, arm, duplicate=True, view_layer=layer,
                )
                meshes = [o for o in (body_n, g_obj, floor_n) if o is not None]
                look.apply_study_shading(meshes, shading=params["shading"],
                                         shadow_threshold=params["shadow_threshold"], line_width_mm=params["line_width_mm"])
                look.apply_study_lighting(scene, meshes, preset=params["lighting"])
                look.frame_reference_camera(scene, meshes, camera_view="FRONT", area=area)
                look.apply_study_viewport_look(scene, area=area, shading=params["shading"])
                if layer is not None:
                    for o in list(layer.objects):
                        o.select_set(False)
                    layer.objects.active = g_obj
                    layer.update()
                card_ctx.push_undo(iface_(TITLE))
                return True, "success", rpt_(_MSG_CUSTOM_OK, name=g_obj.name), ""

            if action == "redrape":
                if subj == "POSES":
                    from .studios.pose_library.pose_bank_apply import apply_starter_pose_to_scene
                    from .studios.pose_library.pose_bank_data import get_starter_pose

                    pid = str(params.get("pose_id") or "contrapposto_classic").strip().lower()
                    pspec = get_starter_pose(pid)
                    if pspec is None:
                        raise ValueError(f"Unknown pose '{pid}'")
                    partner_arm = next(
                        (o for o in scene.objects if o.type == "ARMATURE" and o != arm and o.get(REF_ROLE_PROP) == "MANNEQUIN_PARTNER_ARMATURE"),
                        None,
                    )
                    if arm is None or (pspec["is_duo"] and partner_arm is None and REF_SANDBOX_PROP in (arm or {})):
                        return self.apply("stage", params, host=host)
                    rec = apply_starter_pose_to_scene(
                        scene, arm, pid, partner_armature=partner_arm,
                        blend_factor=float(params.get("pose_blend", 1.0)),
                        mirror=bool(params.get("pose_mirror", False)),
                        view_layer=layer,
                    )
                    if layer is not None:
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "success", rpt_(_MSG_POSED_STARTER, title=rec["title"], bones=rec["bones_applied"]), ""

                ops.apply_body_pose_and_drape(
                    scene, arm, body, garment, stiffness=params["stiffness"], creases=params["creases"],
                    unbutton_top=params["unbutton_top"], wind_speed=params["wind_speed"],
                    wind_dir=params["wind_dir"], redrape=True, sim_steps=20, view_layer=layer,
                )
                card_ctx.push_undo(iface_(TITLE))
                return True, "success", rpt_(_MSG_POSED_CLOTH, pose=params["body_pose"]), ""

            if action == "save_fold":
                if garment is None:
                    raise ValueError("Drape a garment first before saving a fold snapshot")
                idx = len(list_fold_shape_keys(garment)) + 1
                sk_name = save_fold_shape_key(garment, name=f"Fold_{idx:02d}")
                card_ctx.push_undo(iface_(TITLE))
                return True, "success", rpt_(_MSG_FOLD_SAVED, name=sk_name), ""

            if action == "live_pull":
                if garment is None:
                    raise ValueError("Spawn & Drape a garment first")
                ovr = {"scene": scene, "view_layer": layer, "active_object": garment, "object": garment}
                if window is not None:
                    ovr["window"] = window
                if area is not None:
                    ovr["area"] = area
                with bpy.context.temp_override(**ovr):
                    bpy.ops.angelo.garment_live_drape(
                        "INVOKE_DEFAULT", garment_name=garment.name,
                        body_name=body.name if body else "", stiffness=params["stiffness"],
                        creases=params["creases"], wind_speed=params["wind_speed"],
                        wind_dir=params["wind_dir"], unbutton_top=int(params["unbutton_top"]),
                    )
                return True, "info", rpt_(_MSG_LIVE_PULL), ""

            meshes = _study_meshes(scene, body, garment, hand_arm)
            if action == "apply_look":
                look.apply_study_shading(meshes, shading=params["shading"],
                                         shadow_threshold=params["shadow_threshold"], line_width_mm=params["line_width_mm"])
                look.apply_study_lighting(scene, meshes, preset=params["lighting"])
                look.apply_study_viewport_look(scene, area=area, shading=params["shading"])
                card_ctx.push_undo(iface_(TITLE))
                return True, "success", rpt_(_MSG_LOOK_APPLIED, shading=params["shading"], lighting=params["lighting"]), ""

            if action == "view_preset":
                v = params.get("camera_view", "FRONT")
                look.frame_reference_camera(scene, meshes, camera_view=v, area=area)
                return True, "info", rpt_(_MSG_VIEW_FRAMED, view=v), ""

            if action in ("export_pack", "export_multi_pack"):
                from .studios.pose_library.pose_bank_data import get_starter_pose

                pmode = "MULTI_ANGLE_PACK" if action == "export_multi_pack" else "PASS_PACK"
                pspec = get_starter_pose(params.get("pose_id")) if subj == "POSES" else None
                desc = pspec["prompt"] if pspec else ""
                out_dir = pal.resolve_project_output_dir(subdir=f"Reference/PosePack_{int(time.time())}")
                rec = look.export_reference_pack(
                    scene, meshes, output_dir=out_dir, pack_mode=pmode,
                    camera_view=("PALM" if subj == "HANDS" else "FRONT"),
                    line_width_mm=params["line_width_mm"], lighting=params["lighting"],
                    pose_description=desc, area=area,
                )
                return True, "success", rpt_(_MSG_PACK_OK, count=rec["file_count"], path=rec["output_dir"]), ""

            if action == "capture_png":
                fname = f"angelo-ref-{subj.lower()}-{int(time.time())}.png"
                out_dir = pal.resolve_project_output_dir(subdir="Reference")
                os.makedirs(out_dir, exist_ok=True)
                out_path = os.path.join(out_dir, fname)
                rec = look.frame_reference_camera(
                    scene, meshes, camera_view=("PALM" if subj == "HANDS" else "FRONT"),
                    area=area, capture_path=out_path,
                )
                return True, "success", rpt_(_MSG_CAPTURE_OK, path=rec["capture_path"]), ""
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            return False, "error", rpt_(_MSG_ERR, reason=str(exc)), ""
        return False, "error", rpt_(_MSG_ERR, reason=action), ""


class ANGELO_OT_ref_sandbox_card(bpy.types.Operator):
    bl_idname = "angelo.ref_sandbox_card"
    bl_label = "Reference Studio"
    bl_description = "Open the Reference & Fold Sandbox (zero-setup hand poses, live cloth folds, Notan & Line Art)"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import connect_hero
        if connect_hero.is_shown():
            connect_hero._dismissed = True
            connect_hero.fade_out()
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _RefSandboxSource(scope=scope)
        card = card_mod.RefSandboxCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_ref_sandbox_quick_mannequin(bpy.types.Operator):
    bl_idname = "angelo.ref_sandbox_quick_mannequin"
    bl_label = "Spawn Studio Mannequin"
    bl_description = "Spawn a rigged studio mannequin immediately so Garment Studio works with zero setup"
    bl_options = {"REGISTER", "UNDO"}

    cut: bpy.props.EnumProperty(name="Cut", items=[("MENS", "Men's", ""), ("WOMENS", "Women's", "")], default="MENS")

    def execute(self, context):
        scene, layer = context.scene, context.view_layer
        _arm, body, _fl = build.spawn_studio_mannequin(scene, cut=self.cut, mode="FULL")
        for o in list(layer.objects):
            o.select_set(False)
        body.select_set(True)
        layer.objects.active = body
        layer.update()
        self.report({"INFO"}, rpt_("Spawned studio mannequin '{name}'", name=body.name))
        return {"FINISHED"}


class ANGELO_OT_ref_sandbox_import_garment(bpy.types.Operator):
    bl_idname = "angelo.ref_sandbox_import_garment"
    bl_label = "Upload Custom Garment"
    bl_description = "Import any 3D garment (.glb/.obj/.fbx/.stl/.ply) or 2D pattern (.svg/.dxf) and fit it live"
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default=custom_mod.UPLOAD_FILTER_GLOB, options={"HIDDEN"})
    cut: bpy.props.StringProperty(default="MENS")
    shading: bpy.props.StringProperty(default="DEFAULT")
    lighting: bpy.props.StringProperty(default="REMBRANDT")

    def invoke(self, context, _event):
        if self.filepath:
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        scene, layer = context.scene, context.view_layer
        body, arm, _g, _ha = _find_sandbox_targets(scene)
        area = next((a for a in live_windows.areas(context.window) if a.type == "VIEW_3D"), None) if context.window else None
        try:
            g_obj, body_n, _arm_n, floor_n, _rec = custom_mod.import_custom_garment_file(
                scene, self.filepath, body_obj=body, arm_obj=arm, cut=self.cut, view_layer=layer,
            )
            meshes = [o for o in (body_n, g_obj, floor_n) if o is not None]
            look.apply_study_shading(meshes, shading=self.shading)
            look.apply_study_lighting(scene, meshes, preset=self.lighting)
            look.frame_reference_camera(scene, meshes, camera_view="FRONT", area=area)
            look.apply_study_viewport_look(scene, area=area, shading=self.shading)
            for o in list(layer.objects):
                o.select_set(False)
            layer.objects.active = g_obj
            layer.update()
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        shown = card_host.active_card()
        if shown is not None and shown.kind == card_mod.KIND:
            shown.subject = "TOPS"
            shown.active_limb = "R_ARM"
            shown.limb_front = shown.limb_side = shown.limb_bend = 0.0
            shown.status = ("success", rpt_(_MSG_CUSTOM_OK, name=g_obj.name), "")
            shown.error = ""
            shown._version += 1
        self.report({"INFO"}, rpt_(_MSG_CUSTOM_OK, name=g_obj.name))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_ref_sandbox_card, ANGELO_OT_ref_sandbox_quick_mannequin, ANGELO_OT_ref_sandbox_import_garment)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "ref_sandbox", TITLE, WHY, glyph=GLYPH, order=57,
        operator="angelo.ref_sandbox_card", owner="ref_sandbox_ui", opens="card",
        keywords=("reference", "handref", "hand pose", "folds", "clothing folds", "mannequin", "notan", "line art", "drape", "wind"),  # i18n: English search keywords
    ))


def unregister():
    chat_destinations.unregister("ref_sandbox")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
