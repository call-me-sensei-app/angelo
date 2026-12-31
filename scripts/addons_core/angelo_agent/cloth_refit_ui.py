# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Profile-Free Clothing Refit card launcher, live scene bridge, and + menu / F3 registration.

Opens the non-modal ``ClothRefitCard`` corner card from the chat bar's + menu (Rig group) and F3
search via ``angelo.cloth_refit_card``. Actions run Undoable operators in the card's bound scene.
"""

import contextlib
import json

import bpy

from . import (
    card_identity,
    card_keep_clear as keep,
    cloth_refit_card as card_mod,
    cloth_refit_ops as ops,
    live_windows,
)
from .cloth_body_eval import find_body_armature, score_body_candidate
from .cloth_refit_spec import (
    FIT_PRESET_BEND_STIFFNESS,
    FIT_PRESET_CLEARANCE_MM,
    FIT_PRESET_EASE_MM,
    FIT_PRESET_STIFFNESS,
    ORIG_COORDS_ATTR,
)
from .display_text import operator_reason
from .ui_text import iface_, n_, plural_

TITLE = n_("Clothing Refit")
WHY = n_("Refit garments to any avatar, repaint weights, and fix clipping")
GLYPH = "cloth_refit"
FAILED = n_("Clothing refit action could not run")

REFIT_CLEAN_UNRIGGED = n_("Refitted {garment} onto {body}: 0 clips (rest pose)")
RESTORE_DONE = n_("Restored original shape of {garment}")
CLIP_NEXT_STEP = n_("Click Repair Clipping or switch Fit to Loose.")

REST_CLEAN = n_("Rest-pose check clean on {garment}: 0 clipped vertices (rig the body to test movement poses)")
SCAN_CLEAN = n_("Pose sweep clean on {garment}: 0 clipped vertices across {poses} poses")
REPAIR_CLEAN = n_("Repaired {garment}: {pre} → 0 clipped vertices across {poses} poses")
REPAIR_REMAIN = n_("Repaired {garment}: {pre} → {post} clipped vertices across {poses} poses")
REPAIR_REST_CLEAN = n_("Repaired {garment} in rest pose: {pre} → 0 clipped vertices")
REPAIR_REST_REMAIN = n_("Repaired {garment} in rest pose: {pre} → {post} clipped vertices")

EXPORT_BOTH_DONE = n_("Saved shape key '{key}' and toggle '{prop}' on {controller}")
EXPORT_KEY_DONE = n_("Saved {mode} '{key}' on {garment}")
EXPORT_TOGGLE_DONE = n_("Created toggle '{prop}' on {controller} for {garment}")
EXPORT_DONE = n_("Created {mode} for {garment}")

POSE_LABELS = {
    "rest": n_("Rest Pose"),
    "arms_raised": n_("Arms Raised"),
    "arms_forward": n_("Arms Forward"),
    "torso_twist_l": n_("Torso Twist"),
    "torso_twist_r": n_("Torso Twist Right"),
    "crouch_bend": n_("Crouch Bend"),
    "shoulder_shrug": n_("Shoulder Shrug"),
    "stride_step": n_("Stride Step"),
    "seated_chair": n_("Seated Chair"),
    "deep_squat": n_("Deep Squat"),
    "cross_body_reach": n_("Cross-Body Reach"),
    "arm_overhead": n_("Arm Overhead"),
}
MULTI_CLEAN = n_("Fitted {count} stacked garments onto {body}: 0 body clips, 0 inter-layer clips")
MULTI_WARN = n_("Fitted {count} stacked garments onto {body}: {body_clips} body, {layer_clips} inter-layer clips")
FRAME_LABEL = n_("Frame {frame}")


def human_pose_label(pose_id):
    """Map an internal pose ID (such as ``arms_raised``) to a translated human-readable label."""
    if not pose_id:
        return iface_(POSE_LABELS["rest"])
    if pose_id in POSE_LABELS:
        return iface_(POSE_LABELS[pose_id])
    if pose_id.startswith("frame_") and pose_id[6:].isdigit():
        return iface_(FRAME_LABEL, frame=int(pose_id[6:]))
    return pose_id


def _export_mode_label(mode):
    for key, lbl in card_mod.EXPORT_CHOICES:
        if key == mode:
            return iface_(lbl)
    return mode


def _has_cached_original(garment):
    mesh = getattr(garment, "data", None)
    attrs = getattr(mesh, "attributes", None)
    if attrs is None or not hasattr(attrs, "get"):
        return False
    attr = attrs.get(ORIG_COORDS_ATTR)
    return attr is not None and len(getattr(attr, "data", ())) == len(getattr(mesh, "vertices", ()))


def _detect_selection(view_layer):
    """Infer ``(body_obj, garment_obj, selected_mesh_count)`` from selected meshes in ``view_layer``."""
    if view_layer is None:
        return None, None, 0
    active = getattr(view_layer.objects, "active", None)
    selected = [
        obj for obj in view_layer.objects
        if obj.type == "MESH" and obj.library is None and obj.select_get(view_layer=view_layer)
    ]
    if active is not None and active.type == "MESH" and active.library is None and active not in selected:
        selected.insert(0, active)
    count = len(selected)
    if count < 2:
        return (selected[0], None, count) if selected else (None, None, 0)

    body = max(selected, key=score_body_candidate)
    garment = next((o for o in selected if o != body), None)
    return body, garment, count


def _detect_body_and_garment(view_layer):
    """Infer ``(body_obj, garment_obj)`` from selected meshes in ``view_layer`` (no profile required)."""
    body, garment, _count = _detect_selection(view_layer)
    return body, garment


def _pair_key(body, garment):
    if body is None or garment is None or body == garment:
        return None
    return frozenset((int(body.session_uid), int(garment.session_uid)))


def _format_refit_status(garment_name, body_name, rec):
    clipped = int(rec.get("post_clipped_verts", 0))
    bones = int(rec.get("bone_groups_written", 0))
    if clipped > 0:
        title = plural_(
            clipped,
            "Refitted {garment} onto {body}: {count} clipped vertex remaining",
            "Refitted {garment} onto {body}: {count} clipped vertices remaining",
            garment=garment_name, body=body_name,
        )
        return card_mod.WARN_KIND, title, iface_(CLIP_NEXT_STEP)
    if bones > 0:
        title = plural_(
            bones,
            "Refitted {garment} onto {body}: 0 clips, {count} bone group",
            "Refitted {garment} onto {body}: 0 clips, {count} bone groups",
            garment=garment_name, body=body_name,
        )
    else:
        title = iface_(REFIT_CLEAN_UNRIGGED, garment=garment_name, body=body_name)
    return card_mod.SUCCESS_KIND, title, ""


def _format_clipping_status(action, garment_name, rec):
    pre = int(rec.get("pre_clipped_verts", 0))
    post = int(rec.get("post_clipped_verts", 0))
    pen = float(rec.get("post_max_penetration_mm", 0.0))
    pose = human_pose_label(rec.get("post_worst_pose", "rest"))
    poses = int(rec.get("movement_poses_count", max(0, len(rec.get("poses_evaluated", ())) - 1)))
    is_scan = (action == "scan_clipping")

    if poses == 0:
        if rec.get("clean"):
            if (not is_scan) and pre > 0:
                return card_mod.SUCCESS_KIND, iface_(REPAIR_REST_CLEAN, garment=garment_name, pre=pre), ""
            return card_mod.INFO_KIND if is_scan else card_mod.SUCCESS_KIND, iface_(REST_CLEAN, garment=garment_name), ""
        title = plural_(
            post,
            "Found {count} clipped vertex in rest pose ({pen:.1f} mm)",
            "Found {count} clipped vertices in rest pose ({pen:.1f} mm)",
            pen=pen,
        ) if is_scan else iface_(REPAIR_REST_REMAIN, garment=garment_name, pre=pre, post=post)
        return card_mod.WARN_KIND, title, iface_(CLIP_NEXT_STEP)

    if rec.get("clean"):
        if (not is_scan) and pre > 0:
            return card_mod.SUCCESS_KIND, iface_(REPAIR_CLEAN, garment=garment_name, pre=pre, poses=poses), ""
        return card_mod.INFO_KIND if is_scan else card_mod.SUCCESS_KIND, iface_(SCAN_CLEAN, garment=garment_name, poses=poses), ""
    title = plural_(
        post,
        "Found {count} clipped vertex across {poses} poses (worst: {pose}, {pen:.1f} mm)",
        "Found {count} clipped vertices across {poses} poses (worst: {pose}, {pen:.1f} mm)",
        poses=poses, pose=pose, pen=pen,
    ) if is_scan else iface_(REPAIR_REMAIN, garment=garment_name, pre=pre, post=post, poses=poses)
    return card_mod.WARN_KIND, title, iface_(CLIP_NEXT_STEP)


def _format_export_status(mode, garment_name, rec):
    mode_lbl = _export_mode_label(mode)
    key = rec.get("shape_key_name")
    prop = rec.get("toggle_property")
    ctrl = rec.get("controller")
    if mode == "BOTH" and key and prop and ctrl:
        return card_mod.SUCCESS_KIND, iface_(EXPORT_BOTH_DONE, key=key, prop=prop, controller=ctrl), ""
    if mode in ("SHAPE_KEY", "ORIGINAL_KEY") and key:
        return card_mod.SUCCESS_KIND, iface_(EXPORT_KEY_DONE, mode=mode_lbl, key=key, garment=garment_name), ""
    if mode == "TOGGLE" and prop and ctrl:
        return card_mod.SUCCESS_KIND, iface_(EXPORT_TOGGLE_DONE, prop=prop, controller=ctrl, garment=garment_name), ""
    return card_mod.SUCCESS_KIND, iface_(EXPORT_DONE, mode=mode_lbl, garment=garment_name), ""


class Live:
    """Reads live scene state and runs Undoable clothing refit operators in the card's bound scene."""

    def __init__(self, body, garment, scope=None):
        self._body = card_identity.Ref(body)
        self._garment = card_identity.Ref(garment)
        self._detected_pair = _pair_key(body, garment)
        self._swapped = False
        self._selected_count = 2 if self._detected_pair is not None else (1 if body is not None else 0)
        self._single_name = body.name if (body is not None and garment is None) else ""
        self._clipping_summary = ""
        self.card = None
        self.scope = scope

    def _scene_and_layer(self, host=None):
        from . import card_scene
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def swap(self):
        self._body, self._garment = self._garment, self._body
        self._swapped = not self._swapped
        self._clipping_summary = ""

    def _resolve(self, layer):
        live_b, live_g, sel_count = _detect_selection(layer)
        self._selected_count = sel_count
        live_pair = _pair_key(live_b, live_g)
        if live_pair is not None:
            if live_pair != self._detected_pair:
                self._body = card_identity.Ref(live_b)
                self._garment = card_identity.Ref(live_g)
                self._detected_pair = live_pair
                self._swapped = False
                self._clipping_summary = ""
                self._single_name = ""
                return live_b, live_g
            body, garment = self._body.get(), self._garment.get()
            valid_b = body is not None and body.type == "MESH" and (layer is None or layer.objects.get(body.name) == body)
            valid_g = garment is not None and garment.type == "MESH" and (layer is None or layer.objects.get(garment.name) == garment)
            if valid_b and valid_g:
                self._single_name = ""
                return body, garment
            self._body, self._garment = card_identity.Ref(live_b), card_identity.Ref(live_g)
            self._single_name = ""
            return live_b, live_g

        body, garment = self._body.get(), self._garment.get()
        valid_b = body is not None and body.type == "MESH" and (layer is None or layer.objects.get(body.name) == body)
        valid_g = garment is not None and garment.type == "MESH" and (layer is None or layer.objects.get(garment.name) == garment)
        if valid_b and valid_g:
            self._single_name = ""
            return body, garment
        self._detected_pair = None
        self._single_name = live_b.name if live_b is not None else ""
        return live_b, None

    def snapshot(self):
        _window, _scene, layer = self._scene_and_layer()
        body, garment = self._resolve(layer)
        arm = find_body_armature(body) if body is not None else None
        tracked = [obj for obj in (body, garment) if obj is not None]
        screen = keep.view_screen(tracked) if tracked else keep.NOTHING
        return card_mod.Snapshot(
            body_name=body.name if body is not None else "",
            garment_name=garment.name if garment is not None else "",
            armature_name=arm.name if arm is not None else "",
            garment_verts=len(garment.data.vertices) if garment is not None else 0,
            selected_count=self._selected_count,
            single_name=self._single_name,
            clipping_summary=self._clipping_summary,
            keep_clear=screen,
            has_original=_has_cached_original(garment) if garment is not None else False,
        )

    def apply(self, action, options, host):
        from . import card_scene

        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, card_mod.ERROR_KIND, iface_(card_scene.SCENE_GONE), ""
        body, garment = self._resolve(layer)
        if body is None or garment is None or body == garment:
            return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_HINT), ""

        has_armature = find_body_armature(body) is not None
        outer = {"window": window} if window is not None else {}
        area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
        if area is not None:
            outer["area"] = area
        # Only include extra live-selected garments when the displayed garment is actually selected (Astra P0-06).
        if garment.select_get(view_layer=layer):
            sel_garments = [
                obj for obj in layer.objects
                if obj.type == "MESH" and obj.library is None and obj != body and obj.select_get(view_layer=layer)
            ]
            if garment not in sel_garments:
                sel_garments.insert(0, garment)
        else:
            sel_garments = [garment]
        inner = {
            "scene": scene, "view_layer": layer,
            "active_object": garment, "object": garment,
            "selected_objects": (sel_garments + [body]) if action in ("refit_multilayer", "transfer_weights_only") else [garment, body],
        }
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as error:
            stack.close()
            return False, card_mod.ERROR_KIND, operator_reason(error), ""

        with stack:
            try:
                if action == "fabric_physics":
                    from .cloth_fabric_ops import open_fabric

                    result = open_fabric(garment, options.get("fabric_preset"))
                    if result & {"RUNNING_MODAL", "FINISHED"}:
                        return True, card_mod.INFO_KIND, "", ""
                    return False, card_mod.ERROR_KIND, iface_(FAILED), ""
                if action == "refit":
                    from .cloth_fabric_settings import garment_controls

                    key, _ = garment_controls(garment, options.get("fabric_preset"))
                    options = dict(options, fabric_preset=key or "AUTO")
                result = _invoke_op(
                    action, options, garment.name, body.name,
                    has_armature=has_armature,
                    garment_names=json.dumps([g.name for g in sel_garments]),
                )
            except (ValueError, ReferenceError, RuntimeError) as error:
                return False, card_mod.ERROR_KIND, operator_reason(error), ""

        if not (result & {"FINISHED"}):
            return False, card_mod.ERROR_KIND, iface_(FAILED), ""

        if action == "restore_original":
            self._clipping_summary = ""
            return True, card_mod.SUCCESS_KIND, iface_(RESTORE_DONE, garment=garment.name), ""
        if action == "transfer_weights_only":
            from . import weight_inpaint_ops as wt_ops
            rec_w = wt_ops.last_transfer_receipt()
            tlist = rec_w.get("targets") or ()
            n_t = max(1, len(tlist))
            return True, card_mod.SUCCESS_KIND, plural_(
                n_t,
                "Transferred weights from {body} to {count} garment: {direct} direct, {inpainted} inpainted",
                "Transferred weights from {body} to {count} garments: {direct} direct, {inpainted} inpainted",
                body=body.name, count=n_t,
                direct=sum(int(t.get("direct_samples", 0)) for t in tlist),
                inpainted=sum(int(t.get("inpainted_verts", 0)) for t in tlist),
            ), ""
        if action == "refit_multilayer":
            from . import cloth_multilayer_ops as multi_ops

            self._clipping_summary = ""
            rec_m = multi_ops.last_multilayer_receipt()
            cnt = int(rec_m.get("garment_count", 0))
            bc = int(rec_m.get("post_body_clipped_verts", 0))
            lc = int(rec_m.get("post_inter_layer_clipped_verts", 0))
            if bc == 0 and lc == 0:
                return True, card_mod.SUCCESS_KIND, iface_(MULTI_CLEAN, count=cnt, body=body.name), ""
            return True, card_mod.WARN_KIND, iface_(MULTI_WARN, count=cnt, body=body.name, body_clips=bc, layer_clips=lc), ""
        rec = ops.last_receipt()
        if action in ("scan_clipping", "fix_clipping"):
            kind, title, note = _format_clipping_status(action, garment.name, rec)
            self._clipping_summary = title
            return True, kind, title, note
        if action == "refit":
            self._clipping_summary = ""
            kind, title, note = _format_refit_status(garment.name, body.name, rec)
            return True, kind, title, note
        kind, title, note = _format_export_status(options["export_mode"], garment.name, rec)
        return True, kind, title, note


def _invoke_op(action, options, garment_name, body_name, *, has_armature=True, garment_names=""):
    if action == "restore_original":
        return bpy.ops.angelo.cloth_refit_restore("EXEC_DEFAULT", True, garment_name=garment_name)
    if action == "transfer_weights_only":
        return bpy.ops.angelo.weight_transfer(
            "EXEC_DEFAULT", True, source_name=body_name,
            target_names=garment_names or json.dumps([garment_name]),
            inpaint_mode=str(options.get("inpaint_mode", "POINT")),
            anatomy_guard=str(options.get("anatomy_guard", "AUTO")),
            preserve_rigid_islands=bool(options.get("preserve_rigid_islands", True)),
        )
    fabric = options.get("fabric_preset", "AUTO")
    fabric_val = "" if fabric == "AUTO" else str(fabric)
    wmode = str(options.get("weight_transfer_mode", "ROBUST_INPAINT"))
    if action == "refit_multilayer":
        from .weight_inpaint_spec import parse_name_list
        g_list = parse_name_list(garment_names) if garment_names else [garment_name]
        f_presets = ",".join(fabric_val if name == garment_name else "" for name in g_list) if fabric_val else ""
        return bpy.ops.angelo.cloth_refit_multilayer(
            "EXEC_DEFAULT", True, body_name=body_name, garment_names=garment_names or json.dumps([garment_name]),
            fabric_presets=f_presets, align_mode=options["align_mode"],
            match_rest_pose=bool(options["match_rest_pose"]),
            transfer_weights=bool(options["transfer_weights"]) and has_armature,
            weight_transfer_mode=wmode, inpaint_mode=str(options.get("inpaint_mode", "POINT")),
            anatomy_guard=str(options.get("anatomy_guard", "AUTO")),
            preserve_rigid_islands=bool(options["preserve_rigid_islands"]),
            tag_spring_chains=bool(options.get("tag_spring_chains", False)),
        )
    if action == "refit":
        preset = options["fit_preset"]
        return bpy.ops.angelo.cloth_refit(
            "EXEC_DEFAULT", True, garment_name=garment_name, body_name=body_name,
            align_mode=options["align_mode"], match_rest_pose=bool(options["match_rest_pose"]),
            clearance_mm=FIT_PRESET_CLEARANCE_MM.get(preset, 3.5), ease_mm=FIT_PRESET_EASE_MM.get(preset, 3.5),
            stiffness=0.82 if fabric_val else FIT_PRESET_STIFFNESS.get(preset, 0.78),
            bend_stiffness=0.35 if fabric_val else FIT_PRESET_BEND_STIFFNESS.get(preset, 0.30),
            fabric_preset=fabric_val, transfer_weights=bool(options["transfer_weights"]) and has_armature,
            weight_transfer_mode=wmode, inpaint_mode=str(options.get("inpaint_mode", "POINT")),
            anatomy_guard=str(options.get("anatomy_guard", "AUTO")),
            preserve_rigid_islands=bool(options["preserve_rigid_islands"]),
            tag_spring_chains=bool(options.get("tag_spring_chains", False)),
        )
    if action in ("scan_clipping", "fix_clipping"):
        fix_mode = options["fix_mode"]
        if (not has_armature) and fix_mode == "CORRECTIVE_KEYS":
            fix_mode = "REST_PUSH"
        preset = options.get("fit_preset", "STANDARD")
        return bpy.ops.angelo.cloth_refit_clipping(
            "EXEC_DEFAULT", True,
            garment_name=garment_name, body_name=body_name,
            pose_profile=str(options.get("pose_profile", "STANDARD")),
            fix_mode=fix_mode,
            clearance_mm=FIT_PRESET_CLEARANCE_MM.get(preset, 3.0),
            mask_covered_body=(fix_mode == "BODY_MASK"),
            preserve_rigid_islands=bool(options["preserve_rigid_islands"]),
            scan_only=(action == "scan_clipping"),
        )
    return bpy.ops.angelo.cloth_refit_export(
        "EXEC_DEFAULT", True,
        garment_name=garment_name, body_name=body_name,
        export_mode=options["export_mode"],
        sync_body_shape_keys=bool(options["sync_body_shape_keys"]),
        mask_covered_body=bool(options["mask_covered_body"]),
    )


class ANGELO_OT_cloth_refit_card(bpy.types.Operator):
    bl_idname = "angelo.cloth_refit_card"
    bl_label = "Clothing Refit"
    bl_description = "Refit any garment mesh to any avatar without conversion profiles"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import card_host, card_scene

        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
            body, garment = _detect_body_and_garment(scope.view_layer())
            scope.take([obj for obj in (body, garment) if obj is not None])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = Live(body, garment, scope)
        card = card_mod.ClothRefitCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_cloth_refit_card,)


def register():
    from . import chat_destinations

    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "cloth_refit", TITLE, WHY, glyph=GLYPH, order=57,
        operator="angelo.cloth_refit_card", owner="cloth_refit_ui", opens="card",
        keywords=("cloth", "clothing", "garment", "layer", "multilayer", "outfit", "refit", "weights", "clipping"),  # i18n: search keywords
    ))


def unregister():
    from . import card_host, chat_destinations

    chat_destinations.unregister("cloth_refit")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
