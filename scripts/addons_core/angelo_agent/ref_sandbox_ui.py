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
_MSG_STAGED_CLOTH = n_("Draped {garment} on {body} ({pose}).")
_MSG_POSED_HAND = n_("Applied hand pose '{pose}' ({bones} bones).")
_MSG_POSED_CLOTH = n_("Updated pose '{pose}' with live cloth drape.")
_MSG_FOLD_SAVED = n_("Saved fold snapshot '{name}' as a Shape Key.")
_MSG_LOOK_APPLIED = n_("Applied {shading} study look with {lighting} lighting.")
_MSG_VIEW_FRAMED = n_("Framed {view} reference camera.")
_MSG_CAPTURE_OK = n_("Saved reference PNG to {path}.")
_MSG_LIVE_PULL = n_("Live Pull active: drag cloth, W wind, R redrape, Enter commit.")
_MSG_ERR = n_("Reference Studio could not run: {reason}")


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
        body = next((o for o in sel if o.type == "MESH" and o != garment and o.get(REF_ROLE_PROP) != "HAND_MESH"), None)
    hand_arm = next((o for o in sel if o.type == "ARMATURE" and o.get(REF_ROLE_PROP) == "HAND_ARMATURE"), None)
    if hand_arm is None:
        hand_arm = next((o for o in objs if o.type == "ARMATURE" and o.get(REF_ROLE_PROP) == "HAND_ARMATURE"), None)
    arm = find_body_armature(body) if body is not None else None
    if arm is None:
        arm = next((o for o in sel if o.type == "ARMATURE" and o != hand_arm), None)
    if arm is None:
        arm = next((o for o in objs if o.type == "ARMATURE" and o.get(REF_ROLE_PROP) == "MANNEQUIN_ARMATURE"), None)
    return body, arm, garment, hand_arm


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
            return False, "needs_you", rpt_(_MSG_NO_SCENE), ""
        body, arm, garment, hand_arm = _find_sandbox_targets(scene, self.scope)
        subj = str(params.get("subject", "TOPS")).upper()
        area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
        try:
            if action == "stage":
                if subj == "HANDS":
                    h_arm, h_mesh = build.spawn_reference_hand(
                        scene, hand_mode=params["hand_mode"], hand_side=params["hand_side"],
                        style=params["hand_style"],
                    )
                    ops.apply_hand_pose_to_armature(h_arm, hand_pose=params["hand_pose"], hand_side="BOTH")
                    look.apply_study_shading([h_mesh], shading=params["shading"],
                                             shadow_threshold=params["shadow_threshold"], line_width_mm=params["line_width_mm"])
                    look.apply_study_lighting(scene, [h_mesh], preset=params["lighting"])
                    if layer is not None:
                        layer.objects.active = h_arm
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "done", rpt_(_MSG_STAGED_HAND, style=params["hand_style"], pose=params["hand_pose"]), ""
                floor_obj = None
                if body is None or body.get(REF_ROLE_PROP) == "MANNEQUIN_BODY":
                    arm, body, floor_obj = build.spawn_studio_mannequin(scene, cut=params["cut"], mode=subj)
                elif arm is None:
                    arm = find_body_armature(body)
                if layer is not None:
                    layer.update()
                g_obj, _ = build.draft_and_drape_sandbox_garment(
                    scene, body, arm, garment=params["garment"], fit=params["fit"],
                    skirt_length=params["skirt_length"], unbutton_top=params["unbutton_top"], sim_steps=14,
                )
                ops.apply_body_pose_and_drape(
                    scene, arm, body, g_obj, body_pose=params["body_pose"],
                    stiffness=params["stiffness"], creases=params["creases"],
                    unbutton_top=params["unbutton_top"], wind_speed=params["wind_speed"],
                    wind_dir=params["wind_dir"], sim_steps=14, view_layer=layer,
                )
                meshes = [o for o in (body, g_obj, floor_obj) if o is not None]
                look.apply_study_shading(meshes, shading=params["shading"],
                                         shadow_threshold=params["shadow_threshold"], line_width_mm=params["line_width_mm"])
                look.apply_study_lighting(scene, meshes, preset=params["lighting"])
                if layer is not None:
                    layer.objects.active = g_obj
                    layer.update()
                card_ctx.push_undo(iface_(TITLE))
                return True, "done", rpt_(_MSG_STAGED_CLOTH, garment=params["garment"], body=body.name, pose=params["body_pose"]), ""

            if action == "apply_pose":
                if subj == "HANDS":
                    target_arm = hand_arm or arm
                    ov = [{"finger": params["finger"], "joint": params["joint"],
                           "flex": params["finger_flex"], "spread": params["finger_spread"]}]
                    rec = ops.apply_hand_pose_to_armature(
                        target_arm, hand_pose=params["hand_pose"], hand_side="BOTH",
                        curl_scale=params["curl_scale"], finger_overrides=ov,
                    )
                    if layer is not None:
                        layer.update()
                    card_ctx.push_undo(iface_(TITLE))
                    return True, "done", rpt_(_MSG_POSED_HAND, pose=rec["hand_pose"], bones=rec["bones_written"]), ""
                ops.apply_body_pose_and_drape(
                    scene, arm, body, garment, body_pose=params["body_pose"],
                    stiffness=params["stiffness"], creases=params["creases"],
                    unbutton_top=params["unbutton_top"], wind_speed=params["wind_speed"],
                    wind_dir=params["wind_dir"], sim_steps=16, view_layer=layer,
                )
                card_ctx.push_undo(iface_(TITLE))
                return True, "done", rpt_(_MSG_POSED_CLOTH, pose=params["body_pose"]), ""

            if action == "redrape":
                ops.apply_body_pose_and_drape(
                    scene, arm, body, garment, stiffness=params["stiffness"], creases=params["creases"],
                    unbutton_top=params["unbutton_top"], wind_speed=params["wind_speed"],
                    wind_dir=params["wind_dir"], redrape=True, sim_steps=20, view_layer=layer,
                )
                card_ctx.push_undo(iface_(TITLE))
                return True, "done", rpt_(_MSG_POSED_CLOTH, pose=params["body_pose"]), ""

            if action == "save_fold":
                if garment is None:
                    raise ValueError("Drape a garment first before saving a fold snapshot")
                idx = len(list_fold_shape_keys(garment)) + 1
                sk_name = save_fold_shape_key(garment, name=f"Fold_{idx:02d}")
                card_ctx.push_undo(iface_(TITLE))
                return True, "done", rpt_(_MSG_FOLD_SAVED, name=sk_name), ""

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
                card_ctx.push_undo(iface_(TITLE))
                return True, "done", rpt_(_MSG_LOOK_APPLIED, shading=params["shading"], lighting=params["lighting"]), ""

            if action == "view_preset":
                v = params.get("camera_view", "FRONT")
                look.frame_reference_camera(scene, meshes, camera_view=v, area=area)
                return True, "info", rpt_(_MSG_VIEW_FRAMED, view=v), ""

            if action == "capture_png":
                fname = f"angelo-ref-{subj.lower()}-{int(time.time())}.png"
                out_dir = pal.resolve_project_output_dir(subdir="Reference")
                os.makedirs(out_dir, exist_ok=True)
                out_path = os.path.join(out_dir, fname)
                rec = look.frame_reference_camera(
                    scene, meshes, camera_view=("PALM" if subj == "HANDS" else "FRONT"),
                    area=area, capture_path=out_path,
                )
                return True, "done", rpt_(_MSG_CAPTURE_OK, path=rec["capture_path"]), ""
        except (RefusalError, ValueError, RuntimeError, OSError) as exc:
            return False, "error", rpt_(_MSG_ERR, reason=str(exc)), ""
        return False, "error", rpt_(_MSG_ERR, reason=action), ""


class ANGELO_OT_ref_sandbox_card(bpy.types.Operator):
    bl_idname = "angelo.ref_sandbox_card"
    bl_label = "Reference Studio"
    bl_description = "Open the Reference & Fold Sandbox (zero-setup hand poses, live cloth folds, Notan & Line Art)"
    bl_options = {"REGISTER"}

    def execute(self, context):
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


CLASSES = (ANGELO_OT_ref_sandbox_card, ANGELO_OT_ref_sandbox_quick_mannequin)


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
