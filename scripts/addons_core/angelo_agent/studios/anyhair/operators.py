# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Headless-safe Blender operators for Prefab Quad Scalp fitting and Maya XGen Groom export."""

import os

try:
    import bpy
except ImportError:
    bpy = None

from ...refusal_codes import RefusalError
from ...ui_text import n_, rpt_
from .export_xgen import export_groom_xgen
from .prefab_scalp import fit_prefab_scalp_to_mesh


if bpy is not None:
    class ANGELO_OT_fit_prefab_scalp(bpy.types.Operator):
        """Fit a procedural quad-disk binding scalp onto the active head or hair mesh"""

        bl_idname = "angelo.fit_prefab_scalp"
        bl_label = "Fit Prefab Quad Scalp"
        bl_description = "Generate and BVH-fit a seam-free quad-disk scalp with circular UVs for volumetric hair binding"
        bl_options = {"REGISTER", "UNDO"}

        preset: bpy.props.EnumProperty(
            name="Profile",
            items=[
                ("AUTO", "Auto", "Blend realistic and anime hairlines from cranial aspect"),
                ("REALISTIC", "Realistic", "Natural anatomical hairline and nape"),
                ("ANIME", "Anime", "Higher stylized anime crown and hairline"),
            ],
            default="AUTO",
        )
        resolution: bpy.props.IntProperty(name="Resolution", default=32, min=12, max=96)
        forward_axis: bpy.props.EnumProperty(
            name="Front Axis",
            items=[("-Y", "-Y (Blender Front)", ""), ("AUTO", "Auto (-Y)", ""), ("+Y", "+Y", ""), ("+X", "+X", ""), ("-X", "-X", "")],
            default="-Y",
        )

        def execute(self, context):
            obj = context.active_object
            if obj is None or obj.type != "MESH":
                self.report({"WARNING"}, n_("Select a head or hair mesh object first."))
                return {"CANCELLED"}
            try:
                s_obj, info = fit_prefab_scalp_to_mesh(
                    context.scene, obj, head_obj=obj, preset=self.preset,
                    resolution=self.resolution, forward_axis=self.forward_axis,
                )
            except (ValueError, RefusalError) as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            self.report(
                {"INFO"},
                rpt_(n_("Fitted prefab scalp '{name}' ({quads} quads)"), name=s_obj.name, quads=info["quads"]),
            )
            return {"FINISHED"}

    class ANGELO_OT_export_groom_xgen(bpy.types.Operator):
        """Export active Hair Curves to a Maya XGen bundle (Y-up cm .abc + UV scalp .obj + Maya script)"""

        bl_idname = "angelo.export_groom_xgen"
        bl_label = "Export Maya XGen Groom (.abc)"
        bl_description = "Export Hair Curves as Maya XGen Classic cubic B-spline guides or Interactive Groom cache"
        bl_options = {"REGISTER"}

        filepath: bpy.props.StringProperty(subtype="FILE_PATH", default="")
        filter_glob: bpy.props.StringProperty(default="*.abc", options={"HIDDEN"})
        profile: bpy.props.EnumProperty(
            name="Profile",
            items=[
                ("GUIDES", "Classic Guides (Cubic B-Splines)", "Editable individual Maya NURBS guide curves"),
                ("INTERACTIVE", "Interactive Groom Cache", "Unified strands archive for Maya Curve-to-Spline"),
            ],
            default="GUIDES",
        )
        scale_mode: bpy.props.EnumProperty(
            name="Scale",
            items=[
                ("SCENE_METERS_TO_CM", "Meters to cm (100x)", "Standard Blender meters to Maya cm"),
                ("RAW_CM", "Raw cm (1x)", "Keep raw numeric units"),
                ("GROOM_CALIBRATED", "Auto Calibrated", "Auto-calibrate scene scale to Maya cm"),
                ("CUSTOM", "Custom", "Use custom cm per Blender unit"),
            ],
            default="SCENE_METERS_TO_CM",
        )
        custom_scale_cm: bpy.props.FloatProperty(name="Custom cm/unit", default=100.0, min=0.01, max=10000.0)

        def invoke(self, context, _event):
            obj = context.active_object
            if obj is None or obj.type != "CURVES":
                self.report({"WARNING"}, n_("Select a Hair Curves object first."))
                return {"CANCELLED"}
            if not self.filepath:
                from ...studio_command_palette import resolve_project_output_dir
                safe = "".join(c if (c.isalnum() or c in "_-") else "_" for c in obj.name)[:36] or "Angelo_XGen"
                self.filepath = resolve_project_output_dir("Exports/XGen", filename=f"{safe}_XGen_{self.profile.lower()}.abc")
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}

        def execute(self, context):
            obj = context.active_object
            if obj is None or obj.type != "CURVES":
                self.report({"WARNING"}, n_("Select a Hair Curves object first."))
                return {"CANCELLED"}
            raw_path = (self.filepath or "").strip()
            if not raw_path:
                from ...studio_command_palette import resolve_project_output_dir
                safe = "".join(c if (c.isalnum() or c in "_-") else "_" for c in obj.name)[:36] or "Angelo_XGen"
                raw_path = resolve_project_output_dir("Exports/XGen", filename=f"{safe}_XGen_{self.profile.lower()}.abc")
            path = bpy.path.abspath(raw_path)
            if not path.lower().endswith(".abc"):
                path = f"{path}.abc"
            try:
                res = export_groom_xgen(
                    obj, path, profile=self.profile, scale_mode=self.scale_mode,
                    custom_scale_cm=self.custom_scale_cm,
                )
            except RefusalError as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            self.report(
                {"INFO"},
                rpt_(n_("Exported Maya XGen {profile} ({curves} curves) -> {filepath}"),
                     profile=res["profile"], curves=res["curves"], filepath=res["filepath"]),
            )
            return {"FINISHED"}

    CLASSES = (ANGELO_OT_fit_prefab_scalp, ANGELO_OT_export_groom_xgen)
else:
    CLASSES = ()


def register():
    if bpy is None:
        return
    for cls in CLASSES:
        if not hasattr(bpy.types, cls.__name__):
            bpy.utils.register_class(cls)


def unregister():
    if bpy is None:
        return
    for cls in reversed(CLASSES):
        if hasattr(bpy.types, cls.__name__):
            bpy.utils.unregister_class(cls)
