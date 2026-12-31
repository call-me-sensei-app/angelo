# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standalone Undoable ``angelo.weight_transfer`` Blender operator & Weight Paint menu hook.

Supports Object Mode (1 weighted source -> N selected targets) and Weight Paint Mode (active
mesh = target), with zero geometry mutation and full atomic multi-target validation.
"""

import json

import bpy

from . import card_scene
from .display_text import Text, error_message
from .ui_text import n_, plural_, rpt_
from .weight_inpaint_blender import run_weight_transfer_blender
from .weight_inpaint_spec import MAX_INFLUENCES_LIMIT, normalize_transfer_options
from .weight_inpaint_transaction import (
    last_weight_transfer_receipt,
    record_last_transfer_receipt,
    resolve_mode_aware_pair,
)

last_transfer_receipt = last_weight_transfer_receipt


def _parse_name_list(raw):
    text = str(raw or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
        except ValueError as err:
            raise ValueError(Text(n_("Malformed JSON target list: {reason}"), reason=str(err))) from err
        if not isinstance(parsed, list) or not all(isinstance(s, str) for s in parsed):
            raise ValueError(Text(n_("Target list JSON must be an array of object names")))
        names = [s.strip() for s in parsed if s.strip()]
        if not names:
            raise ValueError(Text(n_("Explicit target list cannot be empty")))
        return names
    return [s.strip() for s in text.split(",") if s.strip()]


def resolve_transfer_selection(context, source_name, target_names):
    """Resolve source mesh and target mesh list inside ``context.scene``."""
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    src_name = str(source_name or "").strip()
    src = scene.objects.get(src_name) if src_name else None
    if src_name and src is None:
        raise ValueError(Text(n_("Source mesh '{name}' was not found in the active scene"), name=src_name))
    raw_tgts = _parse_name_list(target_names)
    if str(target_names or "").strip() and not raw_tgts:
        raise ValueError(Text(n_("Explicit target list cannot be empty")))
    tgts = [scene.objects.get(nm) for nm in raw_tgts]
    if any(t is None for t in tgts):
        missing = next(nm for nm, t in zip(raw_tgts, tgts) if t is None)
        raise ValueError(Text(n_("Target mesh '{name}' was not found in the active scene"), name=missing))

    if src is None or not tgts:
        inferred_src, inferred_tgts = resolve_mode_aware_pair(scope)
        if src is None:
            src = inferred_src
        if not tgts:
            tgts = [o for o in inferred_tgts if o != src]

    if src is None or not tgts:
        act = scope.active()
        if act is not None and getattr(act, "mode", "OBJECT") == "WEIGHT_PAINT":
            raise ValueError(Text(n_("Choose a weighted Source Mesh to transfer weights onto '{name}'"), name=act.name))
        raise ValueError(Text(n_("Select a weighted source mesh and one or more target meshes")))
    scope.take([src] + tgts)
    return scope, scene, layer, src, tgts


class ANGELO_OT_weight_transfer(bpy.types.Operator):
    bl_idname = "angelo.weight_transfer"
    bl_label = "Robust Weight Transfer"
    bl_description = "One-click confidence-masked harmonic weight inpainting from source body to clothing/armor without moving geometry"
    bl_options = {"REGISTER", "UNDO"}

    source_name: bpy.props.StringProperty(name="Source Mesh", default="")
    target_names: bpy.props.StringProperty(name="Target Meshes (comma-separated)", default="")
    inpaint_mode: bpy.props.EnumProperty(
        name="Inpaint Mode",
        items=(("POINT", n_("Point / Cross-Shell"), n_("Couple double-sided cloth linings and detached trim across shells")),
               ("SURFACE", n_("Surface (Cotangent)"), n_("Intrinsic cotangent Laplacian strictly along mesh topology"))),
        default="POINT",
    )
    anatomy_guard: bpy.props.EnumProperty(
        name="Anatomy Guard",
        items=(("AUTO", n_("Auto"), n_("Enable humanoid part/limb isolation automatically when a humanoid rig is detected")),
               ("ON", n_("On"), n_("Require humanoid anatomical part isolation")),
               ("OFF", n_("Off"), n_("Pure geometry-driven transfer for non-humanoids, armor, and props"))),
        default="AUTO",
    )
    use_auto_distance: bpy.props.BoolProperty(name="Auto Max Distance", default=True)
    max_distance: bpy.props.FloatProperty(name="Max Distance", default=0.05, min=0.0005, max=5.0, subtype="DISTANCE")
    max_normal_angle: bpy.props.FloatProperty(name="Max Normal Angle", default=60.0, min=5.0, max=175.0)
    transfer_mask: bpy.props.StringProperty(name="Transfer Mask", default="")
    invert_transfer_mask: bpy.props.BoolProperty(name="Invert Transfer Mask", default=False)
    inpaint_mask: bpy.props.StringProperty(name="Inpaint Mask", default="")
    invert_inpaint_mask: bpy.props.BoolProperty(name="Invert Inpaint Mask", default=False)
    inpaint_threshold: bpy.props.FloatProperty(name="Inpaint Threshold", default=0.5, min=0.0, max=1.0)
    smooth_strength: bpy.props.FloatProperty(name="Smooth", default=0.25, min=0.0, max=1.0)
    max_influences: bpy.props.IntProperty(name="Limit Influences", default=4, min=0, max=MAX_INFLUENCES_LIMIT)
    preserve_rigid_islands: bpy.props.BoolProperty(name="Preserve Rigid Trim", default=True)
    write_diagnostic_vgroup: bpy.props.BoolProperty(
        name="Write Inpainted Inspection Group",
        description="Write a utility vertex group (_angelo_wt_inpainted) highlighting harmonically filled vertices",
        default=False,
    )
    bind_armature: bpy.props.EnumProperty(
        name="Armature Binding",
        items=(("AUTO", n_("Auto Bind"), n_("Add matching Armature modifier on unbound targets")),
               ("WEIGHTS_ONLY", n_("Weights Only"), n_("Only write vertex groups without modifying Armature modifiers")),
               ("MATCH_SOURCE", n_("Match Source"), n_("Sync Armature object and Preserve Volume from source"))),
        default="AUTO",
    )

    def invoke(self, context, _event):
        act = getattr(context, "active_object", None)
        in_wp = bool(act is not None and act.type == "MESH" and getattr(act, "mode", "OBJECT") == "WEIGHT_PAINT")
        if in_wp and not self.source_name:
            try:
                scope = card_scene.resolve(context)
                inferred_src, _tgts = resolve_mode_aware_pair(scope)
                if inferred_src is not None:
                    self.source_name = inferred_src.name
                if not self.target_names:
                    self.target_names = json.dumps([act.name])
            except Exception:
                pass
            return context.window_manager.invoke_props_dialog(self, width=340)
        return self.execute(context)

    def draw(self, context):
        layout = self.layout
        scene = getattr(context, "scene", None)
        act = getattr(context, "active_object", None)
        if scene is not None:
            layout.prop_search(self, "source_name", scene, "objects", text="Source Mesh")
        else:
            layout.prop(self, "source_name")
        layout.prop(self, "inpaint_mode")
        layout.prop(self, "anatomy_guard")
        layout.prop(self, "use_auto_distance")
        if not self.use_auto_distance:
            layout.prop(self, "max_distance")
        layout.prop(self, "max_normal_angle")
        layout.prop(self, "smooth_strength")
        layout.prop(self, "max_influences")
        if act is not None and act.type == "MESH":
            row_t = layout.row(align=True)
            row_t.prop_search(self, "transfer_mask", act, "vertex_groups", text="Transfer Mask")
            row_t.prop(self, "invert_transfer_mask", text="", icon="ARROW_LEFTRIGHT")
            row_i = layout.row(align=True)
            row_i.prop_search(self, "inpaint_mask", act, "vertex_groups", text="Inpaint Mask")
            row_i.prop(self, "invert_inpaint_mask", text="", icon="ARROW_LEFTRIGHT")
        else:
            layout.prop(self, "transfer_mask")
            layout.prop(self, "invert_transfer_mask")
            layout.prop(self, "inpaint_mask")
            layout.prop(self, "invert_inpaint_mask")
        if self.inpaint_mask:
            layout.prop(self, "inpaint_threshold")
        layout.prop(self, "bind_armature")
        layout.prop(self, "preserve_rigid_islands")
        layout.prop(self, "write_diagnostic_vgroup")

    def execute(self, context):
        try:
            _scope, _scene, layer, src, tgts = resolve_transfer_selection(context, self.source_name, self.target_names)
            opts = normalize_transfer_options(
                inpaint_mode=self.inpaint_mode,
                anatomy_guard=self.anatomy_guard,
                max_distance=None if self.use_auto_distance else self.max_distance,
                max_normal_angle=self.max_normal_angle,
                transfer_mask=self.transfer_mask,
                invert_transfer_mask=self.invert_transfer_mask,
                inpaint_mask=self.inpaint_mask,
                invert_inpaint_mask=self.invert_inpaint_mask,
                inpaint_threshold=self.inpaint_threshold,
                smooth_strength=self.smooth_strength,
                max_influences=self.max_influences,
                preserve_rigid_islands=self.preserve_rigid_islands,
                bind_armature=self.bind_armature,
            )
            res = run_weight_transfer_blender(
                src, tgts, options=opts, write_diagnostic_vgroup=bool(self.write_diagnostic_vgroup),
            )
        except (ValueError, OverflowError, RuntimeError, card_scene.Refused) as err:
            msg = error_message(err)
            record_last_transfer_receipt({"ok": False, "error": msg})
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}
        if layer is not None:
            layer.update()
        if res.get("all_noop_empty_mask"):
            self.report({"WARNING"}, rpt_("No vertices selected by Transfer Mask; weights left unchanged"))
            return {"FINISHED"}
        self.report({"INFO"}, plural_(
            int(res["target_count"]),
            "Transferred weights from '{src}' to {cnt} mesh: {direct} direct, {inp} inpainted ({ties} lining ties, {br} bridges)",
            "Transferred weights from '{src}' to {cnt} meshes: {direct} direct, {inp} inpainted ({ties} lining ties, {br} bridges)",
            src=src.name, cnt=res["target_count"],
            direct=res["total_direct_samples"], inp=res["total_inpainted_verts"],
            ties=res["total_shell_hard_ties"], br=res["total_shell_soft_bridges"],
        ))
        return {"FINISHED"}


def _draw_weight_paint_menu(self, _context):
    self.layout.separator()
    self.layout.operator("angelo.weight_transfer", text="Robust Weight Transfer (Angelo)")


CLASSES = (ANGELO_OT_weight_transfer,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    menu = getattr(bpy.types, "VIEW3D_MT_paint_weight", None)
    if menu is not None:
        menu.append(_draw_weight_paint_menu)


def unregister():
    menu = getattr(bpy.types, "VIEW3D_MT_paint_weight", None)
    if menu is not None:
        try:
            menu.remove(_draw_weight_paint_menu)
        except ValueError:
            pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
