# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character Precision Pack UI bridge, Undoable RBF/Audit operators, and + menu / F3 registration.

Opens the non-modal ``CharPrecisionCard`` corner card from chat bar
``+ -> Model -> Character Precision`` and F3 search via ``angelo.char_precision_card``.
"""

import contextlib
import os

import bpy

from . import (
    card_identity,
    card_keep_clear as keep,
    card_scene,
    char_precision_card as card_mod,
    char_precision_extra_ops as extra_ops,
    hair_sculpt_layers as hair_layers,
    live_windows,
    poly_flow_extrude as poly_ops,
    pose_space_rbf as rbf_mod,
    ref_board_overlay as ref_ov,
)
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .cloth_refit_pipeline import _mesh_world_arrays
from .cloth_refit_weights import find_body_armature
from .display_text import operator_reason, Text, error_message
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Character Precision")
WHY = n_("Manual surface retopology, loop curvature flow, push-pull extrude, pose correctives, and 5-view audit")
GLYPH = "char_precision"
FAILED = n_("Character Precision action could not run")
RETOPO_STARTED = n_("Click 4 dots on the surface to build a quad (M: Mirror, R: Relax, Enter: Finish)")
FLOW_DONE = n_("Set Flow adjusted {n} vertices (max {mm} mm)")
FLOW_CONNECT_DONE = n_("Flow Connect inserted {e} edges ({n} vertices fitted)")
EXT_DONE = n_("Smart Extrude finished ({faces} faces)")
RBF_DONE = n_("Captured RBF corrective '{key}' (max {mm} mm)")
AUDIT_DONE = n_("5-View Audit ({mode}): min IoU {iou}, worst p95 {p95} mm ({tris} tris)")
AUDIT_SHEET_DONE = n_("Audit sheet saved to {file} ({status}, min IoU {iou}, {mode})")
DIAG_SHEET_DONE = n_("Diagnostic sheet saved to {file}")
DIAG_SHEET_DONE_EDITOR = n_("Diagnostic sheet saved to {file} and shown in Image Editor")
AUDIT_STATUS_PASS = n_("Pass")
AUDIT_STATUS_FAIL = n_("Needs Fix")
REF_IMAGES_PICK = n_("Choose a reference image in the file browser")
HAIR_POLISH_DONE = n_("Polished {layers} ({verts} cleared)")
AUDIT_CLEARED = n_("Cleared 3D silhouette gap overlay")
HAIR_NONE_HINT = n_("No hair layer meshes found in the scene.")

_LAST_PRECISION_RECEIPT = {}


def last_precision_receipt():
    return dict(_LAST_PRECISION_RECEIPT)


def _detect_scene_targets(view_layer):
    if view_layer is None:
        return None, None, None
    sel = [o for o in view_layer.objects if o.type == "MESH" and o.library is None and o.select_get(view_layer=view_layer)]
    active = getattr(view_layer.objects, "active", None)
    if active is not None and active.type == "MESH" and active.library is None and active not in sel:
        sel.insert(0, active)
    if not sel:
        return None, None, None
    mesh = sel[0]
    ref = sel[1] if len(sel) > 1 else None
    arm = find_body_armature(mesh)
    return mesh, ref, arm


def _scene_hair_objects(scene, view_layer):
    if scene is None:
        return []
    tagged = [o for o in scene.objects if o.type == "MESH" and hair_layers.HAIR_LAYER_PROP in o]
    if tagged:
        return tagged
    if view_layer is not None:
        return [o for o in view_layer.objects.selected if o.type == "MESH" and o.library is None]
    return []


def _resolve_precision_mesh(context, object_name="", ref_name=""):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    obj = scene.objects.get(object_name) if object_name else scope.active()
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("Select a mesh object first")))
    ref = scene.objects.get(ref_name) if ref_name else None
    taken = [obj] + ([ref] if ref is not None and ref != obj else [])
    scope.take(taken)
    return scope, scene, layer, obj, ref


def _audit_mode_label(mode_key):
    return iface_(ref_ov.MODE_LABELS.get(str(mode_key or "").upper(), ref_ov.MODE_LABELS["SELF_SYMMETRY"]))


def _hair_layer_label(layer_key):
    from .char_precision_spec import HAIR_LAYER_LABELS
    lmap = dict(HAIR_LAYER_LABELS)
    return iface_(lmap.get(str(layer_key or "").upper(), HAIR_LAYER_LABELS[0][1]))


class ANGELO_OT_pose_rbf_capture(bpy.types.Operator):
    bl_idname = "angelo.pose_rbf_capture"
    bl_label = "Capture Pose-Space RBF Corrective"
    bl_description = "Capture a posed sculpt through the rig, including Preserve Volume, and drive it from the bone pose"
    bl_options = {"REGISTER", "UNDO"}

    object_name: bpy.props.StringProperty(name="Mesh", default="")
    posed_target_name: bpy.props.StringProperty(name="Posed Target Mesh", default="")
    bone_name: bpy.props.StringProperty(name="Bone", default="")
    shape_key_name: bpy.props.StringProperty(name="Shape Key", default="")
    kernel: bpy.props.StringProperty(name="Kernel", default="GAUSSIAN")
    radius_deg: bpy.props.FloatProperty(name="Radius (deg)", default=45.0, min=5.0, max=180.0)
    mirror_x: bpy.props.BoolProperty(name="Mirror L/R", default=True)
    replace_existing: bpy.props.BoolProperty(name="Replace Existing", default=False)

    def execute(self, context):
        try:
            _scope, _scene, layer, obj, posed_obj = _resolve_precision_mesh(context, self.object_name, self.posed_target_name)
            check_writable_targets([obj])
            if posed_obj is not None:
                check_readable_meshes([posed_obj])
            arm = find_body_armature(obj)
            if arm is None:
                raise ValueError(Text(n_("Target mesh must be bound to an armature")))
            bname = self.bone_name.strip() or (arm.data.bones.active.name if arm.data.bones.active is not None else "")
            if not bname:
                raise ValueError(Text(n_("Select an active pose bone on the armature first")))
            rec = rbf_mod.capture_pose_rbf_corrective(
                obj, arm, bname,
                shape_key_name=self.shape_key_name.strip(),
                kernel=self.kernel or "GAUSSIAN",
                radius_deg=self.radius_deg,
                posed_target_mesh=posed_obj,
                mirror_x=self.mirror_x,
                view_layer=layer,
                replace_existing=self.replace_existing,
            )
            if layer is not None:
                layer.update()
        except (ValueError, IndexError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_PRECISION_RECEIPT.clear()
        _LAST_PRECISION_RECEIPT.update(rec)
        self.report({"INFO"}, rpt_("Captured RBF corrective '{key}'", key=rec["shape_key_name"]))
        return {"FINISHED"}


class ANGELO_OT_ref_board_audit(bpy.types.Operator):
    bl_idname = "angelo.ref_board_audit"
    bl_label = "Run 5-View Reference Silhouette Audit"
    bl_description = "Score active character mesh across front/back/left/right/top views and display 3D IN/OUT gaps"
    bl_options = {"REGISTER"}

    object_name: bpy.props.StringProperty(name="Mesh", default="")
    reference_name: bpy.props.StringProperty(name="Reference Mesh", default="")
    install_overlay: bpy.props.BoolProperty(name="Show 3D Gap Overlay", default=True)

    def execute(self, context):
        try:
            _scope, scene, _layer, obj, ref = _resolve_precision_mesh(context, self.object_name, self.reference_name)
            check_readable_meshes([obj] + ([ref] if ref is not None else []))
            tv, _te, tt = _mesh_world_arrays(obj)
            rv, rt = (None, None)
            if ref is not None:
                rv, _re, rt = _mesh_world_arrays(ref)
            rec = ref_ov.audit_meshes_five_views(tv, tt, rv, rt, scene=scene)
            if self.install_overlay:
                ref_ov.set_overlay_report(rec)
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_PRECISION_RECEIPT.clear()
        _LAST_PRECISION_RECEIPT.update(rec)
        self.report({"INFO"}, rpt_(
            "5-View Audit ({mode}): min IoU {iou}, worst p95 {p95} mm",
            mode=_audit_mode_label(rec.get("mode")),
            iou="%.3f" % rec["min_iou"], p95="%.2f" % rec["worst_p95_mm"],
        ))
        return {"FINISHED"}


class Live:
    """Reads live scene state and dispatches Undoable Character Precision operators."""

    def __init__(self, mesh, ref, scope=None):
        self._mesh = card_identity.Ref(mesh)
        self._ref = card_identity.Ref(ref)
        self._hair_mode = "NORMAL"
        self._hair_solo_layer = ""
        self.card = None
        self.scope = scope

    def _scene_and_layer(self, host=None):
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def _resolve(self, layer):
        lm, lr, _la = _detect_scene_targets(layer)
        mesh = self._mesh.get()
        ref = self._ref.get()
        ok_m = mesh is not None and mesh.type == "MESH" and (layer is None or layer.objects.get(mesh.name) == mesh)
        ok_r = ref is not None and ref.type == "MESH" and (layer is None or layer.objects.get(ref.name) == ref)
        if lm is not None:
            self._mesh, mesh = card_identity.Ref(lm), lm
        elif not ok_m:
            mesh = None
        if lr is not None:
            self._ref, ref = card_identity.Ref(lr), lr
        elif not ok_r:
            ref = None
        arm = find_body_armature(mesh) if mesh is not None else None
        return mesh, ref, arm

    def snapshot(self):
        _w, scene, layer = self._scene_and_layer()
        mesh, ref, arm = self._resolve(layer)
        tracked = [o for o in (mesh, ref) if o is not None]
        tris = sum(max(1, len(p.vertices) - 2) for p in mesh.data.polygons) if mesh is not None else 0
        bone = arm.data.bones.active.name if (arm is not None and arm.data.bones.active is not None) else ""
        tagged_hair = [o for o in scene.objects if o.type == "MESH" and hair_layers.HAIR_LAYER_PROP in o] if scene else []
        return card_mod.Snapshot(
            mesh_name=mesh.name if mesh is not None else "",
            ref_name=ref.name if ref is not None else "",
            armature_name=arm.name if arm is not None else "",
            active_bone=bone,
            tri_count=tris,
            in_edit_mode=(mesh is not None and getattr(mesh, "mode", "OBJECT") == "EDIT"),
            rbf_count=len(rbf_mod._read_rbf_table(mesh)) if mesh is not None else 0,
            overlay_active=bool(ref_ov._OVERLAY_STATE["active"]),
            hair_view_mode=self._hair_mode,
            hair_solo_layer=self._hair_solo_layer,
            hair_layer_count=len(tagged_hair),
            keep_clear=keep.view_screen(tracked) if tracked else keep.NOTHING,
        )

    def apply(self, action, options, host):
        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, card_mod.ERROR_KIND, iface_(card_scene.SCENE_GONE), ""
        if action == "clear_audit":
            ref_ov.clear_overlay()
            return True, card_mod.INFO_KIND, iface_(AUDIT_CLEARED), ""
        if action in ("solo_hair_layer", "explode_hair_layers", "show_all_hair_layers"):
            hair_objs = _scene_hair_objects(scene, layer)
            if not hair_objs:
                return False, card_mod.ERROR_KIND, iface_(HAIR_NONE_HINT), ""
            layer_name = str(options.get("hair_layer", "UNDER")).upper()
            mode = "SOLO" if action == "solo_hair_layer" else ("EXPLODED" if action == "explode_hair_layers" else "NORMAL")
            res = hair_layers.set_hair_layer_view(hair_objs, mode=mode, solo_layer=layer_name)
            self._hair_mode = mode
            self._hair_solo_layer = layer_name if mode == "SOLO" else ""
            layer.update()
            bpy.ops.ed.undo_push(message=f"Hair Layer View {mode}")  # i18n: Blender undo step label
            cnt = res["updated_layers"]
            if mode == "SOLO":
                return True, card_mod.SUCCESS_KIND, plural_(
                    cnt,
                    "Soloed hair layer '{layer}' across {count} hair object",
                    "Soloed hair layer '{layer}' across {count} hair objects",
                    layer=_hair_layer_label(layer_name),
                ), ""
            if mode == "EXPLODED":
                return True, card_mod.SUCCESS_KIND, plural_(
                    cnt,
                    "Exploded {count} hair layer object for inspection",
                    "Exploded {count} hair layer objects for inspection",
                ), ""
            return True, card_mod.SUCCESS_KIND, plural_(
                cnt,
                "Restored {count} hair layer object",
                "Restored all {count} hair layer objects",
            ), ""

        mesh, ref, _arm = self._resolve(layer)
        outer = {"window": window} if window is not None else {}
        area = (next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None)
                if (window is not None and not bpy.app.background) else None)
        if area is not None:
            outer["area"] = area

        if action in ("load_ref_images", "polish_hair_layers", "capture_turnaround_png", "capture_silhouette_png"):
            inner = {"scene": scene, "view_layer": layer}
            if mesh is not None:
                inner["active_object"] = mesh
                inner["object"] = mesh
            stack = contextlib.ExitStack()
            try:
                stack.enter_context(bpy.context.temp_override(**outer))
                stack.enter_context(bpy.context.temp_override(**inner))
            except TypeError as err:
                stack.close()
                return False, card_mod.ERROR_KIND, operator_reason(err), ""
            with stack:
                try:
                    if action == "load_ref_images":
                        raw_preset = scene.get("angelo_ref_board_paths")
                        if isinstance(raw_preset, str):
                            try:
                                import json as _json
                                parsed = _json.loads(raw_preset)
                                has_preset = isinstance(parsed, dict) and any(bool(v) for v in parsed.values())
                            except ValueError:
                                has_preset = False
                        else:
                            has_preset = isinstance(raw_preset, dict) and any(bool(v) for v in raw_preset.values())
                        exec_ctx = "EXEC_DEFAULT" if (has_preset or bpy.app.background or window is None) else "INVOKE_DEFAULT"
                        res = bpy.ops.angelo.ref_board_load_images(exec_ctx, True)
                        if res & {"RUNNING_MODAL"}:
                            return True, card_mod.INFO_KIND, iface_(REF_IMAGES_PICK), ""
                    elif action in ("capture_turnaround_png", "capture_silhouette_png"):
                        res = bpy.ops.angelo.visual_diagnostic_sheet(
                            "EXEC_DEFAULT", True,
                            object_name=mesh.name if mesh is not None else "",
                            mode="SILHOUETTE" if action == "capture_silhouette_png" else "TURNAROUND",
                        )
                    else:
                        res = bpy.ops.angelo.hair_sculpt_polish("EXEC_DEFAULT", True)
                except (ReferenceError, RuntimeError) as err:
                    return False, card_mod.ERROR_KIND, operator_reason(err), ""
            if not (res & {"FINISHED"}):
                return False, card_mod.ERROR_KIND, iface_(FAILED), ""
            r = extra_ops.last_extra_receipt()
            if action in ("capture_turnaround_png", "capture_silhouette_png"):
                fname = os.path.basename(str(r.get("out_path") or "")) or "diagnostic_sheet.png"
                msg = DIAG_SHEET_DONE_EDITOR if r.get("opened_in_editor") else DIAG_SHEET_DONE
                return True, card_mod.SUCCESS_KIND, iface_(msg, file=fname), ""
            if action == "load_ref_images":
                return True, card_mod.SUCCESS_KIND, plural_(
                    len(r.get("loaded_views", ())),
                    "Loaded {count} orthographic reference plane",
                    "Loaded {count} orthographic reference planes",
                ), ""
            layers_txt = plural_(int(r.get("hair_layers", 0)), "{count} hair layer", "{count} hair layers")
            verts_txt = plural_(int(r.get("pushed_verts", 0)), "{count} vert", "{count} verts")
            return True, card_mod.SUCCESS_KIND, iface_(HAIR_POLISH_DONE, layers=layers_txt, verts=verts_txt), ""

        if mesh is None:
            return False, card_mod.ERROR_KIND, iface_(card_mod.SELECT_MESH_HINT), ""

        inner = {"scene": scene, "view_layer": layer, "active_object": mesh, "object": mesh}
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as err:
            stack.close()
            return False, card_mod.ERROR_KIND, operator_reason(err), ""

        with stack:
            try:
                if action == "retopo_draw":
                    res = bpy.ops.angelo.retopo_surface_draw("INVOKE_DEFAULT")
                    if res & {"RUNNING_MODAL", "FINISHED"}:
                        return True, card_mod.INFO_KIND, iface_(RETOPO_STARTED), ""
                    return False, card_mod.ERROR_KIND, iface_(FAILED), ""
                if action == "set_flow":
                    res = bpy.ops.angelo.mesh_set_flow("EXEC_DEFAULT", True, object_name=mesh.name)
                elif action == "flow_connect":
                    res = bpy.ops.angelo.mesh_flow_connect("EXEC_DEFAULT", True, object_name=mesh.name)
                elif action == "smart_extrude":
                    res = bpy.ops.angelo.mesh_smart_extrude("EXEC_DEFAULT", True, object_name=mesh.name)
                elif action == "capture_rbf":
                    res = bpy.ops.angelo.pose_rbf_capture(
                        "EXEC_DEFAULT", True, object_name=mesh.name,
                        posed_target_name=ref.name if ref is not None else "",
                        kernel=options["kernel"],
                        radius_deg=float(options.get("radius_deg", 45.0)),
                        mirror_x=bool(options["mirror_x"]),
                    )
                elif action == "export_audit_sheet":
                    res = bpy.ops.angelo.ref_board_audit_sheet(
                        "EXEC_DEFAULT", True, object_name=mesh.name,
                        reference_name=ref.name if ref is not None else "",
                    )
                else:
                    res = bpy.ops.angelo.ref_board_audit(
                        "EXEC_DEFAULT", True, object_name=mesh.name,
                        reference_name=ref.name if ref is not None else "",
                    )
            except (ReferenceError, RuntimeError) as err:
                return False, card_mod.ERROR_KIND, operator_reason(err), ""

        if not (res & {"FINISHED"}):
            return False, card_mod.ERROR_KIND, iface_(FAILED), ""
        if action == "set_flow":
            r = poly_ops.last_poly_receipt()
            return True, card_mod.SUCCESS_KIND, iface_(FLOW_DONE, n=r.get("verts_adjusted", 0), mm=r.get("max_disp_mm", 0.0)), ""
        if action == "flow_connect":
            r = poly_ops.last_poly_receipt()
            return True, card_mod.SUCCESS_KIND, iface_(FLOW_CONNECT_DONE, e=r.get("inserted_edges", 0), n=r.get("verts_adjusted", 0)), ""
        if action == "smart_extrude":
            r = poly_ops.last_poly_receipt()
            return True, card_mod.SUCCESS_KIND, iface_(EXT_DONE, faces=r.get("post_faces", 0)), ""
        if action == "export_audit_sheet":
            r = extra_ops.last_extra_receipt()
            sil = r.get("silhouette") or {}
            fname = os.path.basename(str(r.get("out_path") or "")) or "audit_sheet.json"
            status_txt = iface_(AUDIT_STATUS_PASS if r.get("passed") else AUDIT_STATUS_FAIL)
            return True, card_mod.SUCCESS_KIND, iface_(
                AUDIT_SHEET_DONE, file=fname, status=status_txt,
                iou="%.3f" % sil.get("min_iou", 1.0), mode=_audit_mode_label(sil.get("mode")),
            ), ""
        r = last_precision_receipt()
        if action == "capture_rbf":
            return True, card_mod.SUCCESS_KIND, iface_(RBF_DONE, key=r.get("shape_key_name", ""), mm=r.get("max_delta_mm", 0.0)), ""
        return True, card_mod.SUCCESS_KIND, iface_(
            AUDIT_DONE, mode=_audit_mode_label(r.get("mode")),
            iou="%.3f" % r.get("min_iou", 1.0), p95="%.2f" % r.get("worst_p95_mm", 0.0), tris=r.get("tri_count", 0),
        ), ""


class ANGELO_OT_char_precision_card(bpy.types.Operator):
    bl_idname = "angelo.char_precision_card"
    bl_label = "Character Precision"
    bl_description = "Manual surface retopology, Set Flow, Smart Extrude, Pose-Space RBF and 5-View Reference Audit"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import card_host

        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
            mesh, ref, _arm = _detect_scene_targets(scope.view_layer())
            scope.take([o for o in (mesh, ref) if o is not None])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = Live(mesh, ref, scope)
        card = card_mod.CharPrecisionCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_pose_rbf_capture, ANGELO_OT_ref_board_audit, ANGELO_OT_char_precision_card)


def _on_rbf_load_post(*_args):
    rbf_mod.arm_rbf_handlers_for_scene()


_on_rbf_load_post._bpy_persistent = True


def register():
    from . import app_hooks, chat_destinations

    extra_ops.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    app_hooks.add_handler(bpy.app.handlers.load_post, _on_rbf_load_post)
    chat_destinations.register(chat_destinations.Feature(
        "char_precision", TITLE, WHY, glyph=GLYPH, order=59,
        operator="angelo.char_precision_card", owner="char_precision_ui", opens="card",
        keywords=("retopo", "retopology", "quad draw", "set flow", "smart extrude", "rbf", "corrective", "silhouette", "turnaround", "hair layers"),  # i18n: search keywords
    ))


def unregister():
    from . import app_hooks, card_host, chat_destinations

    app_hooks.remove_handler(bpy.app.handlers.load_post, _on_rbf_load_post)
    rbf_mod.unregister_rbf_runtime_handler()
    chat_destinations.unregister("char_precision")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    extra_ops.unregister()
